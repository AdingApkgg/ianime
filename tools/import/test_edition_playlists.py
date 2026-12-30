"""节目索引只处理复核过的插入段。用虚构域内路径测试窗口和失败保护。"""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import edition_playlists as lists


class ReviewedVodTests(unittest.TestCase):
    def setUp(self):
        self.base = "https://cdn4.ryplay4.com/20260101/10000_0123abcd/1000k/hls/index.m3u8"
        rows = ["#EXTM3U", "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-VERSION:3",
                "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-TARGETDURATION:8"]
        self.names = [f"{i:032x}.ts" for i in range(13)]
        for i, name in enumerate(self.names):
            # 相同时长的另一组必须原样保留。
            if i in (0, 1, 6, 11):
                rows.append(lists.BOUNDARY)
            duration = "2.123456" if not i else "3.880000" if i in (5, 10) else "4.000000"
            rows.extend([f"#EXTINF:{duration},", name])
        self.text = "\n".join([*rows, "#EXT-X-ENDLIST", ""])
        self.review = lists.ReviewedInterval(lists.sha(self.base), lists.sha(self.text), 13, 3, 22003,
                                             (4000, 4000, 4000, 4000, 3880))

    def test_preserve_order_and_boundaries(self):
        out = lists.reviewed_vod(self.base, self.text, self.review)
        root = self.base.rsplit("/", 1)[0]
        self.assertEqual([s for s in out.splitlines() if not s.startswith("#")],
                         [root+"/"+n for n in self.names[:6]+self.names[11:]])
        self.assertEqual(out.count(lists.BOUNDARY), 3)
        self.assertTrue(out.endswith("#EXT-X-ENDLIST\n"))
        self.assertEqual(out.count("#EXTINF:3.880000,"), 1)

    def test_reject_unreviewed_inputs(self):
        for fields in (dict(group=1), dict(group=2), dict(group=4), dict(group=9), dict(start_ms=22004),
                       dict(count=12), dict(durations_ms=(4000,)*5), dict(durations_ms=(4000,))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                lists.reviewed_vod(self.base, self.text, replace(self.review, **fields))
        with self.assertRaises(ValueError):
            lists.reviewed_vod(self.base, self.text.replace(self.names[0], "e"*32+".ts"), self.review)
        with self.assertRaises(ValueError):
            lists.reviewed_vod(self.base.replace("10000", "10001"), self.text, self.review)
        for path in (self.base+"?token=1", self.base.replace("cdn4.", "cdn4.other."),
                     self.base.replace("https:", "http:"), self.base.replace("hls/", "hls/../")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                lists.reviewed_vod(path, self.text, replace(self.review, base_sha=lists.sha(path)))
        for name in (self.names[0], self.names[7]+"?x", "../"+self.names[7], "https://other.example/a.ts",
                     "#EXT-X-KEY:METHOD=AES-128", "#EXT-X-GAP", "", lists.BOUNDARY):
            bad = self.text.replace(self.names[7], name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                lists.reviewed_vod(self.base, bad, replace(self.review, playlist_sha=lists.sha(bad)))


class ProgramTest(unittest.TestCase):
    def setUp(self):
        self.source = lists.ORIGIN+"/vod/1/hls/"
        rows = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:8", "#EXT-X-MEDIA-SEQUENCE:0"]
        self.ad = [self.source + f"insert_{i}.ts" for i in range(7)]
        for i in range(90):
            if i == 74:
                rows.extend([lists.MARKER, lists.BOUNDARY])
                for ms, url in zip(lists.EXTRA, self.ad):
                    rows.extend([f"#EXTINF:{ms / 1000},", url])
                rows.append(lists.BOUNDARY)
            rows.extend(["#EXTINF:4.000000,", f"{i:017x}.ts"])
        self.sample = dict(base=self.source+"index.m3u8", playlist="\n".join([*rows, "#EXT-X-ENDLIST"]),
                           entry="a"*64)
        self.ms = 90*4000 + 25760

    def test_marked_segment_only(self):
        with patch.object(lists, "EXTRA_ID", lists.sha("\n".join(self.ad))):
            part = lists.read_part(self.sample, self.ms)
            program = lists.assemble([part])
            self.assertEqual(part.ms, 360000)
            self.assertEqual(program.count("#EXTINF:"), 90)
            self.assertNotIn("insert", program)
            self.assertNotIn(lists.BOUNDARY, program)
            self.assertEqual(program.count("#EXT-X-ENDLIST"), 1)
            with self.assertRaises(ValueError):
                lists.assemble([part, part])
            other = lists.Part("b"*64, ["#EXTINF:4,", self.source+"b"*17+".ts"], 4000, 7)
            joined = lists.assemble([part, other])
            self.assertEqual(joined.count(lists.BOUNDARY), 1)
            self.assertEqual(joined.count("#EXT-X-ENDLIST"), 1)
            self.assertIn("#EXT-X-TARGETDURATION:8", joined)
            self.assertTrue(joined.endswith(other.rows[-1]+"\n#EXT-X-ENDLIST\n"))

    def test_fail_closed(self):
        with self.assertRaises(ValueError):
            lists.read_part(self.sample, self.ms)
        with patch.object(lists, "EXTRA_ID", lists.sha("\n".join(self.ad))):
            for old, bad in [(lists.MARKER, "#other"), (lists.BOUNDARY, "#EXT-X-KEY:METHOD=AES-128"),
                             (self.ad[0], self.ad[1]), ("4.000000", "8.5"), ("6.0,", "5.9,"),
                             ("0"*17+".ts", "https://other.invalid/file.ts"), (".ts", ".ts?query"),
                             ("#EXT-X-ENDLIST", "#EXT-X-BYTERANGE:123")]:
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    lists.read_part(dict(self.sample,playlist=self.sample["playlist"].replace(old,bad,1)), self.ms)
            with self.assertRaises(ValueError):
                lists.read_part(dict(self.sample,base=self.sample["base"]+"?query"), self.ms)
            with self.assertRaises(ValueError):
                lists.read_part(self.sample, self.ms+1000)

    def test_long_special_verifies_each_window_and_every_part(self):
        origin = "https://media.invalid"
        intro = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:6",
                 "#EXT-X-MEDIA-SEQUENCE:0"]
        urls = [origin + f"/insert/{i}.ts" for i in range(7)]
        marker = [lists.MARKER, lists.BOUNDARY]
        for ms, url in zip(lists.EXTRA, urls):
            marker.extend([f"#EXTINF:{ms/1000},",url])
        marker.append(lists.BOUNDARY)
        rows = intro.copy()
        for i in range(410):
            if i in (60,396):
                rows.extend(marker)
            rows.extend(["#EXTINF:5.0,", f"{i:017x}.ts"])
        text = "\n".join([*rows,"#EXT-X-ENDLIST"])
        ms = 410*5000 + 2*sum(lists.EXTRA)

        def read(n, body=text):
            return lists.read_part(dict(entry=lists.sha(str(n)), playlist=body,
                base=origin+f"/{n}/index.m3u8"),ms,source=lists.SPECIALS)

        with patch.dict(lists.SPECIAL_MARKERS, {origin:lists.sha("\n".join(urls))}):
            parts = [read(n) for n in range(4)]
            program = lists.assemble(parts)
            self.assertEqual(program.count(lists.BOUNDARY), 3)
            self.assertEqual(program.count("#EXTINF:"), 4*410)
            self.assertNotIn("/insert/",program)
            self.assertEqual(sum(p.ms for p in parts),4*410*5000)
            for bad in (text[:text.rindex(urls[0])] + text[text.rindex(urls[0]):].replace(urls[0],urls[1]),
                        text.replace(lists.MARKER, "#EXT-X-KEY:METHOD=AES-128",1),
                        text.replace("00000000000000000.ts","../foreign.ts"),
                        text.replace("TARGETDURATION:6","TARGETDURATION:7")):
                with self.assertRaises(ValueError):
                    read(0,bad)
            with self.assertRaises(ValueError):
                lists.assemble([*parts,read(4),read(5)])

    def test_specials_require_the_reviewed_episode_and_order(self):
        original = lists.CUTS[lists.SPECIALS]
        n, start, chapter = 2000, 3000, 4000
        spec = {n: (chapter, start, (1240000, 1340000))}
        host = "https://example.invalid"

        def parse(snapshot, length, source):
            self.assertEqual(source, lists.SPECIALS)
            i = snapshot["position"]
            return lists.Part(lists.sha(str(i)), ["#EXTINF:4,", f"{host}/{i}.ts"], length-25760, 6)

        with TemporaryDirectory() as tmp, patch.dict(lists.SPECIAL_EPISODES, spec, clear=True), \
                patch.object(lists, "read_part", side_effect=parse):
            folder = Path(tmp)
            for i in (start, start+1):
                row = dict(subject=899, episode=n, chapter=chapter, position=i)
                path = folder/f"{i}.json"
                path.write_text(json.dumps(row))
            cut, programs = lists.specials(folder)
            self.assertNotIn(n, original.entries)
            self.assertEqual(cut.entries[n].seconds, original.previous)
            self.assertEqual(cut.entries[n].measured_ms, 2528480)
            self.assertEqual(cut.playback_reference(n), 2528)
            pair = cut.pairs[n]
            self.assertEqual(lists.sha(programs[pair.checksum]), pair.checksum)
            self.assertEqual(lists.program_index(cut), [
                dict(slug="bgm-899", key=str(n), checksum=pair.checksum,
                     parts=2, baseline=original.previous, ms=2528480)
            ])
            self.assertEqual(pair.host, "example.invalid")
            self.assertEqual([s[0] for s in pair.sources], [start,start+1])
            for field in ("position", "episode", "chapter", "subject"):
                path.write_text(json.dumps(dict(row, **{field: row[field]-1})))
                with self.assertRaises(ValueError):
                    lists.specials(folder)
