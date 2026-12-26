import json
from pathlib import Path
import unittest
from unittest.mock import patch

import identity


ROW = dict(id=400602, anilist=154587, slug="frieren", title="葬送的芙莉莲",
           native="葬送のフリーレン", year=2023, position=3,
           synopsis="旅程", tags=["冒险"], poster="https://example.invalid/poster")
MEDIA = dict(id=154587, title={"native": ROW["native"], "english": "Frieren"},
             countryOfOrigin="JP", isAdult=False, duration=24, episodes=28,
             status="FINISHED", startDate={"year": 2023})
MAPPING = dict(lang="ja", title=ROW["native"], sites=[
    {"site": "aniList", "id": "154587"}, {"site": "bangumi", "id": "400602"},
    {"site": "unknown"}], titleTranslate={"zh-Hant": ["葬送的芙莉蓮"]})


class IdentityTest(unittest.TestCase):
    def test_short_stories_only_accept_the_reviewed_weekly_broadcast(self):
        import episode_match
        import provider_feed as feed
        import source_index as sync
        native = "斉木楠雄のΨ難"
        raw = dict(ROW, id=181354, anilist=21804, year=2016, title="齐木楠雄的灾难", native=native)
        media = dict(MEDIA, id=21804, title={"native":native}, format="TV_SHORT", duration=5,
                     startDate={"year":2016}, episodes=120)
        row = identity.candidate(raw,media)
        self.assertEqual(row["max_episode"], 24)
        self.assertEqual(identity.episode_seconds(row), [1440]*24)
        cfg = dict(id="modu",kind="maccms")
        def listing(count):
            urls = "#".join(f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in range(1,count+1))
            return feed.FeedItem("3727",raw["title"],2016,"日本","","v1",
                                 {"vod_play_from":"hls","vod_play_url":urls})
        self.assertEqual(set(sync.links_for(cfg,listing(24),row,{})),set(range(1,25)))
        for count in (23,25,120):
            with self.assertRaises(sync.Conflict):
                sync.links_for(cfg,listing(count),row,{})
        with self.assertRaises(sync.Conflict):
            sync.links_for(cfg,listing(24),identity.candidate(raw,dict(media,episodes=119)),{})
        task = dict(series=dict(slug="bgm-181354",anilist_id=21804),binding=("modu","3727"))
        episode_match.check_episode(task, dict(number=24,duration=1440))
        for ep in (dict(number=24,duration=300),dict(number=25,duration=1440)):
            with self.assertRaises(ValueError):
                episode_match.check_episode(task, ep)
        with self.assertRaises(ValueError):
            episode_match.check_episode(dict(task,binding=("uku","32788")), dict(number=1,duration=1440))

    def test_full_acts_are_checked_against_each_complete_playlist(self):
        import provider_feed as feed
        import source_index as sync
        native = "プリンセスチュチュ"
        catalog = dict(ROW, id=5694, anilist=721, year=2002, title="萩萩公主", native=native)
        media = dict(MEDIA, id=721, title={"native": native}, format="TV", duration=16,
                     startDate={"year":2002}, episodes=38)
        row = identity.candidate(catalog, media)
        self.assertEqual((row["max_episode"], row["_identity"]["episodes"]), (26,38))
        self.assertEqual(identity.episode_seconds(row), [1436]*25+[1440])
        cfg = dict(id="modu",kind="maccms")
        def listing(count, source="2661"):
            urls = "#".join(f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in range(1,count+1))
            return feed.FeedItem(source,"萩萩公主",2002,"日本","","v1",
                                 {"vod_play_from":"hls","vod_play_url":urls})
        self.assertEqual(sorted(sync.links_for(cfg,listing(26),row,None)),list(range(1,27)))
        for item in (listing(25),listing(38),listing(26,"999")):
            with self.assertRaises(sync.Conflict):
                sync.links_for(cfg,item,row,None)

    def test_reviewed_episode_durations_require_the_exact_finished_edition(self):
        for (bgm, aid, year, title, count, old), (minutes, url) in identity._TV_MINUTES.items():
            self.assertEqual(len(minutes), count)
            self.assertTrue(url.startswith("https://"))
            self.assertTrue(all(type(n) is int and n > 0 for n in minutes))
            media = dict(id=aid, countryOfOrigin="JP", isAdult=False, startDate={"year":year},
                         episodes=count, format="TV", status="FINISHED", duration=old)
            row = dict(id=bgm, series=dict(anilist_id=aid, year=year, title=title),
                       _identity=media, max_episode=count)
            self.assertEqual(identity.episode_seconds(row), [n*60 for n in minutes])
            for change in (dict(id=0), dict(episodes=count+1), dict(format="TV_SHORT"),
                           dict(status="RELEASING"), dict(countryOfOrigin="CN"), dict(isAdult=True),
                           dict(startDate={"year":year+1}), dict(duration=old+1)):
                self.assertIsNone(identity.episode_seconds(dict(row, _identity={**media, **change})))
            self.assertIsNone(identity.episode_seconds(dict(row, max_episode=count-1)))
            self.assertIsNone(identity.episode_seconds(dict(row, id=0)))

    def test_reviewed_source_ids_are_unique_and_episode_targets_fit(self):
        entries = json.loads(Path(identity.__file__).with_name("provider_aliases.json").read_bytes())
        keys = [(i["id"], i["anilist"], i["year"], i["title"]) for i in entries]
        self.assertEqual(len(keys), len(set(keys)))
        pins = set()
        for entry in entries:
            for part in entry.get("parts", []):
                for provider, external_id in part["ids"].items():
                    self.assertNotIn((provider, external_id), pins)
                    pins.add((provider, external_id))
                if "target_episode" in part:
                    self.assertEqual(part["total"], 1)
                    self.assertTrue(1 <= part["target_episode"] <= part["episodes"])
                elif "target_first" in part:
                    self.assertTrue(1 <= part["target_first"] <= part["episodes"]-part["total"]+1)
                elif "missing_tail" in part:
                    self.assertTrue(0 < part["missing_tail"] < part["episodes"])
                    self.assertEqual(part["first"] + part["episodes"] - 1,
                                     part["total"] + part["missing_tail"])
                else:
                    self.assertLessEqual(part.get("first", 1) + part["episodes"] - 1,
                                         part.get("total", part["episodes"]))
        self.assertEqual(pins, set(identity._PINS))

    def test_sekaiichi_wrong_year_is_limited_to_one_first_season_listing(self):
        title = "世界第一初恋第一季"
        record = dict(id=10243, series=dict(title="世界第一初恋", year=2011, anilist_id=9926),
                      max_episode=12, _identity={"episodes": 12})
        index = {identity._key(name): {"bgm-10243": (2011, record)}
                 for name in ("世界第一初恋", title)}
        self.assertIs(identity.reviewed_part(index, "lzizy", "25598", title, 2020), record)
        self.assertIsNone(identity.match(index, title, 2020))
        for provider, source, name, year in (
            ("lzizy", "25600", title, 2020), ("other", "25598", title, 2020),
            ("lzizy", "25598", "世界第一初恋第二季", 2020), ("lzizy", "25598", title, 2011),
            ("lzizy", "25598", title, None),
        ):
            self.assertIsNone(identity.reviewed_part(index, provider, source, name, year, check_detail=True))
        record["_identity"]["episodes"] = 13
        self.assertIsNone(identity.reviewed_part(index, "lzizy", "25598", title, 2020))

    def test_reviewed_ids_are_unique_across_both_sources(self):
        links = json.loads(Path(identity.__file__).with_name("identity_links.json").read_bytes())
        pairs = json.loads(Path(identity.__file__).with_name("title_equivalents.json").read_bytes())
        for field in ("bangumi", "anilist"):
            ids = [e[field] for e in links + pairs if e[field] is not None]
            self.assertEqual(len(ids), len(set(ids)), field)

    def test_reviewed_reassignments_keep_movies_and_seasons_separate(self):
        rows, records = [], []
        for bgm, previous, aid, year, fmt, count in (
            (52787, 1521, 1520, 1993, "OVA", 10),
            (74542, None, 1521, 1996, "MOVIE", 1),
            (46458, 20640, 15061, 2012, "TV", 50),
            (207491, None, 98542, 2017, "TV", 50),
            (143694, None, 20628, 2018, "TV", 12),
            (10356, None, 137, 2002, "OVA", 8),
        ):
            with self.subTest(bangumi=bgm):
                link = identity._LINKS[bgm]
                row = identity.reviewed(dict(ROW, id=bgm, slug=f"bgm-{bgm}", year=year, anilist=previous,
                                             title=link["native"], native=link["native"], aliases=["旧版"]))
                media = dict(MEDIA, id=aid, title={"native": link["reference"]}, format=fmt,
                             episodes=count, startDate={"year": year})
                record = identity.candidate(row, media)
                self.assertEqual(record["max_episode"], count)
                self.assertNotIn("旧版", record["aliases"])
                for change in (dict(episodes=count+1), dict(format="SPECIAL"), dict(id=aid+1),
                               dict(isAdult=True), dict(countryOfOrigin="CN")):
                    self.assertIsNone(identity.candidate(row, dict(media, **change)))
                rows.append(row)
                records.append(record)
        part = "銀河英雄伝説 Die Neue These 策謀 第2章"
        chapter = identity.reviewed(dict(ROW, id=381841, slug="bgm-381841", title=part,
                                         native=part, year=2022, anilist=20628))
        self.assertIsNone(chapter["anilist"])
        names = identity.index(records, [*rows, chapter])
        self.assertIsNone(identity.match(names, part, 2022))
        for row, record in zip(rows, records):
            self.assertIs(identity.match(names, row["title"], row["year"]), record)

    def test_incompatible_editions_have_no_title_or_id_exception(self):
        for bgm, aid in (
            (97045, 20635),  # 龙珠改魔人布欧篇的 61 话版与 69 话版
            (104591, 20826),  # 妄想学生会第二季 OAD 与含额外 OVA 的合集
            (109869, 20805),  # 玉响四部曲与第一部
            (381839, 148970),  # 银河英雄传说策谋第一章与全三章
            (195937, 100791),  # 结城友奈两个篇章与鹫尾须美篇
        ):
            with self.subTest(bangumi=bgm):
                self.assertNotIn((bgm, aid), identity._EQUIVALENTS)
                self.assertNotEqual(identity._LINKS.get(bgm, {}).get("anilist"), aid)

    def test_verified_edition_requires_exact_format_and_episode_count(self):
        for bgm, aid, year, fmt, total, other in (
            (10419, 263, 2000, "TV", 75, 76),
            (115661, 20906, 2015, "TV", 24, 26),
            (46537, 7696, 1992, "MOVIE", 1, 2),
            (404427, 155738, 2023, "MOVIE", 1, 3),
            (216311, 98868, 2018, "OVA", 1, 2),
            (502499, 178972, 2026, "MOVIE", 3, 1),
        ):
            with self.subTest(bangumi=bgm):
                link = identity._LINKS[bgm]
                raw = dict(ROW, id=bgm, slug=f"bgm-{bgm}", year=year, title=link["native"],
                           native=link["native"], anilist=None if bgm == 502499 else aid)
                media = dict(MEDIA, id=aid, title={"native":link["reference"]}, format=fmt,
                             episodes=total, startDate={"year":2017 if bgm == 216311 else year})
                row = identity.reviewed(raw)
                record = identity.candidate(row, media)
                self.assertEqual(record["max_episode"], total)
                self.assertEqual(record["series"]["year"], year)
                self.assertIsNone(identity.candidate(row, dict(media, episodes=other)))
                self.assertIsNone(identity.candidate(row, dict(media, format="SPECIAL")))
                self.assertIsNone(identity.candidate(row, dict(media, duration=None)))
                self.assertIsNone(identity.candidate(row, dict(media, isAdult=True)))
                self.assertIsNone(identity.candidate(row, dict(media, countryOfOrigin="CN")))
                names = identity.index([record], [row])
                self.assertIs(identity.match(names, row["title"], year), record)
                self.assertIsNone(identity.match(names, row["title"]))

    def test_release_minutes_require_exact_identity_and_explicit_null(self):
        for bgm, aid, native, fmt, total, aired, minutes in (
            (208829, 202390, "ガールズ＆パンツァー 最終章 第5話", "MOVIE", 1, 1, 55),
            (590553, 199594, "てつりょー！meet with 鉄道むすめ", "TV", 12, 11, 24),
            (612608, 203275, "デモンズ・クレスト", "ONA", None, 8, 25),
            (621073, 205896, "信者ゼロの女神サマと始める異世界攻略", "TV", None, 11, 24),
        ):
            with self.subTest(bangumi=bgm):
                row = identity.reviewed(dict(ROW, id=bgm, slug=f"bgm-{bgm}", year=2026,
                                             native=native, title=native, anilist=None if bgm == 208829 else aid))
                media = dict(MEDIA, id=aid, format=fmt, title={"native": native}, startDate={"year": 2026},
                             duration=None, episodes=total)
                if fmt != "MOVIE":
                    media.update(status="RELEASING", nextAiringEpisode={"episode": aired+1})
                    self.assertIsNone(identity.candidate(row, dict(media, nextAiringEpisode=None)))
                    self.assertIsNone(identity.candidate(row, dict(media, nextAiringEpisode={"episode": 1})))
                else:
                    self.assertIsNone(identity.candidate(row, dict(media, episodes=2)))
                record = identity.candidate(row, media)
                self.assertEqual(record["max_episode"], aired)
                self.assertEqual(record["_identity"]["duration"], minutes)
                self.assertTrue(record["_identity"]["_duration_source"].startswith("https://"))
                self.assertIsNone(media["duration"])
                self.assertNotIn("_duration_source", media)
                updated = dict(media, duration=minutes+1)
                self.assertIs(identity.candidate(row, updated)["_identity"], updated)
                self.assertIsNone(identity.candidate(row, {k:v for k,v in media.items() if k != "duration"}))
                for change in (dict(duration=0), dict(duration=""), dict(status="NOT_YET_RELEASED"),
                               dict(countryOfOrigin="CN"), dict(isAdult=True), dict(isAdult=None),
                               dict(format="SPECIAL"), dict(title={"native": native+" "})):
                    self.assertIsNone(identity.candidate(row, dict(media, **change)))
                self.assertIsNone(identity.candidate(dict(row, id=bgm+1), media))
                self.assertIsNone(identity.candidate(dict(row, native=native+" "), media))
                self.assertIsNone(identity.candidate(dict(row, anilist=aid+1), dict(media, id=aid+1)))
                self.assertIsNone(identity.candidate(dict(row, year=2025), dict(media, startDate={"year": 2025})))

    def test_reviewed_release_dates_do_not_change_provider_year(self):
        for bgm, aid, year, release, episodes in (
            (593, 1257, 2003, 2002, 13),
            (844, 570, 1999, 2000, 1),
            (8726, 6675, 2010, 2009, 1),
            (21233, 2424, 2000, 1998, 3),
            (37063, 429, 2006, 2005, 1),
            (48289, 10464, 2013, 2012, 10),
            (54552, 12029, 2013, 2012, 26),
            (111762, 13469, 2013, 2012, 1),
            (191302, 99938, 2018, 2017, 1),
            (208825, 107208, 2020, 2019, 1),
            (216311, 98868, 2018, 2017, 1),
            (218963, 20760, 2013, 2012, 2),
            (233926, 100815, 2018, 2019, 6),
            (234349, 100855, 2017, 2018, 13),
            (286132, 112010, 2020, 2019, 1),
            (332261, 131942, 2022, 2021, 12),
            (348335, 138714, 2022, 2021, 11),
        ):
            with self.subTest(bangumi=bgm):
                link = identity._LINKS[bgm]
                raw = dict(ROW, id=bgm, anilist=link["previous"], slug=f"bgm-{bgm}",
                           title=link["native"], native=link["native"], year=year)
                row = identity.reviewed(raw)
                media = dict(MEDIA, id=aid, title={"native": link["reference"]},
                             format=link["format"], startDate={"year":release}, episodes=episodes)
                self.assertIsNone(identity.candidate(raw, media))
                record = identity.candidate(row, media)
                self.assertEqual(record["series"]["year"], year)
                self.assertEqual(record["max_episode"], episodes)
                names = identity.index([record], [row])
                self.assertIs(identity.match(names, row["title"], year), record)
                self.assertIsNone(identity.match(names, row["title"]))
                self.assertIsNone(identity.match(names, row["title"], release, check_detail=True))
                for change in (dict(id=aid+1), dict(format="TV"), dict(episodes=episodes+1),
                               dict(startDate={"year":year}), dict(title={"native":link["reference"]+" 総集編"}),
                               dict(countryOfOrigin="CN"), dict(isAdult=True), dict(status="NOT_YET_RELEASED")):
                    self.assertIsNone(identity.candidate(row, dict(media, **change)))
                for change in (dict(id=1), dict(year=release), dict(native="別作品"),
                               dict(_review=dict(link, episodes=episodes+1))):
                    self.assertIsNone(identity.candidate(dict(row, **change), media))

    def test_stone_ocean_first_part_does_not_take_merged_sequels(self):
        native = "ジョジョの奇妙な冒険 ストーンオーシャン"
        first = dict(ROW, id=332261, slug="bgm-332261", title="JOJO的奇妙冒险 石之海",
                     native=native, anilist=146722, year=2022)
        second = dict(first, id=375913, slug="bgm-375913", title=first["title"]+" 第2部分",
                      native=native+" 第2クール", anilist=131942)
        a, b = map(identity.reviewed, (first, second))
        self.assertIsNone(b["anilist"])
        media = dict(MEDIA, id=131942, title={"native":native}, format="ONA",
                     startDate={"year":2021}, episodes=12)
        merged = dict(media, id=146722, title={"native":native+" 2クール"},
                      startDate={"year":2022}, episodes=26)
        self.assertIsNone(identity.candidate(a, merged))
        self.assertIsNone(identity.candidate(b, merged))
        self.assertIsNone(identity.candidate(b, media))
        record = identity.candidate(a, media)
        names = identity.index([record], [a,b])
        self.assertIs(identity.match(names, first["title"], 2022), record)
        self.assertIsNone(identity.match(names, second["title"], 2022))

    def test_ova_collections_do_not_stand_in_for_individual_releases(self):
        for bgm, original, year, aid, reference, release, count in (
            (225462, "Re:ゼロから始める異世界生活 Memory Snow", 2019, 100049,
             "Re:ゼロから始める異世界生活 OVA", 2018, 2),
            (261805, "Re:ゼロから始める異世界生活 氷結の絆", 2019, 100049,
             "Re:ゼロから始める異世界生活 OVA", 2018, 2),
            (289138, "岸辺露伴は動かない OVA", 2020, 21778, "岸辺露伴は動かない", 2017, 4),
            (17160, "生徒会役員共 OAD", 2011, 10119, "生徒会役員共 OVA", 2011, 8),
        ):
            with self.subTest(bangumi=bgm):
                row = identity.reviewed(dict(ROW, id=bgm, anilist=aid, native=original, year=year))
                media = dict(MEDIA, id=aid, title={"native":reference}, format="OVA",
                             startDate={"year":release}, episodes=count)
                self.assertIsNone(identity.candidate(row, media))

    def test_reviewed_link_never_reuses_previous_aliases_or_changes_catalog(self):
        link = identity._LINKS[331752]
        raw = dict(ROW, id=331752, year=link["year"], title="进击的巨人 最终季 Part.2",
                   native=link["native"], anilist=link["previous"], aliases=["旧季"],
                   _title_link={"names":["旧季"]})
        row = identity.reviewed(raw)
        media = dict(MEDIA, id=link["anilist"], title={"native":link["reference"]},
                     startDate={"year":link["year"]}, format=link["format"])
        record = identity.candidate(row, media)
        self.assertNotIn("旧季", record["aliases"])
        self.assertEqual(raw["anilist"], link["previous"])
        self.assertIsNone(identity.candidate(row, dict(media, format="MOVIE")))
        self.assertIsNone(identity.candidate(row, dict(media, title={"native":"另一季"})))
        for fields in (dict(native="不同标题"), dict(year=2019), dict(anilist=1)):
            changed = dict(raw, **fields)
            self.assertIs(identity.reviewed(changed), changed)

    def test_provider_alias_requires_year_or_a_verified_detail_page(self):
        key = ROW["id"], MEDIA["id"], ROW["year"], ROW["title"]
        with patch.dict(identity._PROVIDER_ALIASES, {key:["旅程"]}):
            row = identity.candidate(ROW, MEDIA)
            index = identity.index([row], [ROW])
            self.assertIsNone(identity.match(index,"旅程"))
            self.assertIsNone(identity.match(index,"旅程",2024,check_detail=True))
            self.assertIs(identity.match(index,"旅程",2023),row)
            self.assertIs(identity.match(index,"旅程",check_detail=True),row)

    @patch("identity.kazumi.fetch")
    def test_batches_by_id_and_preserves_ranking(self, fetch):
        def respond(*args, **kwargs):
            ids = kwargs["json"]["variables"]["ids"]
            media = [dict(MEDIA, id=i) for i in reversed(ids)]
            return json.dumps({"data": {"Page": {"media": media}}})

        fetch.side_effect = respond
        rows = [ROW, *(dict(ROW, id=i, anilist=i, slug=f"bgm-{i}") for i in range(1, 51))]
        results = identity.candidates([*rows, dict(ROW, anilist=None)])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([r["series"]["slug"] for r in results], [r["slug"] for r in rows])
        self.assertEqual(results[0]["max_episode"], 28)
        self.assertEqual(results[0]["series"]["artwork"], ROW["poster"])
        self.assertEqual(results[0]["position"], ROW["position"])
        fetch.return_value = json.dumps({"errors": [{"message": "unavailable"}]})
        fetch.side_effect = None
        with self.assertRaises(ValueError):
            identity.candidates([ROW])

    def test_accepts_only_confirmed_japanese_anime(self):
        for delta in ({"id": 44}, {"countryOfOrigin": "CN"}, {"countryOfOrigin": None},
                      {"isAdult": True}, {"isAdult": None}, {"type": "MANGA"},
                      {"title": {"native": ROW["native"] + " 第2期"}},
                      {"startDate": {"year": 2022}}, {"duration": None},
                      {"status": "NOT_YET_RELEASED"}, {"episodes": 0}):
            with self.subTest(delta=delta):
                self.assertIsNone(identity.candidate(ROW, {**MEDIA, **delta}))
        current = dict(MEDIA, status="RELEASING", episodes=None)
        self.assertIsNone(identity.candidate(ROW, current))
        current["nextAiringEpisode"] = {"episode": 8}
        self.assertEqual(identity.candidate(ROW, current)["max_episode"], 7)
        self.assertEqual(identity.candidate(ROW, dict(current, episodes=6))["max_episode"], 6)

    def test_aliases_require_both_links(self):
        row, = identity.enrich([ROW], {"items": [MAPPING]})
        self.assertNotIn("aliases", ROW)
        record = identity.candidate(row, MEDIA)
        names = identity.index([record], [row])
        for title in ("葬送的芙莉蓮", "葬送のフリーレン", "ＦＲＩＥＲＥＮ"):
            self.assertIs(identity.match(names, title, "2023"), record)
        for title in ("葬送的芙莉莲 第二季", "芙莉莲", "葬送的芙莉蓮 劇場版", "Frieren S2"):
            self.assertIsNone(identity.match(names, title))
        for field in ({"id": 7}, {"anilist": 8}, {"anilist": None}):
            enriched, = identity.enrich([{**ROW, **field}], {"items": [MAPPING]})
            self.assertFalse(enriched["aliases"])

    def test_same_name_cannot_steal_unverified_series(self):
        row = identity.candidate(ROW, MEDIA)
        other = dict(ROW, id=7, slug="bgm-7", anilist=42, year=2020)
        names = identity.index([row], [ROW, other])
        self.assertIsNone(identity.match(names, ROW["title"]))
        self.assertIsNone(identity.match(names, ROW["title"], "2020"))
        self.assertIsNone(identity.match(names, ROW["title"], "2023-24"))
        self.assertIs(identity.match(names, ROW["title"], 2023), row)
        ambiguous = identity.index([row], [ROW, dict(other, year=2023)])
        self.assertIsNone(identity.match(ambiguous, ROW["title"], 2023))
        reused = identity.index([row], [dict(other, anilist=ROW["anilist"])])
        self.assertIsNone(identity.match(reused, ROW["title"], 2023))

    def test_ordinal_keeps_season(self):
        row = identity.candidate(dict(ROW, title="新作 第二季"), MEDIA)
        names = identity.index([row])
        self.assertIs(identity.match(names, "新作 第2期"), row)
        self.assertIsNone(identity.match(names, "新作"))
        self.assertIsNone(identity.match(names, "新作 第二季 Part 2"))

    def test_native_and_confirmed_cross_language_titles(self):
        subject = dict(ROW, id=10380, slug="bgm-10380", native="STEINS;GATE", title="命运石之门",
                       anilist=9253, year=2011)
        item = dict(MEDIA, id=9253, title={"native": "シュタインズ・ゲート", "romaji": "Steins;Gate"},
                    startDate={"year": 2011}, episodes=24)
        mapping = dict(MAPPING, title=subject["native"], titleTranslate={"zh-Hans": ["命运石之门"]},
                       sites=[{"site": "bangumi", "id": 10380}, {"site": "aniList", "id": 9253}])
        self.assertIsNone(identity.candidate(dict(subject, aliases=["Steins;Gate"]), item))
        row, = identity.enrich([subject], {"items": [mapping]})
        record = identity.candidate(row, item)
        self.assertEqual(record["series"]["native_title"], item["title"]["native"])
        names = identity.index([record], [row])
        for name in ("命运石之门", "ＳＴＥＩＮＳ；ＧＡＴＥ", "シュタインズ・ゲート"):
            self.assertIs(identity.match(names, name, 2011), record)
        for name in ("STEINS GATE", "STEINS;GATE 0", "命运石之门 剧场版"):
            self.assertIsNone(identity.match(names, name))
        for delta in ({"isAdult": True}, {"countryOfOrigin": "CN"}, {"id": 9254},
                      {"episodes": 0}, {"startDate": {"year": 2012}}):
            self.assertIsNone(identity.candidate(row, {**item, **delta}))

    def test_mapped_translation_needs_unique_pair(self):
        subject = dict(ROW, native="シャーロット", title="夏洛特")
        mapping = dict(MAPPING, title="シャーロット", titleTranslate={"en": ["Charlotte"]})
        item = dict(MEDIA, title={"native": "Charlotte（シャーロット）", "english": "Charlotte"})
        row, = identity.enrich([subject], {"items": [mapping]})
        record = identity.candidate(row, item)
        self.assertIsNotNone(record)
        self.assertIsNone(identity.match(identity.index([record]), "Charlottte"))
        self.assertIsNone(identity.candidate(dict(row, id=123), item))
        for entries in (
            [dict(mapping, titleTranslate={"en": ["Charlottte"]})],
            [mapping, mapping],
            [mapping, dict(mapping, sites=[MAPPING["sites"][0], {"site": "bangumi", "id": 1}])],
            [mapping, dict(mapping, sites=[MAPPING["sites"][1], {"site": "anilist", "id": 1}])],
            [dict(mapping, sites=[*MAPPING["sites"], {"site": "bangumi", "id": 1}])],
        ):
            other, = identity.enrich([subject], {"items": entries})
            self.assertIsNone(identity.candidate(other, item))

    def test_shared_translation_does_not_mask_different_parts(self):
        for bgm, native in (("星の旅", "星の旅 第2期"), ("星の旅 第2期", "星の旅 第3期"),
                            ("星の旅 2", "星の旅 3"),
                            ("星の旅 第2期", "星の旅 第2期 後半"),
                            ("星の旅 第2クール", "星の旅 第1クール"),
                            ("星の旅", "星の旅 総集編"),
                            ("星の旅 第2章", "星の旅 第3章"), ("星の旅 前編", "星の旅 後編"),
                            ("星の旅", "劇場版 星の旅"), ("K-ON!", "K-ON!!")):
            with self.subTest(bgm=bgm, native=native):
                mapping = dict(MAPPING, title=bgm, titleTranslate={"en": ["Travel"]})
                row, = identity.enrich([dict(ROW, native=bgm)], {"items": [mapping]})
                item = dict(MEDIA, title={"native": native, "english": "Travel"})
                self.assertIsNone(identity.candidate(row, item))

    def test_compares_only_safe_spelling_variants(self):
        for a, b in (("86―エイティシックス―", "86－エイティシックス－"),
                     ("銀魂'", "銀魂’"), ("CLANNAD 〜AFTER STORY〜", "CLANNAD ～AFTER STORY～"),
                     ("厄災編", "厄災篇"), ("未来 第2クール", "未来 2クール"),
                     ("ジョジョの奇妙な冒険 (TV)", "ジョジョの奇妙な冒険"),
                     ("星之旅 第二季！", "星之旅 第2期。")):
            record = identity.candidate(dict(ROW, native=a), dict(MEDIA, title={"native": b}))
            self.assertIsNotNone(record)
            self.assertIs(identity.match(identity.index([record]), a), record)
        record = identity.candidate(dict(ROW, title="星之旅！"), MEDIA)
        names = identity.index([record])
        for name in ("星之旅", "星之旅（TV）", "星之旅。"):
            self.assertIs(identity.match(names, name), record)
        for name in ("星之旅!!", "星之旅 (OVA)", "星之旅 (TV 2)", "星之旅 外传", "星之旅 Part 2"):
            self.assertIsNone(identity.match(names, name))
        collision = dict(ROW, slug="bgm-44", id=44, anilist=44, title="星之旅（TV）")
        self.assertIsNone(identity.match(identity.index([record], [collision]), "星之旅！"))
        movie = dict(MEDIA, format="MOVIE", episodes=1)
        names = identity.index([identity.candidate(ROW, movie)])
        self.assertIsNone(identity.match(names, ROW["title"]+"（TV）"))
        self.assertIsNone(identity.candidate(dict(ROW, native=ROW["native"]+" (TV)"), movie))

    def test_reviewed_pairs_are_exact_and_require_both_links(self):
        entries = json.loads(Path(identity.__file__).with_name("title_equivalents.json").read_bytes())
        self.assertEqual(len(entries), len({e["bangumi"] for e in entries}))
        self.assertEqual(len(entries), len({e["anilist"] for e in entries}))
        for entry in entries:
            bgm, aid, year = entry["bangumi"], entry["anilist"], entry["year"]
            primary = entry["native"]
            with self.subTest(bangumi=bgm):
                source = dict(ROW, id=bgm, title=primary, native=primary, anilist=aid, year=year)
                media = dict(MEDIA, id=aid, title={"native": entry["reference"]},
                             format=entry["format"], startDate={"year": year})
                link = dict(lang="ja", title=primary, sites=[{"site":"bangumi", "id":bgm},
                                                              {"site":"aniList", "id":aid}])
                row, = identity.enrich([source], {"items": [link]})
                record = identity.candidate(row, media)
                self.assertIsNotNone(record)
                names = identity.index([record], [row])
                self.assertIs(identity.match(names, primary, year), record)
                self.assertIsNone(identity.match(names, primary))
                self.assertIsNone(identity.match(names, primary, year+1))
                self.assertIsNone(identity.candidate(source, media))
                self.assertIsNone(identity.candidate(dict(row, native=primary+" 2"), media))
                self.assertIsNone(identity.candidate(dict(row, year=year+1),
                                                     dict(media, startDate={"year":year+1})))
                wrong_format = "TV" if entry["format"] == "SPECIAL" else "SPECIAL"
                for delta in ({"isAdult": True}, {"countryOfOrigin":"CN"}, {"format":wrong_format},
                              {"title":{"native":entry["reference"]+" 総集編"}}):
                    self.assertIsNone(identity.candidate(row, {**media, **delta}))

    def test_new_index_rejects_conflicting_aliases_but_keeps_existing_evidence(self):
        source = dict(ROW, title="星之旅 第二季 后半", native="星の旅 第2期 第2クール",
                      aliases=["未核准 第二季 后半"])
        accepted = "漫游 第二季 Part 2"
        blocked = ["漫游", "漫游 第二季", "漫游 第一季 后半", "漫游 第二季 前半",
                   "漫游 第二季 Part 2 总集篇", "漫游 第二季 Part 2 第三章"]
        mapping = dict(MAPPING, title=source["native"], titleTranslate={"zh-Hans":[accepted, *blocked]})
        row, = identity.enrich([source], {"items":[mapping]})
        media = dict(MEDIA, title={"native":row["native"], "english":"Voyage Season 2 Part 1"})
        record = identity.candidate(row, media)
        names = identity.index([record], [row])
        self.assertIs(identity.match(names, accepted, row["year"]), record)
        for alias in [*blocked, *source["aliases"], media["title"]["english"]]:
            self.assertIn(alias, record["aliases"])
            self.assertIsNone(identity.match(names, alias, row["year"]))
