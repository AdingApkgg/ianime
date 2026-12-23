"""在完成迁移的测试库验证分集租约和原子发布，浏览器仅替代最末端的解码。"""
import os
from threading import Barrier
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psycopg
from psycopg.types.json import Jsonb

import resolve_worker as resolver
import webview


class HealthTest(unittest.TestCase):
    def test_workers_claim_different_episodes_in_parallel(self):
        queue = resolver.Queue(False)
        queue.health.rates = {}
        queue.ids.extend((1, 2))
        both = Barrier(2)

        def claim(db, eid, demand, rates):
            both.wait(timeout=2)
            return eid

        with patch("resolve_worker.claim", side_effect=claim), resolver.ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(queue.take, (None, None)), (1, 2))

    @patch("time.monotonic", return_value=5000)
    @patch("resolve_worker.pending", return_value=[])
    def test_empty_background_poll_is_shared_but_demand_does_not_wait(self, pending, clock):
        warm = resolver.Queue(False)
        warm.health.rates = {}
        demand = resolver.Queue(True, warm.health)
        for _ in range(6):
            self.assertIsNone(warm.take(None))
        self.assertEqual(pending.call_count, 1)
        self.assertIsNone(demand.take(None))
        self.assertEqual(pending.call_count, 2)
        clock.return_value += 4
        self.assertIsNone(warm.take(None))
        self.assertEqual(pending.call_count, 3)

    def test_single_snapshot_and_recent_successes(self):
        db = Mock()
        db.execute.return_value = [("older", 9, 10), ("newer", 0, 1)]
        health = resolver.Health()
        initial = health.snapshot(db)
        self.assertGreater(initial["older"], initial["newer"])
        for _ in range(15):
            health.record(SimpleNamespace(provider="newer"), [], True, "已发布")
        self.assertGreater(health.snapshot(db)["newer"], initial["older"])
        self.assertEqual(db.execute.call_count, 1)

    @patch("time.monotonic", return_value=5000)
    def test_shared_media_failures_expire_and_ignore_duplicates(self, clock):
        health = resolver.Health()
        host, url = "shared.invalid", "https://shared.invalid/1.mp4"
        def fail(eid, error="视频解码或跳转超时"):
            task = SimpleNamespace(provider=f"mirror-{eid}", cfg={"indexed_episode_id": eid})
            health.record(task, [{"failed_media": [(host, error)]}], False, error)
        fail(1)
        fail(1)
        fail(2)
        fail(3, "视频时长不符")
        self.assertTrue(health.allow_media(url))
        fail(3)
        self.assertFalse(health.allow_media(url))
        self.assertTrue(health.allow_media("https://other.invalid/1.mp4"))
        clock.return_value += 901
        self.assertTrue(health.allow_media(url))

    @patch.dict(os.environ, {"IANIME_EXCLUDE_MEDIA_HOSTS": "VIP.invalid, alt.invalid"})
    @patch("webview.decode", return_value={"height": 720, "frames": 30, "duration": 1200})
    @patch("webview.sniff")
    def test_excluded_media_preserves_other_roads_and_probe_budget(self, sniff, decode):
        health = resolver.Health()
        good = "https://public.vip.invalid/ok.m3u8"
        sniff.side_effect = [
            {"https://alt.invalid/bad.m3u8": "HLS"},
            {**{f"https://vip.invalid/{n}.m3u8": "HLS" for n in range(3)}, good: "HLS"}]
        cfg = {"site_hosts": ["site.invalid"], "series": {"homepage": "https://site.invalid"},
               "name": "站点"}
        ep = {"number": 1, "duration": 1200, "links": [
            ["甲", "https://site.invalid/a"], ["乙", "https://site.invalid/b"]]}
        report = []
        result = webview.resolve(None, cfg, {"useWebview": True}, [ep], report,
                                 episode_number=1, allow_media=health.allow_media)
        self.assertEqual(report[0]["error"], "媒体域名暂停验播")
        self.assertEqual(result[0]["lines"][0]["manifest"], good)
        decode.assert_called_once_with(None, good, "HLS", 1200, None)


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

    def test_directory_tls_pause_does_not_hide_existing_media(self):
        self.execute("""UPDATE provider_cursor SET last_error='SSLError',
            paused_until=now()+interval '10 minutes' WHERE provider='ci-res-a'""")
        task = resolver.claim(self.db, self.ids[0])
        self.assertEqual(task.provider, "ci-res-a")
        self.assertTrue(resolver.process(self.db, None, task))
        self.execute("UPDATE provider_cursor SET last_error='来源 HTTP 403' WHERE provider='ci-res-a'")
        self.assertEqual(resolver.claim(self.db, self.ids[1]).provider, "ci-res-b")

    def test_saved_results_override_provider_priority(self):
        self.execute("""UPDATE source_candidate SET last_error='视频解码或跳转超时'
            WHERE source_id='ci-res-a' AND episode_id=%s""", (self.ids[1],))
        self.execute("""UPDATE source_candidate SET resolved_at=now()
            WHERE source_id='ci-res-c' AND episode_id=%s""", (self.ids[1],))
        rates = resolver.Health().snapshot(self.db)
        self.assertEqual(resolver.claim(self.db, self.ids[0], rates=rates).provider, "ci-res-c")

    def test_rate_beats_attempt_count_but_not_known_episode_mismatch(self):
        rates = {"ci-res-a": .02, "ci-res-b": .6, "ci-res-c": .95}
        self.execute("""UPDATE source_candidate SET attempts=1
            WHERE source_id='ci-res-c' AND episode_id=ANY(%s)""", (self.ids,))
        first, second = self.ids
        retry = resolver.claim(self.db, first, rates=rates)
        self.assertEqual(retry.provider, "ci-res-c")
        resolver.failed(self.db, retry, ValueError("视频时长不符"))
        self.assertTrue(self.execute("""SELECT retry_at>=now()+interval '1 hour'
            FROM source_candidate WHERE id=%s""", (retry.id,)).fetchone()[0])
        self.execute("UPDATE source_candidate SET retry_at=now() WHERE id=%s", (retry.id,))
        self.assertEqual(resolver.claim(self.db, first, rates=rates).provider, "ci-res-b")
        self.assertEqual(resolver.claim(self.db, second, rates=rates).provider, "ci-res-c")

    def test_requested_episode_cannot_be_taken_from_stale_background_batch(self):
        first = self.ids[0]
        self.assertIn(first, resolver.pending(self.db, False))
        self.execute("""UPDATE source_candidate SET requested_at=now()
            WHERE episode_id=%s AND source_id='ci-res-c'""", (first,))
        self.assertNotIn(first, resolver.pending(self.db, False))
        self.assertIsNone(resolver.claim(self.db, first))
        self.assertEqual(resolver.claim(self.db, first, True).provider, "ci-res-c")

    def test_expired_link_skipped_before_decode_and_other_road_still_verified(self):
        first, second = self.ids
        expired = ["旧地址", "https://fixture.invalid/old.m3u8?expires=1000000000"]
        task = resolver.claim(self.db, first)
        task.episode["links"].insert(0, expired)
        self.assertTrue(resolver.process(self.db, None, task))
        self.decode.assert_called_once_with(None, task.episode["links"][1][1], "MP4", 1200, None)
        task = resolver.claim(self.db, second)
        task.episode["links"] = [expired]
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.decode.call_count, 1)
        self.assertEqual(self.execute("SELECT last_error FROM source_candidate WHERE id=%s",
                                     (task.id,)).fetchone(), ("临时线路已过期或即将过期",))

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
