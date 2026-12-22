"""离线重放，覆盖规则导入、隔离选择器、版本校验和异构来源。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kazumi as k

SERIES = {"anilist_id": 123, "title": "星之旅", "native_title": "星の旅", "year": 2026}
CFG = {"series": SERIES, "rule": "sample", "site_hosts": ["show.invalid"],
       "media_hosts": ["cdn.invalid"], "max_episode": 2}
RULE = {"type": "anime", "name": "sample", "api": "5", "version": "1.2",
        "baseURL": "https://show.invalid/", "searchURL": "https://show.invalid/s?q=@keyword",
        "searchMode": "xpath", "chapterMode": "xpath", "searchList": "//li",
        "searchName": "//b", "searchResult": "//a", "chapterRoads": "//section",
        "chapterResult": "//a | //span/a"}


class KazumiTest(unittest.TestCase):
    def tearDown(self):
        k.catalog.cache_clear()

    @patch("kazumi.lookup")
    def test_japan(self, lookup):
        valid = {"id": 123, "countryOfOrigin": "JP", "startDate": {"year": 2026},
                 "title": {"native": "星の旅"}}
        lookup.return_value = valid
        self.assertEqual(k.verify_japan(SERIES), valid)
        for value in [{"countryOfOrigin":"CN"}, {"countryOfOrigin":"KR"}, {"countryOfOrigin":None},
                      {"title":{"native":"星の旅 2"}}, {"id":234}, {"startDate":{"year":2025}}]:
            lookup.return_value = {**valid, **value}
            with self.assertRaises(ValueError):
                k.verify_japan(SERIES)
        with self.assertRaises(ValueError):
            k.verify_japan({})

    @patch("kazumi.remote_file")
    def test_index_and_custom_file(self, remote):
        remote.side_effect = [json.dumps([{"name":"sample", "version":"1.2"}]), json.dumps(RULE),
                              json.dumps({**RULE,"version":"1.3"})]
        self.assertEqual(k.load_rule(CFG)[0]["searchMode"], "xpath")
        with self.assertRaises(ValueError):
            k.load_rule(CFG)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"job.json"
            (Path(tmp)/"sample.json").write_text(json.dumps(RULE))
            path.write_text(json.dumps({"series":SERIES,"rules":[{**CFG,"id":"a","rule_file":"sample.json"}]}))
            self.assertEqual(k.load_rule(k.expand(path)[0])[0],RULE)

    @patch("kazumi.fetch")
    def test_xpath(self, fetch):
        fetch.side_effect = [
            "<li><a href='/season2'><b>星之旅 第二季</b></a></li>"
            "<li><a href='/season1'><b>星之旅</b></a></li>",
            "<section><a href='/2'>第02集</a><a href='/1'>第01集</a><a href='/sp'>SP1</a></section>"
            "<section><a href='/2b'>EP02</a><span><a href='/3'>3</a></span></section>",
        ]
        source = k.match_source(CFG, {**RULE, "usePost":True})
        self.assertEqual(source, "/season1")
        self.assertEqual(fetch.call_args.kwargs["data"], [("q","星之旅")])
        self.assertEqual(list(k.episode_links(CFG, RULE, source)), [
            (2,"1","https://show.invalid/2"),(1,"1","https://show.invalid/1"),
            (2,"2","https://show.invalid/2b")])

    @patch("kazumi.fetch")
    def test_api(self, fetch):
        rule = {**RULE,"searchMode":"api","chapterMode":"api",
                "searchApiConfig":{"request":{"method":"POST","url":"https://show.invalid/search",
                    "bodyType":"json","body":{"keyword":"@keyword","filter":{"type":[2]}}},
                    "listPath":"$.data[*]","namePath":"$.title","sourcePath":"$.id"},
                "chapterApiConfig":{"request":{"url":"https://show.invalid/details","query":{"id":"@source"}},
                    "format":"delimited","roadNamesPath":"$.list[0].names","roadEpisodesPath":"$.list[0].items",
                    "roadSeparator":"$$$","episodeSeparator":"#","fieldSeparator":"$"}}
        fetch.side_effect = [json.dumps({"data":[{"id":7,"title":"星之旅"},{"id":8,"title":"星之旅 电影解说"}]}),
                             json.dumps({"list":[{"names":"a$$$b","items":"01$https://cdn.invalid/1.mp4#PV$bad$$$2$https://cdn.invalid/2.m3u8"}]})]
        source = k.match_source(CFG, rule)
        self.assertEqual(source, "7")
        self.assertEqual(fetch.call_args.kwargs["json"]["keyword"], "星之旅")
        self.assertEqual(list(k.episode_links(CFG, rule, source)),
                         [(1,"a","https://cdn.invalid/1.mp4"),(2,"b","https://cdn.invalid/2.m3u8")])
        self.assertEqual(fetch.call_args.kwargs["params"], {"id":"7"})

    @patch("kazumi.api")
    def test_nested(self, api):
        api.return_value = {"rows":[{"title":"本篇-2","url":"abc"}]}
        rule = {**RULE,"chapterMode":"api","chapterApiConfig":{
            "format":"nested","episodesPath":"$.rows[*]","episodeNamePath":"$.title","episodeUrlPath":"$.url",
            "episodePage":{"url":"https://show.invalid/play/@source/@roadNumber","query":{"ep":"@episodeUrl"}}}}
        self.assertEqual(list(k.episode_links({**CFG,"episode_pattern":r"本篇-(\d+)"},rule,"abc")),
                         [(2,"1","https://show.invalid/play/abc/1?ep=abc")])
        with self.assertRaises(ValueError):
            k.select(api.return_value,"$.rows[?(@.type)]")

    @patch("kazumi.fetch")
    def test_media(self, fetch):
        fetch.side_effect = ['<iframe src="/frame"></iframe>', '<video src="https://cdn.invalid/e.mp4"></video>',
                             '<script>file: "https://cdn.invalid/test.m3u8"</script>']
        self.assertEqual(k.media_link(CFG,"https://show.invalid/play"),"https://cdn.invalid/e.mp4")
        self.assertEqual(k.media_link({**CFG,"media_pattern":r'file: "(https://[^"]+)"'},
                                     "https://show.invalid/ep"),"https://cdn.invalid/test.m3u8")
        for addr in ["http://cdn.invalid/a.mp4","https://cdn.invalid.evil.invalid/a.mp4",
                     "https://cdn.invalid@target.invalid/a.mp4","https://cdn.invalid:8888/1.mp4","file:///local"]:
            self.assertIsNone(k.media_link(CFG,addr))
        self.assertEqual(fetch.call_count, 3)

    @patch("kazumi.requests.get")
    @patch("kazumi.fetch")
    def test_hls_checks_first_segment(self, fetch, get):
        fetch.side_effect = ["#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000\nchild/index.m3u8",
                             "#EXTM3U\n#EXTINF:4,\n001.ts", "#EXTM3U\nhttps://unlisted.invalid/index.m3u8"]
        response = get.return_value.__enter__.return_value
        response.status_code = 206
        response.headers = {"Content-Type":"image/png"}
        response.raw.read.return_value = b"\x89PNG\r\n"
        with self.assertRaisesRegex(ValueError, "首分片"):
            k.check_hls("https://cdn.invalid/master.m3u8", CFG["media_hosts"])
        self.assertEqual(get.call_args.args[0], "https://cdn.invalid/child/001.ts")
        with self.assertRaisesRegex(ValueError, "域名"):
            k.check_hls("https://cdn.invalid/master.m3u8", CFG["media_hosts"])
        self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
