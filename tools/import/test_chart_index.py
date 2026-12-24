"""使用离线日漫快照和独立事务验证目录追加与三榜发布。"""
import os
import unittest
from unittest.mock import patch

import psycopg

import chart_index as charts
import source_index


def title(n):
    return dict(position=n, id=2000000+n, slug=f"bgm-{2000000+n}", anilist=1000000+n,
                title=f"星之旅{n}", native=f"星の旅{n}", year=2025, tags=["冒险"],
                poster="https://fixture.invalid/image", synopsis="旅", country="JP", type=2, nsfw=False)


def anime(row):
    return dict(id=row["anilist"], title={"native": row["native"]}, startDate={"year": 2025},
                duration=23, countryOfOrigin="JP", isAdult=False, episodes=3, status="FINISHED")


def ranked(n):
    ranks = {"rank": n, "collects": charts.LIMITS["collects"]+1-n}
    if n <= charts.LIMITS["trends"]:
        ranks["trends"] = n
    return dict(title(n), ranks=ranks)


class ChartInputTest(unittest.TestCase):
    def test_exact_sizes_and_one_subject_in_multiple_charts(self):
        rows = [ranked(i) for i in range(1,1201)]
        first = rows[0]
        rows[0] = dict(first, ranks={"trends": 1})
        catalog, entries = charts.prepare([*rows, first, first])
        self.assertEqual(len(catalog), 1200)
        self.assertNotIn("ranks", catalog[0])
        self.assertEqual(len(entries), 2640)
        self.assertIn(("collects",1200,first["slug"]), entries)
        self.assertIn(("trends",240,rows[239]["slug"]), entries)
        self.assertIn(("rank",1200,rows[-1]["slug"]), entries)

    @patch.dict(charts.LIMITS, trends=2, rank=3, collects=3)
    def test_rejects_missing_duplicate_out_of_order_identity_or_unknown_ranks(self):
        first, second, third = (ranked(n) for n in range(1,4))
        bad = [dict(first, ranks=r) for r in (
            {}, dict(first["ranks"], rank=2), dict(first["ranks"], rank=True),
            dict(first["ranks"], collects=0), dict(first["ranks"], trends=3),
            dict(first["ranks"], other=1))]
        bad.extend([dict(first, position=3), dict(first, slug=second["slug"])])
        for changed in bad:
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                charts.prepare([changed,second,third])
        for extra in [dict(first, ranks={"rank": 2}), dict(first, native="另一部")]:
            with self.assertRaises(ValueError):
                charts.prepare([first,second,third,extra])


class ChartDatabaseTest(unittest.TestCase):
    def setUp(self):
        limits = patch.dict(charts.LIMITS, trends=2, rank=3, collects=3)
        limits.start()
        self.addCleanup(limits.stop)
        self.db = psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.sql = self.db.execute
        # 与其他采集器测试隔离。沿用迁移中的目录表结构，测试退出回滚整个 schema。
        schema = f"ci_chart_{os.getpid()}"
        self.sql(f"CREATE SCHEMA {schema}")
        self.sql(f"SET LOCAL search_path TO {schema}")
        self.sql("CREATE TABLE directory_title (LIKE public.directory_title INCLUDING ALL)")
        self.rows = [ranked(n) for n in range(1,4)]
        for key in ("type","nsfw","country"):
            self.rows[0].pop(key)
        self.media = {str(r["anilist"]): anime(r) for r in self.rows}
        self.old = dict(self.rows[0], aliases=["旧别名"])
        self.old.pop("ranks")
        source_index.bootstrap(self.db, [self.old], self.media)

    def publish(self):
        return charts.publish(self.db, self.rows, self.media)

    def test_replay_preserves_original_data_and_rank_changes_keep_history(self):
        self.rows[0]["aliases"] = ["新别名"]
        self.media[str(self.old["anilist"])]["episodes"] = 100
        first = self.publish()
        self.assertEqual(first, dict(added=2, verified=3, changed=True, version=first["version"]))
        self.assertEqual(self.sql("SELECT catalog,media FROM directory_title WHERE position=1").fetchone(),
                         (self.old, anime(self.old)))
        self.assertEqual(self.publish(), dict(first, changed=False, added=0))
        self.rows[0]["ranks"]["trends"], self.rows[1]["ranks"]["trends"] = 2,1
        second = self.publish()
        self.assertTrue(second["changed"])
        self.assertGreater(second["version"], first["version"])
        self.assertEqual(self.sql("""SELECT snapshot_id,slug FROM chart_entry
            WHERE chart='trends' AND rank=1 ORDER BY snapshot_id""").fetchall(),
            [(first["version"],self.rows[0]["slug"]), (second["version"],self.rows[1]["slug"])])
        self.assertEqual(self.sql("SELECT count(*) FROM chart_snapshot WHERE created_at IS NOT NULL").fetchone(), (2,))
        self.assertEqual(self.sql("SELECT count(*) FROM chart_entry").fetchone(), (16,))
        self.assertEqual(self.sql("SELECT count(*) FROM directory_title").fetchone(), (3,))

    def test_old_identity_and_new_japan_evidence_are_required(self):
        for i, changes in [(0,{"id":12}), (0,{"slug":"different"}), (0,{"title":"改名"}),
                           (0,{"year":2024}), (0,{"native":"別名"}), (0,{"anilist":1234}),
                           (1,{"country":"CN"}), (1,{"nsfw":True}), (1,{"type":3}),
                           (1,{"tags":["美国"]}), (1,{"nsfw":None})]:
            with self.subTest(changes=changes), patch.dict(self.rows[i], changes), self.assertRaises(ValueError):
                self.publish()
        self.rows[1].pop("country")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.sql("SELECT count(*) FROM directory_title").fetchone(), (1,))

    def test_unverified_media_remains_out_of_playback(self):
        self.media[str(self.rows[1]["anilist"])]["title"]["native"] = "另一季"
        self.media.pop(str(self.rows[2]["anilist"]))
        self.assertEqual(self.publish()["verified"], 1)
        self.assertEqual(self.sql("SELECT count(*) FROM directory_title WHERE media IS NULL").fetchone(), (2,))
        self.assertEqual(set(source_index.directory(self.db)[0]), {self.old["anilist"]})

    def test_rejects_media_key_mismatch_and_two_verified_subjects_sharing_one_id(self):
        with patch.dict(self.media, {"123":anime(self.old)}), self.assertRaises(ValueError):
            self.publish()
        self.rows[2].update(native=self.old["native"], anilist=self.old["anilist"])
        with self.assertRaises(ValueError):
            self.publish()

    def test_failed_entry_insert_rolls_back_new_titles_and_version(self):
        first = self.publish()
        fourth = dict(title(4), ranks={"trends":2})
        self.rows[1]["ranks"].pop("trends")
        self.rows.append(fourth)
        self.sql("ALTER TABLE chart_entry ADD CHECK(slug <> 'bgm-2000004')")
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.publish()
        self.assertEqual(self.sql("SELECT id FROM chart_snapshot").fetchall(), [(first["version"],)])
        self.assertEqual(self.sql("SELECT count(*) FROM chart_entry").fetchone(), (8,))
        self.assertEqual(self.sql("SELECT count(*) FROM directory_title").fetchone(), (3,))


if __name__ == "__main__":
    unittest.main()
