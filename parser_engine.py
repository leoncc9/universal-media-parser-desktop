"""Standalone Windows Universal Media Parser Engine wrapping astrbot_plugin_parser."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import mimetypes
import os
import re
import shutil
import sqlite3
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot_shim import (
    BASE_DIR,
    CONFIG_PATH,
    AstrBotConfig,
    Context,
    install_astrbot_shim,
    path_to_rel_url,
)

logger = logging.getLogger("local_universal_parser")

DEFAULT_DOWNLOAD_DIR = Path(
    os.environ.get("PARSER_DOWNLOAD_DIR") or (Path.home() / "Downloads" / "UniversalParser")
)
HISTORY_DB_PATH = BASE_DIR / "history.sqlite"

QUALITY_PRESETS: dict[str, dict[str, str]] = {
    "best": {"label": "原画 / 最高可用 (默认)", "bilibili": "_8K", "iwara": "Source"},
    "4k": {"label": "4K 超高清", "bilibili": "_4K", "iwara": "Source"},
    "1080p60": {"label": "1080P 60帧", "bilibili": "_1080P_60", "iwara": "Source"},
    "1080p": {"label": "1080P 全高清", "bilibili": "_1080P", "iwara": "Source"},
    "720p": {"label": "720P 高清均衡", "bilibili": "_720P", "iwara": "540"},
    "480p": {"label": "480P 省流", "bilibili": "_480P", "iwara": "360"},
}

# Prepend common local FFmpeg locations on Windows if not already in PATH
for _ff_candidate in (Path(r"D:\ffmpeg\bin"), Path(r"C:\ffmpeg\bin")):
    if _ff_candidate.is_dir() and str(_ff_candidate).lower() not in os.environ.get("PATH", "").lower():
        os.environ["PATH"] = str(_ff_candidate) + os.pathsep + os.environ.get("PATH", "")

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

install_astrbot_shim()

from astrbot_plugin_parser.core.config import PluginConfig  # noqa: E402
from astrbot_plugin_parser.core.data import (  # noqa: E402
    AudioContent,
    DynamicContent,
    FileContent,
    GraphicsContent,
    ImageContent,
    MediaContent,
    ParseResult,
    TextContent,
    VideoContent,
)
from astrbot_plugin_parser.core.download import Downloader  # noqa: E402
from astrbot_plugin_parser.core.exception import (  # noqa: E402
    DownloadException,
    DownloadLimitException,
    DurationLimitException,
    SizeLimitException,
    ZeroSizeException,
)
from astrbot_plugin_parser.core.parsers import BaseParser  # noqa: E402
from astrbot_plugin_parser.core.render import Renderer  # noqa: E402

PLATFORM_META: dict[str, dict[str, Any]] = {
    "bilibili": {"label": "哔哩哔哩", "group": "国内", "defaultProxy": False, "cookieHint": "选填；填 SESSDATA 等可解锁 1080P+/4K 与会员视频"},
    "douyin": {"label": "抖音", "group": "国内", "defaultProxy": False, "cookieHint": "选填；偶发风控时可补充网页 Cookie"},
    "xhs": {"label": "小红书", "group": "国内", "defaultProxy": False, "cookieHint": "选填；填入 Cookie 可去除部分图集/视频水印"},
    "weibo": {"label": "微博", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "kuaishou": {"label": "快手", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "xiaoheihe": {"label": "小黑盒", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "zhihu": {"label": "知乎", "group": "国内", "defaultProxy": False, "cookieHint": "建议填写知乎 Cookie（否则部分回答无法解析）"},
    "acfun": {"label": "A站 AcFun", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "ncm": {"label": "网易云音乐", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "nga": {"label": "NGA 论坛", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "shipinhao": {"label": "微信视频号", "group": "国内", "defaultProxy": False, "cookieHint": "需填写腾讯元宝 Cookie 才可换取视频直链"},
    "allcpp": {"label": "CPP 同人站", "group": "国内", "defaultProxy": False, "cookieHint": "选填"},
    "twitter": {"label": "X / Twitter", "group": "海外", "defaultProxy": True, "cookieHint": "选填；受限推文可填 Cookie"},
    "youtube": {"label": "YouTube", "group": "海外", "defaultProxy": True, "cookieHint": "若遇机器人校验，可填 Netscape/Header Cookie"},
    "tiktok": {"label": "TikTok", "group": "海外", "defaultProxy": True, "cookieHint": "选填"},
    "instagram": {"label": "Instagram", "group": "海外", "defaultProxy": True, "cookieHint": "建议填写 Cookie"},
    "pixiv": {"label": "Pixiv", "group": "海外", "defaultProxy": True, "cookieHint": "需填写 PHPSESSID Cookie"},
    "iwara": {"label": "Iwara", "group": "海外", "defaultProxy": True, "cookieHint": "选填"},
    "qzone": {"label": "QQ空间", "group": "国内", "defaultProxy": False, "cookieHint": "默认关闭；仅手动填写 Cookie 后可启用"},
}

_WIN_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(name: str, fallback: str = "media", max_len: int = 80) -> str:
    cleaned = _WIN_INVALID_CHARS.sub("_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = fallback
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    if cleaned.upper() in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned or fallback


def detect_windows_proxy() -> str:
    """Read current Windows HKCU Internet Settings proxy if enabled (read-only)."""
    if os.name != "nt":
        return ""
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
            if not enabled:
                return ""
            server, _ = winreg.QueryValueEx(k, "ProxyServer")
            s = str(server or "").strip()
            if not s:
                return ""
            if "=" in s:
                for part in s.split(";"):
                    if part.lower().startswith("http="):
                        s = part.split("=", 1)[1].strip()
                        break
            if s and "://" not in s:
                s = f"http://{s}"
            return s
    except Exception:
        return ""


def build_default_config() -> dict[str, Any]:
    proxy = detect_windows_proxy()
    templates: list[dict[str, Any]] = []
    for key, meta in PLATFORM_META.items():
        item: dict[str, Any] = {
            "__template_key": key,
            "enable": key != "qzone",
            "use_proxy": bool(meta["defaultProxy"]),
            "cookies": "",
        }
        if key == "bilibili":
            item["video_codec_list"] = ["AVC", "AV1", "HEV"]
            item["video_quality"] = "_8K"
        elif key == "xiaoheihe":
            item["show_body_text"] = True
            item["video_send_mode"] = "first"
        elif key == "iwara":
            item["video_quality"] = "Source"
            item["nsfw"] = "send"
        elif key == "pixiv":
            item["nsfw"] = "send"
            item["max_page"] = 0
        elif key == "allcpp":
            item["show_work_content"] = True
            item["text_max_length"] = 500
        elif key == "qzone":
            item["qzone_credential_source"] = "manual"
            item["snowluma_http_url"] = ""
            item["snowluma_access_token"] = ""
            item["snowluma_credential_cache_seconds"] = 300
            item["send_blue_links"] = False
        templates.append(item)

    return {
        "local_download_dir": str(DEFAULT_DOWNLOAD_DIR),
        "local_video_quality": "best",
        "local_auto_save": False,
        "local_render_card": True,
        "local_save_metadata": True,
        "whitelist": [],
        "blacklist": [],
        "arbiter": False,
        "require_at_in_group": False,
        "enable_reply_parse": False,
        "debounce_interval": 0,
        "source_max_size": 1500,
        "source_max_minute": 120,
        "audio_to_file": True,
        "single_heavy_render_card": True,
        "forward_threshold": 2,
        "show_download_fail_tip": True,
        "download_timeout": 300,
        "download_retry_times": 2,
        "common_timeout": 20,
        "proxy": proxy,
        "clean_cron": "",
        "parsers_template": templates,
    }


def ensure_config_file(path: Path = CONFIG_PATH) -> dict[str, Any]:
    defaults = build_default_config()
    if not path.exists():
        cfg = AstrBotConfig(defaults, path)
        cfg.save_config()
        return defaults
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    changed = False
    for k, v in defaults.items():
        if k not in data:
            data[k] = v
            changed = True
    # Ensure all known platform templates exist without overwriting user values
    existing_keys = {
        str(node.get("__template_key"))
        for node in data.get("parsers_template", [])
        if isinstance(node, dict)
    }
    if not isinstance(data.get("parsers_template"), list):
        data["parsers_template"] = defaults["parsers_template"]
        changed = True
    else:
        for default_node in defaults["parsers_template"]:
            if default_node["__template_key"] not in existing_keys:
                data["parsers_template"].append(default_node)
                changed = True
    if changed:
        AstrBotConfig(data, path).save_config()
    return data


class HistoryStore:
    def __init__(self, db_path: Path = HISTORY_DB_PATH) -> None:
        self.db_path = db_path
        self._init_db()

    @contextlib.contextmanager
    def _session(self):
        con = sqlite3.connect(str(self.db_path), timeout=15)
        con.row_factory = sqlite3.Row
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._session() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS parse_history (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    platform TEXT NOT NULL,
                    platform_display TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL,
                    item_count INTEGER NOT NULL,
                    saved_dir TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_parse_history_created ON parse_history(created_at DESC)")

    def save(self, record: dict[str, Any]) -> None:
        with self._session() as con:
            con.execute(
                """
                INSERT OR REPLACE INTO parse_history
                (id, created_at, platform, platform_display, url, title, author, item_count, saved_dir, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["id"],
                    int(record["createdAt"]),
                    record["platform"]["name"],
                    record["platform"]["displayName"],
                    record.get("url") or record.get("matchedLink") or "",
                    record.get("title") or "",
                    (record.get("author") or {}).get("name") or "",
                    len(record.get("items") or []),
                    record.get("savedDir") or "",
                    json.dumps(record, ensure_ascii=False),
                ),
            )

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._session() as con:
            row = con.execute("SELECT payload_json FROM parse_history WHERE id = ?", (record_id,)).fetchone()
            if not row:
                return None
            return json.loads(row["payload_json"])

    def list_recent(self, limit: int = 40, query: str = "", platform: str = "") -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if platform:
            clauses.append("platform = ?")
            params.append(platform)
        if query:
            like = f"%{query}%"
            clauses.append("(title LIKE ? OR author LIKE ? OR url LIKE ? OR platform_display LIKE ?)")
            params.extend([like, like, like, like])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT payload_json FROM parse_history {where} ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(200, int(limit))))
        with self._session() as con:
            rows = con.execute(sql, params).fetchall()
            return [json.loads(r["payload_json"]) for r in rows]

    def delete(self, record_id: str) -> bool:
        with self._session() as con:
            cur = con.execute("DELETE FROM parse_history WHERE id = ?", (record_id,))
            return cur.rowcount > 0

    def clear_all(self) -> int:
        with self._session() as con:
            cur = con.execute("DELETE FROM parse_history")
            return cur.rowcount


class LocalUniversalParser:
    def __init__(self, config_path: Path = CONFIG_PATH, db_path: Path = HISTORY_DB_PATH) -> None:
        self.config_path = config_path
        self.history = HistoryStore(db_path)
        self.raw_cfg: AstrBotConfig | None = None
        self.cfg: PluginConfig | None = None
        self.renderer: Renderer | None = None
        self.downloader: Downloader | None = None
        self.parser_map: dict[str, BaseParser] = {}
        self.key_pattern_list: list[tuple[str, re.Pattern[str]]] = []
        self.enabled_platforms: list[str] = []
        self._sem = asyncio.Semaphore(3)
        self._reload_lock = asyncio.Lock()
        self._started = False
        self.download_dir_override: Path | None = None

    @property
    def download_dir(self) -> Path:
        if self.download_dir_override is not None:
            self.download_dir_override.mkdir(parents=True, exist_ok=True)
            return self.download_dir_override
        raw = str((self.raw_cfg or {}).get("local_download_dir") or DEFAULT_DOWNLOAD_DIR).strip()
        p = Path(raw) if raw else DEFAULT_DOWNLOAD_DIR
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def cache_dir(self) -> Path:
        assert self.cfg is not None
        return self.cfg.cache_dir

    async def start(self) -> None:
        if self._started:
            return
        await self._load_runtime()
        await asyncio.to_thread(Renderer.load_resources)
        self._started = True
        logger.info(
            "LocalUniversalParser ready: %d platforms enabled, proxy=%s, download_dir=%s",
            len(self.enabled_platforms),
            bool(self.cfg and self.cfg.proxy),
            self.download_dir,
        )

    async def stop(self) -> None:
        await self._close_runtime()
        self._started = False

    async def _close_runtime(self) -> None:
        if self.downloader is not None:
            try:
                await self.downloader.close()
            except Exception:
                pass
            self.downloader = None
        for p in set(self.parser_map.values()):
            try:
                await p.close_session()
            except Exception:
                pass
        self.parser_map.clear()
        self.key_pattern_list.clear()

    async def _load_runtime(self) -> None:
        data = ensure_config_file(self.config_path)
        self.raw_cfg = AstrBotConfig(data, self.config_path)
        context = Context()
        self.cfg = PluginConfig(self.raw_cfg, context=context)
        self.renderer = Renderer(self.cfg)
        self.downloader = Downloader(self.cfg)
        self._register_parsers()
        self.download_dir.mkdir(parents=True, exist_ok=True)

    def _register_parsers(self) -> None:
        assert self.cfg is not None and self.downloader is not None
        all_subclass = BaseParser.get_all_subclass()
        enabled_set = set(self.cfg.parser.enabled_platforms())
        enabled_classes: list[type[BaseParser]] = []
        enabled_names: list[str] = []
        self.parser_map.clear()
        for cls in all_subclass:
            pname = cls.platform.name
            if pname not in enabled_set:
                continue
            enabled_classes.append(cls)
            enabled_names.append(pname)
            parser = cls(self.cfg, self.downloader)
            for kw, _ in cls._key_patterns:
                self.parser_map[kw] = parser
        patterns: list[tuple[str, re.Pattern[str]]] = []
        for cls in enabled_classes:
            for kw, pat in cls._key_patterns:
                patterns.append((kw, re.compile(pat) if isinstance(pat, str) else pat))
        patterns.sort(key=lambda x: -len(x[0]))
        self.key_pattern_list = patterns
        self.enabled_platforms = sorted(enabled_names)

    def extract_matches(self, text: str) -> list[tuple[str, re.Match[str]]]:
        """Extract all unique supported links from arbitrary text/share messages."""
        if not text:
            return []
        found: list[tuple[int, str, re.Match[str]]] = []
        seen_links: set[str] = set()
        for kw, pat in self.key_pattern_list:
            if kw not in text:
                continue
            for m in pat.finditer(text):
                link = m.group(0).strip()
                if not link or link in seen_links:
                    continue
                # Skip overlapping spans already captured by a longer keyword match
                if any(not (m.end() <= prev_m.start() or m.start() >= prev_m.end()) for _, _, prev_m in found):
                    continue
                seen_links.add(link)
                found.append((m.start(), kw, m))
        found.sort(key=lambda x: x[0])
        return [(kw, m) for _, kw, m in found]

    def _rel_media_url(self, path: Path | None) -> str | None:
        if path is None or not path.exists():
            return None
        try:
            return path_to_rel_url(path, self.cache_dir, prefix="/api/media")
        except Exception:
            return None

    async def _serialize_media_item(self, idx: int, cont: MediaContent, warnings: list[str]) -> dict[str, Any] | None:
        if isinstance(cont, TextContent):
            if not cont.text:
                return None
            return {
                "index": idx,
                "kind": "text",
                "text": cont.text,
                "filename": "",
                "sizeBytes": 0,
                "mediaUrl": None,
                "downloadUrl": None,
                "cacheRelPath": None,
                "savedPath": None,
            }

        try:
            path = await cont.get_path()
        except SizeLimitException:
            warnings.append(f"第 {idx + 1} 项媒体超过大小限制（当前上限 {self.cfg.source_max_size if self.cfg else 500} MB）")
            return None
        except DurationLimitException:
            warnings.append(f"第 {idx + 1} 项媒体超过时长限制（当前上限 {self.cfg.source_max_minute if self.cfg else 120} 分钟）")
            return None
        except ZeroSizeException:
            warnings.append(f"第 {idx + 1} 项媒体文件大小为 0，已跳过")
            return None
        except (DownloadLimitException, DownloadException) as exc:
            warnings.append(f"第 {idx + 1} 项媒体下载失败: {exc}")
            return None
        except Exception as exc:
            warnings.append(f"第 {idx + 1} 项媒体处理异常: {exc}")
            return None

        if not path or not path.exists():
            warnings.append(f"第 {idx + 1} 项媒体文件未落盘")
            return None

        kind = "file"
        duration = 0.0
        extra_text = None
        alt = None
        cover_url = None
        cover_rel = None
        display_name = path.name

        if isinstance(cont, VideoContent):
            kind = "video"
            duration = float(cont.duration or 0.0)
            try:
                cpath = await cont.get_cover_path()
                if cpath and cpath.exists():
                    cover_url = self._rel_media_url(cpath)
                    cover_rel = cpath.resolve().relative_to(self.cache_dir.resolve()).as_posix()
            except Exception:
                pass
        elif isinstance(cont, DynamicContent):
            kind = "video"
        elif isinstance(cont, AudioContent):
            kind = "audio"
            duration = float(cont.duration or 0.0)
        elif isinstance(cont, GraphicsContent):
            kind = "graphics"
            extra_text = cont.text
            alt = cont.alt
        elif isinstance(cont, ImageContent):
            kind = "image"
        elif isinstance(cont, FileContent):
            kind = "file"
            display_name = cont.name or path.name

        media_url = self._rel_media_url(path)
        cache_rel = None
        try:
            cache_rel = path.resolve().relative_to(self.cache_dir.resolve()).as_posix()
        except Exception:
            pass
        ctype, _ = mimetypes.guess_type(str(path))
        return {
            "index": idx,
            "kind": kind,
            "filename": display_name,
            "sizeBytes": path.stat().st_size,
            "mimeType": ctype or "application/octet-stream",
            "duration": duration,
            "text": extra_text,
            "alt": alt,
            "mediaUrl": media_url,
            "downloadUrl": f"{media_url}?download=1" if media_url else None,
            "coverUrl": cover_url,
            "coverCacheRelPath": cover_rel,
            "cacheRelPath": cache_rel,
            "savedPath": None,
        }

    async def _serialize_parse_result(
        self,
        res: ParseResult,
        matched_link: str,
        *,
        render_card: bool,
        is_repost: bool = False,
    ) -> dict[str, Any]:
        warnings: list[str] = []

        avatar_url = None
        avatar_rel = None
        if res.author:
            try:
                av = await res.author.get_avatar_path()
                if av and av.exists():
                    avatar_url = self._rel_media_url(av)
                    avatar_rel = av.resolve().relative_to(self.cache_dir.resolve()).as_posix()
            except Exception:
                pass

        items_raw = await asyncio.gather(
            *(self._serialize_media_item(i, c, warnings) for i, c in enumerate(res.contents))
        )
        items = [it for it in items_raw if it is not None]

        cover_url = None
        cover_rel = None
        for it in items:
            if it.get("coverUrl"):
                cover_url = it["coverUrl"]
                cover_rel = it.get("coverCacheRelPath")
                break
        if not cover_url:
            for it in items:
                if it["kind"] in ("image", "graphics") and it.get("mediaUrl"):
                    cover_url = it["mediaUrl"]
                    cover_rel = it.get("cacheRelPath")
                    break

        card_url = None
        card_rel = None
        if render_card and not is_repost and self.renderer is not None:
            try:
                card_path = await self.renderer.render_card(res)
                if card_path and card_path.exists():
                    card_url = self._rel_media_url(card_path)
                    card_rel = card_path.resolve().relative_to(self.cache_dir.resolve()).as_posix()
            except Exception as exc:
                logger.warning("渲染卡片失败（不影响媒体本身）: %s", exc)

        repost_data = None
        if res.repost is not None and not is_repost:
            repost_data = await self._serialize_parse_result(
                res.repost,
                res.repost.url or matched_link,
                render_card=False,
                is_repost=True,
            )

        return {
            "id": uuid.uuid4().hex[:12],
            "createdAt": int(time.time()),
            "matchedLink": matched_link,
            "platform": {
                "name": res.platform.name,
                "displayName": res.platform.display_name,
            },
            "title": (res.title or "").strip(),
            "text": (res.text or "").strip(),
            "url": res.url or matched_link,
            "timestamp": res.timestamp,
            "formattedTime": res.formatted_datetime() or "",
            "extraInfo": res.extra_info or "",
            "author": {
                "name": res.author.name if res.author else "",
                "description": (res.author.description or "") if res.author else "",
                "avatarUrl": avatar_url,
                "avatarCacheRelPath": avatar_rel,
            } if res.author else None,
            "coverUrl": cover_url,
            "coverCacheRelPath": cover_rel,
            "cardImageUrl": card_url,
            "cardCacheRelPath": card_rel,
            "items": items,
            "repost": repost_data,
            "warnings": warnings,
            "savedDir": "",
        }

    async def parse_text(
        self,
        text: str,
        *,
        auto_save: bool | None = None,
        render_card: bool | None = None,
        quality: str | None = None,
    ) -> dict[str, Any]:
        if not self._started:
            await self.start()
        if quality and quality in QUALITY_PRESETS:
            cur_q = str((self.raw_cfg or {}).get("local_video_quality") or "best")
            if quality != cur_q:
                await self.update_config({"local_video_quality": quality})
        matches = self.extract_matches(text)
        if not matches:
            return {
                "ok": False,
                "error": "未识别到受支持的平台链接。请检查链接是否完整，或到设置页确认对应平台已启用。",
                "results": [],
                "errors": [],
            }

        do_save = bool((self.raw_cfg or {}).get("local_auto_save", False)) if auto_save is None else bool(auto_save)
        do_card = bool((self.raw_cfg or {}).get("local_render_card", True)) if render_card is None else bool(render_card)

        results: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        async def _one(kw: str, m: re.Match[str]) -> None:
            link = m.group(0)
            async with self._sem:
                t0 = time.time()
                try:
                    parser = self.parser_map[kw]
                    parsed = await parser.parse(kw, m)
                    rec = await self._serialize_parse_result(parsed, link, render_card=do_card)
                    rec["elapsedSec"] = round(time.time() - t0, 2)
                    if do_save:
                        self._save_record_files(rec, item_index=None, include_card=True)
                    self.history.save(rec)
                    results.append(rec)
                except Exception as exc:
                    logger.exception("解析失败 [%s] %s", kw, link)
                    errors.append({
                        "link": link,
                        "keyword": kw,
                        "error": str(exc) or exc.__class__.__name__,
                    })

        await asyncio.gather(*(_one(kw, m) for kw, m in matches))
        return {
            "ok": len(results) > 0,
            "matchedCount": len(matches),
            "results": results,
            "errors": errors,
        }

    def _resolve_cache_file(self, rel_path: str | None) -> Path | None:
        if not rel_path:
            return None
        root = self.cache_dir.resolve()
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return None
        return target

    def _unique_dest(self, dest: Path) -> Path:
        if not dest.exists():
            return dest
        stem, suf = dest.stem, dest.suffix
        for i in range(2, 500):
            cand = dest.with_name(f"{stem}_{i}{suf}")
            if not cand.exists():
                return cand
        return dest.with_name(f"{stem}_{uuid.uuid4().hex[:6]}{suf}")

    def _save_record_files(
        self,
        record: dict[str, Any],
        *,
        item_index: int | None = None,
        include_card: bool = False,
        include_repost: bool = True,
    ) -> dict[str, Any]:
        plat = sanitize_filename(record["platform"]["name"], fallback="other", max_len=32)
        date_tag = datetime.fromtimestamp(record.get("createdAt") or time.time()).strftime("%Y%m%d")
        author_name = sanitize_filename((record.get("author") or {}).get("name") or "", fallback="", max_len=24)
        title_part = sanitize_filename(record.get("title") or record.get("text") or record["id"], fallback=record["id"], max_len=52)
        folder_name = "_".join(p for p in (date_tag, author_name, title_part) if p)
        if record.get("savedDir") and Path(record["savedDir"]).exists():
            target_dir = Path(record["savedDir"])
        else:
            target_dir = self.download_dir / plat / folder_name
        target_dir.mkdir(parents=True, exist_ok=True)

        saved_files: list[str] = []

        def _copy_items(items: list[dict[str, Any]], prefix: str = "") -> None:
            for idx, it in enumerate(items):
                if item_index is not None and not prefix and idx != item_index:
                    continue
                if item_index is not None and prefix:
                    continue
                src = self._resolve_cache_file(it.get("cacheRelPath"))
                if src is None:
                    continue
                suf = src.suffix or mimetypes.guess_extension(it.get("mimeType") or "") or ".bin"
                base_stem = sanitize_filename(Path(it.get("filename") or f"{it['kind']}_{idx + 1}").stem, fallback=f"item_{idx + 1}", max_len=60)
                if len(items) > 1:
                    fname = f"{prefix}{idx + 1:02d}_{base_stem}{suf}"
                else:
                    fname = f"{prefix}{sanitize_filename(title_part, fallback=base_stem, max_len=64)}{suf}"
                dst = target_dir / fname
                if dst.exists() and dst.stat().st_size == src.stat().st_size:
                    final_dst = dst
                else:
                    final_dst = self._unique_dest(dst)
                    shutil.copy2(src, final_dst)
                it["savedPath"] = str(final_dst)
                saved_files.append(str(final_dst))

        _copy_items(record.get("items") or [])
        if include_repost and record.get("repost"):
            _copy_items(record["repost"].get("items") or [], prefix="repost_")

        if include_card and item_index is None:
            card_src = self._resolve_cache_file(record.get("cardCacheRelPath"))
            if card_src is not None:
                card_dst = target_dir / f"card_{record['id']}{card_src.suffix or '.png'}"
                if not card_dst.exists():
                    shutil.copy2(card_src, card_dst)
                saved_files.append(str(card_dst))

        if item_index is None and bool((self.raw_cfg or {}).get("local_save_metadata", True)):
            meta_txt = target_dir / "info.txt"
            lines = [
                f"平台: {record['platform']['displayName']} ({record['platform']['name']})",
                f"标题: {record.get('title') or '(无标题)'}",
                f"作者: {(record.get('author') or {}).get('name') or '(未知)'}",
                f"时间: {record.get('formattedTime') or ''}",
                f"链接: {record.get('url') or ''}",
            ]
            if record.get("extraInfo"):
                lines.append(f"信息: {record['extraInfo']}")
            if record.get("text"):
                lines.extend(["", "正文:", record["text"]])
            meta_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

        record["savedDir"] = str(target_dir)
        return {
            "savedDir": str(target_dir),
            "savedFiles": saved_files,
            "count": len(saved_files),
        }

    def save_record(self, record_id: str, item_index: int | None = None, include_card: bool = False) -> dict[str, Any]:
        rec = self.history.get(record_id)
        if not rec:
            raise FileNotFoundError(f"未找到解析记录: {record_id}")
        res = self._save_record_files(rec, item_index=item_index, include_card=include_card)
        self.history.save(rec)
        return {"ok": True, "record": rec, **res}

    def get_public_config(self) -> dict[str, Any]:
        assert self.raw_cfg is not None
        raw = dict(self.raw_cfg)
        platforms = []
        tpl_by_key = {
            str(n.get("__template_key")): dict(n)
            for n in raw.get("parsers_template", [])
            if isinstance(n, dict) and n.get("__template_key")
        }
        for key, meta in PLATFORM_META.items():
            node = tpl_by_key.get(key, {"__template_key": key, "enable": key != "qzone", "use_proxy": meta["defaultProxy"], "cookies": ""})
            cookie_val = str(node.get("cookies") or "")
            entry: dict[str, Any] = {
                "key": key,
                "label": meta["label"],
                "group": meta["group"],
                "cookieHint": meta["cookieHint"],
                "enable": bool(node.get("enable", True)),
                "use_proxy": bool(node.get("use_proxy", meta["defaultProxy"])),
                "hasCookie": bool(cookie_val.strip()),
                "cookieLength": len(cookie_val),
            }
            if key == "bilibili":
                entry["video_quality"] = str(node.get("video_quality") or "_8K")
                entry["video_codec_list"] = list(node.get("video_codec_list") or ["AVC", "AV1", "HEV"])
            elif key == "iwara":
                entry["video_quality"] = str(node.get("video_quality") or "Source")
            platforms.append(entry)

        return {
            "local_download_dir": str(raw.get("local_download_dir") or DEFAULT_DOWNLOAD_DIR),
            "local_video_quality": str(raw.get("local_video_quality") or "best"),
            "quality_presets": [
                {"key": k, "label": v["label"]} for k, v in QUALITY_PRESETS.items()
            ],
            "local_auto_save": bool(raw.get("local_auto_save", False)),
            "local_render_card": bool(raw.get("local_render_card", True)),
            "local_save_metadata": bool(raw.get("local_save_metadata", True)),
            "proxy": str(raw.get("proxy") or ""),
            "detected_windows_proxy": detect_windows_proxy(),
            "source_max_size": int(raw.get("source_max_size") or 500),
            "source_max_minute": int(raw.get("source_max_minute") or 120),
            "download_timeout": int(raw.get("download_timeout") or 300),
            "platforms": platforms,
            "cacheBytes": self.get_cache_size_bytes(),
        }

    def get_cache_size_bytes(self) -> int:
        if not self.cfg or not self.cfg.cache_dir.exists():
            return 0
        total = 0
        for p in self.cfg.cache_dir.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
        return total

    def clear_cache(self) -> dict[str, Any]:
        if not self.cfg or not self.cfg.cache_dir.exists():
            return {"ok": True, "deletedFiles": 0, "freedBytes": 0}
        deleted = 0
        freed = 0
        for p in list(self.cfg.cache_dir.rglob("*")):
            if p.is_file():
                try:
                    sz = p.stat().st_size
                    p.unlink()
                    deleted += 1
                    freed += sz
                except OSError:
                    pass
        return {"ok": True, "deletedFiles": deleted, "freedBytes": freed}

    async def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        async with self._reload_lock:
            assert self.raw_cfg is not None
            data = dict(self.raw_cfg)
            if "local_download_dir" in payload:
                d = str(payload["local_download_dir"] or "").strip()
                if d:
                    Path(d).mkdir(parents=True, exist_ok=True)
                    data["local_download_dir"] = d
            quality_changed = False
            if "local_video_quality" in payload:
                q_val = str(payload["local_video_quality"] or "").strip().lower()
                if q_val in QUALITY_PRESETS:
                    quality_changed = q_val != str(data.get("local_video_quality") or "best")
                    data["local_video_quality"] = q_val
            for bool_key in ("local_auto_save", "local_render_card", "local_save_metadata"):
                if bool_key in payload:
                    data[bool_key] = bool(payload[bool_key])
            if "proxy" in payload:
                data["proxy"] = str(payload["proxy"] or "").strip()
            if "source_max_size" in payload:
                data["source_max_size"] = max(10, min(4096, int(payload["source_max_size"])))
            if "source_max_minute" in payload:
                data["source_max_minute"] = max(1, min(600, int(payload["source_max_minute"])))
            if "download_timeout" in payload:
                data["download_timeout"] = max(15, min(1800, int(payload["download_timeout"])))

            tpl_map = {
                str(n.get("__template_key")): dict(n)
                for n in data.get("parsers_template", [])
                if isinstance(n, dict) and n.get("__template_key")
            }
            explicit_quality_keys: set[str] = set()
            if isinstance(payload.get("platforms"), list):
                for upd in payload["platforms"]:
                    if not isinstance(upd, dict) or not upd.get("key"):
                        continue
                    key = str(upd["key"])
                    if key not in tpl_map:
                        continue
                    node = tpl_map[key]
                    if "enable" in upd:
                        node["enable"] = bool(upd["enable"])
                    if "use_proxy" in upd:
                        node["use_proxy"] = bool(upd["use_proxy"])
                    if "video_quality" in upd and upd["video_quality"]:
                        node["video_quality"] = str(upd["video_quality"])
                        explicit_quality_keys.add(key)
                    if "video_codec_list" in upd and isinstance(upd["video_codec_list"], list) and upd["video_codec_list"]:
                        node["video_codec_list"] = [str(c).upper() for c in upd["video_codec_list"]]
                    # Only update cookie if explicitly sent (empty string with clearCookie clears it)
                    if upd.get("clearCookie"):
                        node["cookies"] = ""
                    elif "cookies" in upd and isinstance(upd["cookies"], str) and upd["cookies"].strip():
                        node["cookies"] = upd["cookies"].strip()
                    tpl_map[key] = node

            if quality_changed:
                preset = QUALITY_PRESETS[data["local_video_quality"]]
                if "bilibili" in tpl_map and "bilibili" not in explicit_quality_keys:
                    tpl_map["bilibili"]["video_quality"] = preset["bilibili"]
                if "iwara" in tpl_map and "iwara" not in explicit_quality_keys:
                    tpl_map["iwara"]["video_quality"] = preset["iwara"]

            if isinstance(payload.get("bilibili_codec_order"), list) and "bilibili" in tpl_map:
                tpl_map["bilibili"]["video_codec_list"] = [str(c).upper() for c in payload["bilibili_codec_order"] if c]

            data["parsers_template"] = list(tpl_map.values())

            AstrBotConfig(data, self.config_path).save_config()
            await self._close_runtime()
            await self._load_runtime()
            return self.get_public_config()
