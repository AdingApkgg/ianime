"""长篇发行版的逐话复核记录。每项锁定来源位置、正篇 ID、播放组和已核实的时间线。"""
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
import re
from pathlib import Path
from urllib.parse import urlsplit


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
class Pair:
    # 同一话各段的位置、实测毫秒数、入口摘要。各段及最终清单分别校验。
    sources: tuple
    checksum: str
    host: str | None = None

    def playlist(self):
        if not re.fullmatch(r"[a-f0-9]{64}", self.checksum):
            raise ValueError("节目索引摘要无效")
        return f"https://anime.saop.cc/media/editions/{self.checksum}.m3u8"

    def group(self, links, record):
        positions = [p for p, _, _ in self.sources]
        if (not 2 <= len(positions) <= 5
                or positions != list(range(record.position, record.position + len(positions)))
                or any(len(links.get(p, ())) != 1 or digest(links[p]) != expected
                       for p, _, expected in self.sources)):
            raise ValueError("拆分话的入口已变更")
        road = links[record.position][0][0]
        if any(links[p][0][0] != road for p in positions):
            raise ValueError("拆分话不能跨线路拼接")
        return [(road, self.playlist())]


@dataclass(frozen=True)
class Story:
    # 同一入口包含两次放送的短篇。服务端依据同一份记录核对分片并生成互斥的两段。
    subject: int
    position: int
    episodes: tuple
    entry: str
    host: str

    def playlist(self, n):
        if n not in self.episodes:
            raise ValueError("未知的短篇")
        key = hashlib.sha256(f"bgm-{self.subject}/{n}/{self.entry}".encode()).hexdigest()
        return f"https://anime.saop.cc/media/chapters/{key}.m3u8"


_stories = {(r["provider"], r["external"]):
            Story(r["subject"], r["position"], tuple(r["episodes"]), r["entry"], r["host"])
            for r in json.loads(Path(__file__).with_name("story_editions.json").read_bytes())}
_media_hosts = {s.playlist(n): s.host for s in _stories.values() for n in s.episodes}


def media_host(url):
    # 仅精确命中的站内索引使用核定的分片主机，不能从任意输入推断出独立线路。
    return _media_hosts.get(url) or urlsplit(url).hostname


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
    pairs: dict = field(default_factory=dict)
    # 公网验收确认两条已解码线路中有一条不能稳定跳播时，单独核实的热备。
    backups: frozenset = frozenset()
    story: Story | None = None
    # 已逐段对齐的额外片段，单位毫秒。节目时长和播放清单总时长分开核对。
    inserts: dict[int, int] = field(default_factory=dict)
    # 少数核过正片首尾的剪辑版按本线路片长验播。正篇目录及同话其他线路保持原值。
    playback_seconds: dict[int, int] = field(default_factory=dict)
    # 逐源复核的稀疏目录。observed 只定位内容，不授予播放资格。
    observed: dict[int, Entry] = field(default_factory=dict)

    def agrees(self, row, title, year):
        if not row:
            return False
        s, m = row["series"], row["_identity"]
        return ((row["id"], s["anilist_id"], s["year"], s["title"]) ==
                (self.subject, self.anilist, self.year, self.title)
                and title == self.source_title and year == (self.source_year or self.year)
                and m.get("id") == self.anilist and m.get("format") == "TV"
                and m.get("isAdult") is False and m.get("countryOfOrigin") == "JP"
                and row["max_episode"] >= max(self.observed or self.entries))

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

    def playback_reference(self, n):
        return self.playback_seconds.get(n, self.entries[n].seconds)

    def align(self, row, item, links, refs):
        if not self.agrees(row, item.title, item.year) or item.area != "日本":
            raise ValueError("分集版本身份不符")
        size = self.group_size(len(links))
        if (set(links) != set(range(1, size+1))
                or any(len(group) != 1 for group in links.values())
                or len({group[0][1].partition("?")[0] for group in links.values()}) != size):
            raise ValueError("复核过的播放组已改变")
        result = {}
        used = set()
        story = self.story
        if story:
            if (story.subject != self.subject or len(set(story.episodes)) != 2 or len(story.episodes) != 2
                    or story.position not in links
                    or any(n not in self.entries or self.entries[n].position != story.position
                           or n in self.pairs for n in story.episodes)
                    or hashlib.sha256(links[story.position][0][1].encode()).hexdigest() != story.entry):
                raise ValueError("合辑入口或短篇位置已变更")
            used.add(story.position)
        for n, record in self.entries.items():
            group = links[record.position]
            positions = [record.position]
            if story and n in story.episodes:
                positions = []  # 该位置已整体预留，原合辑不能发布为任何单集。
                group = [(group[0][0], story.playlist(n))]
            elif pair := self.pairs.get(n):
                positions = [p for p, _, _ in pair.sources]
                # 绝不能将前半话作为整话发给播放器。合并清单也要经过正式解码验播。
                group = pair.group(links, record)
            if used.intersection(positions):
                raise ValueError("拆分话与已收录分集重复")
            used.update(positions)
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

    def tracked_links(self, row, item, links, refs):
        """只改已复核的话。错位的源位置不能再以原序号生成第二个候选。"""
        if self.pairs or self.story:
            raise ValueError("合并与拆分须经完整目录核验")
        if self.observed:
            if not self.agrees(row, item.title, item.year) or item.area != "日本":
                raise ValueError("分集版本身份不符")
            if any(not 1 <= p <= self.total for p in links):
                raise ValueError("来源编号超出复核范围")
            # 缺话不压缩序号。地址重复或单话漂移仅隔离受影响的条目。
            paths = Counter(url.split("#", 1)[0].split("?", 1)[0]
                            for group in links.values() for _, url in group)
            result = {}
            for n, entry in self.entries.items():
                group = links.get(entry.position)
                if (group and len(group) == 1 and refs.get(n) == self.reference(n)
                        and digest(group) == entry.signature
                        and paths[group[0][1].split("#", 1)[0].split("?", 1)[0]] == 1):
                    result[n] = group
            return result
        verified = self.align(row, item, links, refs)
        reserved = {record.position for record in self.entries.values()}
        return {n: group for n, group in links.items() if n not in reserved} | verified

    def check_track(self, cfg, episode, evidence=None):
        n = episode["number"]
        if n in self.entries:
            self.check(cfg, episode, evidence)
            return self.entries[n]
        # 旧库可能仍有按旧序号排队或失败待重试的候选，不能借用已纠正的入口。
        signature = digest(episode.get("links"))
        if self.observed or any(n == e.position or signature == e.signature for e in self.entries.values()):
            raise ValueError("分集编号待复核")


_rows = json.loads(Path(__file__).with_name("chapter_editions.json").read_bytes())


def _entries(name):
    return {int(n): Entry(*v) for n, v in _rows[name].items()}


# 这两次放送的前后篇在来源中各占两个位置。
_doraemon = {
    213: Pair(((259, 713996, "260b7c390d0ee59bd1782c2762f9078daa76f0b668d6ee5ef398a6350fc619cd"),
               (260, 713126, "47fa86b08deb57db0dd35ca3b258e16f8d0e4fd8b69557186355a9907a81cc27")),
              "0bc5a1bd491ac5c7e94c95850c9d86422c2bf391c25113834e3a04ec1e01fdfe"),
    220: Pair(((267, 713853, "9e4bcf6863b2bbc275101813b8da9e47ec9ed9df2cc5e534d1021661ee00a41c"),
               (268, 701820, "ae839b725903a714eba95bfecde006dabe2954b8782fbf932ab008eb6c8e186f")),
              "427c6d6e697cc2d1b4533e98b63b19ded45c7ff57ec41a84fc4323863bb53afb"),
}


# 放送版与短篇的原始位置不可互换。这里只列能按片内标题或已复核发行目录确认的正篇。
# https://bgm.tv/subject/18692/ep 和 https://www.tv-asahi.co.jp/doraemon/story/
# https://bgm.tv/subject/40388/ep 和 https://atashi5.net/story05.html
CUTS = {
    ("lzizy", "64564"): Cut(18692, 8687, 2005, "哆啦A梦", "多啦A梦新番水田版", 759, 1500,
                              _entries("lzizy-64564"), pairs=_doraemon),
    ("chang", "123356"): Cut(40388, 3006, 2002, "我们这一家", "我们这一家", 330, 1140,
                               _entries("chang-123356"), story=_stories["chang", "123356"]),
    ("dytt", "/index.php/vod/detail/id/21060.html"):
        Cut(40388, 3006, 2002, "我们这一家", "我们这一家", 330, 1140, _entries("dytt-21060"),
            story=_stories["dytt", "/index.php/vod/detail/id/21060.html"], inserts={209:19066}),
    # 柯南的海外拆分版。只收逐话核对过的片内标题和清单。
    # https://www.conanpedia.com/zh-hans/TV235 和 https://www.conanpedia.com/zh-hans/TV327
    # https://www.ytv.co.jp/conan/archive/k20220312.html
    # 第 1038 话伊达航篇对应国际版 1095，以下两版均以父子通话淡出结束。
    ("lzizy", "32475"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南日语版", 1285, 1500,
            _entries("lzizy-32475"), ongoing=True, playback_seconds={1038:1380}),
    ("bfzy", "23260"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("bfzy-23260"), ongoing=True, backups=frozenset({235,327})),
    ("chang", "562"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("chang-562"), ongoing=True, playback_seconds={1038:1380}),
    ("hongniu", "144009"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("hongniu-144009"), ongoing=True),
    ("ryzy", "19145"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("ryzy-19145"), ongoing=True),
    ("dytt", "/index.php/vod/detail/id/14379.html"):
        Cut(899, 235, 1996, "名侦探柯南", "名侦探柯南", 1285, 1500,
            _entries("dytt-14379"), ongoing=True),
    # 母条目仍然绑定前 220 集。派生项必须保留累计号，并与疾风传的季内号同时匹配。
    ("bfzy", "14902:range:2782"):
        Cut(2782, 1735, 2007, "火影忍者疾风传", "火影忍者", 720, 1380,
            _entries("bfzy-14902-2782"), source_year=2002, cumulative=True),
}

# 同一话有多种剪辑长度。这里仅补充已核定的个别线路，不重排或截断整季绑定。
TRACKS = {
    ("chang", "89782"):
        Cut(36359, 1425, 1977, "鲁邦三世 第二期", "鲁邦三世TV系列2", 155, 1440, {
            34: Entry(34, 154264, 1440, 1321819, "03f1db58bbe91191ef0617c1fa95a08b4d3306ce6d7c2c713465c3c8c445659a"),
            83: Entry(83, 268589, 1440, 1321865, "97b1c0d02a345b3088774f5413c63480fab4e03d1abc14a1d9d34af2a41180ad"),
        }),
    # 去除片头、片尾的版本。第 121 话两篇的出现顺序与目录书写顺序相反。
    ("lzizy", "72344"):
        Cut(2166, 3545, 1996, "乌龙派出所", "乌龙派出所", 342, 1500, {
            118: Entry(116, 432810, 1500, 1373418, "a9cd33f3bc840ed6950ccf4ad735e048af427fd127a30b7f68441bd9ec2f2b28"),
            121: Entry(119, 432813, 1500, 1374861, "08c8a2e889bb3dfe9d4667ae24b7017fe5d2026540917e6677ab9f390aa53fd3"),
            154: Entry(152, 432846, 1500, 1394030, "b1b7b1f2167425153d684c20d6b8fa79b0aa885c504c458b9a83310b4b7788ec"),
            155: Entry(153, 432847, 1500, 1360025, "b7b2305e8fe72f6516a650a15c6cbb2fec90b5d7308718ebb4dcbc15e9ab7095"),
            167: Entry(165, 432859, 1500, 1371967, "c619dd41d6adbaf41c04145a3b50defeb7a6a8f81c579a393d84c78844e7d5ea"),
        }),
}


def position_tracks(records, tracks):
    """以来源和发行版分别建立正篇索引。只接收部署端的复核记录，不读取上游自报映射。"""
    result = dict(tracks)
    seen = set()
    for row in records:
        key = row["provider"], row["external"]
        if (key in seen or key in CUTS or not all(type(x) is str and x.strip() for x in key)
                or not row["episodes"]):
            raise ValueError("重复或无效的来源版本")
        seen.add(key)
        base = Cut(row["subject"], row["anilist"], row["year"], row["title"], row["source_title"],
                   row["total"], row["seconds"], {})
        old = tracks.get(key, base)
        if (replace(old, entries={}) != base or not all(type(x) is int and x > 0 for x in
                (base.subject, base.anilist, base.year, base.total, base.previous))):
            raise ValueError("来源版本与已有目录冲突")
        allowed = dict(old.entries)
        observed = dict(allowed)
        for n, pos, chapter, measured, signature, published, seconds in row["episodes"]:
            if (not all(type(x) is int and x > 0 for x in (n, pos, chapter, measured, seconds))
                    or pos > base.total or type(published) is not bool
                    or not re.fullmatch("[0-9a-f]{64}", signature) or n in observed
                    or measured > 86400000 or seconds > 86400):
                raise ValueError("无效或重复的正篇映射")
            observed[n] = Entry(pos, chapter, seconds, measured, signature, seconds)
            if published:
                allowed[n] = observed[n]
        for attr in ("position", "chapter", "signature"):
            if len({getattr(entry, attr) for entry in observed.values()}) != len(observed):
                raise ValueError("同一发行版重复占用位置、章节或入口")
        result[key] = replace(base, entries=allowed, observed=observed)
    return result


def additional_editions(records, cuts):
    """给已有完整发行表补入复核过的单入口。整表身份、原有分篇和站内时长保持不变。"""
    result = dict(cuts)
    seen = set()
    if not isinstance(records, list):
        raise ValueError("补充分集表须为数组")
    for row in records:
        key = row["provider"], row["external"]
        if key in seen or key not in cuts or not row["episodes"]:
            raise ValueError("来源版本未登记或重复")
        seen.add(key)
        cut = cuts[key]
        for field in ("subject", "anilist", "year", "title", "source_title", "total"):
            expected = getattr(cut, field)
            if type(row[field]) is not type(expected) or row[field] != expected:
                raise ValueError("补充记录与发行版本不符")
        entries = dict(cut.entries)
        durations = dict(cut.playback_seconds)
        positions = {v.position for v in entries.values()}
        chapters = {v.chapter for v in entries.values()}
        signatures = {v.signature for v in entries.values()}
        for pair in cut.pairs.values():
            for pos, _, signature in pair.sources:
                positions.add(pos)
                signatures.add(signature)
        for n, pos, chapter, measured, signature, seconds in row["episodes"]:
            if (not all(type(x) is int and x > 0 for x in (n, pos, chapter, measured, seconds))
                    or pos > cut.total or not 1000 <= measured <= 86400000 or seconds > 86400
                    or not isinstance(signature, str) or not re.fullmatch("[0-9a-f]{64}", signature)):
                raise ValueError("补充分集字段无效")
            if (n in entries or pos in positions or chapter in chapters or signature in signatures):
                raise ValueError("补充记录重复占用正篇、来源位置、章节或入口")
            positions.add(pos)
            chapters.add(chapter)
            signatures.add(signature)
            entries[n] = Entry(pos, chapter, seconds, measured, signature, seconds)
            durations[n] = round(measured / 1000)
        result[key] = replace(cut, entries=entries, playback_seconds=durations)
    return result


_additions = Path(__file__).with_name("chapter_additions.local.json")
if _additions.is_file():
    CUTS = additional_editions(json.loads(_additions.read_bytes()), CUTS)

_positions = Path(__file__).with_name("chapter_positions.local.json")
if _positions.is_file():
    TRACKS = position_tracks(json.loads(_positions.read_bytes()), TRACKS)


def probe_seconds(cfg, episode, evidence=None):
    """解码按片源的实测长度，入库保留正篇目录时长。地址、话号和清单长度都不可漂移。"""
    n = episode["number"]
    key = cfg.get("binding")
    tracks = TRACKS.get(key) or CUTS.get(key)
    if key in TRACKS:
        if not tracks.check_track(cfg, episode, evidence):
            return episode["duration"]
    elif tracks and (n in tracks.inserts or n in tracks.playback_seconds):
        tracks.check(cfg, episode, evidence)
    else:
        return episode["duration"]
    if evidence is not None:
        road, url = episode["links"][0]
        if (evidence.get("road") != road or len(episode.get("lines", [])) != 1
                or episode["lines"][0].get("manifest") != url):
            raise ValueError("分集入口与验播记录不符")
    if n in tracks.inserts:
        return episode["duration"] + tracks.inserts[n] / 1000
    if n in tracks.playback_seconds:
        return tracks.playback_reference(n)
    return tracks.entries[n].measured_ms / 1000
