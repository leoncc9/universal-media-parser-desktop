"""Automated unit & HTTP integration tests for Local Universal Media Parser."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import AioHTTPTestCase

from astrbot_shim import file_path_from_ref
from parser_engine import HistoryStore, LocalUniversalParser, sanitize_filename
from server import create_app


class CoreUtilsTests(unittest.TestCase):
    def test_sanitize_filename_windows_rules(self) -> None:
        self.assertEqual(sanitize_filename('a<b>c:d"e/f\\g|h?i*j'), "a_b_c_d_e_f_g_h_i_j")
        self.assertEqual(sanitize_filename("CON"), "_CON")
        self.assertEqual(sanitize_filename("nul"), "_nul")
        self.assertEqual(sanitize_filename("   ...  ", fallback="ok"), "ok")
        self.assertLessEqual(len(sanitize_filename("x" * 200, max_len=40)), 40)

    def test_file_path_from_ref_windows_uri(self) -> None:
        p = file_path_from_ref("file:///G:/Downloads/UniversalParser/demo%20video.mp4")
        self.assertIsNotNone(p)
        assert p is not None
        self.assertTrue(str(p).endswith("demo video.mp4"))
        self.assertIsNone(file_path_from_ref("https://example.com/a.mp4"))

    def test_history_store_crud(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = HistoryStore(Path(td) / "hist.sqlite")
            rec = {
                "id": "abc123",
                "createdAt": 1700000000,
                "platform": {"name": "bilibili", "displayName": "哔哩哔哩"},
                "url": "https://www.bilibili.com/video/BV1xx411c7mD",
                "title": "测试视频标题",
                "author": {"name": "测试UP"},
                "items": [{"kind": "video", "filename": "a.mp4"}],
                "savedDir": "",
            }
            store.save(rec)
            got = store.get("abc123")
            self.assertIsNotNone(got)
            self.assertEqual(got["title"], "测试视频标题")
            self.assertEqual(len(store.list_recent(query="测试UP")), 1)
            self.assertEqual(len(store.list_recent(platform="douyin")), 0)
            self.assertTrue(store.delete("abc123"))
            self.assertIsNone(store.get("abc123"))


class ServerIntegrationTests(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = Path(tempfile.mkdtemp(prefix="upl_test_"))
        self._dl_dir = self._tmp / "downloads"
        self._cfg_path = self._tmp / "config.json"
        self._db_path = self._tmp / "history.sqlite"
        self._engine = LocalUniversalParser(config_path=self._cfg_path, db_path=self._db_path)
        return create_app(self._engine)

    async def tearDownAsync(self) -> None:
        await super().tearDownAsync()
        shutil.rmtree(self._tmp, ignore_errors=True)

    async def test_static_and_health(self) -> None:
        r_idx = await self.client.get("/")
        self.assertEqual(r_idx.status, 200)
        self.assertIn("万能媒体解析台", await r_idx.text())

        r_js = await self.client.get("/static/app.js")
        self.assertEqual(r_js.status, 200)

        r_css = await self.client.get("/static/styles.css")
        self.assertEqual(r_css.status, 200)

        r_h = await self.client.get("/api/health")
        self.assertEqual(r_h.status, 200)
        data = await r_h.json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["enabledPlatforms"]), 18)
        self.assertIn("bilibili", data["enabledPlatforms"])
        self.assertIn("douyin", data["enabledPlatforms"])
        self.assertIn("xhs", data["enabledPlatforms"])
        self.assertIn("youtube", data["enabledPlatforms"])

    async def test_multi_platform_detect(self) -> None:
        sample = (
            "看这个视频 https://www.bilibili.com/video/BV1GJ411x7h7 "
            "还有推文 https://x.com/elonmusk/status/1234567890123456789 "
            "以及油管 https://youtu.be/dQw4w9WgXcQ"
        )
        r = await self.client.post("/api/detect", json={"text": sample})
        self.assertEqual(r.status, 200)
        body = await r.json()
        plats = {m["platform"] for m in body["matches"]}
        self.assertEqual(plats, {"bilibili", "twitter", "youtube"})

    async def test_config_roundtrip_and_cookie_redaction(self) -> None:
        r = await self.client.post(
            "/api/config",
            json={
                "local_download_dir": str(self._dl_dir),
                "proxy": "http://127.0.0.1:7890",
                "platforms": [{"key": "bilibili", "enable": True, "use_proxy": False, "cookies": "SESSDATA=secret_demo_val"}],
            },
        )
        self.assertEqual(r.status, 200)
        body = await r.json()
        self.assertTrue(body["ok"])
        raw_text = str(body)
        self.assertNotIn("secret_demo_val", raw_text)
        bili = next(p for p in body["config"]["platforms"] if p["key"] == "bilibili")
        self.assertTrue(bili["hasCookie"])
        self.assertEqual(bili["cookieLength"], len("SESSDATA=secret_demo_val"))

    async def test_video_quality_sync(self) -> None:
        r = await self.client.post("/api/config", json={"local_video_quality": "best", "bilibili_codec_order": ["HEV", "AVC", "AV1"]})
        self.assertEqual(r.status, 200)
        cfg = (await r.json())["config"]
        self.assertEqual(cfg["local_video_quality"], "best")
        bili = next(p for p in cfg["platforms"] if p["key"] == "bilibili")
        iwara = next(p for p in cfg["platforms"] if p["key"] == "iwara")
        self.assertEqual(bili["video_quality"], "_8K")
        self.assertEqual(bili["video_codec_list"][0], "HEV")
        self.assertEqual(iwara["video_quality"], "Source")

        r2 = await self.client.post("/api/config", json={"local_video_quality": "720p"})
        self.assertEqual(r2.status, 200)
        cfg2 = (await r2.json())["config"]
        self.assertEqual(next(p for p in cfg2["platforms"] if p["key"] == "bilibili")["video_quality"], "_720P")
        self.assertEqual(next(p for p in cfg2["platforms"] if p["key"] == "iwara")["video_quality"], "540")

    async def test_security_guards(self) -> None:
        # Path traversal on /api/media must fail
        r_trav = await self.client.get("/api/media/..%2F..%2Fconfig.json")
        self.assertIn(r_trav.status, (400, 403, 404))

        # Arbitrary directory outside download_dir must be rejected on /api/open-folder
        await self.client.post("/api/config", json={"local_download_dir": str(self._dl_dir)})
        r_open = await self.client.post("/api/open-folder", json={"path": r"C:\Windows\System32"})
        self.assertEqual(r_open.status, 400)


if __name__ == "__main__":
    unittest.main()
