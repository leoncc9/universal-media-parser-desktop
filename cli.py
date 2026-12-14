"""Command-line interface for Local Universal Media Parser."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

from parser_engine import PLATFORM_META, LocalUniversalParser


def _read_windows_clipboard() -> str:
    if os.name != "nt":
        return ""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
    )
    return (res.stdout or "").strip()


async def _run(args: argparse.Namespace) -> int:
    eng = LocalUniversalParser()
    await eng.start()
    try:
        if args.platforms:
            print(f"已启用平台 ({len(eng.enabled_platforms)}):")
            for key in eng.enabled_platforms:
                meta = PLATFORM_META.get(key, {})
                print(f"  - {key:12s} {meta.get('label', key)} ({meta.get('group', '')})")
            return 0

        if args.out:
            eng.download_dir_override = Path(args.out).resolve()

        chunks = list(args.text or [])
        if args.clip:
            clip_txt = _read_windows_clipboard()
            if clip_txt:
                chunks.append(clip_txt)
        raw_text = "\n".join(chunks).strip()
        if not raw_text:
            print("用法: parse.bat <链接或分享文案> [--clip] [--out 保存目录] [--no-save] [--card] [--json]")
            return 1

        res = await eng.parse_text(
            raw_text,
            auto_save=(not args.no_save),
            render_card=bool(args.card),
            quality=(args.quality or None),
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 2

        if not res.get("results") and res.get("error"):
            print(f"[失败] {res['error']}")
            return 2

        for rec in res.get("results", []):
            plat = rec["platform"]["displayName"]
            author = (rec.get("author") or {}).get("name") or "-"
            title = rec.get("title") or "(无标题)"
            print(f"\n[{plat}] {title}  | 作者: {author}  | 耗时: {rec.get('elapsedSec', 0)}s")
            if rec.get("savedDir"):
                print(f"  保存目录: {rec['savedDir']}")
            for it in rec.get("items", []):
                sz_mb = (it.get("sizeBytes") or 0) / (1024 * 1024)
                loc = it.get("savedPath") or it.get("filename") or ""
                print(f"  - ({it['kind']}) {loc} [{sz_mb:.2f} MB]")
            for w in rec.get("warnings", []):
                print(f"  [提示] {w}")

        for err in res.get("errors", []):
            print(f"\n[解析失败] {err['link']}: {err['error']}")

        if args.open_folder and res.get("results"):
            saved_dir = res["results"][0].get("savedDir") or str(eng.download_dir)
            if os.name == "nt":
                subprocess.Popen(["explorer.exe", saved_dir])

        return 0 if res.get("ok") else 2
    finally:
        await eng.stop()


def main() -> None:
    ap = argparse.ArgumentParser(description="万能媒体解析器命令行工具")
    ap.add_argument("text", nargs="*", help="链接或包含链接的分享文案")
    ap.add_argument("--clip", action="store_true", help="从 Windows 剪贴板读取链接")
    ap.add_argument("--out", default="", help="覆盖保存目录（默认读取配置，初始为用户 Downloads/UniversalParser）")
    ap.add_argument("--quality", default="", choices=["", "best", "4k", "1080p60", "1080p", "720p", "480p"], help="指定视频清晰度档位")
    ap.add_argument("--no-save", action="store_true", help="仅下载到预览缓存，不复制到下载目录")
    ap.add_argument("--card", action="store_true", help="同时生成信息渲染卡片 PNG")
    ap.add_argument("--open", dest="open_folder", action="store_true", help="解析完成后打开保存目录")
    ap.add_argument("--platforms", action="store_true", help="列出当前已启用的平台")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出完整结果")
    args = ap.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
