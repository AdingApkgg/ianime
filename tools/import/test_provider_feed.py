"""离线目录样本，不依赖生产站点或真实影片地址。"""
from contextlib import nullcontext
from dataclasses import replace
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

WYDM_DETAIL = """
<html><head><meta charset="utf-8"></head><body>
  <h1 class="title">星之旅 第二季</h1>
  <a href="/search_-------------2026.html">2026</a>
  <a href="/search_--%E6%97%A5%E6%9C%AC-----------.html">日本</a>
  <div class="stui-pannel-box b playlist mb"><ul>
    <li><a href="/dmplay_xingzhilv-1-1.html">第 １ 集</a></li>
    <li><a href="/dmplay_xingzhilv2-1-2.html">第2集</a></li>
    <li><a href="https://other.invalid/dmplay_xingzhilv-1-2.html">第2集</a></li>
    <li><a href="/dmplay_xingzhilv-1-2.html?ref=other">第2集</a></li>
    <li><a href="/dmplay_xingzhilv-1-2.html#nav">第2集</a></li>
    <li><a href="/dmplay_xingzhilv-1-3.html">预告</a></li>
  </ul></div>
  <div class="stui-pannel-box b playlist mb"><ul>
    <li><a href="/dmplay_xingzhilv-2-2.html">EP02</a></li>
  </ul></div>
  <ul><li><a href="/dmplay_xingzhilv-3-3.html">第3集</a></li></ul>
</body></html>
"""


def page(*rows, current="1", count=3):
    return json.dumps({"code": 1, "page": current, "pagecount": count, "list": list(rows)})


class FeedTest(unittest.TestCase):
    @patch("kazumi.time.sleep")
    @patch("kazumi.requests.Session")
    def test_catalog_reuses_one_proxy_tunnel_and_only_retries_transport(self, factory, sleep):
        session = factory.return_value.__enter__.return_value
        response = session.request.return_value
        response.__enter__.return_value.status_code = 200
        response.__enter__.return_value.raw.read.return_value = b"ok"
        fetch = lambda: kazumi.fetch(CMS["endpoint"], CMS["site_hosts"], proxy="http://127.0.0.1:3128")
        with kazumi.catalog_session():
            session.request.side_effect = [kazumi.requests.Timeout(), response, response]
            self.assertEqual((fetch(), fetch()), ("ok", "ok"))
            self.assertEqual(session.request.call_count, 3)
            self.assertFalse(session.trust_env)
            self.assertEqual(session.request.call_args.kwargs["proxies"], {"https":"http://127.0.0.1:3128"})
            self.assertEqual(session.request.call_args.kwargs["timeout"], (10, 20))
            self.assertFalse(session.request.call_args.kwargs["allow_redirects"])
            sleep.assert_called_once()
            session.request.side_effect = None
            response.__enter__.return_value.status_code = 403
            with self.assertRaisesRegex(ValueError, "HTTP 403"):
                fetch()
            session.request.side_effect = kazumi.requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED")
            with self.assertRaises(kazumi.requests.exceptions.SSLError):
                fetch()
            self.assertEqual(session.request.call_count, 5)
        self.assertIsNone(kazumi._catalog_session.get())

    def test_japanese_series_and_film_categories_use_the_same_source(self):
        providers = {p["id"]: p for p in feed.load_providers()}
        for key, tv, film in (("jjzy", 30, 37), ("ryzy", 30, 47), ("maotai", 31, 20)):
            with self.subTest(provider=key):
                series, movie = providers[key], providers[key + "-film"]
                self.assertEqual((series["type_id"], movie["type_id"]), (tv, film))
                self.assertTrue(movie["single"])
                self.assertEqual(series["rule"], movie["rule"])
                for cfg in (series, movie):
                    self.assertTrue(feed.hourly(cfg))
                    item = dict(JP, type_id=cfg["type_id"], type_name=cfg["type_names"][0])
                    raw = page(item, dict(item, vod_id=8, vod_area="韩国"),
                               dict(item, vod_id=9, type_name="国产动漫"))
                    self.assertEqual([i.source for i in feed.parse_maccms(cfg, raw).items], ["7"])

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

    def test_sparse_tail_requires_recheck_and_correct_page(self):
        cfg = dict(CMS, recheck_tail=True)
        self.assertTrue(feed.parse_maccms(cfg, page(current=228,count=229), 228).has_next)
        for config, n, count in ((CMS,228,229), (cfg,227,229), (cfg,1,2)):
            with self.assertRaises(ValueError):
                feed.parse_maccms(config, page(current=n,count=count), n)

    @patch("kazumi.fetch")
    def test_empty_ruyi_increment_has_no_list_but_is_not_an_empty_backfill(self, fetch):
        providers = {p["id"]:p for p in feed.load_providers()}
        empty = dict(code=1, msg="数据列表", page="1", pagecount=0, total="0", limit=20)
        for pid in ("ryzy","ryzy-film"):
            for payload in (empty, dict(empty, list=None)):
                fetch.return_value = json.dumps(payload)
                with patch("provider_feed.public_network", return_value=nullcontext(("proxy", {}))):
                    result = feed.fetch_page(providers[pid], hours=2)
                self.assertEqual((result.items,result.has_next,result.page_count), ([],False,0))
                self.assertEqual(fetch.call_args.kwargs["params"]["h"], 2)
                with self.assertRaises(ValueError):
                    feed.parse_maccms(providers[pid], fetch.return_value)
            for changes in (dict(total=1),dict(total=None),dict(pagecount=1),dict(page=2),
                            dict(code=0),dict(code=None),dict(list={}),dict(list="")):
                with self.assertRaises(ValueError):
                    feed.parse_maccms(providers[pid], json.dumps(empty | changes), hours=2)
        with self.assertRaises(ValueError):
            feed.parse_maccms(providers["maotai"],json.dumps(empty),hours=2)

    def test_hourly_is_opt_in_and_separate_for_movies(self):
        self.assertFalse(feed.hourly(CMS))
        self.assertFalse(feed.hourly(dict(WEB, incremental_hours=True)))
        self.assertFalse(feed.hourly(dict(CMS, incremental_hours="false")))
        cfg = dict(CMS, incremental_hours=True, film={"type_id": 53})
        for override in (False, True):
            if override:
                cfg["film"]["incremental_hours"] = False
            with patch("provider_feed.Path.read_bytes", return_value=json.dumps([cfg]).encode()):
                series, movie = feed.load_providers()
            self.assertTrue(feed.hourly(series))
            self.assertEqual(feed.hourly(movie), not override)

    def test_hourly_boundary_uses_unfiltered_ids_and_time_not_pagecount(self):
        cfg = dict(CMS, incremental_hours=True)
        def read(*rows, count=3):
            return feed.parse_maccms(cfg, page(*rows, count=count))
        other = dict(JP, vod_id=8, vod_area="韩国")
        first = read(JP, other)
        self.assertEqual(len(first.items), 1)
        self.assertEqual(first.boundary, read(dict(JP, vod_hits=200), other, count=4).boundary)
        self.assertNotEqual(first.boundary, read(other, JP).boundary)
        self.assertNotEqual(first.boundary, read(JP, dict(other, vod_time="2026-12-03")).boundary)
        empty = read(count=0)
        self.assertFalse(empty.has_next)
        self.assertEqual(empty.raw_count, 0)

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
        feature = feed.parse_maccms(CMS, page(dict(JP, vod_play_from="road", vod_play_url="日语$"+url))).items[0]
        self.assertEqual(feed.roads(feature, 1), [])
        self.assertEqual(feed.roads(feature, 2, feature_label="日语"), [])
        self.assertEqual(feed.roads(feature, 1, feature_label="日语"), [("road", [("第1集", url)])])
        self.assertEqual(parse("road", "HD$"+url+"#正片$"+url, 1), [])
        self.assertEqual(parse("a$$$b", "第 １ 集$"+url+"#第4集$"+url+"$$$EP02$"+mp4, 2),
                         [("a", [("第1集", url)]), ("b", [("EP02", mp4)])])
        for invalid in ["http://cdn.invalid/show.mp4", "https://127.0.0.1/1.m3u8",
                        "https://cdn.invalid/player?video=show.m3u8", "javascript:alert(1)"]:
            self.assertEqual(parse("road", "01$"+invalid, 1), [])
        with self.assertRaises(ValueError):
            parse("road$$$extra", "01$"+url, 1)

    def test_year_label_requires_one_feature_and_exact_release_year(self):
        url = "https://cdn.invalid/feature.m3u8?sig=abc%2F"
        def read(label, count=1):
            raw = dict(JP, vod_id=67274, vod_name="攻壳机动队2.0", vod_year="2008",
                       vod_play_url=label+"$"+url)
            item, = feed.parse_maccms(CMS, page(raw)).items
            return feed.roads(item, count)
        self.assertEqual(read("剧场版2008"), [("route", [("第1集", url)])])
        self.assertEqual(read("剧场版2008", 2), [])
        for label in ("剧场版2007", "剧场版", "剧场版2008预告", "剧场版2008$"+url+"#剧场版2008"):
            with self.subTest(label=label):
                self.assertEqual(read(label), [])

    def test_special_item_only_keeps_exact_labels_per_group(self):
        a = "https://cdn.invalid/extra.m3u8?token=x$y"
        b = "https://cdn.invalid/extra.mp4"
        regular = "第11集$https://cdn.invalid/11.mp4#第12集$https://cdn.invalid/12.mp4"
        row = dict(JP, vod_play_from="a,b,c",
                   vod_play_url=regular+"#第11.5集$"+a+"$$$"+regular+"$$$第11.5集$"+b)
        item, = feed.parse_maccms(CMS, page(row)).items
        def extract(original):
            return feed.special_item(original, "第11.5集", "7-oad", "星之旅 OAD", 2027)
        special = extract(item)
        self.assertEqual((special.source, special.title, special.year, special.area),
                         ("7-oad", "星之旅 OAD", 2027, "日本"))
        self.assertEqual(feed.roads(special, 1), [("a", [("第1集", a)]), ("c", [("第1集", b)])])
        self.assertEqual(item.data, row)
        self.assertEqual(extract(item).revision, special.revision)
        one = extract(replace(item, data=dict(row, vod_play_url=regular+"$$$"+regular+"$$$第11.5集$"+b)))
        self.assertEqual(feed.roads(one, 1), [("c", [("第1集", b)])])
        self.assertNotEqual(one.revision, special.revision)

    def test_special_item_rejects_missing_duplicate_or_invalid_entries(self):
        link = "https://cdn.invalid/extra.mp4"
        special = "第11.5集$"+link
        for entry in ["第11集$"+link, "第１１.５集$"+link, "第11.5集预告$"+link,
                      "第11.5集$http://cdn.invalid/extra.mp4", "第11.5集$https://cdn.invalid/show",
                      "第11.5集$https://127.0.0.1/extra.mp4", special+"#"+special,
                      special+"#第11.5集$bad$$$"+special]:
            row = dict(JP, vod_play_from="a,b" if "$$$" in entry else "a", vod_play_url=entry)
            item, = feed.parse_maccms(CMS, page(row)).items
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                feed.special_item(item, "第11.5集", "7-oad", "星之旅 OAD", 2027)

    def test_filtered_groups_keep_order_or_reject_entire_mapping(self):
        first = "https://cdn.invalid/1.m3u8?sig=x,y%24z"
        second = "https://cdn.invalid/2.mp4"
        urls = "01$"+first+"$$$02$"+second
        def read(names, groups):
            raw = dict(JP, vod_play_from=names, vod_play_url=groups)
            return feed.roads(feed.parse_maccms(CMS, page(raw)).items[0], 2)
        for names in ("z1,alpha", "z1$$$alpha", "z1, alpha"):
            self.assertEqual(read(names, urls), [("z1", [("01", first)]), ("alpha", [("02", second)])])
        for names, groups in [
            ("z1", urls), ("z1,alpha", "01$"+first), ("z1$$$bad,alpha", urls),
            ("z1,bad$$$alpha", urls), ("z1,", urls), ("z1,z1", urls), ("z1, a b", urls),
            ("z1,alpha", "01$"+first+"$$$"), ("z1$$$alpha", "# #$$$01$"+second),
            ("z1,alpha", "01$"+first+"$$$$02$"+second),
            ("", "01$"+first), (None, urls), ("z1", None),
        ]:
            with self.subTest(names=names, groups=groups), self.assertRaises(ValueError):
                read(names, groups)

    def test_player_override_cannot_consume_a_signature(self):
        first = "https://cdn.invalid/1.m3u8"
        second = "https://cdn.invalid/2.mp4"
        signed = first+"?sig=%24A%2Bb+%2F&token=x$second"
        def read(link):
            raw = dict(JP, vod_play_from="first,second", vod_play_url="01$"+link+"$$$02$"+second)
            return feed.roads(feed.parse_maccms(CMS, page(raw)).items[0], 2)
        self.assertEqual(read(first+"$second"), [("second", [("01", first), ("02", second)])])
        self.assertEqual(read(signed), [("first", [("01", signed)]), ("second", [("02", second)])])
        for invalid in [first+"$unknown", first+"$#", first+"$second$first", first+"$second?token=x",
                        "https://127.0.0.1/1.m3u8$first", "https://cdn.invalid/player$first"]:
            with self.subTest(link=invalid):
                self.assertEqual(read(invalid), [("second", [("02", second)])])

    def test_dl_requires_ordered_player_strings_and_preserves_revision(self):
        first, second = "https://cdn.invalid/1.m3u8?token=abc%24", "https://cdn.invalid/2.mp4"
        dl = {"z": "第1集$"+first, "a": "第2集$"+second}
        raw = {k: v for k, v in JP.items() if not k.startswith("vod_play_")}
        def parse(**fields):
            return feed.parse_maccms(CMS, page({**raw, **fields})).items
        item, = parse(dl=dl)
        fields = {"vod_play_from": "z$$$a", "vod_play_url": dl["z"]+"$$$"+dl["a"]}
        # source_index 仅保存两个标准播放字段，离线重放仍应得到相同的组。
        self.assertEqual({k: item.data[k] for k in fields}, fields)
        self.assertEqual(item.revision, parse(**fields)[0].revision)
        self.assertNotEqual(item.revision, parse(dl={**dl, "a": "第2集$"+first})[0].revision)
        self.assertEqual(feed.roads(replace(item, data=fields), 2),
                         [("z", [("第1集", first)]), ("a", [("第2集", second)])])
        for invalid in [{"dl": list(dl.values())}, {"dl": {"z": [dl["z"]]}},
                        {"dl": {"z,a": dl["z"]}}, {"dl": {"z": fields["vod_play_url"]}},
                        {"dl": {"z": " # "}}, {"dl": dl, "vod_play_from": "z,a"},
                        {"dl": dl, **fields, "vod_play_from": "a,z"}]:
            with self.subTest(invalid=invalid):
                self.assertEqual(parse(**invalid), [])
        self.assertEqual(parse(dl=dl, vod_area="中国"), [])
        self.assertEqual(parse(dl=dl, type_name="电视剧"), [])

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
            feed.fetch_page(dict(CMS, incremental_hours=True, params={"h": 6}), 3)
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

    @patch("kazumi.fetch")
    def test_dm84_reads_release_year_and_country_before_binding(self, fetch):
        cfg = next(p for p in feed.load_providers() if p["id"] == "dm84")
        item = feed.FeedItem("/v/17.html", "星之旅 OAD", None, "", "", "a")
        row = {"series": {"year": 2013}, "_identity": {"episodes": 1}}
        body = """<h1><a href="/v/17.html">星之旅 OAD</a></h1>
        <p class="v_desc"><span>完结</span><em>|</em>2013<em>|</em>日本<em>|</em>校园</p>
        <ul class="play_list current"><li><a href="/p/17-1-1.html">1</a></li>
        <li><a href="/p/18-1-2.html">2</a></li></ul>"""
        fetch.return_value = body
        self.assertEqual(list(feed.html_links(cfg, item, row)), [(1, "1", "https://dm84.top/p/17-1-1.html")])
        for old, new in (("日本","韩国"), ("2013","2012"), ("星之旅 OAD","星之旅")):
            fetch.return_value = body.replace(old, new)
            with self.assertRaises(feed.DetailConflict):
                list(feed.html_links(cfg, item, row))

    @patch("kazumi.fetch", return_value=WYDM_DETAIL)
    def test_wydm_detail_identity_and_play_paths(self, fetch):
        cfg = next(p for p in feed.load_providers() if p["id"] == "wydm")
        item = feed.FeedItem("/vodetail_xingzhilv.html", "星之旅 第二季", None, "", "", "a")
        row = {"series": {"year": 2026}, "_identity": {"episodes": 3}}
        self.assertEqual(list(feed.html_links(cfg, item, row)), [
            (1, "1", "https://www.vdm5.com/dmplay_xingzhilv-1-1.html"),
            (2, "2", "https://www.vdm5.com/dmplay_xingzhilv-2-2.html"),
        ])
        fetch.assert_called_once_with("https://www.vdm5.com/vodetail_xingzhilv.html", cfg["site_hosts"])
        for old, new in [("2026", "2025"), ("日本", "韩国"), ("第二季", "第一季")]:
            with self.subTest(field=old), self.assertRaises(feed.DetailConflict):
                fetch.return_value = WYDM_DETAIL.replace(old, new)
                list(feed.html_links(cfg, item, row))
        # 缺少资料和站点明确返回了另一部作品要分别处理。
        fetch.return_value = WYDM_DETAIL.replace("日本", "")
        with self.assertRaises(ValueError) as error:
            list(feed.html_links(cfg, item, row))
        self.assertNotIsInstance(error.exception, feed.DetailConflict)
        fetch.reset_mock()
        for source in ["//other.invalid/vodetail_xingzhilv.html", "/dmplay_xingzhilv-1-1.html"]:
            with self.subTest(source=source), self.assertRaises(feed.DetailConflict):
                list(feed.html_links(cfg, replace(item, source=source), row))
        fetch.assert_not_called()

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
