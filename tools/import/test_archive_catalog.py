"""独立的归档和播放身份测试。全部使用本地构造的正片、特别篇、站内编号与别名。"""
from collections import Counter
import datetime as dt
from unittest import TestCase
from unittest.mock import patch

import archive_apply
import archive_catalog as catalog
import chart_index
import discovery
import identity
import provider_feed
import source_index


TODAY = dt.date(2026, 2, 1)
BID, AID = 2000001, 9900001
ROOT = dict(position=1, id=2000000, slug="old", title="旧目录", native="古い星",
            year=2009, anilist=None, tags=["TV"], poster="https://poster.invalid/old", synopsis="")
SUBJECT = dict(id=BID, name="星の紀行！", name_cn="星之旅行", summary="旅程", score=8, date="2025-03-07",
               type=2, platform=1, nsfw=False, meta_tags=["日本", "TV"], tags=[],
               favorite=dict(wish=1, done=1, doing=0, on_hold=0, dropped=0))
EPISODES = [dict(id=BID*2+i, subject_id=BID, type=0, sort=i, duration=sec)
            for i, sec in [(1, "00:24:01"), (2, "00:23:12")]]
LINK = dict(lang="ja", title=SUBJECT["name"], sites=[dict(site="bangumi", id=str(BID)), dict(site="aniList", id=str(AID))],
            titleTranslate={"en": ["Star Trip!"]})
MEDIA = dict(title="Star Trip!", synonyms=[SUBJECT["name"]], status="FINISHED", type="TV", episodes=2,
             sources=[f"https://anilist.co/anime/{AID}"], tags=["japanese production"],
             animeSeason={"year": 2025}, duration=dict(value=1440, unit="SECONDS"))
CFG = dict(id="sample", kind="maccms", rule="sample", priority=1, site_hosts=["feed.invalid"])
URLS = "第1集$https://media.invalid/a.m3u8#第2集$https://media.invalid/b.m3u8"


class ArchiveTest(TestCase):
    def setUp(self):
        limits = patch.object(chart_index, "LIMITS", {"rank": 1})
        limits.start()
        self.addCleanup(limits.stop)

    def run_batch(self, subject=SUBJECT, episodes=EPISODES, item=MEDIA, links=(LINK,), api=False, regions=()):
        return catalog.append([ROOT], [dict(ROOT, ranks={"rank": 1})], [subject],
                              {BID: episodes}, {"items": list(links)}, {"data": [item]}, TODAY,
                              regions=regions, api_ids={BID} if api else set())

    def test_additions_do_not_replace_ranks_or_old_id(self):
        rows, media, reasons = self.run_batch()
        self.assertEqual(rows[0], dict(ROOT, ranks={"rank": 1}))
        extra, ranks = archive_apply.check_batch(rows, media, 1)
        self.assertEqual(ranks, [("rank", 1, "old")])
        self.assertEqual([r["position"] for r in extra], [2])
        self.assertFalse(reasons["deferred"])
        evidence = media[str(AID)]
        row = identity.candidate(extra[0], evidence)
        self.assertEqual(identity.episode_seconds(row), [1441, 1392])
        for invalid in ({"_subject": BID+1}, {"_name": "fuzzy"}, {"_seconds": [1441]},
                        {"isAdult": True}, {"countryOfOrigin": "KR"}, {"_chapters": None}):
            self.assertIsNone(identity.candidate(extra[0], dict(evidence, **invalid)))
        with self.assertRaises(ValueError):
            archive_apply.check_batch(rows, {}, 1)
        with self.assertRaises(ValueError):
            catalog.append([ROOT], [dict(ROOT, position=9)], [], {}, {}, {}, TODAY)

    def test_disputed_origin_promos_and_restricted_ratings_are_not_public(self):
        for changes in (dict(type=3), dict(nsfw=True), dict(tags=[{"name": "R-18"}]),
                        dict(tags=[{"name": "国产"}]), dict(meta_tags=["日本","美国"]),
                        dict(platform=4), dict(tags=[{"name":"PV"}]), dict(locked=True)):
            with self.subTest(changes=changes):
                self.assertEqual(len(self.run_batch(subject=dict(SUBJECT, **changes))[0]), 1)
        for tag in ("hentai", "sino-japanese co-production", "chinese production", "borderline porn"):
            self.assertEqual(len(self.run_batch(item=dict(MEDIA, tags=[tag]))[0]), 1)
        self.assertEqual(len(self.run_batch(regions=[dict(mappings={"bangumi": BID}, country_of_origin="CN")])[0]), 1)
        self.assertEqual(len(self.run_batch(subject=dict(SUBJECT, meta_tags=[]), item=dict(MEDIA, tags=[]))[0]), 1)

    def test_no_unknown_year_playback_or_promotion_to_ranking(self):
        rows, media, _ = self.run_batch(subject=dict(SUBJECT, date=""))
        self.assertIsNone(rows[1]["year"])
        self.assertIsNone(rows[1]["anilist"])
        self.assertFalse(media)
        archive_apply.check_batch(rows, media, 1)
        with self.assertRaises(ValueError):
            chart_index.prepare([ROOT, dict(rows[1], ranks={"rank":1})])

    def test_cross_season_requires_local_episode_reference(self):
        absolute = [dict(e, sort=e["sort"]+12, ep=e["sort"]) for e in EPISODES]
        self.assertFalse(self.run_batch(episodes=absolute)[1])
        self.assertIn(str(AID), self.run_batch(episodes=absolute, api=True)[1])
        for episodes in (absolute[:1], [absolute[0], dict(absolute[1], ep=1)],
                         [absolute[0], dict(absolute[1], type=1)],
                         [absolute[0], dict(absolute[1], subject_id=BID+1)],
                         [absolute[0], dict(absolute[1], airdate="2027-07-01")]):
            self.assertFalse(self.run_batch(episodes=episodes, api=True)[1])

    def test_standalone_movie_retains_the_original_chapter(self):
        movie = dict(SUBJECT, platform=3, meta_tags=["日本", "剧场版"])
        meta = dict(MEDIA, type="MOVIE", episodes=1)
        part = dict(EPISODES[0], sort=3, airdate="2025-03-07")
        trailer = dict(EPISODES[1], sort=1, type=4)
        rows, media, _ = self.run_batch(movie, [part, trailer], meta)
        row = identity.candidate(rows[-1], media[str(AID)])
        refs = catalog.chapters.normalize(row, [part, trailer], "archive", TODAY)
        self.assertEqual((refs[part["id"]]["number"], refs[part["id"]]["ep"]), (3, 1))
        self.assertEqual(refs[trailer["id"]]["state"], "reference")
        for altered in (dict(part, id=17), dict(part, sort=2), dict(part, duration="00:23:54")):
            with self.assertRaises(ValueError):
                catalog.chapters.normalize(row, [altered], "archive", TODAY)
        for invalid in (dict(part, duration=""), dict(part, duration="01:00:00"),
                        dict(part, sort=2.5), dict(part, airdate="2024-03-07")):
            self.assertFalse(self.run_batch(movie, [invalid], meta)[1])
        self.assertFalse(self.run_batch(movie, [part], meta, links=[])[1])
        self.assertFalse(self.run_batch(movie, [part], meta, api=True)[1])
        self.assertFalse(self.run_batch(SUBJECT, [part], dict(meta, type="TV"))[1])

    def test_alias_requires_unique_pair_and_matching_year(self):
        for item in (dict(MEDIA, animeSeason={"year": 2024}), dict(MEDIA, episodes=1),
                     dict(MEDIA, title="Other", synonyms=["星の紀行！！"]), dict(MEDIA, type="MOVIE"),
                     dict(MEDIA, status="RELEASING"),dict(MEDIA, duration={"value":300,"unit":"SECONDS"})):
            self.assertFalse(self.run_batch(item=item)[1])
        self.assertIn(str(AID), self.run_batch(item=dict(MEDIA, synonyms=[]))[1])
        self.assertFalse(self.run_batch(item=dict(MEDIA, synonyms=[]), links=[])[1])
        other = dict(LINK, sites=[dict(site="bangumi", id=str(BID+1)),dict(site="aniList", id=str(AID))])
        self.assertFalse(self.run_batch(links=[LINK, other])[1])

    def test_reviewed_edition_requires_the_same_two_records(self):
        special = dict(MEDIA, type="SPECIAL")
        pin = dict(id=BID, anilist=AID, native=SUBJECT["name"], year=2025, format="TV",
                   type="SPECIAL", reference=MEDIA["title"], episodes=2)
        self.assertFalse(self.run_batch(item=special)[1])
        with patch.dict(catalog._EDITIONS, {BID: pin}):
            proof = self.run_batch(item=special)[1][str(AID)]
            self.assertEqual((proof["format"], proof["_edition"]), ("TV", pin))
            for change in ({"title": "Star Trip!!"}, {"episodes": 1}, {"type": "OVA"},
                           {"status": "RELEASING"}, {"animeSeason": {"year": 2024}}):
                self.assertFalse(self.run_batch(item={**special, **change})[1])
            self.assertFalse(self.run_batch(item=special, links=[])[1])

    def test_reviewed_alias_keeps_episode_count_and_same_year_collisions(self):
        rows, media, _ = self.run_batch()
        key = (BID, AID, 2025, rows[-1]["title"], 2)
        with patch.dict(identity._ARCHIVE_ALIASES, {key: ["星之旅"]}):
            row = identity.candidate(rows[-1], media[str(AID)])
            index = identity.index([row], rows)
            self.assertIs(identity.match(index, "星之旅", 2025), row)
            self.assertIsNone(identity.match(index, "星之旅"))
            self.assertIsNone(identity.match(index, "星之旅", 2024))
            other = dict(ROOT, title="星之旅", year=2025)
            self.assertIsNone(identity.match(identity.index([row], [other]), "星之旅", 2025))
            one = identity.candidate(rows[-1], dict(media[str(AID)], episodes=1, _seconds=[1440]))
            self.assertIsNone(identity.match(identity.index([one]), "星之旅", 2025))

    def test_source_requires_each_road_to_be_complete_and_unambiguous(self):
        rows, media, _ = self.run_batch()
        row = identity.candidate(rows[1], media[str(AID)])
        def match(urls=URLS, area="日本", year=2025, kind="maccms"):
            item = provider_feed.FeedItem("999", SUBJECT["name_cn"], year, area, "", "v1",
                                          {"vod_play_from": "m3u8", "vod_play_url": urls})
            return source_index.links_for(dict(CFG, kind=kind), item, row, {}, new_binding=True)
        self.assertEqual(set(match()), {1, 2})
        for args in (dict(area="中国"), dict(year=None), dict(year=2024), dict(kind="html"),
                     dict(urls=URLS.split("#")[0]), dict(urls=URLS.replace("第2集", "第1集")),
                     dict(urls=URLS.replace("/b.", "/a.")), dict(urls=URLS.replace("第2集", "SP"))):
            with self.assertRaises(ValueError):
                match(**args)
        index = identity.index([row], rows)
        records = [(v, row["series"]["title"], 2025, "rev", dict(area="日本", updated="",
                    data={"vod_play_from":"m3u8","vod_play_url":URLS})) for v in ("999", "1000")]
        stats = Counter()
        self.assertEqual(list(archive_apply.matching(CFG, records, index, {BID}, stats)), [])
        self.assertEqual(stats["ambiguous"], 2)

    def test_annotated_end_and_reviewed_specials_never_renumber_main_episodes(self):
        rows, media, _ = self.run_batch()
        row = identity.candidate(rows[1], media[str(AID)])
        def match(groups):
            item = provider_feed.FeedItem("999", SUBJECT["name_cn"], 2025, "日本", "", "v1",
                                          {"dl": groups})
            links = source_index.links_for(CFG, item, row, {}, new_binding=True)
            self.assertEqual(item.data, {"dl": groups})
            return links
        first, second = URLS.split("#")
        special = "第1.5集$https://media.invalid/middle.m3u8"
        annotated = second.replace("第2集", "第2集完结")
        self.assertEqual(match({"main": first+"#"+annotated}), match({"main": URLS}))
        trio = "#".join((first, special, annotated))
        with self.assertRaises(ValueError):
            match({"main": trio})
        with patch.dict(provider_feed._EXTRA_LABELS, {(BID, AID, 2025, 2): {"第1.5集"}}):
            self.assertEqual(match({"main": trio}), match({"main": URLS}))
            for bad in (trio.replace("1.5", "3"), trio.replace("1.5", "0.5"),
                        trio.replace("middle.", "a."), trio+"#"+special,
                        trio.replace("第1集", "第1集完结"), first+"#"+special,
                        trio.replace("第2集完结", "第3集完结")):
                with self.assertRaises(ValueError):
                    match({"main": trio, "second": bad})

    def test_metadata_merge_keeps_old_credits_and_only_known_relatives(self):
        rows, _, _ = self.run_batch()
        previous = {str(ROOT["id"]):dict(cast=["原配音"], related=[9])}
        fresh = {ROOT["id"]:dict(cast=["另一版"], related=[BID]), BID:dict(related=[])}
        info = discovery.merge_catalog(rows, fresh, previous)
        self.assertEqual(info[ROOT["id"]], dict(cast=["原配音"], related=[BID]))
        self.assertIn("Star Trip!", info[BID]["aliases"])
