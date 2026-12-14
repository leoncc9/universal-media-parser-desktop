"""Native Windows Desktop App wrapper (Edge WebView2 via pywebview) for Universal Media Parser."""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

# Ensure UTF-8 and FFmpeg availability when launched directly via pythonw.exe
os.environ.setdefault("PYTHONUTF8", "1")
for _ff_candidate in (Path(r"D:\ffmpeg\bin"), Path(r"C:\ffmpeg\bin")):
    if _ff_candidate.is_dir() and str(_ff_candidate).lower() not in os.environ.get("PATH", "").lower():
        os.environ["PATH"] = str(_ff_candidate) + os.pathsep + os.environ.get("PATH", "")

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

LOG_PATH = BASE_DIR / "desktop.log"
ICON_PATH = BASE_DIR / "assets" / "app.ico"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("PARSER_PORT", "8780"))
APP_TITLE = "万能媒体解析台 · Universal Parser"
APP_USER_MODEL_ID = "UniversalMediaParser.Desktop"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8")],
)
logger = logging.getLogger("local_universal_parser.desktop")

from aiohttp import web  # noqa: E402
import webview  # noqa: E402

from parser_engine import LocalUniversalParser  # noqa: E402
from server import create_app  # noqa: E402


def _set_windows_app_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _apply_windows_chrome(title: str, icon_path: Path) -> None:
    """Apply dark titlebar and custom icon to the native Win32 top-level window."""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = 0
        for _ in range(30):
            hwnd = user32.FindWindowW(None, title)
            if hwnd:
                break
            time.sleep(0.1)
        if not hwnd:
            return
        # Windows 10/11 dark titlebar (DWMWA_USE_IMMERSIVE_DARK_MODE = 20, fallback 19)
        dark = ctypes.c_int(1)
        for attr in (20, 19):
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        # Set small (16x16) and big (32x32) window icons from app.ico
        if icon_path.is_file():
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            h_small = user32.LoadImageW(0, str(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            h_big = user32.LoadImageW(0, str(icon_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
    except Exception as exc:
        logger.warning("Apply Windows chrome warning: %s", exc)


def _read_win32_clipboard() -> str:
    if os.name != "nt":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(0):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _write_win32_clipboard(text: str) -> bool:
    if os.name != "nt":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    buf = ctypes.create_unicode_buffer(text)
    size_bytes = ctypes.sizeof(buf)
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, size_bytes)
    if not hmem:
        return False
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        return False
    ctypes.memmove(ptr, ctypes.addressof(buf), size_bytes)
    kernel32.GlobalUnlock(hmem)

    if not user32.OpenClipboard(0):
        return False
    try:
        user32.EmptyClipboard()
        return bool(user32.SetClipboardData(CF_UNICODETEXT, hmem))
    finally:
        user32.CloseClipboard()


def _is_our_server_healthy(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/health", timeout=1.2) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(data.get("ok") and "enabledPlatforms" in data)
    except Exception:
        return False


def _pick_free_port(host: str, preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, preferred))
            return preferred
        except OSError:
            s.bind((host, 0))
            return int(s.getsockname()[1])


class EmbeddedServerThread:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._run, name="ParserServer", daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(timeout=15):
            raise TimeoutError("本地解析服务启动超时")
        if self._error is not None:
            raise RuntimeError(f"本地解析服务启动失败: {self._error}") from self._error

    def stop(self) -> None:
        if self._loop and self._stop_event and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop_event.set)
        self._thread.join(timeout=6)

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve())
        except Exception as exc:
            self._error = exc
            self._ready.set()
            logger.exception("Embedded server failed")
        finally:
            try:
                loop.close()
            except Exception:
                pass

    async def _serve(self) -> None:
        self._stop_event = asyncio.Event()
        engine = LocalUniversalParser()
        app = create_app(engine)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        logger.info("Embedded parser backend ready at http://%s:%d/", self.host, self.port)
        self._ready.set()
        try:
            await self._stop_event.wait()
        finally:
            await runner.cleanup()


class DesktopApi:
    """JS <-> Python native desktop bridge exposed at window.pywebview.api."""

    def __init__(self) -> None:
        self._window: Any = None

    def ping(self) -> dict[str, Any]:
        return {"ok": True, "desktop": True}

    def read_clipboard(self) -> str:
        return _read_win32_clipboard()

    def write_clipboard(self, text: str) -> bool:
        return _write_win32_clipboard(str(text or ""))

    def open_external(self, url: str) -> bool:
        u = str(url or "").strip()
        if u.startswith("http://") or u.startswith("https://"):
            webbrowser.open(u)
            return True
        return False

    def pick_folder(self, initial_dir: str = "") -> str:
        if self._window is None:
            return ""
        start_dir = initial_dir if initial_dir and Path(initial_dir).exists() else ""
        dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", webview.FOLDER_DIALOG)
        res = self._window.create_file_dialog(dialog_type, directory=start_dir)
        if not res:
            return ""
        if isinstance(res, (list, tuple)):
            return str(res[0]) if res else ""
        return str(res)


def main() -> None:
    _set_windows_app_id()
    embedded: EmbeddedServerThread | None = None
    port = DEFAULT_PORT

    if _is_our_server_healthy(DEFAULT_HOST, DEFAULT_PORT):
        logger.info("Reusing running Universal Media Parser backend on http://%s:%d/", DEFAULT_HOST, DEFAULT_PORT)
    else:
        port = _pick_free_port(DEFAULT_HOST, DEFAULT_PORT)
        embedded = EmbeddedServerThread(DEFAULT_HOST, port)
        embedded.start()

    url = f"http://{DEFAULT_HOST}:{port}/"
    api = DesktopApi()
    win = webview.create_window(
        title=APP_TITLE,
        url=url,
        js_api=api,
        width=1280,
        height=840,
        min_size=(920, 620),
        background_color="#0a0e17",
        text_select=True,
    )
    api._window = win

    def on_shown() -> None:
        threading.Thread(target=_apply_windows_chrome, args=(APP_TITLE, ICON_PATH), daemon=True).start()

    win.events.shown += on_shown
    try:
        webview.start(gui="edgechromium", icon=str(ICON_PATH) if ICON_PATH.is_file() else None)
    finally:
        if embedded is not None:
            logger.info("Window closed, shutting down embedded backend...")
            embedded.stop()


if __name__ == "__main__":
    main()
