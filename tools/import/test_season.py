"""季度、日漫身份、增量追更与暂停状态回归。"""
from contextlib import nullcontext
from datetime import datetime
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import psycopg

import kazumi
import season
import worker
from test_webview import CFG, ITEMS, RULE

ITEM = {
    "id": 999965, "title": {"native": "新作 第二期"}, "countryOfOrigin": "JP",
    "season": "FALL", "seasonYear": 2026, "format": "TV", "isAdult": False,
    "status": "RELEASING", "episodes": 12, "duration": 24, "startDate": {"year": 2026},
    "bannerImage": "https://example.invalid/banner", "nextAiringEpisode": {"episode": 3, "airingAt": 120},
    "airingSchedule": {"nodes": [{"episode": 1, "airingAt": 30}, {"episode": 3, "airingAt": 120}]},
}
TRANS = {"title": "新作 第二期", "lang": "ja", "sites": [], "titleTranslate": {"zh-Hans": ["新作 第二季"]}}


def candidates(*items):
    return season.candidates(items, [TRANS], 2026, "FALL", 100)


class SeasonTest(unittest.TestCase):
    @patch("kazumi.fetch")
    def test_pinned_catalog_selectors(self, fetch):
        pages = [
            ('<div class="module-card-item module-item"><div class="module-card-item-title">'
             '<a href="/a">新作</a></div></div>',
             '<div class="module-play-list"><a class="module-play-list-link" href="/1">第01集</a></div>'),
            ('<div class="public-list-box search-box"><div class="thumb-txt hide">'
             '<a href="/a">新作</a></div></div>',
             '<ul class="anthology-list-play size"><li><a href="/1">1</a></li></ul>'),
        ]
        cfg = {**CFG, "_raw": json.dumps({**RULE, "searchURL": RULE["baseURL"], "searchList": "//old"})}
        original, digest = kazumi.load_rule(cfg)
        self.assertEqual(original["searchList"], "//old")
        for selectors, (search, chapters) in zip(kazumi.XPATH_FIXES.values(), pages, strict=True):
            with patch.object(kazumi, "XPATH_FIXES", {digest: selectors}):
                rule, _ = kazumi.load_rule(cfg)
                changed, _ = kazumi.load_rule({**cfg, "_raw": cfg["_raw"] + " "})
            self.assertEqual(changed["searchList"], "//old")
            fetch.side_effect = [search, chapters]
            self.assertEqual(list(kazumi.search(rule, cfg["site_hosts"], "新作")), [("新作", "/a")])
            self.assertEqual(list(kazumi.episode_links(cfg, rule, "/a")), [(1, "1", RULE["baseURL"] + "1")])

    @patch("kazumi.fetch")
    def test_catalog_badge_is_not_a_title_prefix(self, fetch):
        fetch.return_value = """<ul><li><a href="/1"><span class="info_right">新番</span>神秘面包小子</a></li>
            <li><a href="/2">新番外篇<span class="info_right">第二季</span></a></li></ul>"""
        rule = {**RULE, "name": "yishijie", "searchMode": "xpath", "searchURL": RULE["baseURL"],
                "searchList": "//li", "searchName": "//a", "searchResult": "//a"}
        self.assertEqual(list(kazumi.search(rule, [], "面包")),
                         [("神秘面包小子", "/1"), ("新番外篇第二季", "/2")])
        self.assertEqual(next(kazumi.search({**rule, "name": "other"}, [], "面包"))[0], "新番神秘面包小子")

    def test_episode_duration_override(self):
        cfg = {**CFG, **candidates({**ITEM, "duration": 23})[0], "target_lines": 2}
        evidence = {"episode": 1, "frames": 8, "height": 720, "mode": "webview", "duration": 1454}
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            def add(name, seconds, measured):
                src = season.SeasonSource({**cfg, "id": "ci-duration-" + name})
                worker.register(db, src, True)
                line = {"manifest": RULE["baseURL"] + name, "origin": RULE["baseURL"],
                        "name": name, "quality": "MP4"}
                ep = {**ITEMS[0], "duration": seconds, "lines": [line]}
                return worker.publish_verified(db, src, ep, {**evidence, "duration": measured})

            self.assertTrue(add("first", 1380, 1454))
            with self.assertRaisesRegex(ValueError, "解码记录"):
                add("second", 1380, 1508)
            with self.assertRaisesRegex(ValueError, "时长不符"):
                add("second", 1500, 1508)
            cfg["episode_info"] = {"1": {"duration_seconds": 1800}}
            with self.assertRaisesRegex(ValueError, "时长不符"):
                add("second", 1800, 1798)
            cfg["episode_info"] = {"1": {"duration_seconds": 1500}}
            self.assertTrue(add("second", 1500, 1508))
            result = db.execute("""SELECT count(*), min(e.duration_seconds) FROM playback_line l
                JOIN episode e ON e.id=l.episode_id WHERE l.provider LIKE 'ci-duration-%'""").fetchone()
            self.assertEqual(result, (2, 1500))

    @patch("season.public_network", side_effect=lambda: nullcontext((None, None)))
    @patch("kazumi.search")
    def test_repository_sweep(self, search, network):
        files = {name: json.dumps({**RULE, "name": name}) for name in ("live", "old", "empty", "denied")}
        files["invalid"] = "{}"
        indexed = {"live": {"version": "1"}}
        def match(rule, hosts, word):
            if rule["name"] == "denied":
                raise ValueError("来源 HTTP 403")
            return iter([] if rule["name"] == "empty" else [("新作 第二季", "1")])
        search.side_effect = match
        doc = {"rules": [{"rule": "live"}], "interval_minutes": 60}
        with patch("kazumi.snapshot", return_value=(indexed, files)):
            configs = season.sources(doc, candidates(ITEM), sweep=True)
            self.assertEqual([c["rule"] for c in configs], ["live", "old"])
            self.assertIsNone(configs[1]["_entry"])
            self.assertEqual(len(season.sources(doc, candidates(ITEM))), 1)
            self.assertEqual(len(season.sources(doc, candidates(ITEM), previous={ITEM["id"]: {"old"}})), 2)
            self.assertEqual(kazumi.match_source({**configs[0], "site_hosts": []}, RULE), "1")
            self.assertEqual(search.call_args.args[2], "新作")
            with self.assertRaisesRegex(ValueError, "目标线路"):
                season.sources({**doc, "target_lines": 0}, candidates(ITEM))

    @patch("kazumi.chapters")
    def test_split_season(self, chapters):
        cfg = {**CFG, "episode_offset": 12}
        entries = [("14", "/14"), ("13", "/13")]
        chapters.return_value = [("HD", entries)]
        self.assertEqual([(n, link.split("/")[-1]) for n, _, link in kazumi.episode_links(cfg, RULE, "1")],
                         [(2, "14"), (1, "13")])
        chapters.return_value = [("HD", [("1", "/1"), *entries])]
        self.assertFalse(list(kazumi.episode_links(cfg, RULE, "1")))
        cfg = {**CFG, "combined": {"title": "新作", "first": 13, "last": 14}}
        self.assertEqual([n for n, _, _ in kazumi.episode_links(cfg, RULE, "1")], [2, 1])
        chapters.return_value = [("HD", entries[:1])]
        self.assertFalse(list(kazumi.episode_links(cfg, RULE, "1")))
        self.assertEqual(kazumi.normalize("A &amp; B 第二季 Part 2"), kazumi.normalize("A&B 第2期 Part 2"))

    @patch("worker.public_network", return_value=nullcontext((None, None)))
    @patch("kazumi.episodes", return_value=[])
    def test_two_verified_lines(self, episodes, network):
        cfg = {**CFG, **candidates(ITEM)[0], "incremental": True, "target_lines": 2, "max_episode": 1}
        evidence = {"episode": 1, "frames": 5, "height": 720, "mode": "webview", "duration": 1561}
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            for name, path in [("one", "a"), ("two", "b"), ("three", "b?token=2")]:
                src = season.SeasonSource({**cfg, "id": "ci-" + name})
                worker.register(db, src, True)
                line = {"manifest": RULE["baseURL"] + path, "origin": RULE["baseURL"],
                        "name": name, "quality": "MP4"}
                ep = {**ITEMS[0], "lines": [line]}
                if name == "three":
                    with self.assertRaisesRegex(ValueError, "媒体地址重复"):
                        worker.publish_verified(db, src, ep, evidence)
                else:
                    self.assertTrue(worker.publish_verified(db, src, ep, evidence))
            worker.incremental(db, src, RULE, ITEM, set())
            episodes.assert_not_called()
            db.execute("UPDATE playback_line SET enabled=false WHERE provider='ci-one'")
            worker.incremental(db, src, RULE, ITEM, set())
            episodes.assert_called_once()

    def test_quarter_and_airing(self):
        boundary = int(datetime.fromisoformat("2026-12-31T15:00:00+00:00").timestamp())
        self.assertEqual(season.quarter(boundary-1), (2026, "FALL"))
        self.assertEqual(season.quarter(boundary), (2027, "WINTER"))
        self.assertEqual(season.released(ITEM, 100), 2)
        self.assertEqual(season.released({**ITEM, "episodes": 1}, 100), 1)
        self.assertEqual(season.released({**ITEM, "nextAiringEpisode": None}, 119), 1)
        self.assertEqual(season.released(ITEM, 120), 3)
        for change in ({"countryOfOrigin": "CN"}, {"isAdult": True}, {"format": "MOVIE"},
                       {"season": "WINTER"}, {"status": "NOT_YET_RELEASED"}, {"duration": None},
                       {"airingSchedule": {"nodes": []}, "nextAiringEpisode": None}):
            self.assertFalse(candidates({**ITEM, **change}))

    def test_names_and_configs(self):
        self.assertEqual(season.names(ITEM, [TRANS, TRANS]), ["新作 第二期"])
        other = {**TRANS, "sites": [{"site": "AniList", "id": 123}]}
        self.assertEqual(season.names(ITEM, [other]), ["新作 第二期"])
        self.assertEqual(kazumi.normalize("新作 第2期"), kazumi.normalize("新作 第二季"))
        self.assertEqual(kazumi.normalize("新作（第二期）"), kazumi.normalize("新作 第2期"))
        self.assertNotEqual(kazumi.normalize("新作（第二期）"), kazumi.normalize("新作 第3期"))
        self.assertNotEqual(kazumi.normalize("新作（第2クール）"), kazumi.normalize("新作 第2期"))
        path = Path(__file__).with_name("season.json")
        with patch("season.quarter", return_value=(2026, "FALL")), \
             patch("season.listings", return_value=[ITEM]), patch("season.translations", return_value=[TRANS]), \
             patch("kazumi.snapshot", return_value=({"DM84": {}}, {"DM84": "{}"})), \
             patch("psycopg.connect") as connect:
            configs = worker.load_configs(path, preview=True)
            connect.assert_not_called()
        self.assertEqual(len(configs), 1)
        cfg = configs[0]
        self.assertEqual(cfg["series"]["title"], "新作 第二季")
        self.assertEqual(cfg["id"], "anilist-999965-dm84")
        self.assertEqual(worker.identity_for(cfg), ITEM)
        with patch("kazumi.lookup", return_value={**ITEM, "countryOfOrigin": "CN"}):
            with self.assertRaises(ValueError):
                worker.identity_for(dict(cfg))

    @patch("kazumi.search")
    def test_search_alternate_title(self, search):
        cfg = {**candidates(ITEM)[0], "site_hosts": [], "aliases": ["另一个名字 第二季"]}
        search.side_effect = [[("新作 第一季", "1")], [("另一个名字 第2季", "2")]]
        self.assertEqual(kazumi.match_source(cfg, RULE), "2")
        self.assertEqual([c.args[2] for c in search.call_args_list], ["新作", "另一个名字"])
        search.reset_mock()
        search.side_effect = [[("新作 第二季", "1"), ("新作 第2季", "2")]]
        with self.assertRaisesRegex(ValueError, "唯一匹配"):
            kazumi.match_source(cfg, RULE)
        search.assert_called_once()

    @patch("worker.public_network", return_value=nullcontext((None, None)))
    @patch("webview.browser_session", return_value=nullcontext(None))
    @patch("kazumi.episodes")
    @patch("webview.resolve")
    def test_follow(self, resolve, episodes, browser, network):
        watched = candidates(ITEM)
        cfg = season.SeasonSource({**CFG, **watched[0], "id": "ci-season-test", "incremental": True})
        calls = []

        def probe(b, config, rule, items, report, used, episode_number):
            calls.append(episode_number)
            if calls == [2, 1]:
                raise ValueError("暂缺第一集")
            report.append({"episode": episode_number, "mode": "webview", "frames": 5,
                           "height": 720, "duration": 1561})
            line = {"manifest": f"https://example.invalid/season/{episode_number}.mp4",
                    "quality": "MP4", "name": RULE["name"], "origin": RULE["baseURL"]}
            return [{**items[0], "lines": [line]}]

        resolve.side_effect = probe
        episodes.return_value = ITEMS
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            season.track(db, watched)
            worker.register(db, cfg, True)
            self.assertFalse(worker.sync(db, cfg))
            self.assertEqual(calls, [2, 1])
            self.assertTrue(worker.sync(db, cfg))
            self.assertTrue(worker.sync(db, cfg))
            self.assertEqual(calls, [2, 1, 1])
            cfg["max_episode"] = 3
            episodes.return_value = ITEMS + [{**ITEMS[0], "number": 3}]
            self.assertTrue(worker.sync(db, cfg))
            self.assertEqual(calls, [2, 1, 1, 3])
            rows = db.execute("""SELECT episode_key,state,attempts FROM import_job
                WHERE source_id=%s ORDER BY episode_key""", (cfg["id"],)).fetchall()
            self.assertEqual(rows, [("1", "ready", 2), ("2", "ready", 1), ("3", "ready", 1)])
            db.execute("UPDATE anime_source SET enabled=false WHERE id=%s", (cfg["id"],))
            self.assertFalse(worker.register(db, cfg, True)[0])
            self.assertTrue(worker.sync(db, cfg, force=True))
            self.assertEqual(calls, [2, 1, 1, 3])
            self.assertEqual(db.execute("SELECT count(*) FROM playback_line WHERE provider=%s",
                                        (cfg["id"],)).fetchone()[0], 3)
