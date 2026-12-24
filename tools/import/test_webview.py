"""规则范围、播放门槛、网络隔离和事务回归。"""
import json
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import Mock, patch

import psycopg

import kazumi as k
import public_net
import webview
import worker

CONFIG = Path(__file__).with_name("frieren.json")
RULE = {"name": "test", "type": "anime", "version": "1", "api": "9", "useWebview": True,
        "baseURL": "https://example.invalid/"}
CFG = {"id": "test-discovery", "kind": "kazumi", "name": "sample", "rule": "test",
       "interval_minutes": 60, "max_episode": 2, "discover": "repository",
       "_raw": json.dumps(RULE), "_entry": None, "site_hosts": ["example.invalid"],
       "series": {**json.loads(CONFIG.read_text())["series"], "slug": "ci-webview", "anilist_id": 999987}}
ITEMS = [{"number": n, "title": str(n), "duration": 1561, "synopsis": "", "thumbnail": "https://example.invalid/img",
          "links": [("1", f"https://example.invalid/play/{n}"), ("2", f"https://example.invalid/next/{n}")]}
         for n in (1, 2)]


class ProbeTest(unittest.TestCase):
    @patch("webview.HLS_JS")
    def test_probe_script_cache_only_in_hls_documents(self, script):
        webview.hls_probe.cache_clear()
        self.addCleanup(webview.hls_probe.cache_clear)
        script.read_text.return_value = "window.Hls = 1;"
        browser = Mock()
        for hls in (False, True, True, False):
            with webview.isolated(browser, probe=True, hls=hls):
                guard = browser.new_context.return_value.route.call_args.args[1]
                route = Mock()
                route.request.url = webview.PROBE
                route.request.resource_type = "document"
                guard(route)
                html = route.fulfill.call_args.kwargs["body"]
                self.assertEqual("window.Hls" in html, hls)
        script.read_text.assert_called_once()
        self.assertEqual(browser.new_context.call_count, 4)
        self.assertEqual(browser.new_context.return_value.close.call_count, 4)
        for special in ("</ScRiPt><img>", "<!--"):
            webview.hls_probe.cache_clear()
            script.read_text.return_value = special
            self.assertEqual(webview.hls_probe(), (webview.PROBE_HTML, special))

    @patch("webview.isolated")
    def test_decode_checks_both_timepoints_and_preserves_failures(self, isolated):
        from contextlib import nullcontext
        page = Mock()
        isolated.side_effect = lambda *args, **kwargs: nullcontext(page)
        first = {"height": 720, "duration": 1200, "time": .5, "frames": 9}
        second = {**first, "time": 60.6, "frames": 18}
        url = "https://media.invalid/title.mp4"
        page.evaluate.side_effect = [None, first, None, second]
        self.assertEqual(webview.decode(None, url, "MP4", 1200), second)
        self.assertEqual([call.kwargs["arg"] for call in page.wait_for_function.call_args_list], [0, 60])
        page.evaluate.side_effect = [None, first, None, None]
        with self.assertRaisesRegex(ValueError, "视频解码失败"):
            webview.decode(None, url, "MP4", 1200)
        page.evaluate.side_effect = [None, {**first, "duration": 30}]
        with self.assertRaisesRegex(ValueError, "视频时长不符"):
            webview.decode(None, url, "MP4", 1200)

    def test_retry_only_network_change(self):
        for error, calls in ((webview.NetworkChanged(), 2), (webview.Blocked("HTTP 429"), 1),
                             (ValueError("视频时长不符"), 1)):
            attempt = Mock(side_effect=error)
            with self.assertRaises(type(error)):
                webview.retry_network_change(attempt)()
            self.assertEqual(attempt.call_count, calls)

    @patch("kazumi.api")
    def test_quarter_label_on_pinned_source(self, api):
        cfg = {**CFG, "source": "123"}
        rule = {**RULE, "name": "giriGiriLove", "chapterMode": "api",
                "chapterApiConfig": {"format": "nested", "episodesPath": "$.rows[*]"}}
        detail = {"vod_area": "十月", "vod_year": "2023", "vod_id": 123}
        api.return_value = {"info": detail}
        self.assertEqual(list(k.chapters(cfg, rule, "123")), [("", [])])
        for change in ({"vod_area": "中国"}, {"vod_area": "韩国"}, {"vod_id": 456}, {"vod_year": "2024"}):
            api.return_value = {"info": {**detail, **change}}
            with self.assertRaisesRegex(ValueError, "产地或年份"):
                list(k.chapters(cfg, rule, "123"))
        api.return_value = {"info": detail}
        with self.assertRaisesRegex(ValueError, "产地或年份"):
            list(k.chapters(cfg, {**rule, "name": "another"}, "123"))

    @patch("kazumi.snapshot")
    def test_expansion(self, snapshot):
        snapshot.return_value = ({"giriGiriLove": {"version": "3"}},
                                 {"giriGiriLove": "{}", "test": json.dumps(RULE)})
        first, second = k.expand(CONFIG)
        self.assertEqual(first["id"], "frieren-giri")
        self.assertIsNone(second["_entry"])
        self.assertEqual(k.load_rule(second)[0]["name"], "test")
        self.assertEqual(second["site_hosts"], ["example.invalid"])
        with self.assertRaisesRegex(ValueError, "验证"):
            k.load_rule({**second, "_raw": json.dumps({**RULE, "antiCrawlerEnabled": True})})

    def test_public_only(self):
        for url in ("file:///etc/hosts", "https://localhost", "https://a.com:444/", "https://a@b.com/",
                    "https://127.0.0.1", "https://[::1]/", "https://a.com\\@b.com/"):
            self.assertFalse(public_net.public_url(url))
        with patch("socket.getaddrinfo") as dns, patch("socket.socket") as sock:
            for ip in ("127.0.0.1", "10.1.2.3", "100.64.0.2", "169.254.169.254", "224.0.0.1", "::1", "fd00::1"):
                dns.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]
                with self.assertRaises(OSError):
                    public_net.connect("cdn.invalid")
            sock.assert_not_called()

    def test_ikun_segment_is_not_an_entrypoint(self):
        url = "https://kkzycdn.com:65/001.ts?token=example"
        self.assertFalse(public_net.public_url(url))
        self.assertTrue(public_net.ikun_segment(url))
        for other in ("http://kkzycdn.com:65/001.ts", "https://user@kkzycdn.com:65/001.ts",
                      "https://kkzycdn.com:65/001.m3u8", "https://kkzycdn.com:65/001.ts/k",
                      "https://kkzycdn.com:66/001.ts", "https://a.kkzycdn.com:65/001.ts",
                      "https://kkzycdn.com:65/\n001.ts", "https://127.0.0.1:65/001.ts"):
            self.assertFalse(public_net.ikun_segment(other))
        with patch("socket.getaddrinfo") as dns, patch("public_net.upstream") as upstream:
            with self.assertRaises(OSError):
                public_net.connect("other.invalid", port=65)
            dns.assert_not_called()
            dns.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 65))]
            with self.assertRaises(OSError):
                public_net.connect("kkzycdn.com", "http://127.0.0.1:20171", 65)
            upstream.assert_not_called()

    @patch("webview.decode")
    @patch("webview.sniff")
    def test_no_partial_or_duplicate(self, sniff, decode):
        decode.return_value = {"height": 720, "duration": 1560, "frames": 23}
        sniff.side_effect = lambda b, url, hosts: {url + ".m3u8": "HLS"}
        with self.assertRaisesRegex(ValueError, "正片不齐"):
            webview.resolve(None, CFG, RULE, ITEMS[:1], [])
        sniff.assert_not_called()
        resolved = webview.resolve(None, CFG, RULE, ITEMS, [], {"https://example.invalid/play/2.m3u8"})
        self.assertEqual([e["lines"][0]["name"] for e in resolved], ["sample · 2"] * 2)
        sniff.side_effect = lambda *args: {"https://cdn.invalid/same.mp4": "MP4"}
        with self.assertRaisesRegex(ValueError, "同一媒体"):
            webview.resolve(None, CFG, RULE, ITEMS, [])
        sniff.side_effect = webview.Blocked("HTTP 429")
        sniff.reset_mock()
        with self.assertRaises(webview.Blocked):
            webview.resolve(None, CFG, RULE, ITEMS, [])
        sniff.assert_called_once()

    @patch("worker.probe")
    @patch("kazumi.verify_japan")
    def test_transaction(self, verify, probe):
        def success(cfg, rule, identity, report, exclude):
            report.extend({"episode": n, "mode": "webview", "height": 720, "duration": 1561, "frames": 25}
                          for n in (1, 2))
            return [{**e, "lines": [{"manifest": "https://cdn.invalid/" + str(e["number"]) + ".mp4",
                     "quality": "MP4", "origin": RULE["baseURL"], "name": "test"}]} for e in ITEMS]

        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            worker.register(db, CFG, True)
            verify.side_effect = ValueError("非日漫")
            self.assertFalse(worker.sync(db, CFG))
            probe.assert_not_called()
            verify.side_effect = None
            probe.side_effect = lambda *args: [success(*args)[0], {**ITEMS[1], "lines": []}]
            self.assertFalse(worker.sync(db, CFG))
            self.assertFalse(db.execute("SELECT 1 FROM series WHERE slug='ci-webview'").fetchone())
            probe.side_effect = success
            self.assertTrue(worker.sync(db, CFG))
            probe.side_effect = ValueError("视频解码失败")
            self.assertFalse(worker.sync(db, CFG))
            self.assertEqual(db.execute("SELECT count(*) FROM playback_line WHERE provider='test-discovery' AND available").fetchone()[0], 2)
            db.execute("UPDATE anime_source SET enabled=false WHERE id='test-discovery'")
            self.assertFalse(worker.register(db, CFG, True)[0])
