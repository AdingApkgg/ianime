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
