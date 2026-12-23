import unittest
from unittest.mock import patch
import json
from popular import ranking
from popular_worker import candidates


class PopularTest(unittest.TestCase):
    def setUp(self):
        self.anime = dict(id=400602, type=2, nsfw=False, name="葬送のフリーレン", name_cn="葬送的芙莉莲",
                          meta_tags=["日本", "奇幻"], date="2023-09-29", score=8.5, summary="测试",
                          favorite=dict(wish=1, done=2, doing=3, on_hold=4, dropped=5))
        self.links = {"items": [{"lang": "ja", "sites": [{"site": "bangumi", "id": "400602"},
                                {"site": "other"}, {"site": "aniList", "id": "154587"}]}]}

    def test_collect_counts_and_japan(self):
        a = self.anime
        rows = ranking([a, a, dict(a, id=7, score=9.9, favorite=dict(a["favorite"], done=0)),
                        dict(a,id=2,nsfw=True), dict(a,id=3,meta_tags=["美国"]),
                        dict(a,id=4,type=3),dict(a,id=5,meta_tags=["日本", "中国"])], self.links, 2)
        self.assertEqual([(r["slug"], r["favorites"]) for r in rows], [("frieren",15),("bgm-7",13)])
        self.assertEqual(rows[0]["anilist"],154587)
        with self.assertRaises(ValueError):
            ranking([a], self.links, 2)

    @patch("popular_worker.kazumi.fetch")
    def test_mapping_alone_is_not_identity(self, fetch):
        row = dict(ranking([self.anime],self.links,1)[0], slug="bgm-123")
        anime = dict(id=154587,title={"native":row["native"]},countryOfOrigin="JP",isAdult=False,
                     duration=24,startDate={"year":2023},status="FINISHED",episodes=28,bannerImage=row["poster"])
        for props in [{"isAdult":True},{"countryOfOrigin":"CN"},{"title":{"native":"外传"}},
                      {"startDate":{"year":2024}},{"episodes":None},{}]:
            fetch.return_value = json.dumps({"data":{"Page":{"media":[{**anime,**props}]}}})
            self.assertEqual(len(candidates([row])),0 if props else 1)
