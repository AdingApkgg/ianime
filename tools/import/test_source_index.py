"""生产路径使用同样的分页事务。测试结束后回滚，不依赖外网。"""
from contextlib import nullcontext
from dataclasses import replace
import os
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import psycopg

import episode_match
import identity
import kazumi
import provider_feed as feed
import public_net
import source_index as sync
from chapter_editions import Cut, Entry, digest


class RoutingTest(unittest.TestCase):
    @patch.dict(os.environ, IANIME_FEED_PROXY_FOR="")
    @patch("kazumi.time.sleep")
    def test_baidu_direct_catalog_recovers_one_read_timeout(self, sleep):
        cfg = next(p for p in feed.load_providers() if p["id"] == "bdzy")
        args = SimpleNamespace(pages=1, spool=None, rules=None, details=0, revisit_unmatched=False)
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [(True,), (False, None)] * 4
        def scan(*_):
            page = feed.fetch_page(cfg, 1, hours=2)
            self.assertEqual((page.page, page.raw_count), (1, 0))
            return 0
        with patch("source_index.connect", return_value=nullcontext(db)), \
             patch("source_index.public_network", return_value=nullcontext(("local", {}))) as network, \
             patch("source_index.scan", side_effect=scan), patch("source_index.reconcile", return_value=0) as reconcile, \
             patch("kazumi.requests.request", side_effect=AssertionError("普通请求不应接管百度目录")), \
             patch("kazumi.requests.Session") as factory:
            session = factory.return_value.__enter__.return_value
            response = MagicMock()
            body = response.__enter__.return_value
            body.status_code = 200
            body.raw.read.return_value = b'{"code":1,"page":1,"pagecount":0,"list":[]}'
            timeout = kazumi.requests.ReadTimeout()
            session.request.side_effect = [timeout, response]
            sync.collect(cfg, {}, {}, args)
            network.assert_called_once()
            self.assertEqual(network.call_args.args, (None,))
            self.assertIsInstance(network.call_args.kwargs["catalog"], public_net.CatalogBudget)
            self.assertFalse(session.trust_env)
            self.assertEqual(session.request.call_count, 2)
            first, second = session.request.call_args_list
            self.assertEqual(first.args, second.args)
            self.assertEqual({k: v for k, v in first.kwargs.items() if k != "timeout"},
                             {k: v for k, v in second.kwargs.items() if k != "timeout"})
            self.assertEqual(first.kwargs["params"], {"ac": "detail", "pg": 1, "t": 30, "h": 2})
            for call in (first, second):
                connect, read = call.kwargs["timeout"]
                self.assertEqual(connect, 20)
                self.assertTrue(60 < read <= 70)
            budget = network.call_args.kwargs["catalog"]
            self.assertEqual(budget.attempts, 2)
            self.assertIsNotNone(budget.headers_ms)
            self.assertEqual(first.kwargs["proxies"], {"https": "local"})
            reconcile.assert_called_once()
            self.assertIsNone(kazumi.site_proxy.get())
            self.assertIsNone(kazumi._catalog_session.get())
            for status in (429, 503):
                body.status_code = status
                session.request.side_effect = [response]
                sync.collect(cfg, {}, {}, args)
                self.assertEqual(db.execute.call_args.args[1], (True, f"来源 HTTP {status}", 60, "bdzy"))
            session.request.side_effect = [timeout, timeout]
            sync.collect(cfg, {}, {}, args)
            self.assertEqual(db.execute.call_args.args[1], (False, "ReadTimeout", 10, "bdzy"))
            self.assertIsNone(network.call_args.kwargs["catalog"].headers_ms)
            self.assertEqual(session.request.call_count, 6)
            self.assertEqual(sleep.call_count, 2)
            reconcile.assert_called_once()

    @patch("kazumi.time.sleep")
    @patch("public_net.time.monotonic")
    @patch("kazumi.requests.Session")
    def test_slow_catalog_budget_includes_retries_and_resets_per_page(self, factory, now, sleep):
        session = factory.return_value.__enter__.return_value
        now.return_value = 100
        budget = public_net.CatalogBudget()
        def respond(*args, **kwargs):
            now.return_value += 43
            if session.request.call_count == 1:
                raise kazumi.requests.ConnectionError()
            response = MagicMock()
            response.__enter__.return_value.status_code = 200
            response.__enter__.return_value.raw.read.return_value = b"ok"
            return response
        session.request.side_effect = respond
        def fetch(page):
            return kazumi.fetch("https://feed.test/", ["feed.test"], proxy="local",
                                params={"pg": page, "t": 30, "h": 2})
        with kazumi.catalog_session(budget):
            with self.assertRaises(kazumi.requests.ReadTimeout):
                fetch(1)  # 即使有完整响应，超过整页期限也不交给上层。
            self.assertEqual(budget.last_ms, 86000)
            self.assertEqual((budget.attempts, budget.headers_ms), (2, 86000))
            self.assertIsNone(budget.started)
            self.assertEqual(fetch(2), "ok")
            self.assertEqual(budget.last_ms, 43000)
            self.assertEqual((budget.attempts, budget.headers_ms), (1, 43000))
            self.assertIsNone(budget.started)
        self.assertEqual([c.kwargs["timeout"] for c in session.request.call_args_list],
                         [(20, 70), (20, 27), (20, 70)])
        self.assertEqual([c.kwargs["params"]["pg"] for c in session.request.call_args_list], [1, 1, 2])
        sleep.assert_called_once_with(1.2)
        self.assertIsNone(kazumi._catalog_session.get())

    @patch("kazumi.time.sleep")
    @patch("public_net.time.monotonic")
    @patch("kazumi.requests.Session")
    def test_slow_catalog_does_not_restart_after_a_full_timeout(self, factory, now, sleep):
        session = factory.return_value.__enter__.return_value
        now.return_value = 0
        def timeout(*args, **kwargs):
            now.return_value = 61
            raise kazumi.requests.ReadTimeout()
        session.request.side_effect = timeout
        with kazumi.catalog_session(public_net.CatalogBudget()):
            with self.assertRaises(kazumi.requests.ReadTimeout):
                kazumi.fetch("https://feed.test/", ["feed.test"], proxy="local")
        session.request.assert_called_once()
        sleep.assert_not_called()

    @patch("public_net.time.monotonic")
    @patch("public_net.select.select")
    @patch("public_net.connect")
    def test_slow_catalog_tunnel_stops_trickling_response_at_page_deadline(self, connect, select, now):
        budget = public_net.CatalogBudget()
        tunnel = MagicMock()
        tunnel.server = SimpleNamespace(auth="test", proxy_url=None, segment_entry=None,
                                        age_player=False, idle_timeout=75, catalog=budget)
        tunnel.headers = {"Proxy-Authorization": "test"}
        tunnel.path = "feed.test:443"
        peer = connect.return_value
        peer.recv.return_value = b"x"
        now.return_value = 0
        def readable(peers, _, errors, wait):
            self.assertEqual(wait, {0: 70, 42: 28, 69: 1}[now.return_value])
            now.return_value = {0: 42, 42: 69, 69: 70}[now.return_value]
            return [peer], [], []
        select.side_effect = readable
        with budget.page():
            public_net.Tunnel.do_CONNECT(tunnel)
        self.assertEqual(select.call_count, 3)
        self.assertEqual(budget.last_ms, 70000)
        self.assertIsNone(budget.started)

    @patch.dict(os.environ, IANIME_FEED_PROXY_FOR="")
    def test_direct_retry_is_opt_in_and_does_not_affect_spool(self):
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [(True,), (False, None)] * 2
        args = SimpleNamespace(pages=1, spool=None, rules=None, details=0, revisit_unmatched=False)
        with patch("source_index.connect", return_value=nullcontext(db)), \
             patch("source_index.public_network", return_value=nullcontext(("local", {}))) as network, \
             patch("source_index.scan", return_value=0), patch("source_index.reconcile", return_value=0), \
             patch("kazumi.catalog_session") as session:
            sync.collect(dict(id="sample", kind="maccms"), {}, {}, args)
            args.spool = "offline"
            sync.collect(dict(id="bdzy", kind="maccms", catalog_retry=True), {}, {}, args)
            for call in network.call_args_list:
                self.assertFalse(call.kwargs["catalog"])
            session.assert_not_called()

    def test_compatible_single_requires_an_explicit_subject(self):
        with patch("sys.argv", ["source_index.py", "--compatible-single"]), patch("sys.stderr"), \
             patch("source_index.connect") as connect, self.assertRaises(SystemExit) as error:
            sync.main()
        self.assertEqual(error.exception.code, 2)
        connect.assert_not_called()

    @patch.dict(os.environ, IANIME_FEED_PROXY="http://127.0.0.1:20171", IANIME_FEED_PROXY_FOR="suoni, modu")
    def test_only_named_catalogs_use_feed_proxy(self):
        for pid in ("suoni", "modu-film"):
            self.assertEqual(sync.feed_proxy(dict(kind="maccms", id=pid)), os.environ["IANIME_FEED_PROXY"])
        self.assertIsNone(sync.feed_proxy(dict(kind="html", id="modu")))
        self.assertIsNone(sync.feed_proxy(dict(kind="maccms", id="suoni2")))

    def test_no_private_destinations_via_proxy(self):
        with patch("public_net.upstream") as upstream, self.assertRaises(OSError):
            public_net.connect("127.0.0.1", "http://127.0.0.1:20171")
        upstream.assert_not_called()


class SingleEpisodeTest(unittest.TestCase):
    def test_shuffled_short_episodes_require_reviewed_title_and_same_link(self):
        cfg = dict(id="lzizy", kind="maccms")
        row = dict(id=37460, max_episode=1787,
                   series=dict(year=1979, anilist_id=2471, title="哆啦A梦 大山版", slug="bgm-37460"),
                   _identity=dict(countryOfOrigin="JP", isAdult=False, duration=11, format="TV_SHORT"))
        item = feed.FeedItem("64563", "哆啦A梦大山版", 1979, "日本", "", "a", {})
        links = [("m", "https://cdn.invalid/309.mp4")]
        task = dict(id="bgm-37460-lzizy", binding=("lzizy","64563"), series=row["series"])
        early = episode_match.EDITIONS[task["binding"]]
        self.assertEqual(early.episodes[382][0], 309)
        self.assertNotIn(6, early.episodes)
        fixture = replace(early,episodes={382:(309,episode_match.digest(links))})
        with patch.dict(episode_match.EDITIONS,{task["binding"]:fixture}), \
             patch.object(sync,"complete_roads",return_value=[("m",[("309",links[0][1])])]) as roads:
            self.assertEqual(sync.links_for(cfg,item,row,{}), {382:links})
            roads.assert_called_once_with(item,1699)
            episode = dict(number=382,links=links,duration=387)
            episode_match.check_episode(task,episode)
            for change in (dict(number=309),dict(duration=660),dict(links=[("m","https://cdn.invalid/310.mp4")])):
                with self.assertRaisesRegex(ValueError,"编号待复核"):
                    episode_match.check_episode(task,dict(episode,**change))
            roads.return_value = [("m",[("309","https://cdn.invalid/310.mp4")])]
            with self.assertRaises(ValueError):
                sync.links_for(cfg,item,row,{})
            with self.assertRaises(ValueError):
                sync.links_for(cfg,replace(item,area="美国"),row,{})

    def test_reviewed_positions_are_unique_within_the_same_cut(self):
        for edition in episode_match.EDITIONS.values():
            self.assertEqual(len({v[0] for v in edition.episodes.values()}), len(edition.episodes))
            self.assertEqual(len({v[1] for v in edition.episodes.values()}), len(edition.episodes))
            for n, (pos, digest) in edition.episodes.items():
                self.assertTrue(1 <= n <= edition.total and 1 <= pos <= edition.source_total)
                self.assertRegex(digest, r"^[a-f0-9]{64}$")
        family = episode_match.EDITIONS[("chang","123356")]
        self.assertEqual(family.episodes[102][0],100)
        self.assertEqual(family.episodes[167][0],168)
        with self.assertRaisesRegex(ValueError,"编号待复核"):
            episode_match.check_episode(dict(binding=("other","7"), series=dict(slug="bgm-40388")),
                                        dict(number=167,duration=1140))

    def test_unreviewed_segments_cannot_publish_from_previous_index(self):
        cfg = dict(id="bgm-24823-lzizy", binding=("lzizy","32084"), series=dict(slug="bgm-24823"))
        with self.assertRaisesRegex(ValueError, "编号待复核"):
            episode_match.check_episode(cfg, {})
        episode_match.check_episode(dict(cfg,binding=("lzizy","other")), {})

    def test_reviewed_arc_keeps_original_positions_and_exact_final_label(self):
        cfg = dict(id="ci-feed", kind="maccms")
        row = dict(id=1, series=dict(title="星之旅", anilist_id=2, year=2025),
                   max_episode=11, _identity={"episodes": 11})
        key = ("ci-feed", "7")
        item = feed.FeedItem("7", "星之旅：新篇", 2025, "日本", "", "a", dict(vod_play_from="a"))
        part = dict(total=3, target_first=9, final_suffix=True)
        def read(*labels):
            item.data["vod_play_url"] = "#".join(
                f"{label}$https://cdn.invalid/{n}.mp4" for n,label in enumerate(labels))
            return sync.links_for(cfg,item,row,{},new_binding=True)
        labels = ["第1集","第2集","第3集完结"]
        self.assertEqual(set(read(*labels)), {1,2})
        pin = (1,2,2025,"星之旅",item.title,11)
        with patch.dict(identity._PARTS,{key:part}), patch.dict(identity._PINS,{key:pin}):
            self.assertEqual(set(read(*labels)), {9,10,11})
            for invalid in (labels[1:], labels+["第4集"], labels[:2]+["第3集完结篇"],
                            ["第1集完结","第2集","第3集"]):
                with self.assertRaises(sync.Conflict):
                    read(*invalid)
            for offset in (0,10,True):
                part["target_first"]=offset
                with self.assertRaises(sync.Conflict):
                    read(*labels)

    def test_new_binding_checks_full_season_before_truncation(self):
        cfg = dict(id="ci-feed", kind="maccms")
        row = dict(max_episode=2, _identity={"episodes": 2})
        item = feed.FeedItem("9", "星之旅", 2025, "日本", "", "a",
                             dict(vod_play_from="a", vod_play_url="#".join(
                                 f"第{n}集$https://cdn.invalid/{n}.mp4" for n in range(1, 4))))
        with self.assertRaises(feed.DetailConflict):
            sync.links_for(cfg, item, row, {}, new_binding=True)
        self.assertEqual(set(sync.links_for(cfg, item, row, {})), {1, 2})
        row["_identity"]["episodes"] = None
        with self.assertRaises(feed.DetailConflict):
            sync.links_for(cfg, item, row, {}, new_binding=True)
        row["_identity"]["episodes"] = 12
        self.assertEqual(set(sync.links_for(cfg, item, row, {}, new_binding=True)), {1, 2})
        with patch("kazumi.episode_links", return_value=[(3,"a","https://cdn.invalid/3.mp4")]):
            row["_identity"]["episodes"] = 2
            with self.assertRaises(sync.Conflict):
                sync.links_for(dict(cfg,kind="html",detail_pattern=r"[0-9]+"),item,row,{},new_binding=True)

    def test_only_reviewed_single_entries_can_target_a_specific_episode(self):
        cfg = dict(id="ci-feed", kind="maccms")
        key = ("ci-feed", "9")
        pin = (1234567,990100,2025,"星之旅","星之旅 OAD2",3)
        part = dict(total=1, target_episode=2, episodes=3, source_year=2026)
        row = dict(id=1234567, max_episode=3, _identity={"episodes":3},
                   series=dict(title="星之旅", year=2025, anilist_id=990100))
        url = "https://cdn.invalid/special.mp4"
        item = feed.FeedItem("9", pin[4], 2026, "日本", "", "a",
                             dict(vod_play_from="a",vod_play_url="HD中字$"+url))
        with patch.dict(identity._PARTS, {key:part}):
            with self.assertRaises(sync.Conflict):
                sync.links_for(cfg,item,row,{})
            with patch.dict(identity._PINS, {key:pin}):
                self.assertEqual(sync.links_for(cfg,item,row,{}), {2:[("a",url)]})
                for change in (dict(target_episode=0), dict(target_episode=True), dict(target_episode=4),
                               dict(total=2), dict(episodes=2), dict(first=2), dict(number_from=2)):
                    with patch.dict(part, change), self.assertRaises(sync.Conflict):
                        sync.links_for(cfg,item,row,{})
                for bad in (replace(item,title="星之旅 OAD3"), replace(item,year=2025)):
                    with self.assertRaises(sync.Conflict):
                        sync.links_for(cfg,bad,row,{})
                for text in ("第2集$"+url, "第1集$"+url+"#第2集$"+url):
                    with patch.dict(item.data, vod_play_url=text), self.assertRaises(sync.Conflict):
                        sync.links_for(cfg,item,row,{})


class SourceIndexTest(unittest.TestCase):
    def setUp(self):
        self.db = psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.sql = self.db.execute
        self.cfg = dict(id="ci-feed", rule="ci-feed", name="目录测试", kind="maccms",
                        site_hosts=["station.invalid"], priority=1)
        row = dict(id=1234567, slug="ci-index", position=1, title="星之旅", native="星の旅",
                   year=2025, tags=[], synopsis="旅", poster="https://fixture.invalid/art", anilist=990100)
        anime = dict(id=990100, title={"native":"星の旅"}, startDate={"year":2025}, duration=23,
                     countryOfOrigin="JP", isAdult=False, episodes=3, status="FINISHED")
        sync.bootstrap(self.db, [row], {"990100":anime})
        self.titles, self.index = sync.directory(self.db)
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('ci-feed')")

    def page(self, revision="a", end=1, title="星之旅"):
        urls = "#".join(f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in range(1,end+1))
        item = feed.FeedItem("9", title, 2025, "日本", "", revision,
                             {"vod_play_from":"hls","vod_play_url":urls})
        return feed.FeedPage([item],1,1,False,1)

    def match(self, revisit=False):
        return sync.reconcile(self.db,self.cfg,self.titles,self.index,None,0,revisit=revisit)

    def test_unreviewed_edition_waits_without_details_and_wakes_on_exact_mapping(self):
        for pid, editions, change in (("age",sync.CUTS,dict(full_acts=True)),
                                      ("dytt",sync.online_sources.PARTS,dict(id=18692))):
            with self.subTest(provider=pid), self.db.transaction(force_rollback=True):
                cfg = next(p for p in feed.load_providers() if p["id"] == pid)
                self.sql("INSERT INTO provider_cursor(provider) VALUES (%s)",(pid,))
                sync.save_page(self.db,pid,self.page(),False)
                self.sql("""INSERT INTO provider_item(provider,external_id,title,year,revision,payload,status,retry_at,error)
                    SELECT provider,'10',title,year,revision,payload,'retry',now()+interval '1 day','TimeoutError'
                    FROM provider_item WHERE provider=%s AND external_id='9'""",(pid,))
                row = dict(self.titles[990100],**change)
                reviewed = SimpleNamespace(anilist=990100,agrees=lambda *args: True)

                def scan(revisit=False):
                    return sync.reconcile(self.db,cfg,self.titles,self.index,None,1,revisit=revisit)

                def state():
                    return self.sql("""SELECT external_id,status,error,retry_at>now() FROM provider_item
                        WHERE provider=%s ORDER BY external_id::int""",(pid,)).fetchall()

                with patch.object(identity,"match",return_value=row), patch("source_index.time.sleep"), \
                     patch.object(sync,"links_for",return_value={1:[("a","https://cdn.invalid/1.mp4")]}) as fetch, \
                     patch.object(sync,"bind") as bind:
                    self.assertEqual(scan(),0)
                    self.assertEqual(state(),[("9","unmatched","等待分集版本复核",True),
                                              ("10","retry","TimeoutError",True)])
                    with patch.dict(editions,{(pid,"10"):reviewed,("other","9"):reviewed}):
                        self.assertEqual(scan(),0)
                        self.assertEqual(scan(revisit=True),0)
                    fetch.assert_not_called()
                    bind.assert_not_called()
                    with patch.dict(editions,{(pid,"9"):reviewed}):
                        self.assertEqual(scan(),1)
                    self.assertEqual(state(),[("9","new",None,False),("10","retry","TimeoutError",True)])
                    self.assertEqual(fetch.call_count,1)
                    self.assertEqual(fetch.call_args.args[1].source,"9")
                    bind.assert_called_once()

    def test_missing_edition_leaves_detail_budget_for_the_next_title(self):
        cfg = next(p for p in feed.load_providers() if p["id"]=="age")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('age')")
        page = self.page()
        page.items.append(replace(page.items[0],source="91",title="星之旅 续"))
        sync.save_page(self.db,"age",page,False)
        row = self.titles[990100]
        with patch.object(identity,"match",side_effect=[dict(row,id=899),row]), patch("source_index.time.sleep"), \
             patch.object(sync,"links_for",return_value={}) as fetch:
            self.assertEqual(sync.reconcile(self.db,cfg,self.titles,self.index,None,1),0)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(fetch.call_args.args[1].source,"91")
        self.assertEqual(self.sql("""SELECT external_id,status,error FROM provider_item
            WHERE provider='age' ORDER BY external_id""").fetchall(),
            [("9","unmatched","等待分集版本复核"),("91","retry","ValueError")])
        sync.save_page(self.db,"age",self.page(revision="b"),True)
        self.assertEqual(self.sql("""SELECT revision,status,error,retry_at<=now() FROM provider_item
            WHERE provider='age' AND external_id='9'""").fetchone(),("b","new",None,True))

    def test_special_label_keeps_parent_binding_and_cursor(self):
        original = self.page(end=3)
        item = original.items[0]
        item.data["vod_play_url"] += "#第00集$https://cdn.invalid/bonus.m3u8"
        sync.save_page(self.db, "ci-feed", original, False)
        self.assertEqual(self.match(), 1)
        key = ("ci-feed", "9:special:2222")
        part = dict(name=item.title, special_label="第00集", parent_anilist=990100)
        pin = (2222,990200,2025,"星之旅 OAD",item.title,1)
        with patch.dict(identity._PARTS, {key:part}), patch.dict(identity._PINS, {key:pin}):
            sync.index_specials(self.db, "ci-feed")
            self.assertEqual(self.sql("""SELECT payload->'data'->>'vod_play_url' FROM provider_item
                WHERE provider=%s AND external_id=%s""", key).fetchone(), ("第1集$https://cdn.invalid/bonus.m3u8",))
            self.assertEqual(self.sql("SELECT external_id,anilist_id FROM source_binding WHERE provider='ci-feed'").fetchall(),
                             [("9",990100)])
            self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(), (2,))
            with patch.dict(part, parent_anilist=990300):
                sync.index_specials(self.db, "ci-feed")
            self.assertEqual(self.sql("SELECT status FROM provider_item WHERE provider=%s AND external_id=%s",
                                      key).fetchone(), ("conflict",))

    def test_revisit_conflict_requires_exact_review_and_no_binding(self):
        sync.save_page(self.db,"ci-feed",self.page(end=3),False)
        self.sql("UPDATE provider_item SET status='conflict' WHERE provider='ci-feed'")
        self.assertEqual(self.match(True),0)
        pin = (1234567,990100,2025,"星之旅","星之旅",3)
        with patch.dict(identity._PINS,{("ci-feed","9"):pin}):
            self.assertEqual(self.match(),0)
            self.assertEqual(self.match(True),1)
            self.sql("UPDATE provider_item SET status='conflict' WHERE provider='ci-feed'")
            self.assertEqual(self.match(True),0)

    def test_measured_track_only_revises_one_candidate(self):
        page = self.page(end=3)
        sync.save_page(self.db,"ci-feed",page,False)
        self.assertEqual(self.match(),1)
        self.sql("UPDATE source_candidate SET attempts=4 WHERE source_id='ci-index-ci-feed'")
        row = self.titles[990100]
        item = page.items[0]
        links = sync.links_for(self.cfg,item,row,{})
        entry = Entry(2,92001,1380,1216000,digest(links[2]))
        cut = Cut(1234567,990100,2025,"星之旅","星之旅",3,1380,{2:entry})
        with patch.dict(sync.TRACKS,{("ci-feed","9"):cut}), \
             patch.dict(row["_identity"],format="TV"), \
             patch.object(sync.chapters,"references",return_value={2:cut.reference(2)}):
            sync.bind(self.db,self.cfg,item,row,links,{})
            result = self.sql("""SELECT e.sort_order,e.duration_seconds,c.attempts,
                       c.descriptor#>>'{chapter,chapter}', c.descriptor#>>'{edition,measured_ms}'
                  FROM source_candidate c JOIN episode e ON e.id=c.episode_id
                 WHERE c.source_id='ci-index-ci-feed' ORDER BY e.sort_order""").fetchall()
            self.assertEqual(result,[(1,1380,4,None,None),(2,1380,0,'92001','1216000'),(3,1380,4,None,None)])
            with self.assertRaises(ValueError):
                sync.bind(self.db,self.cfg,item,row,{**links,2:links[3],3:links[2]}, {})

    def test_partial_correction_preserves_other_rows_and_retries(self):
        page = self.page(end=3)
        sync.save_page(self.db,"ci-feed",page,False)
        self.assertEqual(self.match(),1)
        row, item = self.titles[990100], page.items[0]
        links = sync.links_for(self.cfg,item,row,{})
        entry = Entry(1,92002,1380,1256000,digest(links[1]))
        cut = Cut(1234567,990100,2025,"星之旅","星之旅",3,1380,{2:entry})
        self.sql("UPDATE source_candidate SET attempts=4 WHERE source_id='ci-index-ci-feed'")
        def rows():
            return {n:(d,rev,tries) for n,d,rev,tries in self.sql("""
                SELECT e.sort_order,c.descriptor,c.revision,c.attempts
                FROM source_candidate c JOIN episode e ON e.id=c.episode_id
                WHERE c.source_id='ci-index-ci-feed'""").fetchall()}
        before = rows()
        with patch.dict(sync.TRACKS,{("ci-feed","9"):cut}), \
             patch.dict(row["_identity"],format="TV"), \
             patch.object(sync.chapters,"references",return_value={2:cut.reference(2)}):
            sync.bind(self.db,self.cfg,item,row,links,{})
            after = rows()
            self.assertEqual(after[1], before[1])
            self.assertEqual(after[3], before[3])
            self.assertEqual(after[2][0]["links"], before[1][0]["links"])
            self.assertEqual(after[2][0]["source_numbers"], {links[1][0][0]:1})
            self.assertEqual(after[2][0]["chapter"], cut.reference(2))
            self.assertEqual(after[2][2], 0)
            sync.bind(self.db,self.cfg,item,row,links,{})
            self.assertEqual(rows(), after)

    def test_binding_and_replay(self):
        self.assertEqual(sync.save_page(self.db,"ci-feed",self.page(),False),(1,False))
        self.assertEqual(self.match(),1)
        self.assertEqual(self.sql("SELECT count(*) FROM indexed_episode").fetchone(),(1,))
        self.assertIsNone(self.sql("SELECT 1 FROM playable_episode WHERE title LIKE '星之旅%'").fetchone())
        self.sql("UPDATE source_candidate SET attempts=4 WHERE source_id='ci-index-ci-feed'")
        with patch.object(identity,"match",side_effect=AssertionError("既有绑定不应重搜")):
            self.assertEqual(sync.save_page(self.db,"ci-feed",self.page(),True),(0,False))
            self.assertEqual(self.match(),0)
            self.sql("UPDATE series SET synopsis='手动简介' WHERE slug='ci-index'")
            sync.save_page(self.db,"ci-feed",self.page("b",2),True)
            self.assertEqual(self.match(),1)
            self.assertEqual(self.sql("""SELECT attempts FROM source_candidate
                WHERE source_id='ci-index-ci-feed' ORDER BY id""").fetchall(), [(4,),(0,)])
            self.assertEqual(self.sql("SELECT synopsis FROM series WHERE slug='ci-index'").fetchone(),
                             ("手动简介",))
            self.sql("UPDATE anime_source SET enabled=false WHERE id='ci-index-ci-feed'")
            sync.save_page(self.db,"ci-feed",self.page("c",3),True)
            self.match()
            self.assertFalse(self.sql("SELECT 1 FROM indexed_episode").fetchone())
            sync.save_page(self.db,"ci-feed",self.page("d",3,"星之旅 第二季"),True)
            self.assertEqual(self.match(),0)
            self.assertEqual(self.sql("""SELECT b.anilist_id,p.status FROM source_binding b
                JOIN provider_item p USING(provider,external_id) WHERE p.provider='ci-feed'""").fetchone(),
                (990100,"conflict"))

    def test_page_and_cursor_rollback_together(self):
        with self.db.transaction(force_rollback=True):
            sync.save_page(self.db,"ci-feed",self.page(),False)
            self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(),(2,))
        self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(),(1,))
        self.assertFalse(self.sql("SELECT 1 FROM provider_item WHERE provider='ci-feed'").fetchone())

    def test_revisit_only_unbound_negative_matches(self):
        sync.save_page(self.db, "ci-feed", self.page(), False)
        # 初次目录没有这个译名，下一轮补上后可提前复查，网络失败仍须等退避结束。
        self.assertEqual(sync.reconcile(self.db, self.cfg, self.titles, {}, None, 0), 0)
        self.assertEqual(self.sql("""SELECT status,retry_at>now() FROM provider_item
            WHERE provider='ci-feed' AND external_id='9'""").fetchone(), ("unmatched", True))
        self.sql("""INSERT INTO provider_item(provider,external_id,title,year,revision,payload,status,retry_at)
            SELECT provider,'10',title,year,revision,payload,'retry',now()+interval '12 hours'
            FROM provider_item WHERE provider='ci-feed' AND external_id='9'""")
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.match(revisit=True), 1)
        self.assertEqual(self.sql("""SELECT external_id,status FROM provider_item
            WHERE provider='ci-feed' ORDER BY external_id::int""").fetchall(), [("9","bound"),("10","retry")])
        self.sql("""UPDATE provider_item SET status='unmatched',retry_at=now()+interval '7 days'
            WHERE provider='ci-feed' AND external_id='9'""")
        self.assertEqual(self.match(revisit=True), 0)
        self.assertEqual(self.sql("""SELECT external_id,status,retry_at>now() FROM provider_item
            WHERE provider='ci-feed' ORDER BY external_id::int""").fetchall(),
            [("9","unmatched",True),("10","retry",True)])

    def test_isolate_freezes_leases_and_preserves_verified_lines(self):
        sync.save_page(self.db, "ci-feed", self.page(end=2), False)
        self.assertEqual(self.match(), 1)
        sid = "ci-index-ci-feed"
        self.sql("""UPDATE source_candidate SET requested_at=now(), lease_id='in-flight',
            lease_until=now()+interval '1 minute' WHERE source_id=%s""", (sid,))
        self.sql("""INSERT INTO playback_line(episode_id,name,priority,manifest,quality,provider)
            SELECT episode_id,'已验播',1,'https://cdn.invalid/1.m3u8','HLS',source_id
            FROM source_candidate WHERE source_id=%s ORDER BY id LIMIT 1""", (sid,))
        sync.save_page(self.db, "ci-feed", self.page("changed", 2, "星之旅 第二季"), True)
        self.assertEqual(self.match(), 0)
        self.assertEqual(self.sql("""SELECT active,requested_at,lease_id,lease_until
            FROM source_candidate WHERE source_id=%s""", (sid,)).fetchall(), [(False,None,None,None)]*2)
        self.assertEqual(self.sql("""SELECT b.anilist_id,p.status,a.enabled FROM source_binding b
            JOIN provider_item p USING(provider,external_id) JOIN anime_source a ON a.id=b.source_id
            WHERE b.source_id=%s""", (sid,)).fetchone(), (990100,"conflict",True))
        self.assertEqual(self.sql("SELECT count(*) FROM indexed_episode WHERE title LIKE '星之旅%'").fetchone(), (0,))
        self.assertEqual(self.sql("SELECT count(*) FROM playable_line WHERE provider=%s", (sid,)).fetchone(), (1,))
        # 源站恢复正确身份后，只解冻本轮重新确认的分集，即使其播放入口没有变化。
        sync.save_page(self.db, "ci-feed", self.page("restored", 1), True)
        self.assertEqual(self.match(), 1)
        self.assertEqual(self.sql("""SELECT e.episode_key,c.active FROM source_candidate c
            JOIN episode e ON e.id=c.episode_id WHERE c.source_id=%s ORDER BY e.sort_order""",
            (sid,)).fetchall(), [("1",True),("2",False)])

    def test_html_collision_does_not_stop_cursor(self):
        config = next(p for p in feed.load_providers() if p["id"] == "dm84")
        body = '<ul class="v_list">' + "".join(
            f'<li><div class="item"><a class="title" href="/v/{n}.html" title="{t}"></a></div></li>'
            for n,t in [(1,"A"),(1,"B"),(2,"C")]) + '</ul>'
        self.assertEqual([i.title for i in feed.parse_html(config,body).items],["C"])

    @patch("source_index.time.sleep")
    @patch("provider_feed.fetch_page")
    def test_late_tail_item_does_not_move_either_cursor(self, fetch, sleep):
        self.sql("""UPDATE provider_cursor SET next_page=230,backfill_finished_at=now(),
            next_head_at=now() WHERE provider='ci-feed'""")
        fetch.side_effect = [feed.FeedPage([],1,1,False,0),
                             feed.FeedPage(self.page().items,228,229,True,1),
                             feed.FeedPage([],229,229,False,0)]
        self.assertEqual(sync.scan(self.db,dict(self.cfg,recheck_tail=True),4,None),1)
        self.assertEqual([c.args[1] for c in fetch.call_args_list],[1,228,229])
        self.assertEqual(self.sql("""SELECT next_page,head_page,backfill_finished_at IS NOT NULL
            FROM provider_cursor WHERE provider='ci-feed'""").fetchone(),(230,1,True))
        self.assertEqual(self.match(),1)

    def start_hourly(self, fetch):
        self.cfg["incremental_hours"] = True
        self.sql("""UPDATE provider_cursor SET next_page=20,backfill_finished_at=now()
            WHERE provider='ci-feed'""")
        fetch.return_value = self.page()
        self.assertEqual(sync.scan(self.db, self.cfg, 4, None), 1)
        fetch.assert_called_once_with(self.cfg, 1)
        fetch.reset_mock()
        self.sql("""UPDATE provider_cursor SET next_head_at=now() WHERE provider='ci-feed'""")
        self.sql("""UPDATE provider_head_window SET last_success_at=now()-interval '10 minutes',
            last_full_at=now()-interval '10 minutes' WHERE provider='ci-feed'""")

    @patch("source_index.time.sleep")
    @patch("provider_feed.fetch_page")
    def test_hourly_resumes_after_failure_across_an_hour_and_same_timestamp(self, fetch, sleep):
        self.start_hourly(fetch)
        # 第一页已入库，第二页同一时间更新。第二页失败时不能把第一页的时间当成成功水位。
        first = replace(self.page(), page_count=2, has_next=True, boundary="a")
        fetch.side_effect = [first, TimeoutError()]
        with self.assertRaises(TimeoutError):
            sync.scan(self.db, self.cfg, 2, None)
        self.assertEqual([(c.args[1], c.kwargs["hours"]) for c in fetch.call_args_list], [(1,2),(2,2)])
        self.assertEqual(self.sql("""SELECT next_page,hours,boundary,last_success_at<started_at
            FROM provider_head_window WHERE provider='ci-feed'""").fetchone(), (2,2,"a",True))
        self.sql("""UPDATE provider_head_window SET last_success_at=now()-interval '125 minutes',
            last_full_at=now()-interval '125 minutes',started_at=now()-interval '115 minutes'
            WHERE provider='ci-feed'""")
        fetch.reset_mock()
        second = replace(first, items=[], page=2, page_count=3, boundary="b")
        third = replace(self.page(), items=[replace(first.items[0], source="10")], page=3, page_count=3)
        fetch.side_effect = [replace(first, page_count=3), second, second, third]
        self.assertEqual(sync.scan(self.db, self.cfg, 1, None), 0)
        self.assertEqual(sync.scan(self.db, self.cfg, 1, None), 1)
        self.assertEqual([(c.args[1], c.kwargs["hours"]) for c in fetch.call_args_list],
                         [(1,4),(2,4),(2,4),(3,4)])
        self.assertEqual(self.sql("""SELECT next_page,hours,started_at,
            last_success_at=now()-interval '115 minutes',last_full_at=now()-interval '125 minutes'
            FROM provider_head_window WHERE provider='ci-feed'""").fetchone(), (1,4,None,True,True))
        self.assertEqual(sync.head_window(self.db, "ci-feed").hours, 3)

    @patch("source_index.time.sleep")
    @patch("provider_feed.fetch_page")
    def test_hourly_changed_boundary_rewinds_without_skipping_the_new_first_page(self, fetch, sleep):
        self.start_hourly(fetch)
        first = replace(self.page(), page_count=3, has_next=True, boundary="first")
        second = replace(first, page=2, boundary="second")
        fetch.side_effect = [first, second]
        self.assertEqual(sync.scan(self.db, self.cfg, 2, None), 0)
        fetch.reset_mock()
        new = replace(first, items=[replace(first.items[0], source="11")], boundary="new")
        fetch.side_effect = [replace(second, boundary="first"), new, second,
                             replace(self.page(), page=3, page_count=3)]
        self.assertEqual(sync.scan(self.db, self.cfg, 4, None), 1)
        self.assertEqual([c.args[1] for c in fetch.call_args_list], [2,1,2,3])
        self.assertIsNotNone(self.sql("SELECT 1 FROM provider_item WHERE external_id='11'").fetchone())

    @patch("source_index.time.sleep")
    @patch("provider_feed.fetch_page")
    def test_hourly_empty_response_is_success_and_daily_recheck_is_unfiltered(self, fetch, sleep):
        self.start_hourly(fetch)
        fetch.return_value = feed.FeedPage([],1,0,False,0)
        self.assertEqual(sync.scan(self.db, self.cfg, 4, None), 0)
        self.assertEqual(sync.scan(self.db, self.cfg, 4, None), 0)
        fetch.assert_called_once_with(self.cfg, 1, hours=2)
        self.assertEqual(self.sql("""SELECT last_success_at=now(),last_full_at<now()
            FROM provider_head_window WHERE provider='ci-feed'""").fetchone(), (True,True))
        self.sql("UPDATE provider_cursor SET next_head_at=now() WHERE provider='ci-feed'")
        self.sql("""UPDATE provider_head_window SET last_full_at=now()-interval '24 hours'
            WHERE provider='ci-feed'""")
        fetch.reset_mock()
        fetch.side_effect = [replace(self.page(), page=i, page_count=10, has_next=True) for i in range(1,5)]
        self.assertEqual(sync.scan(self.db, self.cfg, 4, None), 0)
        self.assertEqual([(c.args[1], c.kwargs) for c in fetch.call_args_list], [(i,{}) for i in range(1,5)])
        self.assertEqual(self.sql("""SELECT last_success_at=now(),last_full_at=now(),started_at,hours
            FROM provider_head_window WHERE provider='ci-feed'""").fetchone(), (True,True,None,None))

    @patch("source_index.time.sleep")
    @patch("provider_feed.fetch_page")
    def test_hourly_window_and_items_rollback_without_affecting_history_or_tail(self, fetch, sleep):
        self.start_hourly(fetch)
        self.cfg["recheck_tail"] = True
        self.sql("UPDATE provider_cursor SET backfill_finished_at=NULL WHERE provider='ci-feed'")
        fetch.side_effect = [self.page("new"), replace(self.page("new"), page=20, page_count=20)]
        with self.db.transaction(force_rollback=True):
            self.assertEqual(sync.scan(self.db, self.cfg, 2, None), 1)
        self.assertEqual([(c.args[1], c.kwargs) for c in fetch.call_args_list], [(1,{"hours":2}), (20,{})])
        self.assertEqual(self.sql("""SELECT c.next_page,w.last_success_at<now(),p.revision FROM provider_cursor c
            JOIN provider_head_window w USING(provider) JOIN provider_item p USING(provider)
            WHERE c.provider='ci-feed'""").fetchone(), (20,True,"a"))
        self.sql("UPDATE provider_cursor SET backfill_finished_at=now() WHERE provider='ci-feed'")
        fetch.reset_mock()
        fetch.side_effect = [self.page(), feed.FeedPage([],18,19,True,0), feed.FeedPage([],19,19,False,0)]
        self.assertEqual(sync.scan(self.db, self.cfg, 2, None), 0)
        self.assertEqual([(c.args[1], c.kwargs) for c in fetch.call_args_list],
                         [(1,{"hours":2}), (18,{}), (19,{})])

    def test_local_pages_during_transport_pause_never_bypass_http_block(self):
        args = SimpleNamespace(pages=1, spool="offline", rules=None, details=0, revisit_unmatched=True)
        with patch("source_index.connect", return_value=nullcontext(self.db)), \
             patch("source_index.public_network", return_value=nullcontext(("proxy", {}))), \
             patch("source_index.scan", return_value=0) as scan:
            for error in ("来源 HTTP 403", "来源 HTTP 429", "SSLError"):
                self.sql("""UPDATE provider_cursor SET paused_until=now()+interval '1 hour',last_error=%s
                    WHERE provider='ci-feed'""",(error,))
                sync.collect(self.cfg, {}, {}, args)
            scan.assert_called_once()
            self.assertTrue(self.sql("""SELECT paused_until>now() FROM provider_cursor
                                    WHERE provider='ci-feed'""").fetchone()[0])

    def test_collect_preserves_longer_resolver_pause(self):
        def fail(*args):
            self.sql("""UPDATE provider_cursor SET paused_until=now()+interval '2 hours',
                last_error='来源 HTTP 429' WHERE provider='ci-feed'""")
            raise TimeoutError()
        with patch("source_index.connect", return_value=nullcontext(self.db)), \
             patch("source_index.public_network", return_value=nullcontext(("proxy", {}))), \
             patch("source_index.scan", side_effect=fail) as scan:
            for _ in range(2):
                sync.collect(self.cfg, {}, {}, SimpleNamespace(pages=1, spool=None))
        self.assertEqual(scan.call_count, 1)
        self.assertEqual(self.sql("""SELECT paused_until=now()+interval '2 hours',last_error
            FROM provider_cursor WHERE provider='ci-feed'""").fetchone(), (True,"来源 HTTP 429"))

    def test_combined_edition_only_maps_reviewed_contiguous_range(self):
        key = ("ci-feed", "9")
        pin = (1234567,990100,2025,"星之旅","星之旅 合集",3)
        part = dict(source_year=2024, first=2, total=4)
        with patch.dict(identity._PINS, {key:pin}), patch.dict(identity._PARTS, {key:part}):
            self.assertIsNone(identity.match(self.index,pin[4],2024))
            self.assertIsNone(identity.reviewed_part(self.index,*key,pin[4],2025))
            row = identity.reviewed_part(self.index,*key,pin[4],2024)
            self.assertEqual(row["id"],1234567)
            item = self.page(end=4,title=pin[4]).items[0]
            links = sync.links_for(self.cfg,item,row,{})
            self.assertEqual(list(links), [1,2,3])
            self.assertTrue(links[1][0][1].endswith("/2.m3u8"))
            for end in (3,5):
                with self.assertRaises(sync.Conflict):
                    sync.links_for(self.cfg,self.page(end=end).items[0],row,{})

    def test_absolute_numbers_require_a_complete_reviewed_range(self):
        key = ("ci-feed","9")
        pin = (1234567,990100,2025,"星之旅","星之旅 续",3)
        with patch.dict(identity._PINS,{key:pin}), patch.dict(identity._PARTS,{key:dict(number_from=253)}):
            self.assertIsNone(identity.reviewed_part(self.index,*key,pin[4],None))
            self.assertIsNone(identity.reviewed_part(self.index,*key,pin[4],2024,check_detail=True))
            row = identity.reviewed_part(self.index,*key,pin[4],None,check_detail=True)
            item = self.page(end=3).items[0]
            def read(*numbers):
                item.data["vod_play_url"] = "#".join(f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in numbers)
                return sync.links_for(self.cfg,item,row,{})
            self.assertTrue(read(255,254,253)[1][0][1].endswith("/253.m3u8"))
            for numbers in ((252,253,254,255),(253,255),(1,2,3),(253,254,255,256)):
                with self.assertRaises(sync.Conflict):
                    read(*numbers)

    def test_episode_specific_seconds(self):
        with patch.dict(identity._DURATIONS, {(1234567,990100,2025,"星之旅"):[135,195,315]}):
            sync.save_page(self.db,"ci-feed",self.page(end=3),False)
            self.assertEqual(self.match(),1)
            self.assertEqual(self.sql("""SELECT duration_seconds FROM episode JOIN series s ON s.id=series_id
                WHERE s.slug='ci-index' ORDER BY sort_order""").fetchall(),[(135,),(195,),(315,)])

    def test_duration_recheck_skips_existing_lines_leases_and_nondefault_lengths(self):
        sync.save_page(self.db,"ci-feed",self.page(end=3),False)
        self.assertEqual(self.match(),1)
        with self.assertRaises(ValueError):
            sync.recheck_duration(self.db,1234567)
        ids = [r[0] for r in self.sql("""SELECT e.id FROM episode e JOIN series s ON s.id=e.series_id
            WHERE s.slug='ci-index' ORDER BY sort_order""")]
        self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
            VALUES (%s,'ci-index-ci-feed','a',1,'https://cdn.invalid/1.m3u8','HLS')""", (ids[0],))
        self.sql("""UPDATE source_candidate SET lease_id='test',lease_until=now()+interval '2 minutes'
            WHERE episode_id=%s""", (ids[1],))
        self.sql("UPDATE source_candidate SET last_error='视频时长不符',attempts=2 WHERE episode_id=%s",(ids[2],))
        with patch.dict(identity._DURATIONS, {(1234567,990100,2025,"星之旅"):[1300,1310,1320]}):
            self.assertEqual(sync.recheck_duration(self.db,1234567),1)
            self.assertEqual(sync.recheck_duration(self.db,1234567),0)
            self.assertEqual(self.sql("""SELECT e.duration_seconds,c.attempts,c.last_error FROM episode e
                JOIN source_candidate c ON c.episode_id=e.id WHERE e.id=ANY(%s)
                ORDER BY e.sort_order""",(ids,)).fetchall(),[(1380,0,None),(1380,0,None),(1320,0,None)])
            self.sql("UPDATE episode SET duration_seconds=1200 WHERE id=%s",(ids[2],))
            self.assertEqual(sync.recheck_duration(self.db,1234567),0)

    def test_compatible_single_needs_proof_and_a_different_station(self):
        sync.save_page(self.db, "ci-feed", self.page(), False)
        self.assertEqual(self.match(), 1)
        for pid in ("ci-extra", "ci-copy"):
            self.sql("INSERT INTO provider_cursor(provider) VALUES (%s)", (pid,))
            page = self.page()
            page.items[0].data["vod_play_url"] = f"第1集$https://{pid}.invalid/1.m3u8"
            sync.save_page(self.db, pid, page, False)
            self.assertEqual(sync.reconcile(self.db, dict(self.cfg,id=pid,rule=pid),
                                            self.titles,self.index,None,0), 1)
        eid, = self.sql("""SELECT e.id FROM episode e JOIN series s ON s.id=e.series_id
            WHERE s.slug='ci-index' AND e.episode_key='1'""").fetchone()
        self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
            VALUES (%s,'ci-index-ci-feed','a',1,'https://cdn.invalid/1.m3u8','HLS')""", (eid,))
        self.sql("UPDATE anime_source SET rule_name='ci-feed-film' WHERE id='ci-index-ci-copy'")
        self.sql("""UPDATE source_candidate SET attempts=2,last_error='视频时长不符',
            retry_at=now()+interval '1 day' WHERE episode_id=%s AND source_id<>'ci-index-ci-feed'""", (eid,))
        probe = dict(episode=1, mode="direct", height=720, frames=2, duration=1360.5)

        def evidence(samples):
            self.sql("UPDATE anime_source SET playback_probe=%s WHERE id='ci-index-ci-feed'",
                     (sync.Jsonb(samples),))

        def check():
            return sync.recheck_duration(self.db,1234567,compatible_single=True)

        with patch.dict(identity._DURATIONS, {(1234567,990100,2025,"星之旅"):[1300,1310,1320]}):
            for change in (dict(episode=2),dict(episode=True),dict(height=0),dict(frames=1),
                           dict(duration=1230),dict(duration=1450),dict(duration="1360")):
                evidence([{**probe, **change}])
                self.assertEqual(check(), 0, change)
            for invalid in ([], probe, [probe, probe], [None]):
                evidence(invalid)
                self.assertEqual(check(), 0)
            evidence([probe])
            self.assertEqual(sync.recheck_duration(self.db,1234567), 0)
            for sql in (
                "UPDATE playback_line SET enabled=false WHERE episode_id=%s",
                "UPDATE playback_line SET available=false WHERE episode_id=%s",
                "UPDATE playback_line SET expires_at=now() WHERE episode_id=%s",
                """INSERT INTO playback_line(episode_id,name,priority,manifest,quality,enabled)
                   VALUES (%s,'old',2,'https://old.invalid/1.m3u8','HLS',false)""",
                "UPDATE episode SET duration_seconds=1379 WHERE id=%s",
                "UPDATE source_candidate SET lease_until=now()+interval '10 minutes' WHERE episode_id=%s",
                "UPDATE source_candidate SET active=false WHERE episode_id=%s AND source_id='ci-index-ci-extra'",
                "UPDATE source_candidate SET last_error='视频解码或跳转超时' WHERE episode_id=%s",
                "UPDATE anime_source SET enabled=false WHERE id='ci-index-ci-extra'",
                "UPDATE anime_source SET slug='another' WHERE id='ci-index-ci-feed'",
                "UPDATE source_binding SET anilist_id=900000 WHERE provider='ci-feed'",
                "UPDATE source_binding SET anilist_id=900000 WHERE provider='ci-extra'",
            ):
                with self.db.transaction(force_rollback=True):
                    self.sql(sql, (eid,) if "%s" in sql else ())
                    self.assertEqual(check(), 0, sql)
            line = self.sql("SELECT * FROM playback_line WHERE episode_id=%s", (eid,)).fetchone()
            self.assertEqual(check(), 1)
            self.assertEqual(check(), 0)
            self.assertEqual(self.sql("SELECT * FROM playback_line WHERE episode_id=%s", (eid,)).fetchone(), line)
            self.assertEqual(self.sql("SELECT duration_seconds FROM episode WHERE id=%s", (eid,)).fetchone(), (1300,))
            self.assertEqual(self.sql("""SELECT b.provider,c.attempts,c.last_error,c.retry_at<=now()
                FROM source_candidate c JOIN source_binding b USING(source_id)
                WHERE c.episode_id=%s ORDER BY b.provider""", (eid,)).fetchall(),
                [("ci-copy",2,"视频时长不符",False),("ci-extra",0,None,True),("ci-feed",0,None,True)])

    def test_individual_oad_bindings_keep_one_provider_and_one_target_each(self):
        pins = {}
        parts = {}
        items = []
        for n in (1,2,3):
            title = f"星之旅 OAD{n}"
            key = ("ci-feed", str(n))
            pins[key] = (1234567,990100,2025,"星之旅",title,3)
            parts[key] = dict(target_episode=n, episodes=3, total=1)
            items.append(replace(self.page(title=title).items[0], source=str(n),
                                 data=dict(vod_play_from="hls", vod_play_url=f"正片$https://cdn.invalid/{n}.m3u8")))
        with patch.dict(identity._PINS,pins), patch.dict(identity._PARTS,parts), \
             patch.dict(identity._DURATIONS, {(1234567,990100,2025,"星之旅"):[135,195,315]}):
            sync.save_page(self.db,"ci-feed",feed.FeedPage(items,1,1,False,3),False)
            self.assertEqual(self.match(),3)
            self.sql("UPDATE anime_source SET enabled=false WHERE id='ci-index-ci-feed-oad-2'")
            self.sql("UPDATE provider_item SET status='new' WHERE provider='ci-feed'")
            self.assertEqual(self.match(),3)
            self.assertEqual(self.sql("""SELECT b.external_id,e.episode_key,e.duration_seconds,a.enabled
                FROM source_binding b JOIN anime_source a ON a.id=b.source_id
                JOIN source_candidate c ON c.source_id=b.source_id JOIN episode e ON e.id=c.episode_id
                WHERE b.provider='ci-feed' ORDER BY e.sort_order""").fetchall(),
                [("1","1",135,True),("2","2",195,False),("3","3",315,True)])
            # 同一站再出现整季或另一个相同单话 ID，不能作为另一条独立线路。
            pins[("ci-feed","4")] = pins[("ci-feed","1")]
            parts[("ci-feed","4")] = parts[("ci-feed","1")]
            duplicate = replace(items[0],source="4")
            with patch.dict(identity._PINS,pins), patch.dict(identity._PARTS,parts):
                sync.save_page(self.db,"ci-feed",feed.FeedPage(
                    [duplicate,self.page(end=3).items[0]],1,1,False,2),True)
                self.assertEqual(self.match(),0)
            self.assertEqual(self.sql("""SELECT count(DISTINCT source_id),count(DISTINCT provider)
                FROM source_binding WHERE provider='ci-feed'""").fetchone(), (3,1))

    def test_separate_oad_does_not_repurpose_existing_normal_source(self):
        sync.save_page(self.db,"ci-feed",self.page(end=3),False)
        self.assertEqual(self.match(),1)
        key = ("ci-feed","10")
        pin = (1234567,990100,2025,"星之旅","星之旅 OAD2",3)
        with patch.dict(identity._PINS,{key:pin}), \
             patch.dict(identity._PARTS,{key:dict(target_episode=2, episodes=3, total=1)}):
            item = replace(self.page(title=pin[4]).items[0],source="10")
            sync.save_page(self.db,"ci-feed",feed.FeedPage([item],1,1,False,1),True)
            self.assertEqual(self.match(),0)
        self.assertEqual(self.sql("""SELECT source_id,external_id FROM source_binding
            WHERE provider='ci-feed'""").fetchall(), [("ci-index-ci-feed","9")])

    def test_split_season_needs_reviewed_id_and_complete_numbering(self):
        key = identity._key("星之旅")
        self.index[key]["other-half"] = (2025, None)
        pin = (1234567,990100,2025,"星之旅","星之旅",3)
        with patch.dict(identity._PINS, {("ci-feed","9"):pin}):
            self.assertIsNone(identity.match(self.index,"星之旅",2025))
            self.assertIsNone(identity.reviewed_part(self.index,"ci-feed","8","星之旅",2025))
            self.assertIsNone(identity.reviewed_part(self.index,"ci-feed","9","星之旅",2024))
            self.assertIsNone(identity.reviewed_part(self.index,"ci-feed","9","星之旅 续",2025))
            sync.save_page(self.db,"ci-feed",self.page("a",3),False)
            self.assertEqual(self.match(),1)
            sync.save_page(self.db,"ci-feed",self.page("b",6),True)
            self.assertEqual(self.match(),0)
            self.assertFalse(self.sql("SELECT 1 FROM indexed_episode").fetchone())
            self.assertTrue(self.sql("SELECT 1 FROM source_binding WHERE provider='ci-feed'").fetchone())

    def test_derived_range_replays_only_valid_parent_and_keeps_existing_bindings(self):
        row = dict(id=2222, slug="ci-follow", position=2, title="星之旅 第二季", native="星の旅 第2期",
                   year=2026, tags=[], synopsis="", poster="https://fixture.invalid/art", anilist=990200)
        anime = dict(id=990200, title={"native":row["native"]}, startDate={"year":2026}, duration=23,
                     countryOfOrigin="JP", isAdult=False, episodes=2, status="FINISHED")
        sync.bootstrap(self.db, [row], {"990200":anime})
        self.titles, self.index = sync.directory(self.db)
        sync.save_page(self.db,"ci-feed",self.page(end=3),False)
        self.assertEqual(self.match(), 1)
        key = ("ci-feed", "9:range:2222")
        pin = (2222,990200,2026,row["title"],"星之旅",2)
        part = dict(name=pin[4], source_year=2025, parent_anilist=990100, first=4, total=5, episodes=2)

        def active():
            return self.sql("""SELECT b.external_id,b.anilist_id,e.sort_order,c.descriptor->'links'->0->>1
                FROM source_binding b JOIN source_candidate c ON b.source_id=c.source_id
                JOIN episode e ON e.id=c.episode_id WHERE b.provider='ci-feed' AND c.active
                ORDER BY b.external_id,e.sort_order""").fetchall()

        original = active()
        derived = [(key[1],990200,n,f"https://cdn.invalid/{n+3}.m3u8") for n in (1,2)]
        with patch.dict(identity._PARTS, {key:part}), patch.dict(identity._PINS, {key:pin}):
            sync.save_page(self.db,"ci-feed",self.page("joined",end=5),True)
            self.assertEqual(self.match(), 1)  # 先由原绑定复核变更，再派生。
            self.assertEqual(active(), original)
            self.assertEqual(self.match(), 1)
            self.assertEqual(active(), original+derived)
            self.assertEqual(self.match(), 0)
            for change in (dict(parent_anilist=990300), dict(source_year=2024),
                           dict(name="别的作品"), dict(first=3), dict(total=6)):
                with patch.dict(part, change):
                    self.assertEqual(self.match(revisit=True), 0)
                    self.assertEqual(active(), original)
                self.assertEqual(self.match(), 1)
                self.assertEqual(active(), original+derived)
            self.sql("UPDATE anime_source SET enabled=false WHERE id='ci-index-ci-feed'")
            self.assertEqual(self.match(revisit=True), 0)
            self.assertEqual(active(), original)
            self.assertEqual(self.sql("""SELECT external_id,anilist_id FROM source_binding
                WHERE provider='ci-feed' ORDER BY external_id""").fetchall(), [("9",990100),(key[1],990200)])
            self.assertEqual(self.sql("SELECT next_page FROM provider_cursor WHERE provider='ci-feed'").fetchone(), (2,))


class ReviewedSequenceTest(unittest.TestCase):
    @staticmethod
    def read(key, labels, *, second=None, changes=None, duplicate=False):
        bgm, aid, year, title, name, count = identity._PINS[key]
        row = dict(id=bgm, series=dict(title=title, anilist_id=aid, year=year),
                   max_episode=count, _identity={"episodes": count})
        def entries(group, values):
            return "#".join(f"{label}$https://cdn.invalid/{group}/{1 if duplicate else n}.m3u8?token={n}"
                            for n, label in enumerate(values, 1))
        data = dict(vod_play_from="hls", vod_play_url=entries("hls", labels))
        if second is not None:
            data["vod_play_from"] += "$$$alt"
            data["vod_play_url"] += "$$$" + entries("alt", second)
        item = feed.FeedItem(key[1], name, identity._PARTS[key].get("source_year", year), "日本", "", "a", data)
        return sync.links_for(dict(id=key[0], kind="maccms"), replace(item, **(changes or {})), row, {})

    def test_zexal_prefix_starts_at_74_and_never_invents_the_tail(self):
        for key, total, width in ((("chang", "22923"), 145, 3), (("bfzy", "43553"), 141, 2)):
            with self.subTest(source=key):
                labels = [f"第{n:0{width}d}集" for n in range(1, total+1)]
                links = self.read(key, labels, second=labels)
                self.assertEqual(set(links), set(range(1, total-73+1)))
                self.assertEqual(links[1][0], ("hls", "https://cdn.invalid/hls/74.m3u8?token=74"))
                self.assertEqual(links[total-73][1], ("alt", f"https://cdn.invalid/alt/{total}.m3u8?token={total}"))
                for bad in (labels[:-1], labels+["第146集"], labels+["SP"], labels[1:]+labels[:1],
                            labels[:73]+labels[72:-1], labels[:73]+["第74集国语"]+labels[74:]):
                    with self.assertRaises(sync.Conflict):
                        self.read(key, labels, second=bad)
                for change in (dict(area="CN"), dict(year=2012), dict(title="游戏王ZEXAL II")):
                    with self.assertRaises(sync.Conflict):
                        self.read(key, labels, changes=change)
                with self.assertRaises(sync.Conflict):
                    self.read(key, labels, duplicate=True)

    def test_hale_final_two_chapters_per_volume_require_exact_pin(self):
        key = ("ikunzy", "27135")
        labels = [f"第{n:02d}-{n+1:02d}集" for n in range(1, 15, 2)]
        links = self.read(key, labels)
        self.assertEqual(set(links), set(range(1, 8)))
        self.assertEqual(links[7], [("hls", "https://cdn.invalid/hls/7.m3u8?token=7")])
        self.assertFalse(self.read(key, labels, changes=dict(source="99999999")))
        for bad in (labels[1:], labels+["特典"], ["第01集"]+labels[1:],
                    ["第01-03集"]+labels[1:], [f"第{n:02d}集" for n in range(1, 15)]):
            with self.assertRaises(sync.Conflict):
                self.read(key, bad)


class DerivedRangeTest(unittest.TestCase):
    def test_reviewed_siblings_do_not_claim_the_same_parent_episodes(self):
        spans = {}
        for key, part in identity._PARTS.items():
            pid, source = key
            origin, sep, subject = source.partition(":range:")
            if not sep:
                continue
            pin = identity._PINS[key]
            self.assertEqual(subject, str(pin[0]))
            self.assertNotEqual(part["parent_anilist"], pin[1])
            self.assertGreater(part["first"], 1)
            numbers = set(range(part["first"], part["first"] + pin[5]))
            self.assertLessEqual(max(numbers), part["total"])
            occupied = spans.setdefault((pid, origin), set())
            self.assertFalse(occupied & numbers, key)
            occupied.update(numbers)

    def test_range_requires_complete_distinct_numbering_in_each_group(self):
        urls = [f"第{n}集$https://cdn.invalid/{n}.m3u8" for n in range(1,6)]
        item = feed.FeedItem("9","星之旅",2025,"日本","","a",
                             dict(vod_play_from="hls",vod_play_url="#".join(urls)))
        key = ("ci-feed","9:range:2222")
        part = dict(name=item.title, source_year=2025, parent_anilist=990100, first=4, total=5, episodes=2)
        pin = (2222,990200,2026,"星之旅 第二季",item.title,2)

        def derive(parent=item, config=part):
            return sync.range_item(parent, key[1], config, pin, 3)

        child = derive()
        pages = "#".join(urls).replace(".m3u8", ".html")
        mixed = dict(vod_play_from="web$$$hls",vod_play_url=pages+"$$$"+"#".join(urls))
        self.assertEqual(derive(replace(item,data=mixed)).source, key[1])
        with self.assertRaises(ValueError):
            derive(replace(item,data=dict(mixed,vod_play_url=mixed["vod_play_url"].replace("第2集","第1集",1))))
        self.assertEqual(child.source, key[1])
        self.assertEqual(child.revision, derive().revision)
        self.assertNotEqual(child.revision, derive(replace(item,revision="b")).revision)
        self.assertEqual(item.source, "9")
        self.assertEqual(item.data["vod_play_url"], "#".join(urls))
        cfg = dict(id="ci-feed",kind="maccms")
        with patch.dict(identity._PARTS,{key:part}), patch.dict(identity._PINS,{key:pin}):
            row = dict(_identity={"episodes":2}, max_episode=2)
            self.assertEqual(sync.links_for(cfg, child, row, {}, new_binding=True),
                             {1:[("hls","https://cdn.invalid/4.m3u8")],2:[("hls","https://cdn.invalid/5.m3u8")]})
        for change in (dict(first=3), dict(first=5), dict(first=True), dict(total=4),
                       dict(episodes=1), dict(parent_anilist=990200), dict(number_from=2), dict(target_episode=1)):
            with self.assertRaises(ValueError):
                derive(config=dict(part,**change))
        with self.assertRaises(ValueError):
            derive(replace(item,area="CN"))
        for entries in (urls[:-1], urls+[urls[-1]], urls[:4]+[urls[0]],
                        urls[:4]+["第6集$https://cdn.invalid/6.m3u8"],
                        urls[:4]+["第5集$https://cdn.invalid/3.m3u8?token=other"],
                        urls[:4]+["第5集$https://127.0.0.1/5.m3u8"]):
            with self.assertRaises(ValueError):
                derive(replace(item,data=dict(item.data,vod_play_url="#".join(entries))))
        with self.assertRaises(ValueError):
            derive(replace(item,data=dict(vod_play_from="a$$$b",vod_play_url="#".join(urls[:3])
                                          +"$$$"+"#".join(urls[3:]))))
