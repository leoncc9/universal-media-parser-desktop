"""Local Windows HTTP Web Server for Universal Media Parser Studio."""
from __future__ import annotations

import argparse
import asyncio
import logging
import mimetypes
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

from parser_engine import BASE_DIR, LocalUniversalParser

PUBLIC_DIR = BASE_DIR / "public"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("PARSER_PORT", "8780"))
ENGINE_KEY: web.AppKey[LocalUniversalParser] = web.AppKey("engine", LocalUniversalParser)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("local_universal_parser.server")


def _safe_open_in_explorer(target: Path, allowed_root: Path) -> None:
    resolved = target.resolve()
    root = allowed_root.resolve()
    if resolved != root and not resolved.is_relative_to(root):
        raise ValueError("只能打开当前下载目录内的路径")
    if os.name != "nt":
        return
    if resolved.is_file():
        subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
    else:
        resolved.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer.exe", str(resolved)])


def create_app(engine: LocalUniversalParser) -> web.Application:
    app = web.Application(client_max_size=16 * 1024 * 1024)
    app[ENGINE_KEY] = engine

    async def on_startup(a: web.Application) -> None:
        await a[ENGINE_KEY].start()

    async def on_cleanup(a: web.Application) -> None:
        await a[ENGINE_KEY].stop()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    async def handle_index(_req: web.Request) -> web.StreamResponse:
        idx = PUBLIC_DIR / "index.html"
        if not idx.is_file():
            return web.Response(status=404, text="public/index.html missing")
        return web.FileResponse(path=idx, headers={"Cache-Control": "no-cache"})

    async def handle_static(req: web.Request) -> web.StreamResponse:
        rel = req.match_info.get("rel", "")
        root = PUBLIC_DIR.resolve()
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path=target, headers={"Cache-Control": "no-cache"})

    async def handle_health(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        return web.json_response({
            "ok": True,
            "enabledPlatforms": eng.enabled_platforms,
            "patternCount": len(eng.key_pattern_list),
            "downloadDir": str(eng.download_dir),
            "videoQuality": str((eng.raw_cfg or {}).get("local_video_quality") or "best"),
            "proxy": (eng.cfg.proxy if eng.cfg else None) or "",
            "ffmpegAvailable": bool(shutil.which("ffmpeg")),
            "cacheBytes": eng.get_cache_size_bytes(),
        })

    async def handle_detect(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        body = await req.json()
        text = str(body.get("text") or "")
        matches = []
        for kw, m in eng.extract_matches(text):
            p = eng.parser_map[kw].platform
            matches.append({
                "platform": p.name,
                "displayName": p.display_name,
                "link": m.group(0),
            })
        return web.json_response({"ok": True, "matches": matches})

    async def handle_parse(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        body = await req.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "请先粘贴链接或分享文案", "results": [], "errors": []}, status=400)
        auto_save = body.get("autoSave")
        render_card = body.get("renderCard")
        quality = body.get("quality")
        res = await eng.parse_text(text, auto_save=auto_save, render_card=render_card, quality=quality)
        return web.json_response(res)

    async def handle_media(req: web.Request) -> web.StreamResponse:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        rel = req.match_info.get("rel", "")
        root = eng.cache_dir.resolve()
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise web.HTTPNotFound()
        ctype, _ = mimetypes.guess_type(str(target))
        headers = {"Content-Type": ctype or "application/octet-stream"}
        if req.query.get("download") == "1":
            encoded = quote(target.name)
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded}"
        return web.FileResponse(path=target, headers=headers)

    async def handle_save(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        body = await req.json()
        rec_id = str(body.get("recordId") or "").strip()
        if not rec_id:
            return web.json_response({"ok": False, "error": "缺少 recordId"}, status=400)
        item_index = body.get("itemIndex")
        if item_index is not None:
            item_index = int(item_index)
        include_card = bool(body.get("includeCard", False))
        try:
            res = eng.save_record(rec_id, item_index=item_index, include_card=include_card)
            return web.json_response(res)
        except FileNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except Exception as exc:
            logger.exception("保存媒体失败")
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def handle_open_folder(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        body = await req.json() if req.can_read_body else {}
        raw_path = str((body or {}).get("path") or "").strip()
        target = Path(raw_path) if raw_path else eng.download_dir
        try:
            _safe_open_in_explorer(target, eng.download_dir)
            return web.json_response({"ok": True, "opened": str(target)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_history_list(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        limit = int(req.query.get("limit", "40"))
        q = req.query.get("q", "").strip()
        plat = req.query.get("platform", "").strip()
        items = eng.history.list_recent(limit=limit, query=q, platform=plat)
        return web.json_response({"ok": True, "items": items})

    async def handle_history_delete(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        rec_id = req.match_info.get("id", "")
        deleted = eng.history.delete(rec_id)
        return web.json_response({"ok": deleted})

    async def handle_history_clear(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        count = eng.history.clear_all()
        return web.json_response({"ok": True, "deleted": count})

    async def handle_config_get(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        return web.json_response({"ok": True, "config": eng.get_public_config()})

    async def handle_config_post(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        body = await req.json()
        try:
            updated = await eng.update_config(body)
            return web.json_response({"ok": True, "config": updated})
        except Exception as exc:
            logger.exception("保存配置失败")
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def handle_cache_clear(req: web.Request) -> web.Response:
        eng: LocalUniversalParser = req.app[ENGINE_KEY]
        return web.json_response(eng.clear_cache())

    app.router.add_get("/", handle_index)
    app.router.add_get("/static/{rel:.+}", handle_static)
    app.router.add_get("/api/health", handle_health)
    app.router.add_post("/api/detect", handle_detect)
    app.router.add_post("/api/parse", handle_parse)
    app.router.add_get("/api/media/{rel:.+}", handle_media)
    app.router.add_post("/api/save", handle_save)
    app.router.add_post("/api/open-folder", handle_open_folder)
    app.router.add_get("/api/history", handle_history_list)
    app.router.add_delete("/api/history/{id}", handle_history_delete)
    app.router.add_post("/api/history/clear", handle_history_clear)
    app.router.add_get("/api/config", handle_config_get)
    app.router.add_post("/api/config", handle_config_post)
    app.router.add_post("/api/cache/clear", handle_cache_clear)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Universal Media Parser Web Studio")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open", dest="open_browser", action="store_true", help="Open Web UI in default browser")
    args = parser.parse_args()

    engine = LocalUniversalParser()
    app = create_app(engine)

    if args.open_browser:
        url = f"http://{args.host}:{args.port}/"

        async def _open_later(_a: web.Application) -> None:
            async def _task() -> None:
                await asyncio.sleep(0.8)
                webbrowser.open(url)

            asyncio.create_task(_task())

        app.on_startup.append(_open_later)

    logger.info("Starting Universal Media Parser Web Studio at http://%s:%d/", args.host, args.port)
    web.run_app(app, host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
