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
import webview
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
    def test_animotvslash_version_and_number(self, fetch):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 218217, "duration": 10, "title": {"native": "JKダークサモナーとデキ……ていない!?"}}
        cfg = next(c for c in season.sources({**doc, "rules": []}, candidates(item))
                   if c["rule"] == "external-animotvslash")
        rule, _ = kazumi.load_rule(cfg)
        root = "https://animotvslash.org"
        slug = "dark-summoner-to-dekiteiru-mini-anime-gekijou-tv-short"
        page = f"""<link rel="canonical" href="{root}/anime/{slug}/">
            <h1 class="entry-title" itemprop="name">Dark Summoner to Dekiteiru Mini Anime Gekijou (TV Short)</h1>
            <span class="split"><b>Released:</b> Oct 05, 2026</span>
            <span class="alter">Other, ダークサモナーとできているミニアニメ劇場</span>
            <li data-index="0"><a href="{root}/{slug}-episode-1/"><div class="epl-num">1</div></a></li>
            <li data-index="1"><a href="{root}/{slug}-episode-2/"><div class="epl-num">1</div></a></li>
            <li data-index="2"><a href="{root}/main-episode-2/"><div class="epl-num">2</div></a></li>"""
        fetch.return_value = page
        eps = list(kazumi.episodes(cfg, rule, worker.identity_for(cfg)))
        self.assertEqual([(e["number"], e["duration"]) for e in eps], [(1, 660)])
        for old, new in (("2026", "2025"), ("ミニアニメ劇場", ""), ("Mini Anime", "Main"),
                         ("/anime/", "/other/")):
            fetch.return_value = page.replace(old, new)
            with self.assertRaisesRegex(ValueError, "独立片源"):
                list(kazumi.episode_links(cfg, rule, cfg["detail"]))
        video = "https://cdn.videas.fr/media/s5/hlsv1/test/master.m3u8"
        self.assertTrue(webview.catalog_media(cfg, video, "HLS"))
        mp4 = "https://hugh.cdn.rumble.cloud/video/1.mp4"
        self.assertFalse(webview.catalog_media(cfg, mp4, "MP4", episode=1))
        self.assertTrue(webview.catalog_media(cfg, mp4, "MP4", episode=2))
        for url in (video + "?token=1", video.replace("hlsv1", "ad"), video.replace("cdn.", "other.")):
            self.assertFalse(webview.catalog_media(cfg, url, "HLS"))
        alt = next(c for c in season.sources({**doc, "rules": []}, candidates(item))
                   if c["rule"] == "external-rumble")
        fetch.return_value = page.replace("main-episode-2", slug + "-episode-2")
        self.assertEqual([e[0] for e in kazumi.episode_links(cfg, rule, cfg["detail"])], [1, 2])
        alt_rule, _ = kazumi.load_rule(alt)
        self.assertEqual([e[0] for e in kazumi.episode_links(alt, alt_rule, alt["detail"])], [1])
        self.assertTrue(webview.catalog_media(alt, mp4, "MP4", episode=1))
        self.assertFalse(webview.catalog_media(alt, video, "HLS", episode=1))

    @patch("kazumi.fetch")
    def test_kadr_player_links(self, fetch):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 218532, "title": {"native": "猫猫のひとりごと 第3期"}}
        cfg = next(c for c in season.sources({**doc, "rules": []}, candidates(item))
                   if c["rule"] == "external-kadr")
        rule, _ = kazumi.load_rule(cfg)
        root = "https://anikadr.watch/en/anime/maomao-no-hitorigoto-3rd-season"
        page = f"""<link rel="canonical" href="{root}">
            <p class="text-sakura-200/80">猫猫のひとりごと 第3期</p>
            <h1>Maomao no Hitorigoto 3rd Season</h1><div><span>2026</span></div>
            <a href="https://anilist.co/anime/218532">AniList</a>
            <a aria-label="Episode 1" href="{root}/episode-1#player">1</a>
            <a aria-label="Episode 1" href="{root}/episode-2#player">2</a>
            <a aria-label="Episode 2" href="{root}/episode-1#player">2</a>
            <a aria-label="Episode 2" href="{root}/episode-2#trailer">2</a>"""
        fetch.return_value = page
        self.assertEqual(list(kazumi.episode_links(cfg, rule, cfg["detail"])),
                         [(1, "1", root + "/episode-1#player")])
        for old, new in (("2026", "2024"), ("第3期", "第2期"), ("218532", "1")):
            fetch.return_value = page.replace(old, new)
            with self.assertRaisesRegex(ValueError, "独立片源"):
                list(kazumi.episode_links(cfg, rule, cfg["detail"]))
        url = "https://media.anikadr.watch/api/proxy?url=https%3A%2F%2Fashdi.vip%2Fhls%2Ftest.m3u8"
        self.assertTrue(webview.catalog_media(cfg, url, "HLS"))
        self.assertFalse(webview.catalog_media(cfg, url, "MP4"))
        for invalid in (url + "&url=", url.replace("ashdi.vip", "localhost"), url.replace("proxy", "ads")):
            self.assertFalse(webview.catalog_media(cfg, invalid, "HLS"))

    def test_fenix_requires_episode_master(self):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 218532, "title": {"native": "猫猫のひとりごと 第3期"}}
        sources = season.sources({**doc, "rules": []}, candidates(item))
        cfg = next(c for c in sources if c["rule"] == "external-fenix")
        main = next(c for c in sources if c["rule"] == "external-kadr")
        self.assertEqual(cfg["detail"], main["detail"])
        self.assertNotEqual(cfg["id"], main["id"])
        url = "https://media.fenixplay.xyz/anime/show/ep002/dub/id/video/cut/id/master.m3u8?v=x&token=y"
        self.assertTrue(webview.catalog_media(cfg, url, "HLS", episode=2))
        self.assertFalse(webview.catalog_media(main, url, "HLS", episode=2))
        self.assertFalse(webview.catalog_media(cfg, url, "MP4", episode=2))
        for invalid in (url.replace("ep002", "ep003"), url.replace("fenixplay", "fanixplay"),
                        url.replace("master", "audio/playlist"), url.replace("/video/", "/ad/"),
                        url + "&token=z", url.split("?")[0], url[:-1], url + "#trailer"):
            self.assertFalse(webview.catalog_media(cfg, invalid, "HLS", episode=2))
        # 站点可在第 2 集返回同一部的第 1 集，换签名后也不能发布。
        stale = url.replace("ep002", "ep001").replace("token=y", "token=new")
        episode = {**ITEMS[1], "links": [("1", "https://anikadr.watch/en/anime/mini/episode-2#player")]}
        with patch("webview.sniff", return_value={stale: "HLS"}), patch("webview.decode") as decode:
            with self.assertRaisesRegex(ValueError, "目标集号"):
                webview.resolve(None, cfg, {"useWebview": True}, [episode], [], episode_number=2)
            decode.assert_not_called()

    @patch("kazumi.fetch")
    def test_anispy_bound_episodes(self, fetch):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 215835, "title": {"native": "うまゆるふるげ〜と!"}}
        cfg = next(c for c in season.sources({**doc, "rules": []}, candidates(item))
                   if c["rule"] == "external-anispy")
        rule, _ = kazumi.load_rule(cfg)
        page = """<link rel="canonical" href="https://anispy.com/umayuru-full-gate">
            <h1>Umayuru: Full Gate!</h1>
            <li class="wo-cur"><span class="wo-meta">ONA · 2026 · 26 eps</span></li>
            <div class="ep-all-grid">
              <a href="/umayuru-full-gate/episode/1">1</a>
              <a href="/umayuru-full-gate/episode/2">1</a>
              <a href="/umayuru/episode/2">2</a>
              <a href="/umayuru-full-gate/episode/3">3</a>
            </div>"""
        fetch.return_value = page
        self.assertEqual(list(kazumi.episode_links(cfg, rule, cfg["detail"])),
                         [(1, "1", "https://anispy.com/umayuru-full-gate/episode/1")])
        for old, new in (("2026", "2025"), ("wo-cur", "other"), ("Full Gate!", "PV"),
                         ("full-gate\">", "other\">")):
            fetch.return_value = page.replace(old, new)
            with self.assertRaisesRegex(ValueError, "独立片源"):
                list(kazumi.episode_links(cfg, rule, cfg["detail"]))
        url = "https://anispy.com/playlist.m3u8?url=https%3A%2F%2Fmegavid.buzz%2Fone"
        self.assertTrue(webview.catalog_media(cfg, url, "HLS"))
        for invalid in (url + "&url=", url.replace("megavid.buzz", "localhost"),
                        url.replace("anispy.com", "example.net"), url.replace("playlist", "ad")):
            self.assertFalse(webview.catalog_media(cfg, invalid, "HLS"))
        with patch("worker.time.time", return_value=1800000000):
            self.assertEqual(worker.line_expiry(cfg, url), 1800001800)
            self.assertEqual(worker.line_expiry({**cfg, "expiry_param": "exp"},
                                                url + "&exp=1800001200"), 1800001200)
            with self.assertRaises(ValueError):
                worker.line_expiry({**cfg, "max_age_minutes": 0}, url)

    @patch("kazumi.episode_links")
    def test_external_episode_duration(self, links):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 217782, "duration": 12, "title": {"native": "彼女の友達 ミニアニメ劇場"}}
        # 万代频道第 1 集标注 11 分钟，其他集继续沿用整季默认值。
        for cfg in season.sources({**doc, "rules": []}, candidates(item)):
            rule, _ = kazumi.load_rule(cfg)
            links.return_value = [(n, "1", f"{rule['baseURL']}episode/{n}") for n in (1, 2)]
            self.assertEqual([ep["duration"] for ep in kazumi.episodes(cfg, rule, worker.identity_for(cfg))],
                             [660, 720])

    @patch("kazumi.fetch")
    def test_miruro_episode_identity_and_expiry(self, fetch):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 215835, "title": {"native": "うまゆるふるげ〜と!"}}
        cfg = next(c for c in season.sources({**doc, "rules": []}, candidates(item))
                   if c["rule"] == "external-miruro")
        rule, _ = kazumi.load_rule(cfg)
        root = "https://miruro.at/watch/umayuru-full-gate-ea61th"
        page = f"""<link rel="canonical" href="{root}">
            <h2 class="mr-ep-title"><span class="d-title">Umayuru: Full Gate!</span></h2>
            <div class="mr-w-desc-m"><span>Fall 2026</span></div>
            <a data-num="2" href="{root}/ep-2">02Episode 2</a>
            <a data-num="1" href="{root}/ep-1#comments">1</a>
            <a data-num="2" href="{root}/ep-1">2</a>
            <a data-num="1" href="https://miruro.at/watch/other/ep-1">1</a>"""
        fetch.return_value = page
        self.assertEqual(list(kazumi.episode_links(cfg, rule, cfg["detail"])), [(2, "1", root + "/ep-2")])
        fetch.return_value = page + '<a href="https://anilist.co/anime/999">其他条目</a>'
        with self.assertRaisesRegex(ValueError, "条目"):
            list(kazumi.episode_links(cfg, rule, cfg["detail"]))
        with patch("worker.time.time", return_value=1800000000):
            self.assertEqual(worker.line_expiry(cfg, root + "?exp=1800001800"), 1800001800)
            self.assertIsNone(worker.line_expiry({}, root))
            for value in ("", "?exp=invalid", "?exp=1800000000", "?exp=1800000333&exp=1800004444"):
                with self.assertRaisesRegex(ValueError, "临时线路"):
                    worker.line_expiry(cfg, root + value)

    @patch("worker.public_network", return_value=nullcontext((None, None)))
    @patch("kazumi.episodes", return_value=[])
    def test_expiring_line_reenters_queue(self, episodes, network):
        cfg = season.SeasonSource({**CFG, **candidates(ITEM)[0], "incremental": True, "target_lines": 1,
                                   "max_episode": 1, "expiry_param": "exp", "id": "test-expiring"})
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            worker.register(db, cfg, True)
            line = {"manifest": RULE["baseURL"] + "one?exp=2200000000", "origin": RULE["baseURL"],
                    "name": "临时线路", "quality": "MP4"}
            ev = {"episode": 1, "frames": 8, "height": 720, "mode": "webview", "duration": 1561}
            worker.publish_verified(db, cfg, {**ITEMS[0], "duration": 1560, "lines": [line]}, ev)
            worker.incremental(db, cfg, RULE, ITEM, set())
            episodes.assert_not_called()
            db.execute("UPDATE playback_line SET expires_at=now()+interval '8 minutes' WHERE provider=%s", (cfg["id"],))
            worker.incremental(db, cfg, RULE, ITEM, set())
            episodes.assert_called_once()

    @patch("kazumi.fetch")
    def test_independent_catalog(self, fetch):
        doc = json.loads(Path(__file__).with_name("season.json").read_text())
        item = {**ITEM, "id": 208367, "title": {"native": "Duel Masters LOST ～断罪の少年～"}}
        translated = {**TRANS, "sites": [{"site": "anilist", "id": "208367"}],
                      "titleTranslate": {"zh-Hans": ["决斗大师 LOST ～断罪的少年～"]}}
        rows = season.candidates([item, ITEM], [translated], 2026, "FALL", 100)
        with patch("kazumi.snapshot", side_effect=TimeoutError):
            cfg, extra = season.sources(doc, rows)
            self.assertEqual(extra["rule"], "external-haixing")
            self.assertRaises(TimeoutError, season.sources, doc, candidates(ITEM))
        self.assertEqual(cfg["id"], "anilist-208367-external-dm7go")
        self.assertEqual(cfg["max_episode"], 2)
        rule, _ = kazumi.load_rule(cfg)
        identity = worker.identity_for(cfg)
        detail = """<main><article>
            <h1><a href="/v/12001.html">决斗大师 LOST ～断罪的少年～</a></h1>
            <p><a>日本</a><a>2026</a></p></article>
            <ul id="ewave-playlist-1">
              <li><a href="/p/12001-1-1.html">第1集</a></li>
              <li><a href="/p/12001-1-2.html">第2集</a></li>
              <li><a href="/p/12001-1-3.html">第3集</a></li>
              <li><a href="/p/12001-pv.html">PV</a></li>
              <li><a href="/p/12002-1-1.html">第1集</a></li>
            </ul></main>"""
        fetch.return_value = detail
        self.assertEqual([(e["number"], len(e["links"])) for e in kazumi.episodes(cfg, rule, identity)],
                         [(1, 1), (2, 1)])
        fetch.assert_called_once_with("https://www.dm7go.com/v/12001.html", ["www.dm7go.com"])
        for old, new in (("日本", "美国"), ("2026", "2024"), ("断罪的少年", "追忆的水晶"),
                         ("/v/12001", "/v/12002")):
            fetch.return_value = detail.replace(old, new)
            with self.assertRaisesRegex(ValueError, "独立片源"):
                list(kazumi.episodes(cfg, rule, identity))
        non_jp = {**item, "countryOfOrigin": "CN"}
        self.assertFalse(season.sources({**doc, "rules": []}, candidates(non_jp)))
        with self.assertRaisesRegex(ValueError, "原名"):
            season.sources({**doc, "rules": []}, candidates({**item, "title": ITEM["title"]}))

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
