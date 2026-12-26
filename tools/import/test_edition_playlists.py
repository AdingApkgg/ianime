"""节目索引只处理复核过的插入段。用虚构域内路径测试窗口和失败保护。"""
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
