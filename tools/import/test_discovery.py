import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cover_cache import urls, extension
from discovery import discovery


class DiscoveryTest(unittest.TestCase):
    def test_credits_bound_to_catalog_and_voice_edition(self):
        titles = [dict(id=1,native="劇"),dict(id=2,native="劇Ⅱ")]
        subjects = [dict(id=k,name=n,type=2,nsfw=False,infobox="|话数= 12\n|导演= 甲",score_details={"9":10})
                    for k,n in [(1,"劇"),(2,"劇Ⅱ"),(3,"其他")]]
        data = {
            "person-characters":[dict(subject_id=1,character_id=3,person_id=1,type=0),
                                 dict(subject_id=1,character_id=3,person_id=2,type=3)],
            "subject-characters":[dict(subject_id=1,character_id=3,type=1,order=0)],
            "person":[dict(id=1,name="甲",career=["seiyu"]),dict(id=2,name="乙",career=["seiyu"]),
                      dict(id=3,name="动画公司")],
            "subject-persons":[dict(subject_id=1,person_id=3,position=67)],
            "subject-relations":[dict(subject_id=1,related_subject_id=i) for i in (2,3)],
        }
        result=discovery(titles,subjects,data.__getitem__)
        self.assertEqual(set(result), {1,2})
        self.assertEqual(result[1],dict(cast=["甲"],related=[2],director="甲",studio="动画公司",total=12,votes=10))
        titles[0]["native"]="不同原名"
        self.assertNotIn(1,discovery(titles,subjects,data.__getitem__))

    def test_cover_requires_exact_original_and_host(self):
        url="https://lain.bgm.tv/r/400/pic/cover/l/1a/b3/42_aA.jpg"
        with TemporaryDirectory() as td:
            path=Path(td,"searchheat.json")
            for variant in (url.replace("/42_", "/43_"), url.replace(".tv/",".tv.example/"),url+"?q=1",url):
                path.write_text(json.dumps({"data":[dict(id=42,images={"common":variant})]}))
                self.assertEqual(urls(Path(td),{42}),{42:url} if variant==url else {})
            self.assertEqual(urls(Path(td),{33}),{})
            self.assertEqual(urls(Path(td),{118335,212293}), {
                118335:"https://lain.bgm.tv/r/400/pic/cover/l/0e/ca/212293_J3Bv5.jpg"})
        self.assertIsNone(extension(b"<html>"))
        self.assertIsNone(extension(b"\xff\xd8\xffpartial"))
