"""在完成迁移的测试库验证分集租约和原子发布，浏览器仅替代最末端的解码。"""
import os
import time
import unittest
from unittest.mock import patch

import psycopg
from psycopg.types.json import Jsonb

import resolve_worker as resolver
import webview


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.execute = self.db.execute
        self.series, = self.execute("""INSERT INTO series(slug,title,synopsis,year,artwork,homepage,
            published,country_code,anilist_id) VALUES ('ci-resolver','运营标题','运营简介',2018,
            'art','https://fixture.invalid/catalog',true,'JP',991123) RETURNING id""").fetchone()
        self.ids = [r[0] for r in self.execute("""INSERT INTO episode(series_id,episode_key,sort_order,
            label,title,synopsis,thumbnail,duration_seconds,published)
            SELECT %s,n::text,n,'集','自定标题','自定简介','poster',1200,true
            FROM generate_series(1,2) n RETURNING id""", (self.series,))]
        for priority, source in enumerate(("ci-res-a", "ci-res-b", "ci-res-c")):
            self.execute("""INSERT INTO anime_source(id,name,kind,slug,enabled,interval_minutes)
                VALUES (%s,%s,'maccms','ci-resolver',true,30)""", (source, source))
            self.execute("INSERT INTO provider_cursor(provider) VALUES (%s)", (source,))
            self.execute("""INSERT INTO provider_item(provider,external_id,title,revision,payload)
                VALUES (%s,'1','test','v1','{}')""", (source,))
            self.execute("""INSERT INTO source_binding(source_id,provider,external_id,anilist_id)
                VALUES (%s,%s,'1',991123)""", (source, source))
            for number, eid in enumerate(self.ids, 1):
                url = f"https://fixture.invalid/{source}/{number}.mp4?token=abc"
                desc = {"links": [["mp4", url]], "priority": priority, "rule": {}, "hosts": []}
                self.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
                    VALUES (%s,%s,'v1',%s)""", (source, eid, Jsonb(desc)))
        decoder = patch("webview.decode", return_value={"height": 720, "frames": 30, "duration": 1200})
        self.decode = decoder.start()
        self.addCleanup(decoder.stop)

    def test_demand_then_warmup_and_refresh(self):
        first, second = self.ids
        self.execute("UPDATE source_candidate SET requested_at=now() WHERE episode_id=%s", (second,))
        self.assertIn(second, resolver.pending(self.db, True))
        self.assertNotIn(second, resolver.pending(self.db, False))
        task = resolver.claim(self.db, second, True)
        self.assertIsNone(resolver.claim(self.db, second, True))
        self.assertTrue(resolver.process(self.db, None, task))
        self.assertEqual(self.execute("""SELECT count(*) FROM source_candidate
            WHERE episode_id=%s AND requested_at IS NOT NULL""", (second,)).fetchone(), (0,))
        self.assertEqual(self.execute("""SELECT s.title,s.synopsis,e.title,e.thumbnail FROM series s
            JOIN episode e ON e.series_id=s.id WHERE e.id=%s""", (second,)).fetchone(),
            ("运营标题", "运营简介", "自定标题", "poster"))
        ids = resolver.pending(self.db, False)
        self.assertLess(ids.index(first), ids.index(second))
        self.execute("UPDATE source_candidate SET retry_at=now() WHERE episode_id=%s", (second,))
        task = resolver.claim(self.db, second)
        self.assertEqual(task.provider, "ci-res-b")
        self.assertTrue(resolver.process(self.db, None, task))
        self.assertIsNone(resolver.claim(self.db, second))
        self.execute("""UPDATE playback_line SET expires_at=now()+interval '10 minutes'
            WHERE episode_id=%s AND provider='ci-res-a'""", (second,))
        refresh = resolver.claim(self.db, second)
        self.assertEqual(refresh.provider, "ci-res-a")
        self.assertTrue(resolver.process(self.db, None, refresh))
        self.assertEqual(self.execute("""SELECT count(*) FROM playable_line WHERE episode_id=%s
            AND expires_at>now()+interval '15 minutes'""", (second,)).fetchone(), (2,))

    def test_lease_reclaimed_and_revision_change(self):
        first = self.ids[0]
        lost = resolver.claim(self.db, first)
        self.execute("UPDATE source_candidate SET lease_until=now() WHERE id=%s", (lost.id,))
        current = resolver.claim(self.db, first)
        self.assertNotEqual(current.lease, lost.lease)
        self.assertFalse(resolver.process(self.db, None, lost))
        self.assertIsNone(resolver.claim(self.db, first))
        self.execute("UPDATE source_candidate SET revision='v2' WHERE id=%s", (current.id,))
        self.assertFalse(resolver.process(self.db, None, current))
        self.assertFalse(self.execute("SELECT 1 FROM playback_line WHERE episode_id=%s", (first,)).fetchone())

    def test_manual_stop_and_bad_decode(self):
        first = self.ids[0]
        task = resolver.claim(self.db, first)
        self.execute("UPDATE episode SET published=false WHERE id=%s", (first,))
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertIsNone(resolver.claim(self.db, first))
        self.execute("UPDATE episode SET published=true WHERE id=%s", (first,))
        self.execute("UPDATE anime_source SET enabled=false WHERE id='ci-res-a'")
        task = resolver.claim(self.db, first)
        self.assertEqual(task.provider, "ci-res-b")
        self.decode.return_value["frames"] = 1
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertFalse(self.execute("SELECT 1 FROM playback_line WHERE episode_id=%s", (first,)).fetchone())
        self.assertEqual(self.execute("""SELECT attempts,retry_at>now(),lease_id FROM source_candidate
            WHERE id=%s""", (task.id,)).fetchone(), (1, True, None))

    def test_blocked_pauses_provider_across_episodes(self):
        first, second = self.ids
        self.decode.side_effect = webview.Blocked("媒体 HTTP 429")
        task = resolver.claim(self.db, first)
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.execute("""SELECT paused_until>=now()+interval '1 hour'
            FROM provider_cursor WHERE provider='ci-res-a'""").fetchone(), (True,))
        self.assertEqual(resolver.claim(self.db, second).provider, "ci-res-b")

    def test_signed_alias_and_cross_episode_reuse(self):
        first, second = self.ids
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, first)))
        for eid in (first, second):
            task = resolver.claim(self.db, eid)
            task.episode["links"] = [["mp4", "https://fixture.invalid/ci-res-a/1.mp4?token=other"]]
            self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.decode.call_count, 1)
        self.execute("UPDATE playback_line SET enabled=false WHERE episode_id=%s", (first,))
        self.execute("UPDATE source_candidate SET retry_at=now() WHERE episode_id=%s", (first,))
        self.assertNotEqual(resolver.claim(self.db, first).provider, "ci-res-a")

    def test_webview_uses_bound_page_and_shorter_expiry(self):
        eid = self.ids[0]
        page = "https://fixture.invalid/play/1"
        expires = int(time.time()) + 3600
        url = f"https://media.invalid/first.m3u8?expires={expires}"
        desc = {"links": [["播放器", page]], "hosts": ["fixture.invalid"],
                "priority": 0, "rule": {"baseURL": "https://fixture.invalid/"}}
        self.execute("""UPDATE source_candidate SET descriptor=%s
            WHERE source_id='ci-res-a' AND episode_id=%s""", (Jsonb(desc), eid))
        with patch("webview.sniff", return_value={url: "HLS"}) as sniff:
            self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, eid)))
        sniff.assert_called_once_with(None, page, None)
        self.assertEqual(self.execute("""SELECT extract(epoch FROM expires_at)::bigint
            FROM playback_line WHERE episode_id=%s""", (eid,)).fetchone(), (expires,))

    def test_path_taken_between_decode_and_publish(self):
        first, second = self.ids
        task = resolver.claim(self.db, first)
        def race(*args):
            self.execute("""INSERT INTO playback_line(episode_id,name,priority,manifest,quality)
                VALUES (%s,'另一集',1,'https://fixture.invalid/ci-res-a/1.mp4?token=new','MP4')""",
                (second,))
            return self.decode.return_value
        self.decode.side_effect = race
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertFalse(self.execute("SELECT 1 FROM playback_line WHERE episode_id=%s", (first,)).fetchone())
        self.assertFalse(self.execute("SELECT 1 FROM import_job WHERE source_id='ci-res-a'").fetchone())


if __name__ == "__main__":
    unittest.main()
