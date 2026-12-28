"""经过复核的长篇发行版不得按数组顺序猜话号。"""
from dataclasses import asdict, replace
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from chapter_editions import CUTS, TRACKS, Cut, Entry, Pair, Story, digest, media_host, probe_seconds
import episode_match
import online_sources
import webview
from chapter_editions import additional_editions, position_tracks


class EditionsTest(unittest.TestCase):
    def setUp(self):
        self.links = {n: [("正片", f"https://media.invalid/{n}.m3u8")] for n in range(1, 5)}
        self.entry = Entry(3, 91001, 1080, 1078500, digest(self.links[3]))
        self.cut = Cut(98001, 123, 2024, "小镇", "小镇 TV", 4, 1140, {1: self.entry})
        self.item = SimpleNamespace(title=self.cut.source_title, year=2024, area="日本")
        self.row = dict(id=98001, max_episode=3,
                        series=dict(slug="bgm-98001", anilist_id=123, title="小镇", year=2024),
                        _identity=dict(id=123, format="TV", countryOfOrigin="JP", isAdult=False))
        self.cfg = dict(binding=("sample", "99"), series=self.row["series"], chapter=self.cut.reference(1),
                        source_numbers={"正片": 3}, source_title="小镇 TV", edition=asdict(self.entry))
        self.ep = dict(number=1, duration=1140, links=self.links[3])

    def addition(self, *episodes):
        return dict(provider="sample", external="99", subject=98001, anilist=123, year=2024,
                    total=4, title="小镇", source_title="小镇 TV", episodes=list(episodes))

    def test_addition_only_changes_the_reviewed_cut_and_keeps_program_duration(self):
        key = self.cfg["binding"]
        series = {key: self.cut, ("other", "1"): self.cut}
        row = [2, 1, 91002, 1080137, digest(self.links[1]), 1500]
        added = additional_editions([self.addition(row)], series)
        cut = added[key]
        self.assertEqual(series[key], self.cut)
        self.assertEqual(added["other", "1"], self.cut)
        self.assertEqual(set(self.cut.entries), {1})
        self.assertIs(cut.entries[1], self.entry)
        self.assertEqual(cut.playback_seconds, {2: 1080})
        self.assertEqual(cut.previous_seconds(2), 1500)
        refs = {n: cut.reference(n) for n in cut.entries}
        self.assertEqual(cut.align(self.row, self.item, self.links, refs),
                         {1: self.links[3], 2: self.links[1]})
        cfg = dict(self.cfg, edition=asdict(cut.entries[2]), chapter=refs[2], source_numbers={"正片": 1})
        ep = dict(number=2, duration=1500, links=self.links[1],
                  lines=[dict(manifest=self.links[1][0][1])])
        proof = dict(episode=2, duration=1080.137, road="正片")
        with patch.dict(CUTS, added):
            self.assertEqual(episode_match.check_episode(cfg, ep), 1500)
            self.assertEqual(probe_seconds(cfg, ep, proof), 1080)
            with self.assertRaises(ValueError):
                probe_seconds(cfg, ep, dict(proof, duration=1082))
            with self.assertRaises(ValueError):
                probe_seconds(cfg, dict(ep, links=self.links[2]), proof)
            with self.assertRaises(ValueError):
                probe_seconds(dict(cfg, source_numbers={"正片": 2}), ep, proof)
            with self.assertRaises(ValueError):
                probe_seconds(dict(cfg, chapter=refs[1]), ep, proof)
            with self.assertRaises(ValueError):
                episode_match.check_episode(dict(cfg, binding=("unreviewed", "1")), ep)

    def test_no_overwrite_or_reuse_of_an_existing_episode_or_split_position(self):
        key = self.cfg["binding"]
        row = [2, 1, 91002, 1080137, digest(self.links[1]), 1500]
        entry = self.addition(row)
        for field, value in (("external", "new"), ("subject", 1), ("total", 3),
                             ("anilist", 2), ("year", 2020), ("source_title", "另一季")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                additional_editions([dict(entry, **{field: value})], {key: self.cut})
        for index, bad in ((0, 1), (1, 3), (1, True), (1, 5), (2, 91001), (3, 0),
                           (4, self.entry.signature), (4, "wrong"), (5, True)):
            broken = row.copy()
            broken[index] = bad
            with self.subTest(index=index, value=bad), self.assertRaises(ValueError):
                additional_editions([self.addition(broken)], {key: self.cut})
        for batch in ([entry, entry], [self.addition(row, row)], [self.addition()]):
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                additional_editions(batch, {key: self.cut})
        split = Pair(((3, 501000, "a"*64), (4, 579000, "b"*64)), "c"*64)
        series = {key: replace(self.cut, pairs={1: split})}
        with self.assertRaises(ValueError):
            additional_editions([self.addition([2, 4, *row[2:]])], series)
        self.assertEqual(additional_editions([entry], series)[key].pairs, {1: split})

    def test_only_the_reviewed_position(self):
        refs = {1: self.cut.reference(1)}
        self.assertEqual(self.cut.align(self.row, self.item, self.links, refs), {1: self.links[3]})
        for change in ({1: self.links[3]}, {3: self.links[2], 2: self.links[3]},
                       {3: self.links[3]*2}, {4: []}, {5: self.links[1]}):
            with self.assertRaises(ValueError):
                self.cut.align(self.row, self.item, {**self.links, **change}, refs)
        for ref in ({}, {1: dict(refs[1], chapter=91002)}, {1: dict(refs[1], sort=2)}):
            with self.assertRaises(ValueError):
                self.cut.align(self.row, self.item, self.links, ref)
        for change in (dict(id=1234), dict(countryOfOrigin="US"), dict(isAdult=True), dict(format="MOVIE")):
            row = dict(self.row, _identity={**self.row["_identity"], **change})
            with self.assertRaises(ValueError):
                self.cut.align(row, self.item, self.links, refs)

    def test_version_rechecked_at_claim_and_commit(self):
        with patch.dict(CUTS, {self.cfg["binding"]: self.cut}):
            self.assertTrue(online_sources.strict(self.cfg["binding"]))
            self.assertEqual(episode_match.check_episode(self.cfg, self.ep), 1080)
            self.assertEqual(self.cut.check(self.cfg, dict(self.ep, duration=1080),
                                           dict(episode=1, duration=1078.37)), 1080)
            for change in (dict(chapter=None), dict(source_numbers={"正片": 2}), dict(edition={}),
                           dict(source_title="小镇"), dict(series=dict(self.cfg["series"], anilist_id=42))):
                with self.assertRaisesRegex(ValueError, "编号待复核"):
                    episode_match.check_episode(dict(self.cfg, **change), self.ep)
            for change in (dict(number=2), dict(links=self.links[2]), dict(duration=1100)):
                with self.assertRaisesRegex(ValueError, "编号待复核"):
                    episode_match.check_episode(self.cfg, dict(self.ep, **change))
            for duration in (1076, 1084, "1078", float("nan"), None):
                with self.assertRaisesRegex(ValueError, "时长不符"):
                    self.cut.check(self.cfg, self.ep, dict(episode=1, duration=duration))
            with self.assertRaises(ValueError):
                self.cut.check(self.cfg, self.ep, dict(episode=2, duration=1078.5))

    def test_unique_positions_and_chapters(self):
        for key, cut in CUTS.items():
            self.assertTrue(online_sources.strict(key))
            self.assertTrue(cut.entries)
            for attr in ("chapter", "signature"):
                self.assertEqual(len({getattr(v, attr) for v in cut.entries.values()}), len(cut.entries))
            positions = {(v.position, n if cut.story and n in cut.story.episodes else 0)
                         for n, v in cut.entries.items()}
            self.assertEqual(len(positions), len(cut.entries))
            self.assertTrue(cut.playback_seconds.keys() <= cut.entries.keys())
            self.assertFalse(cut.playback_seconds.keys() & cut.inserts.keys())
            for n, v in cut.entries.items():
                self.assertTrue(0 < v.position <= cut.total and n > 0 and v.chapter > 0)
                self.assertRegex(v.signature, r"^[0-9a-f]{64}$")
                self.assertTrue(webview.duration_matches((v.measured_ms-cut.inserts.get(n,0))/1000,
                                                         cut.playback_reference(n)))

    def test_short_edit_requires_the_same_episode_and_source(self):
        entry = replace(self.entry, seconds=1500, measured_ms=1375650)
        cut = replace(self.cut, entries={1:entry}, playback_seconds={1:1380})
        cfg = dict(self.cfg, edition=asdict(entry))
        ep = dict(self.ep, duration=1500, lines=[{"manifest":self.links[3][0][1]}])
        proof = dict(episode=1, duration=1375.65, road="正片")
        self.assertFalse(webview.duration_matches(proof["duration"],entry.seconds))
        with patch.dict(CUTS,{cfg["binding"]:cut}):
            self.assertEqual(cut.check(cfg,ep,proof),1500)
            self.assertEqual(probe_seconds(cfg,ep,proof),1380)
            self.assertEqual(probe_seconds(cfg,dict(ep,number=2)),1500)
            self.assertEqual(probe_seconds(dict(cfg,binding=("other","99")),ep),1500)
            for bad in (dict(proof,episode=2),dict(proof,road="备用"),dict(proof,duration=1373)):
                with self.assertRaises(ValueError):
                    probe_seconds(cfg,ep,bad)
            for stale in (dict(ep,links=self.links[2]),dict(ep,lines=[]),dict(ep,duration=1380)):
                with self.assertRaises(ValueError):
                    probe_seconds(cfg,stale,proof)

    def test_line_timing_does_not_change_the_catalog_or_other_lines(self):
        entry = replace(self.entry, position=1, seconds=1140, measured_ms=1021100,
                        signature=digest(self.links[1]))
        cut = replace(self.cut, entries={1:entry})
        cfg = dict(self.cfg, edition=asdict(entry), source_numbers={"正片":1})
        ep = dict(self.ep, links=self.links[1], lines=[{"manifest":self.links[1][0][1]}])
        proof = dict(episode=1, road="正片", duration=1021.09)
        with patch.dict(TRACKS, {cfg["binding"]:cut}):
            self.assertEqual(probe_seconds(cfg, ep), 1021.1)
            self.assertEqual(probe_seconds(cfg, ep, proof), 1021.1)
            cfg["name"] = "测试"
            cfg["series"]["homepage"] = "https://example.invalid"
            with patch("webview.decode",return_value=dict(height=720,frames=3,duration=1021.09)) as decode:
                log = []
                resolved, = webview.resolve(None, cfg, {}, [ep], log, episode_number=1)
                self.assertEqual(decode.call_args.args[3], 1021.1)
                self.assertEqual(resolved["duration"], 1140)
                self.assertEqual(probe_seconds(cfg, resolved, log[0]), 1021.1)
            other = dict(ep, number=2, links=self.links[2], lines=[{"manifest":self.links[2][0][1]}])
            self.assertEqual(probe_seconds(cfg, other), 1140)
            with self.assertRaisesRegex(ValueError, "编号待复核"):
                probe_seconds(cfg, dict(ep, number=2))
            self.assertEqual(probe_seconds(dict(cfg, binding=("other","99")), ep), 1140)
            self.assertEqual(ep["duration"], 1140)
            for change in (dict(edition=None), dict(chapter=None), dict(source_numbers={"正片":2})):
                with self.assertRaises(ValueError):
                    probe_seconds(dict(cfg, **change), ep)
            for bad in (dict(proof, duration=1023), dict(proof, episode=2), dict(proof, road="其他")):
                with self.assertRaises(ValueError):
                    probe_seconds(cfg, ep, bad)
            for change in (dict(lines=[]), dict(lines=[{"manifest":"https://media.invalid/2.m3u8"}]),
                           dict(links=self.links[2])):
                with self.assertRaises(ValueError):
                    probe_seconds(cfg, dict(ep, **change), proof)

    def test_insert_is_pinned_to_one_track_and_still_checks_actual_runtime(self):
        ep = dict(self.ep, duration=1080, lines=[{"manifest":self.links[3][0][1]}])
        entry = replace(self.entry, measured_ms=self.entry.measured_ms + 19066)
        cut = replace(self.cut, entries={1:entry}, inserts={1:19066})
        cfg = dict(self.cfg,edition=asdict(entry))
        with patch.dict(CUTS,{cfg["binding"]:cut}):
            self.assertAlmostEqual(probe_seconds(cfg,ep), 1099.066)
            self.assertEqual(probe_seconds(cfg,dict(ep,number=2)),1080)
            self.assertAlmostEqual(probe_seconds(cfg,ep,dict(episode=1,duration=1097.566,road="正片")),1099.066)
            with self.assertRaisesRegex(ValueError,"时长不符"):
                probe_seconds(cfg, ep, dict(episode=1, duration=1078.5, road="正片"))

    def test_lupin_preserves_unreviewed_episodes(self):
        key = ("chang","89782")
        self.assertFalse(online_sources.strict(key))
        cut = TRACKS[key]
        self.assertEqual((cut.subject,cut.anilist,cut.total), (36359,1425,155))
        self.assertEqual({n:(e.position,e.chapter) for n,e in cut.entries.items()},
                         {34:(34,154264),83:(83,268589)})

    def test_partial_remap_reserves_the_original_position(self):
        refs = {1: self.cut.reference(1)}
        result = self.cut.tracked_links(self.row, self.item, self.links, refs)
        self.assertEqual(result, {1:self.links[3], 2:self.links[2], 4:self.links[4]})
        with patch.dict(TRACKS, {self.cfg["binding"]:self.cut}):
            episode_match.check_episode(self.cfg, self.ep)
            self.assertEqual(probe_seconds(self.cfg, self.ep), 1078.5)
            for n, pos in [(3,3), (2,3), (1,1)]:
                stale = dict(self.ep, number=n, links=self.links[pos])
                with self.assertRaisesRegex(ValueError, "编号待复核"):
                    episode_match.check_episode(self.cfg, stale)
                with self.assertRaisesRegex(ValueError, "编号待复核"):
                    probe_seconds(self.cfg, stale)
            other = dict(self.ep, number=2, links=self.links[2])
            self.assertEqual(probe_seconds(self.cfg, other), 1140)
            with self.assertRaises(ValueError):
                episode_match.check_episode(dict(self.cfg, source_numbers={"正片":1}), self.ep)

    def test_sparse_sources_map_independently_and_preserve_holes(self):
        def version(site, total, positions):
            return dict(provider=site, external="9", subject=98001, anilist=123, year=2024,
                        title="小镇", source_title="小镇 TV", total=total, seconds=1140,
                        episodes=[[n,p,91000+n,1078500,digest(self.links[p]),ok,1080]
                                  for n,p,ok in positions])
        a = version("a",4,[(1,3,True),(2,4,False),(3,1,True)])
        b = version("b",2,[(1,1,True),(3,2,True)])
        tracks = position_tracks([a,b], {})
        left, right = tracks["a","9"], tracks["b","9"]
        refs = {n:dict(subject=98001, chapter=91000+n, ep=n, sort=n) for n in (1,2,3)}
        self.assertEqual(left.observed[2].position,4)
        self.assertNotIn(2,left.entries)
        with self.assertRaises(ValueError):
            left.check_track(self.cfg,dict(self.ep, number=2, links=self.links[4]))
        # 缺失位置 2，位置 4 只有题名观测，仍能取到位置 3 对应的第一话。
        raw = {n:self.links[n] for n in (1,3,4)}
        self.assertEqual(left.tracked_links(self.row,self.item,raw,refs),{1:raw[3],3:raw[1]})
        self.assertEqual(right.tracked_links(self.row,self.item,{1:raw[1],2:raw[3]},refs),{1:raw[1]})
        self.assertEqual(right.tracked_links(self.row,self.item,dict(list(self.links.items())[:2]),refs),
                         {1:self.links[1],3:self.links[2]})
        dup = {**raw,2:[("正片",raw[3][0][1]+"?s=1")]}
        self.assertEqual(left.tracked_links(self.row,self.item,dup,refs),{3:raw[1]})
        changed = {**refs,3:dict(refs[3],chapter=123)}
        self.assertEqual(left.tracked_links(self.row,self.item,raw,changed),{1:raw[3]})
        self.assertEqual(left.tracked_links(self.row,self.item,{**raw,1:raw[1]*2},refs),{1:raw[3]})
        with self.assertRaises(ValueError):
            left.tracked_links(self.row,SimpleNamespace(title="小镇 TV",year=2024,area="美国"),raw,refs)
        for bad in ([a,a], [version("c",3,[(1,1,True),(2,1,False)])],
                    [version("c",2,[(1,3,True)])], [version("c",4,[(1,1,1)])]):
            with self.assertRaises(ValueError):
                position_tracks(bad,{})

    def test_kochikame_uses_reviewed_titles_only(self):
        cut = TRACKS["lzizy","72344"]
        self.assertEqual((cut.subject, cut.anilist, cut.total), (2166,3545,342))
        self.assertEqual((cut.entries[118].chapter,cut.entries[118].position), (432810,116))
        self.assertEqual((cut.entries[121].chapter,cut.entries[121].position), (432813,119))
        self.assertNotIn(124, {e.position for e in cut.entries.values()})

    def test_cut_only_duration_cannot_be_borrowed_by_another_station(self):
        with patch.dict(CUTS, {self.cfg["binding"]: self.cut}):
            other = dict(self.cfg, binding=("other", "101"))
            with self.assertRaisesRegex(ValueError, "编号待复核"):
                episode_match.check_episode(other, dict(self.ep, duration=1080))
            episode_match.check_episode(other, dict(self.ep, number=2, duration=1080))

    def test_no_specials_or_date_sorting(self):
        version = CUTS["lzizy", "64564"].entries
        self.assertEqual([version[n].position for n in (1, 10, 11, 23, 24, 70)], [2, 11, 13, 26, 27, 79])
        self.assertEqual([version[n].position for n in (83, 104, 200, 202, 211, 214, 221, 294)],
                         [99, 129, 241, 243, 257, 261, 269, 349])
        self.assertFalse({1, 12, 24, 32, 39, 43, 244, 245, 260, 268, 283, 322, 342, 348}
                         & {v.position for v in version.values()})
        self.assertEqual([version[n].position for n in (72, 125, 213, 220)], [82, 153, 259, 267])
        self.assertNotIn(56, version)
        for n, pair in CUTS["lzizy", "64564"].pairs.items():
            self.assertEqual(version[n].signature, digest([("lzm3u8", pair.playlist())]))
            self.assertNotIn(version[n].signature, [sig for _, _, sig in pair.sources])

    def test_both_parts_and_final_program_are_pinned(self):
        pair = Pair(tuple((p, 500000, digest(self.links[p])) for p in (3,4)), "c"*64)
        complete = [("正片", pair.playlist())]
        record = replace(self.entry, signature=digest(complete))
        cut = replace(self.cut, pairs={1: pair}, entries={1: record})
        refs = {1: cut.reference(1)}
        self.assertEqual(cut.align(self.row, self.item, self.links, refs), {1: complete})
        for p in (3,4):
            links = {**self.links, p: [("正片", "https://media.invalid/other.m3u8")]}
            with self.assertRaises(ValueError):
                cut.align(self.row, self.item, links, refs)
        with self.assertRaises(ValueError):
            replace(cut, pairs={1: replace(pair, checksum="d"*64)}).align(self.row,self.item,self.links,refs)
        with self.assertRaises(ValueError):
            cut.check(dict(self.cfg, edition=asdict(record)), self.ep)

    def test_multi_part_reserves_each_consecutive_position(self):
        sections = tuple((p, 1200000, digest(self.links[p])) for p in range(1, 5))
        pair = Pair(sections, "b"*64)
        program = [("正片", pair.playlist())]
        first = replace(self.entry, position=1, signature=digest(program))
        cut = replace(self.cut, pairs={1: pair}, entries={1: first})
        refs = {1: cut.reference(1)}
        self.assertEqual(cut.align(self.row, self.item, self.links, refs), {1: program})
        for bad in [sections[1:], sections[:1], sections[::2], sections[::-1], sections[:2]*2]:
            with self.assertRaises(ValueError):
                replace(pair, sources=bad).group(self.links, first)
        with self.assertRaisesRegex(ValueError, "重复"):
            replace(cut, entries={1: first, 2: self.entry}).align(self.row, self.item, self.links, refs)
        with self.assertRaises(ValueError):
            replace(pair, checksum="../path").playlist()

    def test_two_stories_reserve_one_source_and_never_publish_the_unsplit_file(self):
        pin = sha256(self.links[3][0][1].encode()).hexdigest()
        story = Story(self.cut.subject, 3, (1, 3), pin, "media.invalid")
        groups = {n: [("正片", story.playlist(n))] for n in story.episodes}
        entries = {n: replace(self.entry, chapter=91000+n, signature=digest(g)) for n,g in groups.items()}
        cut = replace(self.cut, story=story, entries=entries)
        refs = {n: cut.reference(n) for n in entries}
        self.assertEqual(cut.align(self.row,self.item,self.links,refs), groups)
        self.assertNotEqual(groups[1],groups[3])
        for bad in (replace(cut, story=None), replace(cut, entries={1:entries[1]}),
                    replace(cut, entries={**entries,2:self.entry}),
                    replace(cut, story=replace(story, entry="c"*64)),
                    replace(cut, story=replace(story, episodes=(1,1)))):
            with self.assertRaises(ValueError):
                bad.align(self.row,self.item,self.links,refs)
        a = CUTS["chang","123356"].story.playlist(75)
        b = CUTS["dytt","/index.php/vod/detail/id/21060.html"].story.playlist(75)
        self.assertNotEqual(media_host(a),media_host(b))
        self.assertEqual(media_host(a+"?host=bad"),"anime.saop.cc")

    def test_append_only_series_does_not_guess_the_next_episode(self):
        extended = {**self.links, 5: [("正片", "https://media.invalid/5.m3u8")]}
        refs = {1: self.cut.reference(1)}
        with self.assertRaises(ValueError):
            self.cut.align(self.row, self.item, extended, refs)
        cut = replace(self.cut, ongoing=True)
        self.assertEqual(cut.align(self.row, self.item, extended, refs), {1: self.links[3]})
        for bad in ({n:self.links[n] for n in (1,2,3)}, {**extended, 5:self.links[1]},
                    {**extended, 3:self.links[2], 2:self.links[3]}, {**self.links, 6:extended[5]}):
            with self.assertRaises(ValueError):
                cut.align(self.row, self.item, bad, refs)

    def test_split_and_cumulative_numbers_have_different_meanings(self):
        # 同一来源在不同时期的拆分数量也不相同。
        third = CUTS["chang", "562"]
        for n, pos, chapter in ((22,23,810), (246,265,20352), (577,628,37965)):
            self.assertEqual(third.entries[n].position, pos)
            self.assertEqual(third.reference(n), dict(subject=899, chapter=chapter, ep=n, sort=n))
        for key in (("lzizy", "32475"), ("dytt", "/index.php/vod/detail/id/14379.html")):
            cut = CUTS[key]
            for n, pos, chapter in ((235,254,20341), (327,352,20433)):
                self.assertEqual(cut.entries[n].position, pos)
                self.assertEqual(cut.reference(n), dict(subject=899, chapter=chapter, ep=n, sort=n))
        cut = CUTS["bfzy", "14902:range:2782"]
        self.assertEqual(cut.reference(483), dict(subject=2782, chapter=674482, ep=483, sort=703))
        derived = replace(self.cut, source_year=2001, cumulative=True)
        self.assertFalse(derived.agrees(self.row, self.item.title, self.item.year))
        self.assertTrue(derived.agrees(self.row, self.item.title, 2001))
        with self.assertRaises(ValueError):
            derived.align(self.row, SimpleNamespace(title=self.item.title, area="日本", year=2001),
                          self.links, {1:self.cut.reference(1)})

    def test_same_cut_is_checked_for_both_stations(self):
        first = CUTS["chang", "123356"].entries
        second = CUTS["dytt", "/index.php/vod/detail/id/21060.html"].entries
        self.assertEqual(first.keys(), second.keys())
        self.assertEqual(CUTS["dytt", "/index.php/vod/detail/id/21060.html"].inserts, {209:19066})
        self.assertEqual((second[209].position, second[209].chapter), (210,1689379))
        legacy = episode_match.EDITIONS["chang", "123356"]
        for n, v in first.items():
            other = second[n]
            if n in legacy.episodes:
                self.assertEqual(tuple(legacy.episodes[n]), (v.position, v.signature))
            self.assertEqual((v.chapter, v.position, v.seconds), (other.chapter, other.position, other.seconds))
            self.assertNotEqual(v.signature, other.signature)
            self.assertEqual(other.measured_ms - v.measured_ms, 0 if n==77 else 19066)
        self.assertEqual((second[102].position, second[167].position), (100, 168))
        self.assertEqual([second[n].position for n in (297, 298, 311, 312)],
                         [298, 297, 312, 311])
        with self.assertRaisesRegex(ValueError, "编号待复核"):
            episode_match.check_episode(dict(binding=("other", "1"), series=dict(slug="bgm-40388")),
                                        dict(number=190, duration=first[190].seconds))
