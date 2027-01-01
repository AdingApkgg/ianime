"""在完成迁移的测试库验证分集租约和原子发布，浏览器仅替代最末端的解码。"""
import os
import socket
from threading import Barrier
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import psycopg
from psycopg.types.json import Jsonb

import resolve_worker as resolver
import public_net
import webview


class HealthTest(unittest.TestCase):
    def test_shared_segment_hosts_do_not_count_as_independent_lines(self):
        for a, b in (("1080p.huyall.com", "hd.kuktxu.com"), ("play.subokk.com", "play.xluuss.com")):
            self.assertTrue(resolver.same_media_host(a, f"https://{b}/1.m3u8"))
            self.assertTrue(resolver.same_media_host("cdn.invalid,"+b, f"https://{a}/2.m3u8"))
            self.assertFalse(resolver.same_media_host(a, "https://other.invalid/1.m3u8"))
        self.assertFalse(resolver.same_media_host("play.subokk.com", "https://hd.kuktxu.com/1.m3u8"))

    def test_background_cost_uses_recent_network_samples_only(self):
        health = resolver.Health()
        health.rates = {"fast": .95, "slow": .95, "broken": .1}
        with patch.object(resolver.time, "monotonic", return_value=1000):
            for provider, elapsed in (("fast", 3), ("slow", 22)):
                for _ in range(3):
                    health.record(SimpleNamespace(provider=provider), [], True, "已发布", elapsed=elapsed)
            task = SimpleNamespace(provider="slow")
            health.record(task, [], False, "视频时长不符", elapsed=32)
            rates = health.snapshot(None)
            self.assertEqual(health.background_rates(rates), rates)
            health.record(task, [], True, "已发布", elapsed=22)
            scores = health.background_rates(health.snapshot(None))
            self.assertGreater(scores["fast"], scores["slow"])
            self.assertGreater(scores["slow"], scores["broken"])
            self.assertGreater(health.snapshot(None)["slow"], health.snapshot(None)["fast"])
        with patch.object(resolver.time, "monotonic", return_value=1610):
            rates = health.snapshot(None)
            self.assertEqual(health.background_rates(rates), rates)
            health.record(task, [], True, "已发布", elapsed=2)
            self.assertEqual(health.latency["slow"], (1, 2, 1610))

    def test_modu_cold_probe_only_extends_background_single_link(self):
        for provider in ("modu", "dytt"):
            self.assertTrue(resolver.slow_probe(provider, None, "maccms", 1, False))
            self.assertFalse(resolver.slow_probe(provider, None, "maccms", 1, True))
            self.assertFalse(resolver.slow_probe(provider, None, "maccms", 2, False))
            self.assertFalse(resolver.slow_probe(provider, None, "kazumi", 1, False))
            self.assertFalse(resolver.slow_probe(provider, "分集编号待复核", "maccms", 1, False))
        self.assertFalse(resolver.slow_probe("lzizy", None, "maccms", 1, False))
        self.assertTrue(resolver.slow_probe("lzizy", "视频解码或跳转超时", "maccms", 1, False))

    @patch("public_net.threading.Thread")
    @patch("public_net.ThreadingHTTPServer")
    def test_resolver_tunnel_outlives_slow_probe(self, server, thread):
        tunnel = server.return_value.__enter__.return_value
        tunnel.server_port = 8080
        with public_net.public_network():
            self.assertEqual(tunnel.idle_timeout, 15)
        with public_net.public_network("http://127.0.0.1:8888"):
            self.assertEqual(tunnel.idle_timeout, 25)
        budget = public_net.CatalogBudget()
        with public_net.public_network(catalog=budget):
            self.assertIs(tunnel.catalog, budget)
            self.assertIsNone(tunnel.proxy_url)
            self.assertEqual(tunnel.idle_timeout, 75)
        with patch("webview.browser_session"), resolver.browser_session():
            self.assertIsNone(tunnel.catalog)
            self.assertGreater(tunnel.idle_timeout, 34)

    @patch("resolve_worker.process")
    def test_simultaneous_claims_release_only_the_unused_lease(self, process):
        queue = resolver.Queue(False)
        links = [["hls","https://shared.invalid/a.m3u8"]]
        task = SimpleNamespace(provider="modu",episode=dict(links=links),id=7,lease="mine",revision="v1")
        db = Mock()
        with queue.health.probing("modu",links), queue.health.probing("modu",links):
            self.assertFalse(resolver.run_claimed(db, None, queue, task))
            process.assert_not_called()
            sql, args = db.execute.call_args.args
            self.assertEqual(args, (7,"mine","v1"))
            self.assertNotIn("attempts",sql)
            self.assertNotIn("retry_at",sql)
            self.assertEqual(queue.health.busy_media["shared.invalid"],2)
            self.assertTrue(resolver.run_claimed(db,None,resolver.Queue(True,queue.health),task))
            process.assert_called_once()
        self.assertTrue(resolver.run_claimed(db,None,queue,task))
        self.assertFalse(queue.health.busy_media)

    def test_slow_shared_host_yields_only_background_claims(self):
        health = resolver.Health()
        links = [["hls","https://Shared.invalid/a.m3u8"]]
        with health.probing("modu",links):
            self.assertNotIn("shared.invalid",health.paused_hosts(background=True))
            with self.assertRaises(RuntimeError), health.probing("modu",links):
                self.assertIn("shared.invalid",health.paused_hosts(background=True))
                self.assertNotIn("shared.invalid",health.paused_hosts())
                self.assertTrue(health.allow_media(links[0][1]))
                raise RuntimeError("模拟中断")
            self.assertNotIn("shared.invalid",health.paused_hosts(background=True))
        self.assertFalse(health.busy_media)

    def test_slow_movie_host_has_two_background_slots(self):
        health = resolver.Health()
        links = [["dyttm3u8", "https://edge.invalid/1.m3u8"]]
        with health.probing("dytt",links) as a, health.probing("dytt",links) as b:
            self.assertTrue(a and b)
            self.assertIn("edge.invalid", health.paused_hosts(background=True))
            with health.probing("dytt",links) as third:
                self.assertFalse(third)
            with health.probing("dytt",links,demand=True) as demand:
                self.assertTrue(demand)
        self.assertFalse(health.busy_media)

    @patch("builtins.print")
    @patch("resolve_worker.failed")
    @patch("webview.isolated")
    def test_only_final_mismatch_logs_safe_seconds(self, isolated, failed, log):
        task = SimpleNamespace(cfg={"id": "test", "indexed_episode_id": 1}, provider="test",
                               episode={"number": 7, "duration": 660, "links": [
                                   ["道路", "https://fixture.invalid/clip.mp4?token=secret"]]},
                               rule={}, avoid=None)
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        page = isolated.return_value.__enter__.return_value
        for state, reason, fields in (
                ({"duration": 385.12389}, "视频时长不符", ("actual_s=385.124", "expected_s=660.000")),
                ({"duration": float("inf")}, "视频时长不符", ()),
                (None, "跨站播放或视频解码失败", ())):
            page.evaluate.side_effect = [None, state]
            self.assertFalse(resolver.process(db, None, task))
            self.assertEqual(resolver.worker.reason(failed.call_args.args[-1]), reason)
            log.assert_called_once_with("test", 7, reason, *fields, flush=True)
            log.reset_mock()

    @patch.dict(public_net._unresolved, {}, clear=True)
    @patch("time.monotonic", return_value=1000)
    @patch("socket.getaddrinfo")
    def test_dns_absence_skips_only_the_missing_host_for_five_minutes(self, lookup, clock):
        health = resolver.Health()
        health.rates = {"test": .8}
        lookup.side_effect = socket.gaierror(socket.EAI_NONAME, "missing")
        with self.assertRaises(socket.gaierror):
            public_net.connect("offline.invalid")
        self.assertIn("offline.invalid", health.paused_hosts())
        self.assertFalse(health.allow_media("https://offline.invalid/a.mp4"))
        self.assertTrue(health.allow_media("https://live.invalid/a.mp4"))
        health.record(SimpleNamespace(provider="test"), [
            {"failed_media": [("offline.invalid", "跨站播放或视频解码失败")]}], False, "跨站播放或视频解码失败")
        self.assertEqual(health.rates["test"], .8)
        lookup.side_effect = socket.gaierror(socket.EAI_AGAIN, "temporary")
        with self.assertRaises(socket.gaierror):
            public_net.connect("live.invalid")
        self.assertNotIn("live.invalid", health.paused_hosts())
        clock.return_value += 300
        self.assertTrue(health.allow_media("https://offline.invalid/a.mp4"))

    def test_background_favors_idle_stations_without_delaying_demand(self):
        warm = resolver.Queue(False)
        demand = resolver.Queue(True, warm.health)
        warm.health.rates = {"busy": .9, "idle": .8, "unhealthy": .2}
        warm.ids.append(1)
        demand.ids.append(2)
        with patch("resolve_worker.claim", side_effect=lambda db, eid, demand, rates, **kw: rates):
            with self.assertRaises(RuntimeError), warm.health.probing("busy"):
                rates = warm.take(None)
                self.assertLess(rates["busy"], rates["idle"])
                self.assertGreater(rates["busy"], rates["unhealthy"])
                self.assertEqual(demand.take(None)["busy"], .9)
                raise RuntimeError("浏览器连接中断")
        self.assertEqual(warm.health.background_rates(warm.health.rates), warm.health.rates)

    def test_preferred_road_is_bound_to_source_and_never_resolves_ambiguous_links(self):
        health = resolver.Health()
        task = SimpleNamespace(cfg={"id": "a"}, episode={"links": [
            ["首选", "1"], ["别名", "1"], ["备选", "2"], ["歧义", "1"], ["歧义", "3"]]})
        health.record(task, [{"road": "备选"}], True, "已发布")
        self.assertEqual(health.prepare(task)["links"], [["备选", "2"], ["首选", "1"]])
        task.cfg["id"] = "b"
        self.assertEqual(health.prepare(task)["links"], [["首选", "1"], ["备选", "2"]])
        health.record(task, [{"road": "别名"}], True, "已发布")
        self.assertEqual(health.prepare(task)["links"], [["首选", "1"], ["备选", "2"]])

    def test_workers_claim_different_episodes_in_parallel(self):
        queue = resolver.Queue(False)
        queue.health.rates = {}
        queue.ids.extend((1, 2))
        both = Barrier(2)

        def claim(db, eid, demand, rates, **kw):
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
        before = health.rates.copy()
        health.record(SimpleNamespace(provider="newer"), [], False, "媒体域名暂停验播")
        self.assertEqual(health.rates, before)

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


class QueuePlanTest(unittest.TestCase):
    def test_serial_plan_is_local_to_background_batch(self):
        # 在实际批次查询的位置读取会话设置，检查提交及外层事务边界。
        probe = """SELECT current_setting('max_parallel_workers_per_gather')::int
                   WHERE %s::text[] IS NOT NULL AND %s::jsonb IS NOT NULL"""
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as db, \
                patch.object(resolver, "BACKGROUND_BATCH", probe):
            db.execute("SET max_parallel_workers_per_gather=2")
            self.assertEqual(resolver.pending(db, False), [0])
            self.assertEqual(db.execute("SHOW max_parallel_workers_per_gather").fetchone(), ("2",))
            with db.transaction():
                self.assertEqual(resolver.pending(db, False), [2])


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
                host = "fixture.invalid" if not priority else f"{source}.invalid"
                url = f"https://{host}/{source}/{number}.mp4?token=abc"
                desc = {"links": [["mp4", url]], "priority": priority, "rule": {}, "hosts": []}
                self.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
                    VALUES (%s,%s,'v1',%s)""", (source, eid, Jsonb(desc)))
        decoder = patch("webview.decode", return_value={"height": 720, "frames": 30, "duration": 1200})
        self.decode = decoder.start()
        self.addCleanup(decoder.stop)

    def test_batch_matches_single_episode_check_for_legacy_alias_and_refresh(self):
        first, second = self.ids
        self.execute("""INSERT INTO anime_source(id,name,kind,slug,enabled,interval_minutes,rule_name)
            VALUES ('ci-legacy','legacy','maccms','ci-resolver',true,30,'CI-RES-A')""")
        for eid, providers in ((first, ("ci-res-a", "ci-legacy")), (second, ("ci-res-a", "ci-res-b"))):
            for sid in providers:
                self.execute("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                    VALUES (%s,%s,%s,1,%s,'MP4')""", (eid, sid, sid, f"https://{sid}.invalid/{eid}/{sid}"))

        def check():
            batch = [eid for eid in resolver.pending(self.db, False) if eid in self.ids]
            singles = self.execute("SELECT DISTINCT e.id " + resolver.ELIGIBLE + resolver.FREE +
                                   resolver.BACKGROUND + " AND e.id=ANY(%s)", (self.ids,))
            self.assertCountEqual(batch, [r[0] for r in singles])
            return batch

        self.assertEqual(check(), [first])
        self.execute("""UPDATE playback_line SET expires_at=now()+interval '10 minutes'
            WHERE episode_id=%s AND provider='ci-res-a'""", (second,))
        self.assertEqual(check(), [second, first])
        self.execute("UPDATE playback_line SET enabled=false WHERE episode_id=%s", (first,))
        self.execute("""UPDATE source_candidate SET retry_at=now()+interval '1 hour'
            WHERE episode_id=%s AND source_id<>'ci-res-a'""", (first,))
        self.assertEqual(check(), [second])
        self.assertEqual(resolver.claim(self.db, second).provider, "ci-res-a")
        self.assertEqual(check(), [])

    def test_mismatch_backoff_increases_only_after_repeated_failure(self):
        first = self.ids[0]
        self.execute("UPDATE anime_source SET enabled=false WHERE id IN ('ci-res-b','ci-res-c')")
        self.execute("UPDATE source_candidate SET attempts=2,last_error='视频解码或跳转超时' WHERE episode_id=%s", (first,))
        self.decode.side_effect = ValueError("视频时长不符")
        for delay in (60, 360, 1440):
            task = resolver.claim(self.db, first)
            self.assertFalse(resolver.process(self.db, None, task))
            self.assertIsNone(resolver.claim(self.db, first))
            self.assertEqual(self.execute("""SELECT retry_at=now()+interval '1 minute'*%s
                FROM source_candidate WHERE id=%s""", (delay, task.id)).fetchone(), (True,))
            self.execute("UPDATE source_candidate SET retry_at=now() WHERE id=%s", (task.id,))
        self.execute("""UPDATE source_candidate SET revision='v2',attempts=0,last_error=NULL
            WHERE id=%s""", (task.id,))
        self.decode.side_effect = None
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, first)))

    @patch("webview.sniff")
    def test_distinct_players_share_failed_probe_but_new_signature_is_checked(self, sniff):
        url = "https://fixture.invalid/1.m3u8?token=first"
        other = "https://fixture.invalid/1.m3u8?token=second"
        for i, eid in enumerate(self.ids):
            task = resolver.claim(self.db, eid)
            task.cfg["site_hosts"] = ["fixture.invalid"]
            task.rule["useWebview"] = True
            task.episode["links"] = [["甲", "https://fixture.invalid/p1"],
                                     ["别名", "https://fixture.invalid/p1"],
                                     ["乙", "https://fixture.invalid/p2"]]
            sniff.return_value = {url: "HLS"}
            self.decode.side_effect = [ValueError("视频时长不符"), self.decode.return_value]
            if i:
                sniff.side_effect = [{url: "HLS"}, {url: "HLS", other: "HLS"}]
            self.assertEqual(resolver.process(self.db, None, task), bool(i))
            self.assertEqual(sniff.call_count, 2)
            self.assertEqual(self.decode.call_count, 1+i)
            if not i:
                self.assertEqual(self.execute("SELECT last_error FROM source_candidate WHERE id=%s",
                                              (task.id,)).fetchone(), ("视频时长不符",))
            else:
                self.decode.assert_called_with(None, other, "HLS", 1200, None)
            self.decode.reset_mock()
            sniff.reset_mock()

    @patch("webview.sniff")
    def test_duplicate_media_keeps_its_own_failure(self, sniff):
        task = resolver.claim(self.db, self.ids[0])
        task.cfg["site_hosts"] = ["fixture.invalid"]
        task.rule["useWebview"] = True
        task.episode["links"] = [["甲", "https://fixture.invalid/a"], ["乙", "https://fixture.invalid/b"]]
        u1, u2 = "https://fixture.invalid/1.m3u8", "https://fixture.invalid/2.m3u8"
        sniff.side_effect = [{u1:"HLS", u2:"HLS"}, {u1:"HLS"}]
        self.decode.side_effect = [ValueError("视频解码或跳转超时"), ValueError("视频时长不符")]
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.decode.call_count, 2)
        self.assertEqual(self.execute("SELECT last_error FROM source_candidate WHERE id=%s",
                                      (task.id,)).fetchone(), ("视频解码或跳转超时",))

    def _reordered(self, subject=2166):
        self.execute("UPDATE series SET slug=%s WHERE id=%s", (f"bgm-{subject}", self.series))
        self.execute("UPDATE anime_source SET slug=%s WHERE slug='ci-resolver'", (f"bgm-{subject}",))

    def test_unreviewed_orders_cannot_enter_either_queue_or_commit(self):
        first, second = self.ids
        earlier = resolver.claim(self.db, first)
        self._reordered()
        self.execute("UPDATE source_candidate SET requested_at=now() WHERE episode_id=%s", (second,))
        self.assertNotIn(second, resolver.pending(self.db, True))
        self.assertNotIn(second, resolver.pending(self.db, False))
        self.assertIsNone(resolver.claim(self.db, second))
        self.assertFalse(resolver.finish(self.db, earlier, {}, {}))
        self.assertEqual(self.execute("SELECT lease_id FROM source_candidate WHERE id=%s",
                                      (earlier.id,)).fetchone(), (None,))
        self.assertEqual(self.execute("SELECT count(*) FROM playback_line WHERE episode_id=ANY(%s)",
                                      (self.ids,)).fetchone(), (0,))

    def test_source_needs_its_own_matching_chapter_and_edition(self):
        self._reordered(40388)
        eid = self.ids[0]
        def mark(subject, ep, chapter):
            desc = dict(chapter=dict(subject=subject, ep=ep, chapter=123),
                        edition=dict(chapter=chapter, signature='c'*64), source_numbers=dict(hls=2))
            self.execute("""UPDATE source_candidate SET descriptor=descriptor || %s
                WHERE episode_id=%s AND source_id='ci-res-b'""", (Jsonb(desc), eid))
        for wrong in [(899,1,123), (40388,2,123), (40388,1,456)]:
            mark(*wrong)
            self.assertIsNone(resolver.claim(self.db, eid))
        mark(40388,1,123)
        self.assertIn(eid, resolver.pending(self.db, False))
        self.assertEqual(resolver.claim(self.db, eid).provider, "ci-res-b")

    def test_only_existing_temporary_media_can_renew_without_an_edition(self):
        self._reordered()
        eid = self.ids[0]
        path = 'https://fixture.invalid/ci-res-a/1.mp4'
        self.execute("""INSERT INTO playback_line(episode_id,provider,name,manifest,quality,priority,expires_at)
            VALUES (%s,'ci-res-a','原名',%s,'MP4',1,now()+interval '1 minute')""",
            (eid, path+'?token=before'))
        task = resolver.claim(self.db, eid)
        self.assertEqual(task.provider, 'ci-res-a')
        for url in (path.replace('1.mp4','2.mp4')+'?token=abc', path+'?ep=2', path):
            with self.assertRaisesRegex(ValueError, '分集编号待复核'):
                cfg = dict(task.cfg)
                resolver.expiry(cfg, url)
                resolver.renewal_name(self.db, cfg, [dict(quality='MP4',manifest=url)])
        self.assertTrue(resolver.process(self.db, None, task))
        self.assertEqual(self.execute("""SELECT name,manifest,expires_at>now()+interval '15 minutes'
            FROM playback_line WHERE episode_id=%s""", (eid,)).fetchall(),
            [('原名', path+'?token=abc', True)])
        self.assertIsNone(resolver.claim(self.db, eid))

    def test_expiring_line_does_not_grant_another_episode_or_source_a_pass(self):
        self._reordered(899)
        first, second = self.ids
        self.execute("""INSERT INTO playback_line(episode_id,provider,name,manifest,quality,priority,expires_at)
            VALUES (%s,'ci-res-b','限时','https://fixture.invalid/1.mp4?ep=1','MP4',1,now())""", (first,))
        self.assertIn(first, resolver.pending(self.db, False))
        self.assertIsNone(resolver.claim(self.db, second))
        cid, = self.execute("""SELECT id FROM source_candidate WHERE episode_id=%s
            AND source_id='ci-res-a'""", (first,)).fetchone()
        self.assertIsNone(resolver.claim(self.db, first, candidate_id=cid))
        task = resolver.claim(self.db, first)
        self.assertEqual(task.provider, 'ci-res-b')
        self.execute("UPDATE playback_line SET enabled=false WHERE episode_id=%s", (first,))
        self.assertFalse(resolver.finish(self.db, task, {}, {}))
        self.assertIsNone(resolver.claim(self.db, first))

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

    def test_sole_region_limited_line_gets_backup_before_other_fresh_work(self):
        first, second = self.ids
        def pending():
            return [eid for eid in resolver.pending(self.db, False) if eid in self.ids]
        self.assertEqual(pending(), [first, second])
        self.execute("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
            VALUES (%s,'ci-res-a','a',1,'https://svip.jijiplay14.com/test.m3u8','HLS')""", (second,))
        self.assertEqual(pending(), [second, first])
        self.execute("UPDATE source_candidate SET attempts=1 WHERE episode_id=%s", (second,))
        self.assertEqual(pending(), [first, second])

    def test_two_region_limited_lines_need_an_independent_backup(self):
        first, second = self.ids
        for eid, hosts in zip(self.ids, (resolver.REGIONAL[:2], resolver.REGIONAL[2:4])):
            for sid, host in zip(("ci-res-a", "ci-res-b"), hosts):
                self.execute("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                    VALUES (%s,%s,%s,1,%s,'HLS')""", (eid, sid, sid, f"https://{host}/{eid}.m3u8"))
        self.assertIn(first, resolver.pending(self.db, False))
        task = resolver.claim(self.db, first)
        self.assertEqual(set(task.avoid.split(",")), set(resolver.REGIONAL[:2]))
        self.assertTrue(resolver.process(self.db, None, task))
        self.assertNotIn(first, resolver.pending(self.db, False))
        self.assertIsNone(resolver.claim(self.db, first))
        self.assertEqual(self.execute("SELECT count(*) FROM playback_line WHERE episode_id=%s", (first,)).fetchone()[0], 3)
        task = resolver.claim(self.db, second)
        task.episode["links"] = [[str(i), f"https://{host}/duplicate.mp4"]
                                 for i, host in enumerate(resolver.REGIONAL[2:4])]
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.decode.call_count, 1)

    def test_background_does_not_claim_paused_hosts_or_charge_attempts(self):
        first = self.ids[0]
        paused = {"fixture.invalid", "ci-res-b.invalid", "ci-res-c.invalid"}
        self.assertNotIn(first, resolver.pending(self.db, False, paused_hosts=paused))
        self.assertIsNone(resolver.claim(self.db, first, paused_hosts=paused))
        self.assertEqual(self.execute("""SELECT sum(attempts),count(lease_id) FROM source_candidate
            WHERE episode_id=%s""", (first,)).fetchone(), (0, 0))
        paused.remove("ci-res-c.invalid")
        self.assertIn(first, resolver.pending(self.db, False, paused_hosts=paused))
        self.assertEqual(resolver.claim(self.db, first, paused_hosts=paused).provider, "ci-res-c")

    def test_single_paused_direct_link_loses_to_live_alternative(self):
        first, second = self.ids
        rates = {"ci-res-a": .95, "ci-res-b": .65, "ci-res-c": .25}
        paused = {"fixture.invalid"}
        self.assertEqual(resolver.claim(self.db, first, rates=rates, paused_hosts=paused).provider, "ci-res-b")
        self.execute("""UPDATE source_candidate SET descriptor=jsonb_set(descriptor,'{links}',
            (descriptor->'links') || '[["backup","https://other.invalid/stream.m3u8"]]'::jsonb)
            WHERE source_id='ci-res-a' AND episode_id=%s""", (second,))
        self.assertEqual(resolver.claim(self.db, second, rates=rates, paused_hosts=paused).provider, "ci-res-a")

    def test_duration_penalty_scoped_to_binding_and_requires_two_other_episodes(self):
        first, second = self.ids
        rates = {"ci-res-a": .95, "ci-res-b": .65, "ci-res-c": .25}
        self.execute("""UPDATE source_candidate SET last_error='视频时长不符'
            WHERE source_id='ci-res-a' AND episode_id=%s""", (second,))
        with self.db.transaction(force_rollback=True):
            self.assertEqual(resolver.claim(self.db, first, rates=rates).provider, "ci-res-a")
        other, = self.execute("""INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,
            thumbnail,duration_seconds,published)
            VALUES (%s,'3',3,'3','3','简介','poster',1200,true) RETURNING id""", (self.series,)).fetchone()
        self.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor,last_error)
            VALUES ('ci-res-a',%s,'v1','{}','视频时长不符')""", (other,))
        with self.db.transaction(force_rollback=True):
            self.assertEqual(resolver.claim(self.db, first, rates=rates).provider, "ci-res-b")
        self.execute("UPDATE source_candidate SET active=false WHERE episode_id=%s AND source_id<>'ci-res-a'", (first,))
        self.assertEqual(resolver.claim(self.db, first, rates=rates).provider, "ci-res-a")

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

    @patch("webview.sniff")
    def test_second_line_skips_duplicate_hosts_before_probe_budget(self, sniff):
        first, second = self.ids
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, first)))
        task = resolver.claim(self.db, first)
        task.cfg["site_hosts"] = ["fixture.invalid"]
        task.rule["useWebview"] = True
        task.episode["links"] = [["播放器", "https://fixture.invalid/player"]]
        other = "https://different.invalid/independent.m3u8"
        sniff.return_value = {**{f"https://fixture.invalid/{n}.m3u8": "HLS" for n in range(4)}, other: "HLS"}
        self.decode.reset_mock()
        self.assertTrue(resolver.process(self.db, None, task))
        self.decode.assert_called_once_with(None, other, "HLS", 1200, None)
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, second)))
        self.assertIsNone(resolver.claim(self.db, first))

    def test_same_site_film_alias_never_spends_a_decode(self):
        eid, other = self.ids
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, eid)))
        self.assertTrue(resolver.process(self.db, None, resolver.claim(self.db, other)))
        self.execute("UPDATE anime_source SET rule_name='ci-res-a-film' WHERE id='ci-res-b'")
        self.assertEqual(resolver.claim(self.db, other).provider, "ci-res-c")
        self.execute("""UPDATE source_candidate SET retry_at=now()+interval '1 hour'
            WHERE episode_id=%s AND source_id='ci-res-c'""", (eid,))
        self.decode.reset_mock()
        task = resolver.claim(self.db, eid)
        self.assertFalse(resolver.process(self.db, None, task))
        self.decode.assert_not_called()
        self.assertEqual(self.execute("""SELECT last_error,retry_at>=now()+interval '1 hour'
            FROM source_candidate WHERE id=%s""", (task.id,)).fetchone(),
            ("与已有线路共用来源或媒体主机", True))
        self.assertIsNone(resolver.claim(self.db, eid))

    def test_host_rechecked_at_publish_and_previous_lines_remain_renewable(self):
        first = self.ids[0]
        task = resolver.claim(self.db, first)
        self.execute("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
            VALUES (%s,'ci-res-b','旧线',1,'https://fixture.invalid/legacy.mp4','MP4')""", (first,))
        self.assertFalse(resolver.process(self.db, None, task))
        self.assertEqual(self.execute("SELECT name FROM playable_line WHERE episode_id=%s",
                                      (first,)).fetchall(), [("旧线",)])
        self.execute("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality,expires_at)
            VALUES (%s,'ci-res-c','旧备线',2,'https://fixture.invalid/older.mp4','MP4',
                    now()+interval '10 minutes')""", (first,))
        renewal = resolver.claim(self.db, first)
        self.assertEqual(renewal.provider, "ci-res-c")
        renewal.episode["links"] = [["旧备线", "https://fixture.invalid/older.mp4"]]
        self.assertTrue(resolver.process(self.db, None, renewal))
        self.assertEqual(self.execute("SELECT count(*) FROM playable_line WHERE episode_id=%s",
                                      (first,)).fetchone(), (2,))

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

    @patch("webview.sniff")
    def test_refresh_via_another_player_reuses_enabled_line_and_new_evidence(self, sniff):
        first, second = self.ids
        health = resolver.Health()
        url = "https://media.invalid/shared.m3u8?token=original"
        sniff.side_effect = [{url: "HLS"}, {"https://media.invalid/two.m3u8": "HLS"},
                             {url: "HLS"}, {url: "HLS"}]

        def claim(eid):
            task = resolver.claim(self.db, eid)
            self.assertEqual(task.cfg["id"], "ci-res-a")
            task.cfg["site_hosts"] = ["fixture.invalid"]
            task.rule["useWebview"] = True
            roads = ("甲", "乙") if eid == first else ("乙",)
            task.episode["links"] = [[road, f"https://fixture.invalid/{eid}/{i}"]
                                     for i, road in enumerate(roads)]
            return task

        def refresh():
            self.execute("""UPDATE playback_line SET expires_at=now()+interval '10 minutes'
                WHERE episode_id=%s""", (first,))
            self.execute("UPDATE source_candidate SET retry_at=now() WHERE episode_id=%s", (first,))
            return claim(first)

        self.assertTrue(resolver.process(self.db, None, claim(first), health))
        line_id, name = self.execute("SELECT id,name FROM playback_line WHERE episode_id=%s", (first,)).fetchone()
        self.assertTrue(name.endswith("甲"))
        self.assertTrue(resolver.process(self.db, None, claim(second), health))
        self.decode.return_value["height"] = 1080
        self.assertTrue(resolver.process(self.db, None, refresh(), health))
        sniff.assert_called_with(None, f"https://fixture.invalid/{first}/1", None)
        self.assertEqual(self.execute("""SELECT id,name,manifest,enabled,available,
            expires_at>now()+interval '15 minutes' FROM playback_line WHERE episode_id=%s""",
            (first,)).fetchall(), [(line_id, name, url, True, True, True)])
        probes, = self.execute("SELECT playback_probe FROM anime_source WHERE id='ci-res-a'").fetchone()
        self.assertEqual([(p["episode"], p["height"]) for p in probes], [(1, 1080), (2, 720)])
        task = refresh()
        self.execute("UPDATE playback_line SET enabled=false,available=false WHERE id=%s", (line_id,))
        self.assertFalse(resolver.process(self.db, None, task, health))
        self.assertEqual(self.execute("SELECT id,enabled,available FROM playback_line WHERE episode_id=%s",
                                      (first,)).fetchall(), [(line_id, False, False)])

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
