import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import chart_snapshot as snapshot


def anime(n, tags=None):
    return dict(id=n, type=2, nsfw=False, name=f"作品{n}", name_cn="", score=8.0,
                date="2026-03-30", meta_tags=tags or ["日本","TV"], summary="",
                rating={"rank":n}, favorite=dict(wish=0,done=n,doing=1,on_hold=0,dropped=0))


class SnapshotTest(unittest.TestCase):
    def test_compact_rank_after_filtering_and_deduplication(self):
        archive = {i:anime(i) for i in range(1,7)}
        archive[2]["meta_tags"] = ["美国"]
        stream = [anime(2), anime(5), anime(5), dict(anime(3), nsfw=True), anime(4),
                  dict(anime(1), locked=True), anime(6)]
        with patch.dict(snapshot.LIMITS, rank=3):
            self.assertEqual(snapshot.collect("rank", stream, archive), {5:1,4:2,6:3})
            with self.assertRaises(ValueError):
                snapshot.collect("rank", stream[:-1], archive)

    def test_append_without_replacing_position_or_leaking_old_ranks(self):
        old = [dict(id=9, position=1, slug="bgm-9", anilist=555, ranks={"rank":1})]
        mapping = {"items":[dict(lang="ja", sites=[dict(site="bangumi",id="2"),
                                                    dict(site="aniList",id="555")])]}
        rows = snapshot.merge(old, {"trends":{2:1,1:2}, "rank":{1:1,9:2}},
                              {1:anime(1),2:anime(2)}, mapping)
        self.assertEqual([r["id"] for r in rows], [9,2,1])
        self.assertEqual([r["position"] for r in rows], [1,2,3])
        self.assertEqual(rows[0]["ranks"], {"rank":2})
        self.assertEqual(rows[2]["ranks"], {"trends":2,"rank":1})
        self.assertIsNone(rows[1]["anilist"])
        self.assertEqual(old[0]["ranks"], {"rank":1})

    def test_page_offset_must_match(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for name in ("board", "board-2"):
                (root/(name+".json")).write_text(json.dumps(dict(offset=0, data=[anime(1),anime(2)])))
            with self.assertRaises(ValueError):
                list(snapshot.pages(root, "board", 2))
