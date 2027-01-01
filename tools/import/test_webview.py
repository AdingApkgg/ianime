"""规则范围、播放门槛、网络隔离和事务回归。"""
import json
import os
from pathlib import Path
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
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
    @unittest.skipUnless(os.getenv("TEST_CHROMIUM_PATH"), "需指定隔离 Chromium")
    def test_concurrent_probes_keep_separate_storage_and_reject_webview(self):
        import resolve_worker
        barrier = Barrier(3)
        with resolve_worker.background_browser(3) as pool:
            with self.assertRaises(ValueError), webview.isolated(pool):
                pass

            def check(i):
                with webview.isolated(pool, probe=True) as page:
                    page.goto(webview.PROBE)
                    self.assertIsNone(page.evaluate("()=>localStorage.getItem('probe')"))
                    page.evaluate("n=>localStorage.setItem('probe',n)", str(i))
                    barrier.wait(timeout=12)
                    page.wait_for_function("n=>localStorage.getItem('probe')===n", arg=str(i), timeout=1000)
                    return page.evaluate("()=>localStorage.getItem('probe')")

            with ThreadPoolExecutor(max_workers=3) as workers:
                self.assertEqual(list(workers.map(check, range(3))), ["0", "1", "2"])
            old = pool.browser
            pool._wait(old.close())
            with webview.isolated(pool, probe=True) as page:
                self.assertIsNot(old, pool.browser)
                page.goto(webview.PROBE)
                self.assertIsNone(page.evaluate("()=>localStorage.getItem('probe')"))
                with patch("webview.public_url", return_value=False) as guard:
                    self.assertTrue(page.evaluate("""async () => {
                        try { await fetch('https://reject.invalid/sample.ts'); return false }
                        catch { return true }
                    }"""))
                    guard.assert_any_call("https://reject.invalid/sample.ts")
        self.assertFalse(pool.thread.is_alive())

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
        with self.assertRaisesRegex(ValueError, "^视频时长不符$") as caught:
            webview.decode(None, url, "MP4", 1200)
        self.assertIs(type(caught.exception), ValueError)
        self.assertEqual(worker.reason(caught.exception), "视频时长不符")
        self.assertEqual(caught.exception.duration_sample, (30, 1200))
        page.on.side_effect = lambda event, callback: callback(Mock(status=403)) if event == "response" else None
        page.evaluate.side_effect = [None, {**first, "duration": 30}]
        with self.assertRaisesRegex(webview.Blocked, "HTTP 403"):
            webview.decode(None, url, "MP4", 1200)

    @patch("webview.hls_probe", return_value=("", None))
    @patch("webview.isolated")
    def test_pinned_program_checks_actual_response(self, isolated, _):
        from contextlib import nullcontext
        from hashlib import sha256
        page = Mock()
        isolated.side_effect = lambda *args, **kwargs: nullcontext(page)
        state = {"height": 720, "duration": 5400, "time": 60.8, "frames": 19}
        url = "https://media.invalid/title.m3u8"
        raw = b"#EXTM3U\n"
        code = sha256(raw).hexdigest()
        response = Mock(url=url, status=200)
        response.body.return_value = raw
        page.on.side_effect = lambda event, fn: fn(response) if event == "response" else None
        page.evaluate.side_effect = [None, dict(state), None, dict(state)]
        self.assertEqual(webview.decode(None, url, "HLS", 5400, checksum=code)["checksum"], code)
        response.body.return_value = raw + b"#changed\n"
        page.evaluate.side_effect = [None, dict(state), None, dict(state)]
        with self.assertRaisesRegex(ValueError, "索引已变化"):
            webview.decode(None, url, "HLS", 5400, checksum=code)
        response.status = 412
        page.evaluate.side_effect = [None, None]
        with self.assertRaisesRegex(webview.Blocked, "HTTP 412"):
            webview.decode(None, url, "HLS", 5400, checksum=code)

    def test_duration_samples_only_contain_bounded_numbers(self):
        self.assertEqual(webview.duration_sample(385.12389, 660), (385.124, 660))
        for bad in (0, -1, .00001, 86401, 10**500, float("inf"), float("-inf"), float("nan"),
                    True, None, "123", "https://example.invalid/?token=secret", {}):
            self.assertIsNone(webview.duration_sample(bad, 660))
            self.assertIsNone(webview.duration_sample(385, bad))

    @patch("webview.isolated")
    @patch("webview.sniff")
    def test_cached_mismatch_uses_the_measurement_for_its_own_media(self, sniff, isolated):
        first = "https://cdn.invalid/a.mp4?token=secret"
        second = "https://cdn.invalid/b.mp4"
        sniff.side_effect = [{first: "MP4", second: "MP4"}, {first: "MP4"}]
        page = isolated.return_value.__enter__.return_value
        page.evaluate.side_effect = [None, {"duration": 385.12389}, None, {"duration": 765.4}]
        report = []
        with self.assertRaisesRegex(ValueError, "^视频时长不符$"):
            webview.resolve(None, CFG, RULE, ITEMS[:1], report, episode_number=1)
        self.assertEqual(isolated.call_count, 2)
        self.assertEqual([(r["actual_s"], r["expected_s"]) for r in report],
                         [(765.4, 1561), (385.124, 1561)])
        self.assertNotIn("cdn.invalid", json.dumps(report))
        self.assertNotIn("secret", json.dumps(report))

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

    def test_segment_is_not_an_entrypoint(self):
        expected = {"bfikuncdn.com": "kkzycdn.com:65", "v.gsuus.com": "gs.gszyi.com:999",
                    "play.hhuus.com": "p.hhwenjian.com:65", "hn.bfvvs.com": "hnts.ymuuy.com:65",
                    "1080p.huyall.com": "c.baisiweiting.com:18443",
                    "hd.kuktxu.com": "c.baisiweiting.com:18443",
                    "play.subokk.com": "g.xlzyd.com:9999", "play.xluuss.com": "g.xlzyd.com:9999"}
        self.assertEqual(public_net.SEGMENT_TARGETS, expected)
        for entry, target in expected.items():
            url = f"https://{target}/001.ts?token=example"
            self.assertFalse(public_net.public_url(url))
            for source in [*expected, None, "other.invalid"]:
                self.assertEqual(public_net.media_segment(source, url), expected.get(source) == target)
        for other in ("http://kkzycdn.com:65/001.ts", "https://user@kkzycdn.com:65/001.ts",
                      "https://kkzycdn.com:65/001.m3u8", "https://kkzycdn.com:65/001.ts/k",
                      "https://kkzycdn.com:66/001.ts", "https://a.kkzycdn.com:65/001.ts",
                      "https://kkzycdn.com:65/001.ts#alt", "https://kkzycdn.com:65/001.ts?" + "s"*8192,
                      "https://kkzycdn.com:65/\n001.ts", "https://127.0.0.1:65/001.ts"):
            self.assertFalse(public_net.media_segment("bfikuncdn.com", other))
        with patch("socket.getaddrinfo") as dns, patch("public_net.upstream") as upstream:
            for entry in (None, "other.invalid", "hn.bfvvs.com"):
                with self.assertRaises(OSError):
                    public_net.connect("kkzycdn.com", port=65, segment_entry=entry)
            dns.assert_not_called()
            for entry, target in expected.items():
                host, port = target.split(":")
                dns.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port)))]
                with self.assertRaises(OSError):
                    public_net.connect(host, "http://127.0.0.1:20171", int(port), segment_entry=entry)
            upstream.assert_not_called()

    @patch("public_net.connect", side_effect=OSError)
    def test_tunnel_only_allows_its_own_entry(self, connect):
        tunnel = Mock()
        tunnel.server.auth = "Basic test"
        tunnel.server.proxy_url = None
        tunnel.headers = {"Proxy-Authorization": tunnel.server.auth}
        tunnel.path = "p.hhwenjian.com:65"
        for entry in (None, "bfikuncdn.com", "hn.bfvvs.com"):
            tunnel.server.segment_entry = entry
            public_net.Tunnel.do_CONNECT(tunnel)
            tunnel.send_error.assert_called_with(403)
            connect.assert_not_called()
        tunnel.server.segment_entry = "play.hhuus.com"
        public_net.Tunnel.do_CONNECT(tunnel)
        connect.assert_called_once_with("p.hhwenjian.com", None, 65, segment_entry="play.hhuus.com")

    @patch("webview.hls_probe", return_value=("probe", None))
    @patch("webview.public_network")
    def test_scoped_segment_page(self, network, _):
        from contextlib import contextmanager
        browser = Mock()
        context = browser.new_context.return_value
        proxy = {"server": "http://127.0.0.1:20000"}

        @contextmanager
        def scoped(**kwargs):
            yield None, proxy
            context.close.assert_called_once()

        def request(method="GET", kind="xhr", target="gs.gszyi.com:999/1.ts", allowed=False):
            route = Mock()
            route.request.method = method
            route.request.resource_type = kind
            route.request.url = "https://" + target
            context.route.call_args.args[1](route)
            self.assertEqual(route.continue_.called, allowed)
            self.assertEqual(route.abort.called, not allowed)

        network.side_effect = scoped
        for probe, hls, entry in ((False, True, "v.gsuus.com"), (True, False, "v.gsuus.com"),
                                  (True, True, "other.invalid")):
            with webview.isolated(browser, probe=probe, hls=hls, entry=entry):
                self.assertNotIn("proxy", browser.new_context.call_args.kwargs)
                request()
        network.assert_not_called()
        context.reset_mock()
        with webview.isolated(browser, probe=True, hls=True, entry="v.gsuus.com"):
            network.assert_called_once_with(segment_entry="v.gsuus.com")
            browser.new_context.assert_called_with(accept_downloads=False, service_workers="block", proxy=proxy)
            request(allowed=True)
            request(method="OPTIONS", kind="fetch", allowed=True)
            request(method="HEAD")
            request(method="POST")
            request(kind="document")
            request(kind="script")
            request(target="gs.gszyi.com:999/index.m3u8")
            request(target="p.hhwenjian.com:65/1.ts")
            for _ in range(212):
                request(allowed=True)
            request()
        context.reset_mock()
        with webview.isolated(browser, probe=True, hls=True, entry="v.gsuus.com", hosts=["v.gsuus.com"]):
            request()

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
