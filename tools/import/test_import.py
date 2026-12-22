"""在完成迁移的测试库中验证授权 MacCMS 解析、合并、回滚与运营状态。"""
import os
import unittest
from unittest.mock import patch

import psycopg

import worker

SERIES = {"slug":"ci-import", "title":"同步测试", "year":2026, "anilist_id":123, "native_title":"テスト",
          "synopsis":"", "tags":[],
          "artwork":"https://fixture.invalid/art", "homepage":"https://fixture.invalid/info",
          "credit":"fixture"}


def feed(name):
    return {"kind":"maccms", "id":"fixture-"+name, "name":name, "interval_minutes":30,
            "endpoint":"https://fixture.invalid/api", "vod_id":123, "expected_title":"同步测试",
            "groups":["hls"], "hosts":["fixture.invalid"], "duration_seconds":24, "series":SERIES}


def result(name):
    return {"list":[{"vod_id":123, "vod_name":"同步测试", "vod_play_from":"hls",
           "vod_play_url":"#".join(f"第{n}集$https://fixture.invalid/{name}/{n}.m3u8" for n in [1,2])}]}


class ImportTest(unittest.TestCase):
    @patch("kazumi.lookup")
    @patch("kazumi.fetch")
    @patch("worker.check_stream")
    def test_japan_gate_and_rule_import(self, probe, fetch, lookup):
        cfg = {**feed("jp"), "kind":"kazumi", "rule":"sample", "site_hosts":["fixture.invalid"],
               "media_hosts":["fixture.invalid"]}
        identity = {"id":123, "title":{"native":"テスト"}, "countryOfOrigin":"CN",
                    "startDate":{"year":2026}, "duration":1, "episodes":2}
        lookup.return_value = identity
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            worker.register(db, cfg, True)
            self.assertFalse(worker.sync(db, cfg))
            fetch.assert_not_called()
            self.assertFalse(db.execute("SELECT 1 FROM series WHERE slug='ci-import'").fetchone())
            identity["countryOfOrigin"] = "JP"
            fetch.side_effect = [
                '[{"name":"sample","version":"1"}]',
                '{"api":"5","name":"sample","type":"anime","version":"1","baseURL":"https://fixture.invalid/",'
                '"searchURL":"https://fixture.invalid/s?q=@keyword","searchList":"//li","searchName":"//a",'
                '"searchResult":"//a","chapterRoads":"//ul","chapterResult":"//a"}',
                '<li><a href="/title">同步测试</a></li>',
                '<ul><a href="/ep1.mp4">第01集</a><a href="/ep3.mp4">第03集</a></ul>']
            self.assertTrue(worker.sync(db, cfg))
            self.assertEqual(probe.call_count, 1)
            self.assertEqual(db.execute("""SELECT s.country_code, s.anilist_id, e.episode_key, p.rule_version
                         FROM series s JOIN playable_episode e ON e.series_id=s.id
                         JOIN anime_source p ON s.source_id=p.id WHERE s.slug='ci-import'""").fetchall(),
                             [("JP",123,"1","1")])
            db.execute("UPDATE series SET country_code=NULL WHERE slug='ci-import'")
            self.assertFalse(db.execute("""SELECT 1 FROM series s JOIN playable_episode e ON e.series_id=s.id
                                           WHERE s.slug='ci-import'""").fetchone())

    @patch("kazumi.lookup", return_value={"id":123, "countryOfOrigin":"JP", "startDate":{"year":2026},
                                         "title":{"native":"テスト"}})
    @patch("worker.check_stream")
    @patch("archive_source.metadata")
    def test_two_sources(self, metadata, check, lookup):
        with psycopg.connect(os.environ["DATABASE_URL"]) as db, db.transaction(force_rollback=True):
            for name in ("a","b","a"):
                cfg = feed(name)
                worker.register(db, cfg, True)
                metadata.return_value = result(name)
                self.assertTrue(worker.sync(db, cfg))
            self.assertEqual(check.call_count, 6)
            def totals():
                return db.execute("""SELECT count(DISTINCT s.id), count(DISTINCT e.id), count(l.id)
                  FROM series s JOIN playable_episode e ON e.series_id=s.id
                  JOIN playback_line l ON e.id=l.episode_id AND l.available AND l.enabled
                  WHERE s.slug='ci-import'""").fetchone()
            self.assertEqual(totals(), (1,2,4))
            db.execute("UPDATE playback_line SET enabled=false WHERE provider='fixture-a'")
            self.assertTrue(worker.sync(db, cfg))
            self.assertEqual(totals(), (1,2,2))
            check.side_effect = ValueError("在线源 HTTP 503")
            self.assertFalse(worker.sync(db, cfg))
            self.assertEqual(totals(), (1,2,2))
            db.execute("UPDATE anime_source SET enabled=false WHERE id='fixture-a'")
            self.assertFalse(worker.register(db, cfg, True)[0])
            metadata.return_value["list"][0]["vod_name"] = "另一部番"
            self.assertFalse(worker.sync(db, cfg))


if __name__ == "__main__":
    unittest.main()
