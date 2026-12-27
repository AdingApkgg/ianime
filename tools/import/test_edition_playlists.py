"""节目索引只处理复核过的插入段。用虚构域内路径测试窗口和失败保护。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import edition_playlists as lists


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
