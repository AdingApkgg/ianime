import unittest
from unittest.mock import Mock, patch

from lxml import html

import online_sources as online
import provider_feed as feed
import public_net
import source_index
import identity
import webview


def provider(site):
    return next(cfg for cfg in feed.load_providers() if cfg["id"]==site)


ROW = dict(id=111,max_episode=2,series=dict(native_title="星の旅 第2期"),_native="星の旅 第2期",
           _identity=dict(format="TV",status="FINISHED"))
REFS = {1:dict(sort=29),2:dict(sort=30)}
AGE = """<main><button data-bs-target="#playlist-source-bfzym3u8">暴风</button>
<div id="playlist-source-bfzym3u8"><ul class="video_detail_episode">
<li><a href="/play/20250203/2/1">第30集</a></li>
<li><a href="/play/20250203/2/2">第29集</a></li></ul></div></main>"""
DYTT = """<main><ul class="playlist dyttm3u8">
<li><input name="copy_dyttm3u8[]" value="第29集$https://vip.dytt-hot.com/a.m3u8">
<a title="第29集">第29集$https://vip.dytt-hot.com/a.m3u8</a></li>
<li><input onclick="checkAll('dyttm3u8',this.checked)"></li></ul></main>"""


class OnlineTest(unittest.TestCase):
    def test_archive_can_wait_for_other_editions_without_touching_existing_bindings(self):
        row = dict(ROW, _identity=dict(ROW["_identity"], _origin=identity.ARCHIVE))
        database = Mock()
        cfg = provider("jinying")
        index = {identity._key("星旅"): {111: (2025, row)}}
        pending = [(row, None, True)]
        database.execute.return_value = [("13", "星旅", 2025), ("14", "星旅", 2024)]
        self.assertFalse(source_index.ambiguous_archives(database, cfg, index, pending))
        database.execute.return_value.append(("15", "星旅", 2025))
        self.assertEqual(source_index.ambiguous_archives(database, cfg, index, pending), {111})
        database.reset_mock()
        self.assertFalse(source_index.ambiguous_archives(database, cfg, index, [(row, None, False)]))
        self.assertFalse(source_index.ambiguous_archives(database, cfg, index, [(ROW, None, True)]))
        database.execute.assert_not_called()

    def test_archive_detail_requires_the_full_group_and_consistent_ordinals(self):
        item = feed.FeedItem("/vodetail_travel.html", "星旅", None, "", "", "v1")
        row = dict(ROW, series=dict(ROW["series"], year=2025),
                   _identity=dict(ROW["_identity"], episodes=2, _origin=identity.ARCHIVE))
        doc = """<main><h1 class="title">星旅</h1>
        <a href="/search_-------------2025">2025</a>
        <a href="/search_--%E6%97%A5%E6%9C%AC-">日本</a>
        <div class="stui-pannel-box b playlist mb"><ul>
        <li><a href="/dmplay_travel-1-1.html">第01集</a></li>
        <li><a href="/dmplay_travel-1-2.html">第02集</a></li></ul></div></main>"""
        def parse(raw):
            return source_index.links_for(provider("wydm"), item, row, {}, detail_html=raw)
        self.assertEqual(set(parse(doc)), {1, 2})
        for bad in (doc.replace("第02集", "第01集"), doc.replace("第01集", "PV"),
                    doc.replace("travel-1-2", "travel-1-1"), doc.replace("travel-1-1", "other-1-1"),
                    doc.replace("</ul>", '<li><a href="/dmplay_travel-1-3.html">SP</a></li></ul>')):
            self.assertFalse(parse(bad))
        for bad in (doc.replace(">日本", ">美国"), doc.replace("星旅", "星旅第二季"),
                    doc.replace("2025", "2024")):
            with self.assertRaises(ValueError):
                parse(bad)
        for p in ("kuaiche", "jinying", "subo"):
            self.assertFalse(source_index.archive_provider(provider(p), ROW))
            self.assertTrue(source_index.archive_provider(provider(p+"-film"), row))

    def test_archive_page_checks_the_selected_episode_and_title(self):
        link = "https://www.vdm5.com/dmplay_travel-1-2.html"
        expected = ("wydm","星旅",2,None)
        page, active, title = Mock(url=link), Mock(), Mock()
        page.locator.side_effect = lambda s: title if s=="h1.title" else active
        active.get_attribute.return_value = "/dmplay_travel-1-2.html"
        active.text_content.return_value = "第02集"
        active.count.return_value = 1
        title.all_text_contents.return_value = ["星旅"]
        self.assertTrue(webview.archive_player(page,link,expected))
        active.text_content.return_value = "第01集"
        self.assertFalse(webview.archive_player(page,link,expected))
        title.all_text_contents.return_value = ["星旅 第二季"]
        active.text_content.return_value = "第02集"
        self.assertFalse(webview.archive_player(page,link,expected))
        page.title.return_value = "《星旅》第47集免费在线观看-日本动漫-动漫巴士"
        self.assertFalse(webview.archive_player(page,link,("dm84","星旅",48,None)))

    def test_age_single_feature_is_not_a_tv_episode(self):
        title = "星旅 HD中字 - 在线播放 - AGE动漫"
        self.assertTrue(online.age_page(title, ["红牛"], ("星旅", 1, "红牛", "MOVIE")))
        self.assertFalse(online.age_page(title, ["红牛"], ("星旅", 1, "红牛")))
        self.assertFalse(online.age_page(title, ["暴风"], ("星旅", 1, "红牛", "MOVIE")))
        self.assertFalse(online.age_page(title.replace("HD中字","PV"), ["红牛"], ("星旅", 1, "红牛", "MOVIE")))

    def aligned(self, doc=AGE):
        return online.align(ROW,online.age_links(html.fromstring(doc),"20250203",ROW,
                            "星の旅 第2期","TV"),REFS)

    def test_number_is_not_playlist_position(self):
        links=self.aligned()
        self.assertEqual(links[1],[("暴风","https://www.agedm.io/play/20250203/2/2")])
        self.assertTrue(online.age_page("星旅 第二季 第29集 - 在线播放 - AGE动漫",["暴风"],("星旅 第2季",29,"暴风")))
        self.assertFalse(online.age_page("星旅 第1季 第29集 - 在线播放 - AGE动漫",["暴风"],("星旅 第2季",29,"暴风")))
        self.assertFalse(online.age_page("星旅 第2季 第29集 - 在线播放 - AGE动漫",["暴风"],("星旅 第2季",1,"暴风")))

    def test_only_complete_and_unambiguous_non_vip_groups(self):
        for old,new in (("暴风","<span>VIP</span> 暴风"),("30集","29集"),("30集","SP"),
                        ("30集","1集"),("30集","3集"),("/2/1","/2/2"),("20250203","20250204"),
                        ('href="/play','href="//other.invalid/play')):
            with self.subTest(new):
                self.assertFalse(self.aligned(AGE.replace(old,new)))
        self.assertFalse(online.align({**ROW,"id":18692},[(1,"a","b"),(2,"a","c")],REFS))
        self.assertFalse(online.align(ROW,[(1,"a","b"),(2,"a","c")],{1:dict(sort=2),2:dict(sort=1)}))

    def test_dytt_does_not_use_cloud_or_different_link(self):
        links=list(online.dytt_links(html.fromstring(DYTT),"日韩动漫,动画","日语"))
        self.assertEqual(links,[(29,"dyttm3u8","https://vip.dytt-hot.com/a.m3u8")])
        for bad in (DYTT.replace("dyttm3u8","dytt"),DYTT.replace("vip.dytt-hot.com","127.0.0.1"),
                    DYTT.replace("vip.dytt-hot.com","vip.dytt-hot.com.example.org"),
                    DYTT.replace("第29集","第28集",1),DYTT.replace('title="第29集"','title="第30集"')):
            with self.assertRaises(ValueError):
                list(online.dytt_links(html.fromstring(bad),"日韩动漫","日语"))

    def test_same_site_canonicalization_only(self):
        data="""<div class="cata_video_item"><h5><a href="http://www.agedm.io/detail/20250203">
            星之旅</a></h5><span>首播时间：</span>2025-01-01</div>
            <a href="http://www.agedm.io/catalog/all-all-all-all-all-time-2-%E6%97%A5%E6%9C%AC-all-all">下一页</a>
            <a href="http://www.agedm.io/catalog/all-all-all-all-all-time-3-日本-all-all">尾页</a>"""
        page=feed.parse_html(provider("age"),data)
        self.assertEqual((page.items[0].source,page.items[0].year,page.page_count),("/detail/20250203",2025,3))
        self.assertFalse(feed.parse_html(provider("age"),data.replace("www.agedm.io/detail","bad.invalid/detail")).items)

    @patch("public_net.connect",side_effect=OSError)
    def test_embed_is_not_a_general_media_port(self,connect):
        link="https://m3u8.wuzhoupai.com:8443/?url=test"
        self.assertFalse(public_net.public_url(link))
        self.assertTrue(online.age_embed(link))
        for bad in (link.replace("m3u8","other"),link.replace("8443","8444"),link.replace("https","http"),
                    link.replace("m3u8","user@m3u8"),link.replace("/?","/video?")):
            self.assertFalse(online.age_embed(bad))
        tunnel=Mock()
        tunnel.server.auth="Basic test"
        tunnel.server.proxy_url=None
        tunnel.headers={"Proxy-Authorization":tunnel.server.auth}
        tunnel.path=public_net.AGE_EMBED
        tunnel.server.age_player=False
        public_net.Tunnel.do_CONNECT(tunnel)
        connect.assert_not_called()
        tunnel.server.age_player=True
        public_net.Tunnel.do_CONNECT(tunnel)
        connect.assert_called_once_with("m3u8.wuzhoupai.com",None,8443,age_player=True)

    def test_shin_requires_exact_full_original_set(self):
        row=dict(id=24823,max_episode=1367,series=dict(title="蜡笔小新",year=1992,anilist_id=966),
                 _identity=dict(format="TV",countryOfOrigin="JP",isAdult=False))
        item=feed.FeedItem("91770","蜡笔小新2026",1992,"日本","","v1")
        links=[(n,"h",f"https://media.invalid/{n}.m3u8") for n in range(1338,1367)]
        refs={n:dict(sort=n) for n in (1338,1351,1366)}
        self.assertEqual(set(online.part_links(online.SHIN,row,item,links,refs)),set(refs))
        for bad in (links[:-1],links[1:]+links[:1]*2,links+[(1,"h","https://media.invalid/1.m3u8")]):
            with self.assertRaises(ValueError):
                online.part_links(online.SHIN,row,item,bad,refs)
