"""离线目录样本，不依赖生产站点或真实影片地址。"""
from contextlib import nullcontext
import json
import unittest
from unittest.mock import patch

import kazumi
import provider_feed as feed


CMS = {"id": "sample", "rule": "Sample", "kind": "maccms", "site_hosts": ["feed.invalid"],
       "endpoint": "https://feed.invalid/api.php/provide/vod/", "type_id": 52, "type_names": ["日韩动漫"]}
JP = {"vod_id": 7, "vod_name": "星之旅 第二季", "vod_area": "日本", "vod_year": "2026",
      "type_id": "52", "type_name": "日韩动漫", "vod_play_from": "route",
      "vod_play_url": "第1集$https://cdn.invalid/one.m3u8", "vod_time": "2026-12-02 00:30:00"}
WEB = {"id": "sample", "rule": "Sample", "kind": "html", "site_hosts": ["feed.invalid"],
       "endpoint": "https://feed.invalid/list/{page}.html", "detail_pattern": r"/show/[0-9]+\.html",
       "xpath": {"items": "//article", "source": "//a/@href", "title": "//a/@title",
                 "area": "//i", "year": "//b", "status": "//u", "next": "//a[@rel='next']"}}


def page(*rows, current="1", count=3):
    return json.dumps({"code": 1, "page": current, "pagecount": count, "list": list(rows)})


class FeedTest(unittest.TestCase):
    def test_type_and_origin(self):
        rows = [JP, JP, dict(JP, vod_id=8, vod_area="韩国"), dict(JP, vod_id=9, type_id=2),
                dict(JP, vod_id=10, type_name="电视剧"), dict(JP, vod_id=11, vod_area=""),
                dict(JP, vod_id=12, vod_year="未知"), dict(JP, vod_id="7&ids=10")]
        result = feed.parse_maccms(CMS, page(*rows))
        self.assertEqual(result.raw_count, len(rows))
        self.assertEqual([item.source for item in result.items], ["7"])
        item = result.items[0]
        self.assertEqual((item.title, item.year, item.area), (JP["vod_name"], 2026, "日本"))
        self.assertEqual(item.data["vod_play_url"], JP["vod_play_url"])
        self.assertEqual(item.updated, JP["vod_time"])
        # 即使地区过滤后为空，同一分类也可能还有下一页。
        empty = feed.parse_maccms(CMS, page(dict(JP, vod_area="韩国")))
        self.assertEqual(empty.items, [])
        self.assertTrue(empty.has_next)
        self.assertFalse(feed.parse_maccms(CMS, page(count=0)).has_next)

    def test_update_and_ambiguity(self):
        def rev(**attrs):
            return feed.parse_maccms(CMS, page(dict(JP, **attrs))).items[0].revision
        self.assertEqual(rev(), rev(vod_hits=200))
        self.assertNotEqual(rev(), rev(vod_play_url=JP["vod_play_url"]+"#第2集$https://cdn.invalid/two.m3u8"))
        with self.assertRaises(ValueError):
            feed.parse_maccms(CMS, page(JP, dict(JP, vod_name="异名")))

    def test_wrong_page_or_response(self):
        for raw in [page(JP, current=2), page(JP, count=0), page(), "{}", "[]", "<html/>",
                    '{"code":0,"page":1,"pagecount":1,"list":[]}']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                feed.parse_maccms(CMS, raw)

    def test_roads(self):
        def parse(name, playlist, count):
            row = dict(JP, vod_play_from=name, vod_play_url=playlist)
            return feed.roads(feed.parse_maccms(CMS, page(row)).items[0], count)
        url = "https://cdn.invalid/show.m3u8?sig=aa%2Fbb"
        mp4 = "https://cdn.invalid/show.MP4"
        for label in ["正片", "HD中字", "HD日语中字", "1080P"]:
            self.assertEqual(parse("road", label+"$"+url, 1), [("road", [("第1集", url)])])
            self.assertEqual(parse("road", label+"$"+url, 2), [])
        self.assertEqual(parse("road", "预告$"+url, 1), [])
        self.assertEqual(parse("road", "HD$"+url+"#正片$"+url, 1), [])
        self.assertEqual(parse("a$$$b", "第 １ 集$"+url+"#第4集$"+url+"$$$EP02$"+mp4, 2),
                         [("a", [("第1集", url)]), ("b", [("EP02", mp4)])])
        for invalid in ["http://cdn.invalid/show.mp4", "https://127.0.0.1/1.m3u8",
                        "https://cdn.invalid/player?video=show.m3u8", "javascript:alert(1)"]:
            self.assertEqual(parse("road", "01$"+invalid, 1), [])
        with self.assertRaises(ValueError):
            parse("road$$$extra", "01$"+url, 1)

    @patch("provider_feed.public_network", return_value=nullcontext(("proxy", {})))
    @patch("kazumi.fetch", return_value=page(JP, current="3"))
    def test_incremental_request(self, fetch, network):
        result = feed.fetch_page(CMS, 3, hours=12)
        self.assertFalse(result.has_next)
        self.assertEqual((result.page, result.page_count), (3, 3))
        fetch.assert_called_once_with(CMS["endpoint"], CMS["site_hosts"],
                                      params={"pg": 3, "t": 52, "ac": "detail", "h": 12}, proxy="proxy")
        token = kazumi.site_proxy.set("configured")
        try:
            feed.fetch_page(CMS, 3)
            self.assertNotIn("h", fetch.call_args.kwargs["params"])
            network.assert_called_once()
        finally:
            kazumi.site_proxy.reset(token)

    @patch("kazumi.fetch")
    def test_endpoint_guards(self, fetch):
        for url in ["http://feed.invalid/", "https://other.invalid/", "https://a@feed.invalid/",
                    "https://feed.invalid:443/", "https://127.0.0.1/"]:
            with self.assertRaises(ValueError):
                feed.fetch_page(dict(CMS, endpoint=url))
        for params in [{"page": 0}, {"hours": -1}, {"hours": "6&wd="}]:
            with self.assertRaises(ValueError):
                feed.fetch_page(CMS, **params)
        fetch.assert_not_called()

    def test_html_paths(self):
        body = """
        <article><a href='/show/12.html?track=1' title='星之旅'/><b>2026</b><i>日本</i><u>更新至第2集</u></article>
        <article><a href='https://feed.invalid/show/13.html#nav' title='星之旅 第二季'/></article>
        <article><a href='/show/14.html' title='其他'/><i>中国</i></article>
        <article><a href='//other.invalid/show/15.html' title='星之旅'/></article>
        <article><a href='/player/16.html' title='广告'/></article>
        <a href='//other.invalid' rel='next'>下一页</a>
        """
        result = feed.parse_html(WEB, body)
        self.assertEqual([i.source for i in result.items], ["/show/12.html", "/show/13.html"])
        self.assertEqual([i.year for i in result.items], [2026, None])
        self.assertTrue(result.has_next)
        updated = feed.parse_html(WEB, body.replace("第2集", "第3集"))
        self.assertNotEqual(result.items[0].revision, updated.items[0].revision)
        with self.assertRaises(ValueError):
            feed.parse_html(WEB, "<html>无目录条目</html>")

    @patch("provider_feed.public_network", return_value=nullcontext(("proxy", {})))
    @patch("kazumi.fetch")
    def test_html_providers(self, fetch, network):
        providers = {cfg["id"]: cfg for cfg in feed.load_providers()}
        samples = {
            "dm84": ("/v/123.html", 10, """
                <ul class="v_list"><li><div class="item">
                  <a href="/v/123.html" class="cover lazy" title="星之旅在线观看"></a>
                  <a class="title" href="/v/123.html" title="星之旅"></a>
                  <span class="desc">第18话</span></div></li></ul>
                <div class="card pages mb20"><a href="/list-2-2.html">下一页</a>
                  <a href="/list-2-10.html">尾页</a></div>
            """),
            "wydm": ("/vodetail_xingzhilv.html", 262, """
                <ul class="stui-vodlist clearfix"><li><div class="stui-vodlist__box">
                  <a class="stui-vodlist__thumb lazyload" href="/vodetail_xingzhilv.html" title="星之旅">
                  <span class="pic-text text-right">第18话</span></a></div></li></ul>
                <ul class="stui-page text-center clearfix">
                  <li><a href="/show_ribendongman--------2---.html">下一页</a></li>
                  <li><a href="/show_ribendongman--------262---.html">尾页</a></li></ul>
            """)
        }
        for key, (source, count, sample) in samples.items():
            cfg = providers[key]
            with self.subTest(provider=key):
                fetch.return_value = sample
                result = feed.fetch_page(cfg, 1, hours=3)
                self.assertEqual(fetch.call_args.args[0], cfg["first_endpoint"])
                self.assertEqual(fetch.call_args.kwargs["params"], {})
                self.assertEqual((result.page_count, result.has_next), (count, True))
                item, = result.items
                self.assertEqual((item.source, item.title, item.area, item.year), (source, "星之旅", "", None))
                updated = feed.parse_html(cfg, sample.replace("第18话", "第19话"))
                self.assertNotEqual(item.revision, updated.items[0].revision)
                with self.assertRaises(ValueError):
                    feed.parse_html(cfg, sample, page=2)
                fetch.return_value = sample.replace("下一页", "上一页")
                result = feed.fetch_page(cfg, count)
                self.assertEqual(fetch.call_args.args[0], cfg["endpoint"].format(page=count))
                self.assertFalse(result.has_next)


if __name__ == "__main__":
    unittest.main()
