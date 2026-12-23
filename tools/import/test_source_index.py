"""生产路径使用同样的分页事务。测试结束后回滚，不依赖外网。"""
import os
import unittest
from unittest.mock import patch

import psycopg

import identity
import provider_feed as feed
import source_index as sync


class SourceIndexTest(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.sql = self.db.execute
        self.cfg = dict(id="ci-feed", rule="ci-feed", name="目录测试", kind="maccms",
                        site_hosts=["station.invalid"], priority=1)
        row = dict(id=1234567, slug="ci-index", position=1, title="星之旅", native="星の旅",
                   year=2025, tags=[], synopsis="旅", poster="https://fixture.invalid/art", anilist=990100)
        anime = dict(id=990100, title={"native":"星の旅"}, startDate={"year":2025}, duration=23,
                     countryOfOrigin="JP", isAdult=False, episodes=3, status="FINISHED")
        sync.bootstrap(self.db, [row], {"990100":anime})
        self.titles, self.index = sync.directory(self.db)
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('ci-feed')")

    def page(self, revision="a", end=1, title="星之旅"):
        urls = "#".join(f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in range(1,end+1))
        item = feed.FeedItem("9", title, 2025, "日本", "", revision,
                             {"vod_play_from":"hls","vod_play_url":urls})
        return feed.FeedPage([item],1,1,False,1)

    def match(self):
        return sync.reconcile(self.db,self.cfg,self.titles,self.index,None,0)

    def test_binding_and_replay(self):
        self.assertEqual(sync.save_page(self.db,"ci-feed",self.page(),False),(1,False))
        self.assertEqual(self.match(),1)
        self.assertEqual(self.sql("SELECT count(*) FROM indexed_episode").fetchone(),(1,))
        self.assertIsNone(self.sql("SELECT 1 FROM playable_episode WHERE title LIKE '星之旅%'").fetchone())
        self.sql("UPDATE source_candidate SET attempts=4 WHERE source_id='ci-index-ci-feed'")
        with patch.object(identity,"match",side_effect=AssertionError("既有绑定不应重搜")):
            self.assertEqual(sync.save_page(self.db,"ci-feed",self.page(),True),(0,False))
            self.assertEqual(self.match(),0)
            self.sql("UPDATE series SET synopsis='手动简介' WHERE slug='ci-index'")
            sync.save_page(self.db,"ci-feed",self.page("b",2),True)
            self.assertEqual(self.match(),1)
            self.assertEqual(self.sql("""SELECT attempts FROM source_candidate
                WHERE source_id='ci-index-ci-feed' ORDER BY id""").fetchall(), [(4,),(0,)])
            self.assertEqual(self.sql("SELECT synopsis FROM series WHERE slug='ci-index'").fetchone(),
                             ("手动简介",))
            self.sql("UPDATE anime_source SET enabled=false WHERE id='ci-index-ci-feed'")
            sync.save_page(self.db,"ci-feed",self.page("c",3),True)
            self.match()
            self.assertFalse(self.sql("SELECT 1 FROM indexed_episode").fetchone())
            sync.save_page(self.db,"ci-feed",self.page("d",3,"星之旅 第二季"),True)
            self.assertEqual(self.match(),0)
            self.assertEqual(self.sql("""SELECT b.anilist_id,p.status FROM source_binding b
                JOIN provider_item p USING(provider,external_id) WHERE p.provider='ci-feed'""").fetchone(),
                (990100,"conflict"))

    def test_page_and_cursor_rollback_together(self):
        with self.db.transaction(force_rollback=True):
            sync.save_page(self.db,"ci-feed",self.page(),False)
            self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(),(2,))
        self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(),(1,))
        self.assertFalse(self.sql("SELECT 1 FROM provider_item WHERE provider='ci-feed'").fetchone())

    def test_html_collision_does_not_stop_cursor(self):
        config = next(p for p in feed.load_providers() if p["id"] == "dm84")
        body = '<ul class="v_list">' + "".join(
            f'<li><div class="item"><a class="title" href="/v/{n}.html" title="{t}"></a></div></li>'
            for n,t in [(1,"A"),(1,"B"),(2,"C")]) + '</ul>'
        self.assertEqual([i.title for i in feed.parse_html(config,body).items],["C"])
