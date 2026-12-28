"""分集目录、跨季编号和上架前二次核验。使用 CI 的独立数据库。"""
from datetime import date
from dataclasses import asdict, replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import psycopg

import bangumi_episodes as bgm
import chapter_editions as editions
import embedded
import embedded_backup as backup
import provider_feed as feed
import reviewed_repair as repair
import resolve_worker as resolver
import source_index as index


SID, AID = 9875001, 9875002
CAT = dict(id=SID, slug="ci-episode", title="星之旅 第二季", native="星の旅 第2期",
           position=SID, year=2025, tags=[], synopsis="旅", poster="", anilist=AID)
JP = dict(id=AID, title={"native":CAT["native"]}, startDate={"year":2025}, duration=24,
          countryOfOrigin="JP", isAdult=False, episodes=2, status="FINISHED", format="TV")


def ep(i, **kwargs):
    return {**dict(id=8000000+i, subject_id=SID, type=0, sort=i+28, ep=i, name=f"旅{i}",
                   airdate="2025-01-01",duration="00:23:51"), **kwargs}


class CatalogTest(unittest.TestCase):
    def test_programs_are_pinned_independently_of_the_hls_catalog(self):
        self.assertEqual([(n, backup.PROGRAMS[2166, n].part) for n in (189, 263, 281, 335)],
                         [(189, 8), (263, 62), (281, 80), (335, 334)])
        part = backup.PROGRAMS[2166, 263]
        self.assertEqual(part.chapter, 432955)
        self.assertIn("cid=68312991&p=62&", part.manifest)
        other = backup.PROGRAMS[2166, 281]
        self.assertEqual(backup.program_catalog([asdict(part)])[(2166, 263)], part)
        for diff in (dict(cid=part.cid), dict(part=part.part), dict(episode=263),
                     dict(chapter=part.chapter), dict(part=0), dict(seconds=0), dict(token="")):
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                backup.program_catalog([asdict(part), {**asdict(other), **diff}])

    def test_rollback_check_never_enters_the_writer(self):
        value = "1"*64
        args = ["reviewed_repair.py", "42.after.json", "--check-rollback", value]
        with patch("sys.argv", args), patch.object(index, "connect") as connect, \
                patch.object(repair, "check_rollback") as check, patch.object(repair, "rollback") as write, \
                patch("builtins.print"):
            repair.main()
            db = connect.return_value.__enter__.return_value
            db.transaction.assert_called_once_with()
            db.execute.assert_called_once_with("SET TRANSACTION READ ONLY")
            check.assert_called_once_with(db, Path(args[1]), value)
            write.assert_not_called()

    def test_embed_waits_for_media_duration_but_rechecks_after_seeking(self):
        clip = backup.BACKUPS[145][0]
        video = Mock()
        video.evaluate.side_effect = [1290, 1290, 1288.793, 1290]
        self.assertEqual(embedded._duration(video, clip, [], initial=True), 1288.793)
        self.assertEqual(video.page.wait_for_timeout.call_count, 2)
        with self.assertRaisesRegex(ValueError, "片长不符"):
            embedded._duration(video, clip, [])
        self.assertEqual(video.evaluate.call_count, 4)
        for wrong in (1290, 1288, float("nan"), None, True):
            video = Mock()
            video.evaluate.return_value = wrong
            with self.assertRaisesRegex(ValueError, "片长不符"):
                embedded._duration(video, clip, [], initial=True)
            self.assertEqual(video.page.wait_for_timeout.call_count, 25)

    def test_refusal_cannot_be_reported_as_duration_change_or_timeout(self):
        clip = backup.BACKUPS[145][0]
        video = Mock()
        video.evaluate.return_value = 1290
        with self.assertRaisesRegex(embedded.webview.Blocked, "HTTP 412"):
            with embedded._watch_refusals(clip) as blocked:
                video.page.wait_for_timeout.side_effect = lambda ms: blocked.append(412)
                embedded._duration(video, clip, blocked, initial=True)
        self.assertEqual(video.evaluate.call_count, 1)
        with self.assertRaisesRegex(embedded.webview.Blocked, "HTTP 429"):
            with embedded._watch_refusals(clip) as blocked:
                blocked.append(429)
                raise TimeoutError

    def test_part_duration_comes_from_the_last_media_segment(self):
        clip = backup.BACKUPS[150][0]
        video = Mock()
        video.evaluate.side_effect = [1290, [1290, 1289.04], [1289.04, 1289.04]]
        self.assertEqual(embedded._targets(video, clip, [], {clip.cid}),
                         (1289 * .55, 1274, 1284))
        self.assertEqual(embedded._duration(video, clip, [], tail=True), 1289.04)
        for pair in ([1290,1289], [1289,1290], [1288,1289], [1289,None], [1289,float("nan")]):
            video = Mock()
            video.evaluate.return_value = pair
            with self.assertRaisesRegex(ValueError, "片长不符"):
                embedded._duration(video, clip, [], tail=True)
        for cids in (set(), {clip.cid + 1}, {clip.cid,clip.cid + 1}):
            with self.assertRaisesRegex(ValueError, "分 P"):
                embedded._targets(video, clip, [], cids)
        video.evaluate.return_value = 1300
        with self.assertRaisesRegex(ValueError, "初始时长"):
            embedded._targets(video, clip, [], {clip.cid})
        single = embedded.PLAYERS[0]
        video.evaluate.return_value = single.seconds
        self.assertEqual(embedded._targets(video,single,[],set()),
                         (single.seconds * .55, single.seconds - 15))

    def test_calibration_pins_directory_and_tail_separately(self):
        clip = backup.BACKUPS[150][0]
        end = clip.seconds-4
        observations = [dict(start=clip.seconds, duration=end+.01*i, buffered=end,
                             cid=clip.cid, part=clip.part, sha=str(i)*64) for i in range(1,4)]
        row = dict(episode=150, original=asdict(clip), primary=backup.CUT.entries[150].signature,
                   observations=observations, seconds=end, comparison="a"*64)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"timings.json"

            def load(*records):
                raw = json.dumps(records).encode()
                path.write_bytes(raw)
                return backup.calibrated(path, sha256(raw).hexdigest())

            item, = load(row)[150]
            self.assertEqual(backup.BACKUPS[150], (clip,))
            self.assertEqual((item.seconds, item.directory_seconds, item.manifest),
                             (end,clip.seconds,clip.manifest))
            video = Mock()
            video.evaluate.return_value = clip.seconds
            self.assertEqual(embedded._targets(video, item, [], {clip.cid})[-1], end-5)
            video.evaluate.return_value = clip.seconds-2
            with self.assertRaises(ValueError):
                embedded._targets(video, item, [], {clip.cid})
            video.evaluate.side_effect = [[end, end-2]]*13 + [[end,end]]
            self.assertEqual(embedded._duration(video, item, [], tail=True), end)
            for bad in [dict(row, original=asdict(replace(clip, part=5))),
                        dict(row, primary="b"*64), dict(row, seconds=end-1),
                        dict(row, observations=observations[:2]),
                        dict(row, observations=observations[:1]*3), dict(row, comparison="")]:
                with self.assertRaises(ValueError):
                    load(bad)
            for bad in [dict(cid=clip.cid+1),dict(part=clip.part+1),dict(buffered=end-2),
                        dict(duration=end+.35),dict(start=end-3)]:
                rows = observations[:2]+[dict(observations[-1],**bad)]
                with self.assertRaises(ValueError):
                    load(dict(row,observations=rows))
            with self.assertRaises(ValueError):
                load(row,row)
            with self.assertRaises(ValueError):
                backup.calibrated(path, "c"*64)

    def test_cid_required_even_when_the_position_and_length_match(self):
        clip = backup.BACKUPS[23][0]
        self.assertEqual(clip.chapter,103326)
        self.assertIn("&cid=16558797&p=26&",clip.manifest)
        proof = self.proof(clip)
        with self.assertRaisesRegex(ValueError,"分 P"):
            clip.check(proof)
        with self.assertRaisesRegex(ValueError,"分 P"):
            clip.check(dict(proof,cid=clip.cid+1))
        clip.check(dict(proof,cid=clip.cid))
        for parts in ([[1,1,630],[2,1,621]],[[2,1,630],[1,2,621]],[[1,True,635]],[]):
            with self.assertRaises(ValueError):
                backup.catalog([dict(subject=clip.subject,id=clip.id,token=clip.token,episodes=[
                    dict(episode=clip.episode,chapter=clip.chapter,title=clip.title,parts=parts)])])

    def test_embedded_proof_requires_the_exact_episode_and_both_seeks(self):
        item = embedded.PLAYERS[0]
        proof = self.proof(item)
        item.check(proof)
        for changed in (dict(episode=99),dict(chapter=2),dict(duration=float("nan")),dict(token="错集"),
                        dict(manifest=item.manifest+"&index=2"),dict(duration=item.seconds+1),dict(frames=1),
                        dict(time=1),dict(middle=1),dict(height=0),dict(mode="direct")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                item.check({**proof,**changed})
        for bad in ("av1#","BV0123456789?","av1２","av1&p=2"):
            with self.assertRaises(ValueError):
                replace(item,id=bad).manifest

    @staticmethod
    def proof(item):
        return dict(mode="embed",chapter=item.chapter,episode=item.episode,token=item.token,
                    duration=item.seconds,manifest=item.manifest,height=240,frames=125,
                    time=item.seconds-12,middle=item.seconds*.55)

    def parse(self, items, source="api", **meta):
        row = dict(id=SID, series=dict(anilist_id=AID), max_episode=2, _identity={**JP,**meta})
        return list(bgm.normalize(row,items,source,date(2026,1,1)).values())

    def test_subject_identity_and_complete_pages(self):
        for data in ([],[ep(1),ep(1)],[ep(1,subject_id=SID+1)],[ep(0,sort=float("nan"))],
                     [ep(1,sort=True)],[ep(1,type=-1)]):
            with self.assertRaises(ValueError):
                self.parse(data)
        for flags in (dict(isAdult=True),dict(countryOfOrigin="CN"),dict(id=3)):
            with self.assertRaises(ValueError):
                self.parse([ep(1)],**flags)
        with self.assertRaises(ValueError):
            bgm.fetch(SID,read=lambda p:dict(total=2,offset=0,limit=100,data=[ep(1)]))
        with patch.object(bgm.time,"sleep"):
            rows=bgm.fetch(SID,read=lambda p:dict(total=101,offset=p["offset"],limit=100,
                data=[ep(i+1) for i in range(p["offset"],min(101,p["offset"]+100))]))
            self.assertEqual(rows[-1]["ep"],101)

    def test_regular_only_and_ambiguous_numbers(self):
        data=self.parse([ep(1,sort=823),ep(2,sort=823),ep(3,type=1,sort=823)])
        self.assertEqual([e["state"] for e in data],["conflict","conflict","reference"])
        self.assertEqual([e["state"] for e in self.parse([ep(1),ep(2,ep=1)])],["conflict"]*2)
        for values in (dict(airdate="2099-09-01"),dict(type=2),dict(sort=1.5),dict(ep=None)):
            self.assertEqual(self.parse([ep(1,**values)])[0]["state"],"reference")
        self.assertEqual(self.parse([ep(1,airdate="2099")],status="RELEASING")[0]["state"],"reference")

    def test_verified_calendar_requires_the_exact_old_record(self):
        seen = set()
        for slug, dates in bgm._BROADCAST_DATES.items():
            subject = int(slug.removeprefix("bgm-"))
            self.assertEqual(slug, f"bgm-{subject}")
            for key, (local, number, stale, new) in dates.items():
                self.assertNotIn(key, seen)
                seen.add(key)
                self.assertNotEqual(date.fromisoformat(stale), date.fromisoformat(new))
                row = dict(kind=0, ep=local, number=number, id=int(key), air_date=stale)
                self.assertEqual(bgm.broadcast_day(subject, row), new)
                self.assertEqual(bgm.broadcast_day(subject+100000, row), stale)
                for diff in (dict(kind=1), dict(ep=local+1), dict(number=number+1),
                             dict(id=99999999), dict(air_date="2001-05-06"), dict(air_date=None)):
                    changed = dict(row, **diff)
                    self.assertEqual(bgm.broadcast_day(subject, changed), changed["air_date"])
        self.assertGreaterEqual(len(seen), 287)
        self.assertEqual(bgm._BROADCAST_DATES["bgm-2782"]["24607"],
                         [142,362,"2009-01-07","2010-01-07"])

    def test_calendar_does_not_release_the_next_episode_a_year_early(self):
        row = dict(id=899, max_episode=1226, series=dict(anilist_id=235),
                   _identity=dict(JP, id=235, status="RELEASING"))
        raw = ep(1226, sort=1226, subject_id=899, id=1775690, airdate="2026-01-09")
        def state(day):
            return bgm.normalize(row, [raw], "api", day)[raw["id"]]
        early = state(date(2027, 1, 8))
        self.assertEqual(early["state"], "reference")
        self.assertEqual(early["air_date"], raw["airdate"])
        self.assertEqual(state(date(2027, 1, 9))["state"], "eligible")
        raw["airdate"] = "2027-01-20"
        self.assertEqual(state(date(2027, 1, 9))["state"], "reference")

    def test_sort_is_not_a_season_number(self):
        self.assertEqual(self.parse([ep(1),ep(2)],"archive")[0]["state"],"reference")
        self.assertEqual(self.parse([ep(1,sort=1)],"archive")[0]["state"],"reference")
        first=self.parse([ep(1,sort=1),ep(2,sort=2)],"archive")[0]
        self.assertEqual((first["state"],first["ep"],first["seconds"]),("eligible",1,1431))
        self.assertEqual(bgm.seconds({"duration_seconds":1455,"duration":"24m"}),1455)
        self.assertIsNone(bgm.seconds({"duration":"00:65:77"}))


class BindTest(unittest.TestCase):
    def setUp(self):
        self.db=psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(self.db.close)
        self.addCleanup(self.db.rollback)
        self.sql=self.db.execute
        self.sql("SELECT 1")  # bootstrap 和 ensure 的子事务随本用例回滚。
        index.bootstrap(self.db,[CAT],{str(AID):JP})
        self.row=index.directory(self.db)[0][AID]
        bgm.ensure(self.db)
        self.cfg=next(p for p in feed.load_providers() if p["id"]=="age")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('age')")
        self.item=feed.FeedItem("/detail/20250002",CAT["title"],2025,"日本","","v1")
        index.save_page(self.db,"age",feed.FeedPage([self.item],1,1,False,1),False)
        self.links={i+28:[("暴风",f"https://www.agedm.io/play/20250002/2/{i}")] for i in (1,2)}

    def bind(self):
        index.bind(self.db,self.cfg,self.item,self.row,self.links,dict(useWebview=True))

    def test_backup_requires_exact_primary_and_both_halves(self):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug,SID))
        self.row["series"]["slug"] = slug
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"api")
        self.links = {n-28: links for n,links in self.links.items()}
        self.bind()
        self.sql("UPDATE series SET published=true WHERE anilist_id=%s",(AID,))
        self.sql("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                     VALUES(%s,'maccms','量子',%s,true,600)""",(slug+"-lzizy",slug))
        entries = {}
        for n,eid in self.sql("SELECT ep,episode_id FROM bangumi_chapter WHERE subject_id=%s",(SID,)):
            self.sql("UPDATE episode SET published=true,duration_seconds=1500 WHERE id=%s",(eid,))
            url = f"https://media.invalid/{n}.m3u8"
            self.sql("""INSERT INTO playback_line(episode_id,name,priority,manifest,provider,quality)
                        VALUES(%s,'量子',20,%s,%s,'HLS')""",(eid,url,slug+"-lzizy"))
            entries[n] = editions.Entry(n,8000000+n,1500,1480000,editions.digest([("lzm3u8",url)]))
        cut = replace(backup.CUT,subject=SID,anilist=AID,entries=entries)
        clips = {n:tuple(replace(backup.BACKUPS[23][0],subject=SID,episode=n,title=f"旅{n}",
                                 chapter=8000000+n,part=10*n+i,cid=100*n+i) for i in range(n))
                 for n in (1,2)}
        proofs = {n:[dict(CatalogTest.proof(c),cid=c.cid) for c in group] for n,group in clips.items()}
        with patch.object(backup,"CUT",cut), patch.object(backup,"BACKUPS",clips), TemporaryDirectory() as tmp:
            folder = Path(tmp)
            before = [backup.inspect(self.db,n) for n in (1,2)]
            with self.assertRaisesRegex(ValueError,"分篇"):
                backup.publish(self.db,before,{1:proofs[1],2:proofs[2][:1]},folder)
            with self.db.transaction(force_rollback=True):
                self.sql("UPDATE playback_line SET enabled=false WHERE id=%s",(before[1]["primary"]["id"],))
                with self.assertRaisesRegex(ValueError,"正片"):
                    backup.publish(self.db,before,proofs,folder)
            sha = backup.publish(self.db,before,proofs,folder)
            def active():
                return self.sql("""SELECT quality,count(*) FROM playable_line WHERE episode_id=ANY(%s)
                    GROUP BY quality ORDER BY quality""",([r["eid"] for r in before],)).fetchall()
            self.assertEqual(active(),[("EMBED",2),("HLS",2)])
            with self.assertRaisesRegex(ValueError,"主线"):
                backup.inspect(self.db,1)
            with self.db.transaction(force_rollback=True):
                self.sql("UPDATE playback_line SET priority=40 WHERE id=%s",(before[1]["primary"]["id"],))
                with self.assertRaisesRegex(ValueError,"原线已变化"):
                    backup.rollback(self.db,folder/"after.json",sha)
                self.assertEqual(active(),[("EMBED",2),("HLS",2)])
            backup.rollback(self.db,folder/"after.json",sha)
            self.assertEqual(active(),[("HLS",2)])
            self.assertEqual([p[0] for p in self.sql("""SELECT to_jsonb(l) FROM playback_line l
                WHERE provider=%s ORDER BY episode_id""",(slug+"-lzizy",))],[r["primary"] for r in before])

    def test_embedded_publish_only_missing_and_conditional_rollback(self):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug,SID))
        self.row["series"]["slug"] = slug
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"api")
        self.links = {n-28: links for n,links in self.links.items()}
        self.bind()
        entries = tuple(replace(p,subject=SID,episode=i,chapter=8000000+i,title=f"旅{i}")
                        for i,p in enumerate(embedded.PLAYERS[:2],1))
        proofs = [CatalogTest.proof(e) for e in entries]
        one,two = [r[0] for r in self.sql(
            "SELECT episode_id FROM bangumi_chapter WHERE subject_id=%s ORDER BY ep",(SID,))]
        def state():
            return self.sql("""SELECT e.duration_seconds,count(l.id) FROM episode e
                LEFT JOIN playable_line l ON l.episode_id=e.id WHERE e.id IN (%s,%s)
                GROUP BY e.id ORDER BY e.sort_order""",(one,two)).fetchall()
        self.sql("UPDATE episode SET published=true,duration_seconds=1500 WHERE id IN (%s,%s)",(one,two))
        self.sql("UPDATE series SET published=true WHERE anilist_id=%s",(AID,))
        empty = [(1500,0),(1500,0)]
        full = [(p.seconds,1) for p in entries]
        with patch.object(embedded,"PLAYERS",entries), TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for other in (replace(entries[0],title="错篇"),replace(entries[0],episode=2)):
                with self.assertRaises(ValueError):
                    embedded.inspect(self.db,other)
            with self.assertRaises(ValueError):
                embedded.publish(self.db,entries,proofs[:1],folder)
            self.sql("UPDATE source_candidate SET requested_at=now() WHERE episode_id=%s",(two,))
            with self.assertRaisesRegex(ValueError,"排队"):
                embedded.publish(self.db,entries,proofs,folder)
            self.sql("UPDATE source_candidate SET requested_at=NULL WHERE episode_id=%s",(two,))
            self.sql("UPDATE episode SET duration_seconds=1234 WHERE id=%s",(two,))
            with self.assertRaisesRegex(ValueError,"片长"):
                embedded.publish(self.db,entries,proofs,folder)
            self.sql("UPDATE episode SET duration_seconds=1500 WHERE id=%s",(two,))
            with self.db.transaction(force_rollback=True):
                self.sql("""INSERT INTO playback_line(episode_id,name,priority,manifest,provider,quality,enabled)
                    SELECT episode_id,'旧线',1,'https://example.invalid/old.m3u8',source_id,'HLS',false
                    FROM source_candidate WHERE episode_id=%s LIMIT 1""",(two,))
                with self.assertRaisesRegex(ValueError,"非空"):
                    embedded.publish(self.db,entries,proofs,folder)
            self.assertEqual(state(),empty)
            sha = embedded.publish(self.db,entries,proofs,folder)
            after = folder/"after.json"
            self.assertTrue((folder/"before.json").is_file())
            self.assertEqual(state(),full)
            with self.assertRaisesRegex(ValueError,"已登记"):
                embedded.publish(self.db,entries,proofs,folder)
            with self.assertRaisesRegex(ValueError,"摘要"):
                embedded.rollback(self.db,after,"0"*64)
            self.sql("UPDATE playback_line SET priority=901 WHERE episode_id=%s",(two,))
            with self.assertRaisesRegex(ValueError,"变化"):
                embedded.rollback(self.db,after,sha)
            self.assertEqual(state(),full)
            self.sql("UPDATE playback_line SET priority=900 WHERE episode_id=%s",(two,))
            embedded.rollback(self.db,after,sha)
            self.assertEqual(state(),empty)
            with self.assertRaises(ValueError):
                embedded.rollback(self.db,after,sha)

    def test_reviewed_replacement_and_conditional_rollback(self):
        self.check_replacement(False)

    def test_line_only_repair_never_mutates_catalog_or_queues(self):
        self.check_replacement(True)

    def test_dytt_fixed_lines_reuse_one_verified_listing_outside_write_lock(self):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug, SID))
        self.row["series"]["slug"] = slug
        cfg = next(p for p in feed.load_providers() if p["id"] == "dytt")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('dytt')")
        item = feed.FeedItem("/index.php/vod/detail/id/123456.html", CAT["title"], 2025, "日本", "", "v1")
        index.save_page(self.db, "dytt", feed.FeedPage([item], 1, 1, False, 1), False)
        bgm.store(self.db, self.row, [ep(1, sort=1), ep(2, sort=2)], "api")
        links = {i:[("dyttm3u8",f"https://vip.dytt-hot.com/{i}.m3u8")] for i in (1,2,3)}
        records = {i:editions.Entry(i+1, 8000000+i, 1440, 1440000, editions.digest(links[i+1]))
                   for i in (1,2)}
        cut = editions.Cut(SID,AID,2025,item.title,item.title,3,1440,records)
        html = (f'<html><body><main><h1>{item.title}</h1><table>' +
                ''.join(f'<tr><td>{key}</td><td>{value}</td></tr>' for key,value in
                        [('地区','日本'),('年代','2025'),('语言','日语'),('类型','日韩动漫')]) +
                '</table><ul class="dyttm3u8">' +
                ''.join(f'<li><input name="copy_dyttm3u8[]" value="第{i}集${group[0][1]}">'
                        f'<a title="第{i}集">第{i}集${group[0][1]}</a></li>' for i,group in links.items()) +
                '</ul></main></body></html>')
        with patch.dict(editions.CUTS, {("dytt",item.source):cut}), patch("kazumi.fetch") as fetch, \
                patch("webview.decode") as decode, TemporaryDirectory() as tmp:
            index.bind(self.db,cfg,item,self.row,links,{})
            self.sql("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                        VALUES ('ci-old','maccms','原线',%s,true,360)""",(slug,))
            reviews = []
            for i in (1,2):
                url = f"https://previous.invalid/{i}.m3u8"
                old = self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                    SELECT episode_id,'ci-old','旧线',1,%s,'HLS' FROM bangumi_chapter WHERE id=%s
                    RETURNING id""",(url,8000000+i)).fetchone()[0]
                reviews.append(repair.Review(SID,i,8000000+i,old,"ci-old",repair.fingerprint(url),
                                             8000003-i,"a"*64,"dytt",item.source,i+1,"b"*64))
            first = reviews[0]
            with self.assertRaises(ValueError):
                repair.fixed_line(self.db,first,lock=True)
            with self.assertRaises(ValueError):
                repair.inspect(self.db,first)
            fetch.assert_not_called()
            with patch("kazumi.fetch", side_effect=ValueError("来源 HTTP 429")):
                with self.assertRaises(repair.webview.Blocked):
                    repair.fixed_line(self.db,first)
            for bad in (html.replace("日语","英语"), html.replace("3.m3u8","1.m3u8"),
                        html.replace("2.m3u8","4.m3u8"), html.replace("vip.dytt-hot.com","localhost")):
                fetch.return_value = bad
                with self.assertRaises(ValueError):
                    repair.fixed_line(self.db,first)
            decode.assert_not_called()
            fetch.reset_mock()
            fetch.return_value = html
            pages = {}
            repair.fixed_line(self.db,first,pages=pages)
            with self.db.transaction(force_rollback=True):
                self.sql("UPDATE provider_item SET revision='v2' WHERE provider='dytt'")
                with self.assertRaises(ValueError):
                    repair.fixed_line(self.db,first,lock=True,pages=pages)
            decode.return_value = dict(height=720,duration=1440,time=61,frames=50)
            for r in reviews:
                new, check = repair.swap(self.db,None,r,Path(tmp),lines_only=True,pages=pages)
                self.assertEqual(self.sql("SELECT manifest FROM playable_line WHERE id=%s",
                                          (new,)).fetchone(),(links[r.position][0][1],))
                repair.check_rollback(self.db,Path(tmp)/f"{r.old_id}.after.json",check)
                repair.rollback(self.db,Path(tmp)/f"{r.old_id}.after.json",check)
                self.assertIsNotNone(self.sql("SELECT 1 FROM playable_line WHERE id=%s",(r.old_id,)).fetchone())
            fetch.assert_called_once()

    def check_replacement(self, only):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug, SID))
        self.row["series"]["slug"] = slug
        cfg = next(p for p in feed.load_providers() if p["id"]=="lzizy")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('lzizy')")
        item = feed.FeedItem("987654321", CAT["title"], 2025, "日本", "", "v1",
            dict(vod_play_from="main",vod_play_url="#".join(
                f"第{i}集$https://media.invalid/{i}.m3u8" for i in (1,2,3))))
        index.save_page(self.db, "lzizy", feed.FeedPage([item],1,1,False,1), False)
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"api")
        links = {i:[("main", f"https://media.invalid/{i}.m3u8")] for i in (1,2,3)}
        records = {i: editions.Entry(i+1, 8000000+i, 1440, 1440000, editions.digest(links[i+1]))
                   for i in (1,2)}
        cut = editions.Cut(SID, AID, 2025, item.title, item.title, 3, 1440, records)
        with patch.dict(editions.CUTS, {("lzizy", item.source):cut}), patch("webview.decode") as decode, \
                TemporaryDirectory() as tmp:
            index.bind(self.db,cfg,item,self.row,links,{})
            self.sql("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                        VALUES ('ci-old','maccms','旧线',%s,true,360)""",(slug,))
            url = "https://previous.invalid/1.m3u8"
            old = self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                       SELECT episode_id,'ci-old','旧线',1,%s,'HLS' FROM bangumi_chapter WHERE id=8000001
                       RETURNING id""",(url,)).fetchone()[0]
            r = repair.Review(SID,1,8000001,old,"ci-old",repair.fingerprint(url),8000002,"a"*64,
                              "lzizy",item.source,2,"b"*64)
            live = lambda: [row[0] for row in self.sql("""SELECT id FROM playable_line WHERE episode_id IN
                                                        (SELECT episode_id FROM bangumi_chapter WHERE id=8000001)""")]
            folder=Path(tmp)
            for bad in [replace(r,old_hash="c"*64),replace(r,position=1),replace(r,observed_chapter=8000001),
                        replace(r,old_card=r.new_card),replace(r,observed_chapter=9999999)]:
                with self.assertRaises(ValueError):
                    repair.swap(self.db,None,bad,folder,lines_only=only)
            decode.assert_not_called()
            decode.return_value=dict(height=720,duration=1450,time=60.8,frames=50)
            with self.assertRaises(ValueError):
                repair.swap(self.db,None,r,folder,lines_only=only)
            self.assertEqual(live(),[old])
            if only:
                def catalog_state():
                    return [self.sql(f"SELECT to_jsonb(t) FROM {tbl} t ORDER BY 1").fetchall()
                            for tbl in ("source_binding","source_candidate","provider_item",
                                        "anime_source","import_job","episode","bangumi_chapter")]
                with self.db.transaction(force_rollback=True):
                    self.sql("UPDATE source_candidate SET requested_at=now() WHERE source_id=%s",
                             (slug+"-lzizy",))
                    with self.assertRaisesRegex(ValueError,"等待重试"):
                        repair.fixed_line(self.db,r)
                with self.db.transaction(force_rollback=True):
                    self.sql("UPDATE provider_item SET title='另一季' WHERE provider='lzizy'")
                    with self.assertRaisesRegex(ValueError,"来源版本"):
                        repair.fixed_line(self.db,r)
                decode.return_value["duration"]=1440
                # 无法用前半段替换整话，也不能借站内清单隐藏后半段的跨集占用。
                pair = editions.Pair(tuple((i, 1400000, editions.digest(links[i])) for i in (2,3)),
                                     "e"*64, "media.invalid")
                joined = replace(records[1], measured_ms=2800000,
                                 signature=editions.digest([("main", pair.playlist())]))
                composite = replace(cut, entries={1: joined}, pairs={1:pair}, playback_seconds={1:2800})
                multi = replace(r, assembly=pair.checksum)
                with patch.dict(editions.CUTS, {("lzizy", item.source):composite}), \
                        patch.object(repair, "SPECIALS", ("lzizy", item.source)), \
                        self.db.transaction(force_rollback=True):
                    with self.assertRaises(ValueError):
                        repair.fixed_line(self.db, r)
                    with self.assertRaises(ValueError):
                        repair.swap(self.db, None, multi, folder)
                    with self.db.transaction(force_rollback=True):
                        sibling = self.sql("""INSERT INTO playback_line(episode_id,name,priority,manifest,quality)
                            SELECT episode_id,'另一版',9,'https://alt.invalid/index.m3u8','HLS'
                            FROM bangumi_chapter WHERE id=8000001 RETURNING id""").fetchone()[0]
                        self.assertEqual(repair.fixed_line(self.db,multi).priority, 8)
                        self.assertEqual(self.sql("SELECT priority FROM playback_line WHERE id=%s",
                                                  (sibling,)).fetchone()[0], 9)
                        self.sql("UPDATE playback_line SET priority=1 WHERE id=%s", (sibling,))
                        with self.assertRaisesRegex(ValueError,"首选位置"):
                            repair.fixed_line(self.db,multi)
                    with self.db.transaction(force_rollback=True):
                        self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                            SELECT episode_id,'ci-old','后半段',1,%s,'HLS' FROM bangumi_chapter WHERE id=8000002""",
                            (links[3][0][1],))
                        with self.assertRaisesRegex(ValueError,"占用"):
                            repair.fixed_line(self.db, multi)
                    prior = catalog_state()
                    out = folder/"multi"
                    out.mkdir()
                    result = dict(decode.return_value, duration=2800)
                    with patch.object(repair.webview, "decode", return_value=result):
                        with self.assertRaises(ValueError):
                            repair.swap(self.db, None, multi, out, lines_only=True)
                        result["checksum"] = pair.checksum
                        new, check = repair.swap(self.db, None, multi, out, lines_only=True)
                    self.assertEqual(live(), [new])
                    self.assertEqual(self.sql("SELECT manifest FROM playback_line WHERE id=%s",
                                              (new,)).fetchone()[0], pair.playlist())
                    repair.rollback(self.db, out/f"{old}.after.json", check)
                    self.assertEqual(live(), [old])
                    self.assertEqual(catalog_state(), prior)
                with self.db.transaction(force_rollback=True):
                    def drift(*args,**kwargs):
                        self.sql("UPDATE playback_line SET priority=20 WHERE id=%s",(old,))
                        return decode.return_value
                    (folder/"stale").mkdir()
                    with patch.object(repair.webview,"decode",side_effect=drift), self.assertRaisesRegex(
                            ValueError,"已变化"):
                        repair.swap(self.db,None,r,folder/"stale",lines_only=True)
                    self.assertEqual(live(),[old])
                for existing in (True,False):
                    with self.db.transaction(force_rollback=True):
                        if not existing:
                            # 只在回滚的测试事务内模拟没有候选的目标集。
                            self.sql("UPDATE source_candidate SET source_id='ci-old' WHERE source_id=%s",
                                     (slug+"-lzizy",))
                        prior = catalog_state()
                        out = folder/str(existing)
                        out.mkdir()
                        new, sha = repair.swap(self.db,None,r,out,lines_only=True)
                        self.assertEqual(live(),[new])
                        self.assertEqual(catalog_state(),prior)
                        repair.rollback(self.db,out/f"{old}.after.json",sha)
                        self.assertEqual(live(),[old])
                        self.assertEqual(catalog_state(),prior)
                return
            decode.return_value["duration"]=1440
            (folder/"failed").mkdir()
            with patch("resolve_worker.finish",return_value=False), self.assertRaises(ValueError):
                repair.swap(self.db,None,r,folder/"failed")
            self.assertEqual(live(),[old])
            self.sql("UPDATE anime_source SET kind='kazumi',rule_indexed=false WHERE id=%s",(slug+"-lzizy",))
            with self.assertRaises(ValueError):
                repair.inspect(self.db,r)
            self.sql("UPDATE anime_source SET rule_indexed=true WHERE id=%s",(slug+"-lzizy",))
            self.sql("""UPDATE source_candidate SET descriptor=jsonb_set(descriptor,'{rule}','{"useWebview":true}')
                     WHERE source_id=%s""",(slug+"-lzizy",))
            with self.assertRaises(ValueError):
                repair.inspect(self.db,r)
            self.sql("""UPDATE source_candidate SET descriptor=jsonb_set(descriptor,'{rule}','{}')
                     WHERE source_id=%s""",(slug+"-lzizy",))
            new, sha=repair.swap(self.db,None,r,folder,slow=True)
            self.assertTrue(decode.call_args.kwargs["slow_retry"])
            self.assertEqual(live(),[new])
            path=folder/f"{old}.after.json"
            repair.check_rollback(self.db,path,sha)
            self.assertEqual(live(),[new])
            with self.assertRaisesRegex(ValueError,"摘要不符"):
                repair.check_rollback(self.db,path,"c"*64)
            with self.assertRaisesRegex(ValueError,"回滚条件已改变"), self.db.transaction():
                self.sql("UPDATE playback_line SET priority=priority+1 WHERE id=%s",(new,))
                repair.check_rollback(self.db,path,sha)
            with self.assertRaisesRegex(ValueError,"回滚条件已改变"), self.db.transaction():
                self.sql("UPDATE anime_source SET enabled=false WHERE id=%s",(r.old_provider,))
                repair.check_rollback(self.db,path,sha)
            with self.assertRaisesRegex(ValueError,"回滚条件已改变"), self.db.transaction():
                self.sql("UPDATE episode SET published=false WHERE id=(SELECT episode_id FROM playback_line WHERE id=%s)",(old,))
                repair.check_rollback(self.db,path,sha)
            with self.assertRaises(ValueError):
                repair.rollback(self.db,path,"c"*64)
            self.sql("UPDATE playback_line SET priority=priority+1 WHERE id=%s",(old,))
            with self.assertRaisesRegex(ValueError,"回滚条件已改变"):
                repair.check_rollback(self.db,path,sha)
            with self.assertRaises(ValueError):
                repair.rollback(self.db,path,sha)
            self.assertEqual(live(),[new])
            self.sql("UPDATE playback_line SET priority=priority-1 WHERE id=%s",(old,))
            repair.rollback(self.db,path,sha)
            self.assertEqual(live(),[old])
            with self.assertRaisesRegex(ValueError,"回滚条件已改变"):
                repair.check_rollback(self.db,path,sha)
            with self.assertRaises(ValueError):
                repair.rollback(self.db,path,sha)

    def test_backup_requires_an_individually_reviewed_cut(self):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug, SID))
        self.row["series"]["slug"] = slug
        cfg = next(p for p in feed.load_providers() if p["id"]=="bfzy")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('bfzy')")
        item = feed.FeedItem("987654321", CAT["title"], 2025, "日本", "", "v1")
        index.save_page(self.db,"bfzy",feed.FeedPage([item],1,1,False,1),False)
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"api")
        links = {i:[("main",f"https://third.invalid/{i}.m3u8")] for i in (1,2)}
        records = {i: editions.Entry(i,8000000+i,1440,1440000,editions.digest(links[i])) for i in links}
        cut = editions.Cut(SID,AID,2025,item.title,item.title,2,1440,records,backups=frozenset({2}))
        with patch.dict(editions.CUTS,{("bfzy",item.source):cut}), patch("webview.decode") as decode:
            index.bind(self.db,cfg,item,self.row,links,{})
            for provider in ("ci-fast","ci-slow"):
                self.sql("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes)
                            VALUES (%s,'maccms',%s,%s,true,360)""",(provider,provider,slug))
                self.sql("""INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality)
                     SELECT episode_id,%s,%s,1,'https://'||%s||'.invalid/'||id||'.m3u8','HLS'
                     FROM bangumi_chapter WHERE subject_id=%s""",(provider,provider,provider,SID))
            one,two = [r[0] for r in self.sql(
                "SELECT episode_id FROM bangumi_chapter WHERE subject_id=%s ORDER BY ep",(SID,))]
            pending = resolver.pending(self.db,False)
            self.assertNotIn(one,pending)
            self.assertIn(two,pending)
            self.assertIsNone(resolver.claim(self.db,one))
            self.assertIsNone(resolver.claim(self.db,two,candidate_id=-1))
            task = resolver.claim(self.db,two)
            decode.return_value = dict(height=720,duration=1440,frames=75)
            self.assertTrue(resolver.process(self.db,None,task))
            self.assertNotIn(two,resolver.pending(self.db,False))
            self.assertEqual(self.sql("SELECT count(*) FROM playable_line WHERE episode_id=%s",
                                      (two,)).fetchone()[0],3)

    def test_link_only_by_approved_chapter_until_publish(self):
        with self.assertRaises(ValueError):
            self.bind()
        bgm.store(self.db,self.row,[ep(2),ep(1),ep(3,type=1,sort=29)],"api")
        self.bind()
        self.bind()
        rows=self.sql("""SELECT e.id,c.descriptor FROM episode e JOIN source_candidate c ON c.episode_id=e.id
            WHERE c.source_id='ci-episode-age' ORDER BY e.sort_order""").fetchall()
        self.assertEqual(len(rows),2)
        eid,desc=rows[0]
        self.assertEqual(desc["chapter"],dict(subject=SID,ep=1,sort=29,chapter=8000001))
        self.assertEqual(desc["source_numbers"],{"暴风":29})
        cfg=dict(binding=("age",self.item.source),chapter=desc["chapter"],indexed_episode_id=eid,series=self.row["series"])
        bgm.guard(self.db,cfg,1)
        for change in (dict(chapter=None),dict(indexed_episode_id=rows[1][0])):
            with self.assertRaises(ValueError):
                bgm.guard(self.db,{**cfg,**change},1)
        bgm.store(self.db,self.row,[ep(1,sort=30,name="错版"),ep(2,sort=29)],"api")
        self.assertEqual(self.sql("SELECT state,name,episode_id FROM bangumi_chapter WHERE id=8000001").fetchone(),
                         ("conflict","旅1",eid))
        with self.assertRaisesRegex(ValueError,"分集编号"):
            bgm.guard(self.db,cfg,1,lock=True)
        self.assertIsNone(self.sql("SELECT id FROM playback_line WHERE episode_id=%s",(eid,)).fetchone())

    def test_withdrawn_chapter_cannot_be_reassigned(self):
        bgm.store(self.db,self.row,[ep(1),ep(2)],"api")
        self.bind()
        bgm.store(self.db,self.row,[ep(1,id=9000001),ep(2)],"api")
        self.assertEqual(self.sql("""SELECT id,state FROM bangumi_chapter WHERE subject_id=%s ORDER BY id""",
                         (SID,)).fetchall(),[(8000001,"withdrawn"),(8000002,"matched"),(9000001,"conflict")])
        bgm.store(self.db,self.row,[ep(1,sort=1),ep(2,sort=2)],"archive")
        self.assertEqual(list(bgm.references(self.db,self.row)),[2])

    def test_bad_fetch_does_not_partially_replace(self):
        bgm.store(self.db,self.row,[ep(1),ep(2)],"api")
        with self.assertRaises(ValueError):
            bgm.store(self.db,self.row,[ep(1),ep(2,subject_id=100)],"api")
        self.assertEqual(set(bgm.references(self.db,self.row)),{1,2})

    def test_bound_cut_rechecks_actual_media_and_preserves_manual_changes(self):
        slug = f"bgm-{SID}"
        self.sql("UPDATE directory_title SET slug=%s WHERE subject_id=%s", (slug, SID))
        self.row["series"]["slug"] = slug
        cfg = next(p for p in feed.load_providers() if p["id"] == "dytt")
        self.sql("INSERT INTO provider_cursor(provider) VALUES ('dytt')")
        item = feed.FeedItem("/index.php/vod/detail/id/123456.html", CAT["title"], 2025, "日本", "", "v1")
        index.save_page(self.db, "dytt", feed.FeedPage([item], 1, 1, False, 1), False)
        bgm.store(self.db, self.row, [ep(1, sort=1), ep(2, sort=2)], "api")
        links = {i: [("m3u8", f"https://foo.invalid/{i}.m3u8")] for i in (1, 2, 3)}
        records = {i: editions.Entry(i+1, 8000000+i, 1260, 1260040, editions.digest(links[i+1]))
                   for i in (1, 2)}
        cut = editions.Cut(SID, AID, 2025, item.title, item.title, 3, 1440, records)
        with patch.dict(editions.CUTS, {("dytt", item.source): cut}), patch("webview.decode") as decode:
            index.bind(self.db, cfg, item, self.row, links, {})
            one, two = [r[0] for r in self.sql("""SELECT episode_id FROM source_candidate
                WHERE source_id=%s ORDER BY (descriptor#>>'{chapter,ep}')::int""", (slug+"-dytt",))]
            self.sql("UPDATE episode SET duration_seconds=1440 WHERE id=ANY(%s)", ([one, two],))
            self.assertTrue(resolver.claim(self.db, one).cfg["slow_retry"])
            self.sql("""UPDATE source_candidate SET lease_id=NULL,lease_until=NULL,
                        last_error='视频解码或跳转超时' WHERE episode_id=%s""", (one,))
            task = resolver.claim(self.db, one)
            self.assertTrue(task.cfg["slow_retry"])
            self.assertEqual(task.cfg["source_numbers"], {"m3u8": 2})
            decode.return_value = dict(height=720, duration=1250, frames=75)
            self.assertFalse(resolver.process(self.db, None, task))
            self.assertEqual(self.sql("SELECT duration_seconds FROM episode WHERE id=%s", (one,)).fetchone(), (1440,))
            self.sql("UPDATE source_candidate SET retry_at=now() WHERE episode_id=%s", (one,))
            task = resolver.claim(self.db, one)
            self.assertNotIn("slow_retry", task.cfg)
            decode.return_value = dict(height=720, duration=1260, frames=75)
            self.assertTrue(resolver.process(self.db, None, task))
            self.assertEqual(self.sql("SELECT duration_seconds FROM episode WHERE id=%s", (one,)).fetchone(), (1260,))
            self.sql("""UPDATE source_candidate SET requested_at=now(),last_error='视频解码或跳转超时'
                        WHERE episode_id=%s""", (two,))
            task = resolver.claim(self.db, two, demand=True)
            self.assertNotIn("slow_retry", task.cfg)
            self.sql("UPDATE episode SET duration_seconds=1390 WHERE id=%s", (two,))
            self.assertFalse(resolver.process(self.db, None, task))
            self.assertEqual(self.sql("SELECT duration_seconds FROM episode WHERE id=%s", (two,)).fetchone(), (1390,))
            self.assertIsNone(self.sql("SELECT id FROM playback_line WHERE episode_id=%s", (two,)).fetchone())
