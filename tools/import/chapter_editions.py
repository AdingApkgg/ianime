"""长篇发行版的逐话复核记录。每项锁定来源位置、正篇 ID、播放组和已核实的时间线。"""
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path


def digest(links):
    return hashlib.sha256(json.dumps(links).encode()).hexdigest()


@dataclass(frozen=True)
class Entry:
    position: int
    chapter: int
    seconds: int          # 该发行版的参考片长，验播时仍执行通用阈值。
    measured_ms: int      # 复核时的清单长度。用于发现入口没变但内容已被替换。
    signature: str
    original: int | None = None


@dataclass(frozen=True)
class Cut:
    subject: int
    anilist: int
    year: int
    title: str
    source_title: str
    total: int
    previous: int
    entries: dict
    ongoing: bool = False
    source_year: int | None = None
    cumulative: bool = False

    def agrees(self, row, title, year):
        if not row:
            return False
        s, m = row["series"], row["_identity"]
        return ((row["id"], s["anilist_id"], s["year"], s["title"]) ==
                (self.subject, self.anilist, self.year, self.title)
                and title == self.source_title and year == (self.source_year or self.year)
                and m.get("id") == self.anilist and m.get("format") == "TV"
                and m.get("isAdult") is False and m.get("countryOfOrigin") == "JP"
                and row["max_episode"] >= max(self.entries))

    def reference(self, n):
        entry = self.entries[n]
        return dict(subject=self.subject, chapter=entry.chapter, ep=n,
                    sort=entry.position if self.cumulative else n)

    def group_size(self, size):
        # 连载可在尾部追加。不能容忍删除、空缺或调换，只有逐话复核的入口可以入库。
        if size != self.total and not (self.ongoing and self.total < size <= 10000):
            raise ValueError("复核过的播放组已改变")
        return size

    def previous_seconds(self, n):
        return self.entries[n].original or self.previous

    def align(self, row, item, links, refs):
        if not self.agrees(row, item.title, item.year) or item.area != "日本":
            raise ValueError("分集版本身份不符")
        size = self.group_size(len(links))
        if (set(links) != set(range(1, size+1))
                or any(len(group) != 1 for group in links.values())
                or len({group[0][1].partition("?")[0] for group in links.values()}) != size):
            raise ValueError("复核过的播放组已改变")
        result = {}
        for n, record in self.entries.items():
            group = links[record.position]
            if refs.get(n) != self.reference(n) or digest(group) != record.signature:
                raise ValueError("复核过的分集入口已变更")
            result[n] = group
        return result

    def check(self, cfg, episode, evidence=None):
        n = episode["number"]
        record = self.entries.get(n)
        series = cfg["series"]
        if (not record or series.get("slug") != f"bgm-{self.subject}"
                or series.get("anilist_id") != self.anilist or cfg.get("source_title") != self.source_title
                or cfg.get("chapter") != self.reference(n) or digest(episode["links"]) != record.signature
                or cfg.get("source_numbers") != {road: record.position for road, _ in episode["links"]}
                or cfg.get("edition") != asdict(record)
                or episode["duration"] not in (self.previous_seconds(n), record.seconds)):
            raise ValueError("分集编号待复核")
        if evidence is not None:
            actual = evidence.get("duration")
            if (evidence.get("episode") != n or type(actual) not in (float, int)
                    or not math.isfinite(actual) or abs(actual*1000 - record.measured_ms) > 1500):
                raise ValueError("视频时长不符")
        return record.seconds


_rows = json.loads(Path(__file__).with_name("chapter_editions.json").read_bytes())


def _entries(name):
    return {int(n): Entry(*v) for n, v in _rows[name].items()}


# 放送版与短篇的原始位置不可互换。这里只列能按片内标题或已复核发行目录确认的正篇。
# https://bgm.tv/subject/18692/ep 和 https://www.tv-asahi.co.jp/doraemon/story/
# https://bgm.tv/subject/40388/ep 和 https://atashi5.net/story05.html
CUTS = {
    ("lzizy", "64564"): Cut(18692, 8687, 2005, "哆啦A梦", "多啦A梦新番水田版", 759, 1500,
                              _entries("lzizy-64564")),
    ("chang", "123356"): Cut(40388, 3006, 2002, "我们这一家", "我们这一家", 330, 1140,
                               _entries("chang-123356")),
    ("dytt", "/index.php/vod/detail/id/21060.html"):
        Cut(40388, 3006, 2002, "我们这一家", "我们这一家", 330, 1140, _entries("dytt-21060")),
    # 柯南的海外拆分版。TV235 和 TV327 的片内标题、剧情及清单已单独核对。
    # https://www.conanpedia.com/zh-hans/TV235 和 https://www.conanpedia.com/zh-hans/TV327
    ("lzizy", "32475"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南日语版", 1285, 1500,
            _entries("lzizy-32475"), ongoing=True),
    ("dytt", "/index.php/vod/detail/id/14379.html"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("dytt-14379"), ongoing=True),
    # 母条目仍然绑定前 220 集。派生项必须保留累计号，并与疾风传的季内号同时匹配。
    ("bfzy", "14902:range:2782"):
        Cut(2782, 1735, 2007, "火影忍者疾风传", "火影忍者", 720, 1380,
            _entries("bfzy-14902-2782"), source_year=2002, cumulative=True),
}
