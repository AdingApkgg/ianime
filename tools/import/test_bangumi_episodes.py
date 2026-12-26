"""分集目录、跨季编号和上架前二次核验。使用 CI 的独立数据库。"""
from datetime import date
import os
import unittest
from unittest.mock import patch

import psycopg

import bangumi_episodes as bgm
import provider_feed as feed
import source_index as index


SID, AID = 9875001, 9875002
CAT = dict(id=SID, slug="ci-episode", title="星之旅 第二季", native="星の旅 第2期",
           position=SID, year=2025, tags=[], synopsis="旅", poster="", anilist=AID)
JP = dict(id=AID, title={"native":CAT["native"]}, startDate={"year":2025}, duration=24,
          countryOfOrigin="JP", isAdult=False, episodes=2, status="FINISHED", format="TV")


def ep(i, **kwargs):
    return {**dict(id=8000000+i, subject_id=SID, type=0, sort=i+28, ep=i, name=f"旅{i}",
                   airdate="2025-01-01",duration="00:23:51"), **kwargs}


class CatalogTest(unittest.TestCase):
    def parse(self, items, source="api", **meta):
        row = dict(id=SID, series=dict(anilist_id=AID), max_episode=2, _identity={**JP,**meta})
        return list(bgm.normalize(row,items,source,date(2026,1,1)).values())

    def test_subject_identity_and_complete_pages(self):
        for data in ([],[ep(1),ep(1)],[ep(1,subject_id=SID+1)],[ep(0,sort=float("nan"))],
                     [ep(1,sort=True)],[ep(1,type=-1)]):
            with self.assertRaises(ValueError):
                self.parse(data)
        for flags in (dict(isAdult=True),dict(countryOfOrigin="CN"),dict(id=3)):
            with self.assertRaises(ValueError):
                self.parse([ep(1)],**flags)
        with self.assertRaises(ValueError):
            bgm.fetch(SID,read=lambda p:dict(total=2,offset=0,limit=100,data=[ep(1)]))
        with patch.object(bgm.time,"sleep"):
            rows=bgm.fetch(SID,read=lambda p:dict(total=101,offset=p["offset"],limit=100,
                data=[ep(i+1) for i in range(p["offset"],min(101,p["offset"]+100))]))
            self.assertEqual(rows[-1]["ep"],101)

    def test_regular_only_and_ambiguous_numbers(self):
        data=self.parse([ep(1,sort=823),ep(2,sort=823),ep(3,type=1,sort=823)])
        self.assertEqual([e["state"] for e in data],["conflict","conflict","reference"])
        self.assertEqual([e["state"] for e in self.parse([ep(1),ep(2,ep=1)])],["conflict"]*2)
        for values in (dict(airdate="2099-09-01"),dict(type=2),dict(sort=1.5),dict(ep=None)):
            self.assertEqual(self.parse([ep(1,**values)])[0]["state"],"reference")
        self.assertEqual(self.parse([ep(1,airdate="2099")],status="RELEASING")[0]["state"],"reference")

    def test_sort_is_not_a_season_number(self):
        self.assertEqual(self.parse([ep(1),ep(2)],"archive")[0]["state"],"reference")
        self.assertEqual(self.parse([ep(1,sort=1)],"archive")[0]["state"],"reference")
        first=self.parse([ep(1,sort=1),ep(2,sort=2)],"archive")[0]
        self.assertEqual((first["state"],first["ep"],first["seconds"]),("eligible",1,1431))
        self.assertEqual(bgm.seconds({"duration_seconds":1455,"duration":"24m"}),1455)
        self.assertIsNone(bgm.seconds({"duration":"00:65:77"}))


class BindTest(unittest.TestCase):
    def setUp(self):
        self.db=psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.sql=self.db.execute
        self.sql("SELECT 1")  # bootstrap 和 ensure 的子事务随本用例回滚。
        index.bootstrap(self.db,[CAT],{str(AID):JP})
        self.row=index.directory(self.db)[0][AID]
        bgm.ensure(self.db)
        self.cfg=next(p for p in feed.load_providers() if p["id"]=="age")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('age')")
        self.item=feed.FeedItem("/detail/20250002",CAT["title"],2025,"日本","","v1")
        index.save_page(self.db,"age",feed.FeedPage([self.item],1,1,False,1),False)
        self.links={i+28:[("暴风",f"https://www.agedm.io/play/20250002/2/{i}")] for i in (1,2)}

    def bind(self):
        index.bind(self.db,self.cfg,self.item,self.row,self.links,dict(useWebview=True))

    def test_link_only_by_approved_chapter_until_publish(self):
        with self.assertRaises(ValueError):
            self.bind()
        bgm.store(self.db,self.row,[ep(2),ep(1),ep(3,type=1,sort=29)],"api")
        self.bind()
        self.bind()
        rows=self.sql("""SELECT e.id,c.descriptor FROM episode e JOIN source_candidate c ON c.episode_id=e.id
            WHERE c.source_id='ci-episode-age' ORDER BY e.sort_order""").fetchall()
        self.assertEqual(len(rows),2)
        eid,desc=rows[0]
        self.assertEqual(desc["chapter"],dict(subject=SID,ep=1,sort=29,chapter=8000001))
        self.assertEqual(desc["source_numbers"],{"暴风":29})
        cfg=dict(binding=("age",self.item.source),chapter=desc["chapter"],indexed_episode_id=eid,series=self.row["series"])
        bgm.guard(self.db,cfg,1)
        for change in (dict(chapter=None),dict(indexed_episode_id=rows[1][0])):
            with self.assertRaises(ValueError):
                bgm.guard(self.db,{**cfg,**change},1)
        bgm.store(self.db,self.row,[ep(1,sort=30,name="错版"),ep(2,sort=29)],"api")
        self.assertEqual(self.sql("SELECT state,name,episode_id FROM bangumi_chapter WHERE id=8000001").fetchone(),
                         ("conflict","旅1",eid))
        with self.assertRaisesRegex(ValueError,"分集编号"):
            bgm.guard(self.db,cfg,1,lock=True)
        self.assertIsNone(self.sql("SELECT id FROM playback_line WHERE episode_id=%s",(eid,)).fetchone())

    def test_withdrawn_chapter_cannot_be_reassigned(self):
        bgm.store(self.db,self.row,[ep(1),ep(2)],"api")
        self.bind()
        bgm.store(self.db,self.row,[ep(1,id=9000001),ep(2)],"api")
        self.assertEqual(self.sql("""SELECT id,state FROM bangumi_chapter WHERE subject_id=%s ORDER BY id""",
                         (SID,)).fetchall(),[(8000001,"withdrawn"),(8000002,"matched"),(9000001,"conflict")])
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"archive")
        self.assertEqual(list(bgm.references(self.db,self.row)),[2])

    def test_bad_fetch_does_not_partially_replace(self):
        bgm.store(self.db,self.row,[ep(1),ep(2)],"api")
        with self.assertRaises(ValueError):
            bgm.store(self.db,self.row,[ep(1),ep(2,subject_id=100)],"api")
        self.assertEqual(set(bgm.references(self.db,self.row)),{1,2})
