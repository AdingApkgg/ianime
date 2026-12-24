import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import schedule


ROW = dict(id=602733, year=2026, title="星之旅", native="星の旅", position=8, slug="bgm-602733",
           anilist=123, ranks={"rank": 19, "trends": 4}, country="JP", nsfw=False, type=2)
BGM = {"site": "bangumi", "id": "602733"}
BEGIN = "2026-07-04T17:38:00.000Z"
END = "2026-09-19T18:08:00.000Z"


def item(**changes):
    record = dict(lang="ja", type="tv", begin=BEGIN, end=END, broadcast=f"R/{BEGIN}/P7D", sites=[BGM])
    return {**record, **changes}


class ScheduleTest(unittest.TestCase):
    def test_exact_id_seconds_and_only_video_platforms(self):
        source = item(sites=[BGM, dict(site="aniList", id="123"),
                             dict(site="gamer", id="1", broadcast="R/2026-07-05T00:00:00Z/P7D"),
                             dict(site="gamer_hk", id="2"), dict(site="netflix", id="3"),
                             dict(site="bilibili_tw", id="4"), dict(site="bilibili", id="5"),
                             dict(site="unext", id=""), dict(site="unknown", id="6"), dict(site=[], id="7")])
        rows = [dict(ROW, id=123, slug="another"), ROW]
        old = copy.deepcopy(rows)
        result = schedule.enrich(rows, {"items": [source]})
        self.assertEqual(result[0], rows[0])
        begin = int(datetime(2026, 7, 4, 17, 38, tzinfo=timezone.utc).timestamp())
        end = int(datetime(2026, 9, 19, 18, 8, tzinfo=timezone.utc).timestamp())
        self.assertEqual(result[1], dict(ROW, beginAt=begin, endAt=end, weeklyAt=begin, format="TV",
                                         platforms=["巴哈姆特动画疯", "Netflix", "哔哩哔哩"]))
        self.assertEqual(schedule.enrich(result, {"items": [source]}), result)
        self.assertEqual(rows, old)

    def test_japanese_premiere_year_and_independent_weekly_start(self):
        source = item(begin="2025-12-31T15:15:00Z", broadcast="R/2026-01-08T00:15:00+09:00/P7D", end="")
        row, = schedule.enrich([ROW], {"items": [source]})
        self.assertEqual(row["weeklyAt"] - row["beginAt"], 7*24*3600)
        self.assertNotIn("endAt", row)
        self.assertNotIn("status", row)
        self.assertNotIn("platforms", row)

    def test_no_title_guess_or_unverified_season(self):
        for records in (
            [item(lang="zh")], [item(sites=[dict(site="aniList", id="602733")])],
            [item(sites=[dict(site="bangumi", id="7")], title=ROW["native"])],
            [item(sites=[BGM, dict(site="bangumi", id="7")])],
            [item(), item(begin="2026-11-01T00:00:00Z")],
            [item(begin="2025-11-01T00:00:00Z")], [item(begin="2026-02-30T12:00:00Z")],
            [item(begin="2026-07-04T17:38:00")], [item(begin=None)], [item(sites=None)],
        ):
            with self.subTest(records=records):
                self.assertEqual(schedule.enrich([ROW], {"items": records}), [ROW])
        for change in (dict(nsfw=True), dict(country="CN"), dict(type=1)):
            row = dict(ROW, **change)
            self.assertEqual(schedule.enrich([row], {"items": [item()]}), [row])

    def test_omit_unknown_end_and_nonweekly_or_out_of_range_rules(self):
        for rule in (None, "", f"R12/{BEGIN}/P7D", f"R/{BEGIN}/P1W", f"R/{BEGIN}/P14D",
                     "R/2026-06-01T00:00:00Z/P7D", "R/2026-11-01T00:00:00Z/P7D", f"R/{BEGIN}/P7D/"):
            row, = schedule.enrich([ROW], {"items": [item(broadcast=rule)]})
            self.assertNotIn("weeklyAt", row)
        for end in ("2026-01-01T00:00:00Z", "bad date", "", None):
            row, = schedule.enrich([dict(ROW, endAt=123, weeklyAt=456)], {"items": [item(end=end, broadcast=None)]})
            self.assertNotIn("endAt", row)
            self.assertNotIn("weeklyAt", row)
        for kind, fmt in (("movie", "剧场版"), ("ova", "OVA"), ("web", "WEB"), ("other", None)):
            row, = schedule.enrich([ROW], {"items": [item(type=kind, broadcast=None)]})
            self.assertEqual(row.get("format"), fmt)

    def test_cli_preserves_input_and_previous_output_on_invalid_mapping(self):
        with TemporaryDirectory() as folder:
            popular, mapping, out = [Path(folder, name+".json") for name in ("popular", "mapping", "out")]
            popular.write_text(json.dumps([ROW]), encoding="utf-8")
            mapping.write_text(json.dumps({"items": [item()]}), encoding="utf-8")
            with patch("sys.argv", ["schedule.py", str(popular), str(mapping), str(out)]), patch("builtins.print"):
                schedule.main()
                saved = out.read_bytes()
                self.assertEqual(json.loads(saved), schedule.enrich([ROW], {"items": [item()]}))
                mapping.write_text("{}", encoding="utf-8")
                with self.assertRaises(ValueError):
                    schedule.main()
                self.assertEqual(out.read_bytes(), saved)
                self.assertEqual(json.loads(popular.read_bytes()), [ROW])
