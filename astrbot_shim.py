"""Minimal Windows-safe AstrBot compatibility shim for standalone astrbot_plugin_parser."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import types
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent
DATA_ROOT = BASE_DIR / "data_root"
CONFIG_PATH = BASE_DIR / "config.json"

logger = logging.getLogger("local_universal_parser")


class AstrBotConfig(dict):
    def __init__(self, data: dict[str, Any], path: Path = CONFIG_PATH):
        super().__init__(data)
        self._path = Path(path)

    def save_config(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(dict(self), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if os.name != "nt":
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
        os.replace(tmp, self._path)


class Context:
    def __init__(self, admins_id: list[str] | None = None, timezone: str = "Asia/Shanghai"):
        self._cfg = {
            "admins_id": admins_id or ["local-user"],
            "timezone": timezone,
        }

    def get_config(self) -> dict[str, Any]:
        return self._cfg


@dataclass
class BaseMessageComponent:
    pass


@dataclass
class Plain(BaseMessageComponent):
    text: str = ""


@dataclass
class Image(BaseMessageComponent):
    file: str = ""
    raw_bytes: bytes | None = None

    @classmethod
    def fromFileSystem(cls, path: str) -> "Image":
        return cls(file=str(path))

    @classmethod
    def fromBytes(cls, data: bytes) -> "Image":
        return cls(raw_bytes=data)


@dataclass
class Video(BaseMessageComponent):
    file: str = ""

    @classmethod
    def fromFileSystem(cls, path: str) -> "Video":
        return cls(file=str(path))


@dataclass
class Record(BaseMessageComponent):
    file: str = ""

    @classmethod
    def fromFileSystem(cls, path: str) -> "Record":
        return cls(file=str(path))


@dataclass
class File(BaseMessageComponent):
    name: str = ""
    file: str = ""


@dataclass
class Node(BaseMessageComponent):
    uin: str = ""
    name: str = ""
    content: list[BaseMessageComponent] = field(default_factory=list)


@dataclass
class Nodes(BaseMessageComponent):
    nodes: list[Node] = field(default_factory=list)


class AstrMessageEvent:
    """Placeholder event class for compatibility with astrbot_plugin_parser."""

    def get_self_id(self) -> str:
        return "local-parser"

    def chain_result(self, segs: list[BaseMessageComponent]) -> list[BaseMessageComponent]:
        return segs

    async def send(self, chain: list[BaseMessageComponent]) -> None:
        return None


def install_astrbot_shim() -> None:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    if "astrbot" in sys.modules:
        return

    def _pkg(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        m.__path__ = []
        sys.modules[name] = m
        return m

    _pkg("astrbot")
    api = _pkg("astrbot.api")
    api.logger = logger

    core = _pkg("astrbot.core")
    core.AstrBotConfig = AstrBotConfig

    _pkg("astrbot.core.config")
    cfg_mod = types.ModuleType("astrbot.core.config.astrbot_config")
    cfg_mod.AstrBotConfig = AstrBotConfig
    sys.modules["astrbot.core.config.astrbot_config"] = cfg_mod

    _pkg("astrbot.core.star")
    ctx_mod = types.ModuleType("astrbot.core.star.context")
    ctx_mod.Context = Context
    sys.modules["astrbot.core.star.context"] = ctx_mod

    _pkg("astrbot.core.utils")
    path_mod = types.ModuleType("astrbot.core.utils.astrbot_path")
    path_mod.get_astrbot_plugin_data_path = lambda: str(DATA_ROOT)
    path_mod.get_astrbot_plugin_path = lambda: str(BASE_DIR)
    sys.modules["astrbot.core.utils.astrbot_path"] = path_mod

    _pkg("astrbot.core.message")
    comp_mod = types.ModuleType("astrbot.core.message.components")
    comp_mod.BaseMessageComponent = BaseMessageComponent
    comp_mod.Plain = Plain
    comp_mod.Image = Image
    comp_mod.Video = Video
    comp_mod.Record = Record
    comp_mod.File = File
    comp_mod.Node = Node
    comp_mod.Nodes = Nodes
    sys.modules["astrbot.core.message.components"] = comp_mod

    _pkg("astrbot.core.platform")
    ev_mod = types.ModuleType("astrbot.core.platform.astr_message_event")
    ev_mod.AstrMessageEvent = AstrMessageEvent
    sys.modules["astrbot.core.platform.astr_message_event"] = ev_mod


_WIN_DRIVE_URI_RE = re.compile(r"^/[A-Za-z]:/")


def file_path_from_ref(ref: str) -> Path | None:
    s = str(ref or "").strip()
    if not s:
        return None
    if s.startswith("file://"):
        parsed = urlparse(s)
        raw_path = unquote(parsed.path)
        if os.name == "nt" and _WIN_DRIVE_URI_RE.match(raw_path):
            raw_path = raw_path[1:]
        return Path(raw_path)
    if s.startswith("http://") or s.startswith("https://") or s.startswith("base64://"):
        return None
    return Path(s)


def path_to_rel_url(path: Path, root_dir: Path, prefix: str = "/api/media") -> str:
    resolved = path.resolve()
    root = root_dir.resolve()
    rel = resolved.relative_to(root)
    encoded = "/".join(quote(part) for part in rel.parts)
    return f"{prefix.rstrip('/')}/{encoded}"
