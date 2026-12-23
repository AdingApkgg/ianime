import json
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
                            ("星の旅 第2章", "星の旅 第3章"), ("星の旅 前編", "星の旅 後編"),
                            ("星の旅", "劇場版 星の旅"), ("K-ON!", "K-ON!!")):
            with self.subTest(bgm=bgm, native=native):
                mapping = dict(MAPPING, title=bgm, titleTranslate={"en": ["Travel"]})
                row, = identity.enrich([dict(ROW, native=bgm)], {"items": [mapping]})
                item = dict(MEDIA, title={"native": native, "english": "Travel"})
                self.assertIsNone(identity.candidate(row, item))

    def test_compares_only_safe_spelling_variants(self):
        for a, b in (("86―エイティシックス―", "86－エイティシックス－"),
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
