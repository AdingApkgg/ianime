"""复核过的分集编号。来源显示的序号未必等于日本播出话号。"""
from dataclasses import dataclass
import json
from pathlib import Path

from chapter_editions import CUTS, TRACKS, digest


@dataclass(frozen=True)
class Broadcast:
    aid: int
    year: int
    title: str
    native: str
    format: str
    parts: int
    minutes: int
    seconds: tuple
    bindings: frozenset


# AniList 按短篇或前后篇计，站内按完整放送版计。只接受逐组核过的来源。
# https://bgm.tv/subject/5694/ep 和 https://www.b-ch.com/titles/1106/
# https://bgm.tv/subject/181354/ep 和 https://www.b-ch.com/titles/5342/001
BROADCASTS = {
    5694: Broadcast(721, 2002, "萩萩公主", "プリンセスチュチュ", "TV", 38, 16,
                    (1436,)*25+(1440,), frozenset({
                        ("lzizy","83292"), ("modu","2661"), ("ryzy","10048"), ("uku","32896")})),
    181354: Broadcast(21804, 2016, "齐木楠雄的灾难", "斉木楠雄のΨ難", "TV_SHORT", 120, 5,
                      (1440,)*24, frozenset({
                          ("lzizy","21216"), ("modu","3727"), ("guangsu","176424"),
                          ("haohua","47978"), ("hongniu","145200"), ("huya","3093"),
                          ("jjzy","19389"), ("ryzy","1057"), ("zy360","66067")})),
}


@dataclass(frozen=True)
class Edition:
    subject: int
    aid: int
    year: int
    title: str
    source_title: str
    format: str
    total: int
    source_total: int
    default: int
    seconds: int
    # 播出话号 -> (来源序号, 整组入口摘要)。只收目录和正片能对上的部分。
    episodes: dict

    def matches(self, item, row):
        s, m = row["series"], row["_identity"]
        return (item.area == "日本" and item.year == self.year and item.title == self.source_title
                and row["id"] == self.subject and row["max_episode"] == self.total
                and s["anilist_id"] == self.aid and s["title"] == self.title and s["year"] == self.year
                and m.get("format") == self.format and m.get("duration") == self.default
                and m.get("countryOfOrigin") == "JP" and m.get("isAdult") is False)

    def reviewed_links(self, entries):
        result = {}
        for number, (pos, expected) in self.episodes.items():
            if pos not in entries or digest(entries[pos]) != expected:
                raise ValueError("复核过的分集入口已变更")
            result[number] = entries[pos]
        return result


_records = json.loads(Path(__file__).with_name("episode_match.json").read_bytes())
# 大山版仅收早期短篇。按画面标题逐条对照，不能按偏移外推。
# https://bgm.tv/subject/37460/ep 与 https://hanaballoon.com/dorachan/data/anime/ooyama/list1980c.html
# 我们这一家对照发行目录两段标题与放送目录，播放表按 330 条核对，错序区不做连续推算。
# https://bgm.tv/subject/40388/ep 与 https://zh.wikipedia.org/wiki/我們這一家動畫集數列表
# 19 分钟版 https://video.friday.tw/anime/detail/3986?epiSort=11
EDITIONS = {
    ("lzizy", "64563"): Edition(37460, 2471, 1979, "哆啦A梦 大山版", "哆啦A梦大山版",
                               "TV_SHORT", 1787, 1699, 11, 387,
                               {int(n): entry for n, entry in _records["37460"].items()}),
    ("chang", "123356"): Edition(40388, 3006, 2002, "我们这一家", "我们这一家",
                                "TV", 330, 330, 25, 1140,
                                {int(n): entry for n, entry in _records["40388"].items()}),
}

# 已知拆条版。旧候选也必须通过同一关，其他版本可单独绑定。
SPLIT = {
    (24823, "lzizy", "32084"), (24823, "ryzy", "18025"),
    (18692, "ryzy", "21141"), (18692, "bfzy", "120456"),
    (18692, "chang", "53095"), (18692, "jjzy", "14412"),
}


def check_episode(cfg, episode):
    """在验播前检查存量候选，不能只防止新绑定。"""
    series = cfg.get("series", {})
    slug, binding = series.get("slug"), cfg.get("binding")
    if binding in CUTS:
        return CUTS[binding].check(cfg, episode)
    if binding in TRACKS:
        TRACKS[binding].check_track(cfg, episode)
    # 一部作品可以只有新复核目录。其他候选不得借该目录的片长绕过发行版核对。
    for cut in CUTS.values():
        if slug == f"bgm-{cut.subject}" and (record := cut.entries.get(episode.get("number"))):
            if episode["duration"] == record.seconds:
                raise ValueError("分集编号待复核")
    if any(slug == f"bgm-{subject}" and binding == (site, external)
           for subject, site, external in SPLIT):
        raise ValueError("分集编号待复核")
    for subject, version in BROADCASTS.items():
        if slug != f"bgm-{subject}":
            continue
        n = episode["number"]
        if (binding not in version.bindings or series.get("anilist_id") != version.aid
                or not 1 <= n <= len(version.seconds) or episode["duration"] != version.seconds[n-1]):
            raise ValueError("分集编号待复核")
    for key, edition in EDITIONS.items():
        if binding != key:
            # 特定版本的时长不能让其他未经核实的候选借用。
            if slug == f"bgm-{edition.subject}" and episode["duration"] == edition.seconds:
                raise ValueError("分集编号待复核")
            continue
        pair = edition.episodes.get(episode["number"])
        if (slug != f"bgm-{edition.subject}" or series.get("anilist_id") != edition.aid
                or pair is None or episode["duration"] != edition.seconds
                or digest(episode["links"]) != pair[1]):
            raise ValueError("分集编号待复核")
