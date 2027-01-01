"""公开来源的播放组与播出章节。播放页序号、上游话号、站内集号各自独立。"""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

import kazumi
from chapter_editions import CUTS
from public_net import AGE_EMBED, public_url

CHAPTER_SITES = ("age","dytt")
ARCHIVE_SITES = ("age", "wydm", "dm84")
DYTT_HOSTS = {
    "play.dyttzyv.com", "vip.dytt-cine.com", "vip.dytt-cinema.com", "vip.dytt-hot.com",
    "vip.dytt-see.com", "vip.dytt-luck.com", "vip.dytt-tv.com", "svip.dyttplay1.com",
}


@dataclass(frozen=True)
class Part:
    subject: int
    anilist: int
    year: int
    title: str
    source_title: str
    first: int
    last: int
    through: int

    def agrees(self, row, title, year):
        if not row:
            return False
        s, m = row["series"],row["_identity"]
        return ((row["id"],s["anilist_id"],s["year"],s["title"]) ==
                (self.subject,self.anilist,self.year,self.title)
                and title==self.source_title and year==self.year and row["max_episode"]>=self.through
                and m.get("format")=="TV" and m.get("isAdult") is False and m.get("countryOfOrigin")=="JP")


# 作品名不能作为通用别名。只有这些独立条目使用此版本的日本播出号。
SHIN = Part(24823,966,1992,"蜡笔小新","蜡笔小新2026",1338,1366,1366)
KERORO = Part(1849,516,2004,"Keroro军曹","青蛙军曹第一季",1,51,51)
PARTS = {
    ("dytt","/index.php/vod/detail/id/85706.html"): SHIN,
    ("ryzy","91770"): SHIN, ("lzizy","168909"): SHIN,
    ("dytt","/index.php/vod/detail/id/23021.html"): KERORO,
    ("bfzy","120755"): KERORO, ("ryzy","23042"): KERORO,
    ("lzizy","65199"): Part(1849,516,2004,"Keroro军曹","青蛙军曹合集",1,358,51),
}


def strict(key):
    return key[0] in CHAPTER_SITES or key in PARTS or key in CUTS


def part_links(part,row,item,entries,refs):
    if not part.agrees(row,item.title,item.year) or item.area!="日本":
        raise ValueError("分集版本身份不符")
    links = {}
    seen = set()
    for n,road,url in entries:
        if n in links or url.partition("?")[0] in seen:
            raise ValueError("分集入口有重复")
        links[n] = [(road,url)]
        seen.add(url.partition("?")[0])
    if set(links)!=set(range(part.first,part.last+1)):
        raise ValueError("分集版本范围已改变")
    # 新版小新与同站数千个 7 分钟拆条并存。这里只收已经逐集核对的年度正片。
    return {n:links[n] for n in range(part.first,part.through+1)
            if n in refs and refs[n]["sort"]==n}


AGE_ORIGIN = "https://www.agedm.io"
# 只识别普通播放组，页面上的 VIP、未知播放器或改名组均不接入。
AGE_ROADS = {
    "bfzym3u8": ("暴风", "bfzy"),
    "hnm3u8": ("红牛", "hongniu"),
    "lzm3u8": ("计算云", "lzizy"),
    "wjm3u8": ("无尽", "wujin"),
    "sdm3u8": ("闪电", "sdzy"),
    "wolong": ("凤雏云", "wolong"),
}
AGE_OWNER = {v[0]: v[1] for v in AGE_ROADS.values()}


def dytt_links(doc, genre, language):
    """只采公开目录中标签、复制项和播放组一致的 HLS，排除云解析地址及站外跳转。"""
    groups = doc.xpath("//ul[contains(concat(' ',normalize-space(@class),' '),' dyttm3u8 ')]")
    if len(groups)!=1 or "日韩动漫" not in genre or language not in ("日语","日語"):
        raise ValueError("电影天堂正片组待复核")
    for li in groups[0].xpath("./li"):
        if li.xpath("./input[starts-with(@onclick,'checkAll(') and not(@name)]") and not li.xpath("./a[@title]"):
            continue
        anchors = li.xpath("./a[@title]")
        copies = li.xpath("./input[@name='copy_dyttm3u8[]']/@value")
        if len(anchors)!=1 or copies!=[anchors[0].text_content().strip()]:
            raise ValueError("播放表不一致")
        label,_,url = copies[0].partition("$")
        m = re.fullmatch(r"第0*([1-9][0-9]{0,4})[集话話]",label)
        if (not m or anchors[0].get("title")!=label or not public_url(url)
                or urlsplit(url).hostname not in DYTT_HOSTS or not urlsplit(url).path.endswith(".m3u8")
                or urlsplit(url).fragment):
            raise ValueError("来源集号或媒体主机待复核")
        yield int(m[1]),"dyttm3u8",url


def age_embed(link):
    try:
        u = urlsplit(link)
        return (u.netloc == AGE_EMBED and u.scheme == "https" and u.path == "/" and not u.fragment
                and len(link)<=8192 and not any(c.isspace() or c=="\\" or ord(c)<32 for c in link))
    except ValueError:
        return False


def archive_label(label, single=None):
    """网页上没有话号的正片必须是已核定只有一话的作品，不把 SP、PV 当成第 1 集。"""
    label = "".join(unicodedata.normalize("NFKC", label).split())
    if match := re.fullmatch(r"第0*([1-9][0-9]{0,4})[集话話](?:完结)?", label):
        return int(match[1])
    if single in ("MOVIE", "OVA", "ONA"):
        if label in ("正片", "HD", "HD中字", "HD日语中字", "全集", "全集简体"):
            return 1
        if single == "OVA" and label in ("OVA", "OAD"):
            return 1


def age_page(title, active, expected):
    """定位当前播放页。目录与播放页可能在两次请求间换源或重排。"""
    name, number, road = expected[:3]
    m = re.fullmatch(r"(.+?)\s+(\S+)\s+-\s+在线播放\s+-\s+AGE动漫",title.strip())
    return bool(m and kazumi.normalize(m[1])==kazumi.normalize(name)
                and archive_label(m[2], expected[3] if len(expected)>3 else None)==number
                and active==[road] and road in AGE_OWNER)


def age_links(doc, source, row, native, kind, *, archive=False):
    s = row["series"]
    names = (s["native_title"],row["_native"])
    formats = {"TV":"TV", "剧场版":"MOVIE", "OVA":"OVA", "WEB":"ONA"} if archive else {"TV":"TV"}
    if (not native or kazumi.normalize(native) not in [kazumi.normalize(n) for n in names]
            or kind not in formats or row["_identity"].get("format") != formats[kind]):
        raise ValueError("AGE 原名或版本待复核")
    for code,(name,_) in AGE_ROADS.items():
        target = "playlist-source-"+code
        tabs = doc.xpath("//button[@data-bs-target=$target]",target="#"+target)
        groups = doc.xpath("//div[@id=$target]",target=target)
        if (len(tabs)!=1 or len(groups)!=1 or tabs[0].text_content().strip()!=name
                or tabs[0].xpath(".//span") or tabs[0].get("disabled") is not None):
            continue
        entries, roads, urls = {}, set(), set()
        for a in groups[0].xpath(".//ul[contains(@class,'video_detail_episode')]//a"):
            path = a.get("href","")
            match = re.fullmatch(r"/play/([0-9]{8})/([1-9][0-9]?)/([1-9][0-9]{0,4})",path)
            label = "".join(unicodedata.normalize("NFKC",a.text_content()).split())
            single = formats[kind] if archive and row["max_episode"] == 1 else None
            number = archive_label(label, single)
            if (not match or match[1]!=source or not number or number in entries
                    or (label.endswith("完结") and number!=row["max_episode"]) or path in urls
                    or (archive and number != int(match[3]))):
                break
            roads.add(match[2])
            urls.add(path)
            entries[number] = AGE_ORIGIN+path
        else:
            if len(roads)==1 and (not archive or set(entries)==set(range(1,row["max_episode"]+1))):
                for n,url in entries.items():
                    yield n,name,url


def requires_edition(row):
    """即使详情返回连续话号，这些作品也要先确定来源的分篇版本。"""
    return bool(row.get("full_acts")) or row["id"] in {18692,24823,37460,40388,899,2166,1849}


def align(row, entries, refs):
    """整组比对两套标签。拒绝截短、插入、重复、多个解释以及已知拆条/合篇版本。"""
    if requires_edition(row) or not refs:
        return {}
    local = {n:n for n in refs}
    absolute = {c["sort"]:n for n,c in refs.items()}
    groups, result = {}, {}
    for number,name,url in entries:
        groups.setdefault(name,[]).append((number,url))
    for name, group in groups.items():
        labels = {n for n,_ in group}
        if (len(group)!=len(labels) or len({url.partition("?")[0] for _,url in group})!=len(group)
                or len(absolute)!=len(refs)):
            continue
        options = set()
        for mapping in (local,absolute):
            if labels <= mapping.keys():
                ns = tuple(mapping[n] for n,_ in group)
                # 只接受完整季或连载中从第 1 集开始的连续段。
                if (set(ns)==set(range(1,len(group)+1))
                        and (len(group)==row["max_episode"] or row["_identity"]["status"]=="RELEASING")):
                    options.add(ns)
        if len(options)!=1:
            continue
        for n,(_,url) in zip(options.pop(),group):
            result.setdefault(n,[]).append((name,url))
    return result
