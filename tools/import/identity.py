"""热门榜身份校验与本地反向索引。片源标题只能指向唯一的已验证日漫。"""
from collections import defaultdict
import json
from pathlib import Path
import re
import unicodedata

import episode_match
import kazumi

ARCHIVE = "bangumi-archive-v1"

QUERY = """query($ids:[Int]){Page(perPage:50){media(id_in:$ids,type:ANIME,
 countryOfOrigin:"JP",isAdult:false,status_in:[FINISHED,RELEASING]){
 id title{native romaji english} countryOfOrigin isAdult duration episodes startDate{year}
 nextAiringEpisode{episode} format status bannerImage coverImage{large}
}}}"""


def _positive(value):
    return type(value) is int and value > 0


def _names(values):
    return list(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


_PUNCTUATION = str.maketrans("‐‑‒–—―−〜’", "-------~'")
_TV = re.compile(r"\(\s*TV\s*\)$", re.I)
_EQUIVALENTS = {
    (entry["bangumi"], entry["anilist"]): (entry["year"], entry["format"], entry["native"], entry["reference"])
    for entry in json.loads(Path(__file__).with_name("title_equivalents.json").read_bytes())
}
_ALIASES = json.loads(Path(__file__).with_name("provider_aliases.json").read_bytes())
_PROVIDER_ALIASES = {
    (i["id"],i["anilist"],i["year"],i["title"]): i["aliases"]
    for i in _ALIASES
}
# 扩充目录的译名只对已核对的作品、发行年和完整话数生效，不推广到旧榜或其他季度。
_ARCHIVE_ALIASES = {
    (i["id"], i["anilist"], i["year"], i["title"], i["episodes"]): i["aliases"]
    for i in json.loads(Path(__file__).with_name("archive_aliases.json").read_bytes())
}
_PINS = {
    (provider, external_id): (i["id"], i["anilist"], i["year"], i["title"], part["name"], part["episodes"])
    for i in _ALIASES for part in i.get("parts", [])
    for provider, external_id in part["ids"].items()
}
_PARTS = {
    (provider, external_id): part
    for i in _ALIASES for part in i.get("parts", [])
    for provider, external_id in part["ids"].items()
}
_DURATIONS = {
    (i["id"], i["anilist"], i["year"], i["title"]): i["duration_seconds"]
    for i in _ALIASES if "duration_seconds" in i
}
# 日本发行目录的正片参考时长，分钟精度。只修订同一完结版本的旧默认值。
# 键含 Bangumi、AniList、首播年、站内标题、总话数、原默认分钟数。
# 分篇、合卷、SP 都不能通过变更这里的参考时长来改编集号。
_TV_MINUTES = {
    (1515, 1486, 1996, "玩偶游戏", 102, 22):
        ([25]*102, "https://www.video.unext.jp/title/SID0027055"),
    (1972, 3837, 1988, "魔神英雄传", 45, 20):
        ([25]*44+[24], "https://www.b-ch.com/titles/149/"),
    (1973, 4807, 1990, "魔神英雄传2", 46, 20):
        ([25]*45+[24], "https://www.b-ch.com/titles/1999/"),
    (1974, 3432, 1997, "超魔神英雄传", 51, 20):
        ([24]*51, "https://www.b-ch.com/titles/2000/"),
    (37183, 2257, 1981, "太阳之牙达格拉姆", 75, 23):
        ([25]*75, "https://www.b-ch.com/titles/151/"),
    (36359, 1425, 1977, "鲁邦三世 第二期", 155, 25):
        ([24]*155, "https://www.tms-e.co.jp/screening/pdf/screening_lineup.pdf#page=6"),
    (4025, 3312, 1997, "阿拉蕾", 74, 25):
        ([24]*74, "https://navicon.jp/title92310/"),
    (2481, 1459, 1992, "宇宙骑士BLADE", 49, 25):
        ([22]*49, "https://animestore.docomo.ne.jp/animestore/ci_pc?partId=11144001&workId=11144"),
    (13607, 1678, 2001, "人造人009", 51, 25):
        ([24]*51, "https://animestore.docomo.ne.jp/animestore/ci_pc?partId=23232013&workId=23232"),
    (1849, 516, 2004, "Keroro军曹", 358, 23):
        ([24]*358, "https://animestore.docomo.ne.jp/animestore/ci_pc?partId=20210046&workId=20210"),
    (2166, 3545, 1996, "乌龙派出所", 344, 26):
        ([25]*344, "https://bgm.tv/subject/2166/ep"),
}
# https://www.b-ch.com/titles/5693/ 第二话和末话较长。
_ONA_MINUTES = {
    (917, 4177, 2008, "亡念之扎姆德", 26, 24): [25, 26]+[25]*23+[28],
}


def episode_seconds(row):
    """用于新入库与旧默认值复核。来源返回的片长不能反向充当自己的验收标准。"""
    s, m = row["series"], row["_identity"]
    key = (row["id"], s["anilist_id"], s["year"], s["title"])
    if key in _DURATIONS:
        return _DURATIONS[key]
    if (m.get("status") != "FINISHED" or m.get("isAdult") is not False
            or m.get("countryOfOrigin") != "JP"
            or m.get("id") != s["anilist_id"] or (m.get("startDate") or {}).get("year") != s["year"]):
        return None
    version = episode_match.BROADCASTS.get(row["id"])
    if version and row.get("full_acts") and row["max_episode"] == len(version.seconds):
        return list(version.seconds)
    if m.get("episodes") != row["max_episode"]:
        return None
    if m.get("_origin") == ARCHIVE:
        return m.get("_seconds")
    version = (*key, row["max_episode"], m["duration"])
    if m.get("format") == "ONA" and version in _ONA_MINUTES:
        return [v*60 for v in _ONA_MINUTES[version]]
    if m.get("format") != "TV":
        return None
    reviewed = _TV_MINUTES.get(version)
    if reviewed:
        return [v*60 for v in reviewed[0]]


# 发行方或放映影院标注的单集分钟数。只补 AniList 明确返回 null 的字段，
# 两边的日文原名和年份必须逐字一致。分集特例仍单独按 _DURATIONS 处理。
_RELEASE_MINUTES = {
    (208829, 202390, 2026, "MOVIE", "ガールズ＆パンツァー 最終章 第5話"):
        (55, "https://www.aeoncinema.com/cinema2/all/movie/1014649/"),
    (590553, 199594, 2026, "TV", "てつりょー！meet with 鉄道むすめ"):
        (24, "https://www.b-ch.com/titles/9967/"),
    (612608, 203275, 2026, "ONA", "デモンズ・クレスト"):
        (25, "https://www.primevideo.com/detail/0J35D20PPSSNACER7Z6BEAHQFW"),
    (621073, 205896, 2026, "TV", "信者ゼロの女神サマと始める異世界攻略"):
        (24, "https://www.b-ch.com/titles/9914/"),
}
_LINKS = {e["bangumi"]: e for e in json.loads(Path(__file__).with_name("identity_links.json").read_bytes())}


def reviewed(row):
    """按榜单原始字段复核缺失、错季和异年发行。保留榜单和绑定，丢弃旧映射的别名。"""
    link = _LINKS.get(row["id"])
    if not link or (row.get("anilist"), row["year"], row["native"]) != (
            link["previous"], link["year"], link["native"]):
        return row
    return dict(row, anilist=link["anilist"], aliases=[], _title_link=None, _review=link.copy())


_RECAP = re.compile(r"総集|总集|總集|ダイジェスト|recap|compilation")
_VERSION = re.compile(
    r"season\d+|\d+(?:st|nd|rd|th)season|第[一二三四五六七八九十〇零0-9]+(?:季|期|章|部分?|クール)"
    r"|part\d+|s?\d+$|劇場版|剧场版|映画|(?:ova|oad|ona)$|[!?]{2,}$"
)


def _key(value):
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).strip().translate(_PUNCTUATION)
    text = _TV.sub("", text).rstrip()
    # K-ON! 和 K-ON!! 是两季，保留重复标点和名称内部的符号。
    text = re.sub(r"(?<![.。!?…])[.。!?]$", "", text)
    text = kazumi.normalize(text)
    text = re.sub(r"(?<![第0-9])([0-9]+クール)$", r"第\1", text)
    return re.sub(r"編$", "篇", text)


def _format_agrees(value, media):
    if media.get("format") in (None, "TV", "TV_SHORT"):
        return True
    return not _TV.search(unicodedata.normalize("NFKC", value).strip())


def _same_work(row, media):
    title = media["title"]
    source, native = _key(row.get("native")), _key(title.get("native"))
    if not source or not native:
        return False
    if review := row.get("_review"):
        return (review == _LINKS.get(row["id"]) and review["anilist"] == media["id"]
                and review["native"] == row["native"] and review["year"] == row["year"]
                and review["reference"] == title["native"] and review["format"] == media.get("format")
                and ("episodes" not in review or review["episodes"] == media.get("episodes")))
    if source == native:
        return True
    # 同一对 ID 的跨语言标题也不能用共用译名覆盖季号、篇章或作品版本的差异。
    link = row.get("_title_link")
    if not link or link["bangumi"] != row["id"] or link["anilist"] != row["anilist"]:
        return False
    # 仅确认这两个完整原名属于同一条目。不能把某部作品的副标题规则推广到其他作品。
    pair = _EQUIVALENTS.get((row["id"], media["id"]))
    if pair:
        return pair == (row["year"], media.get("format"), row["native"], title["native"])
    if (_VERSION.findall(source) != _VERSION.findall(native) or re.search("[篇編]", source + native)
            or _RECAP.search(source + native) or _numbers(_PART, source) != _numbers(_PART, native)):
        return False
    mapped = {_key(t) for t in link["names"]} - {""}
    official = {native, _key(title.get("romaji")), _key(title.get("english"))} - {""}
    return bool(mapped & {source, _key(row["title"])} and official & (mapped | {source}))


def enrich(rows, mapping):
    """仅沿同一对 Bangumi / AniList ID 补译名。不覆盖榜单原名或排序。"""
    linked = defaultdict(list)
    owners = defaultdict(set)
    for item in mapping.get("items", []):
        if item.get("lang") != "ja":
            continue
        ids = defaultdict(set)
        for site in item.get("sites", []):
            value = str(site.get("id", ""))
            if value.isdecimal() and int(value) > 0:
                ids[site.get("site", "").lower()].add(int(value))
        for bgm in ids["bangumi"]:
            for aid in ids["anilist"]:
                linked[bgm].append((aid, item))
                owners[aid].add(bgm)

    result = []
    for row in rows:
        records = linked[row["id"]]
        names = []
        link = None
        if (len(records) == 1 and records[0][0] == row.get("anilist")
                and len(owners[records[0][0]]) == 1):
            item = records[0][1]
            names.append(item.get("title"))
            translations = item.get("titleTranslate") or {}
            for lang in ("ja", "zh-Hans", "zh-Hant", "en"):
                names.extend(translations.get(lang) or [])
            link = dict(bangumi=row["id"], anilist=row["anilist"], names=_names(names))
        result.append({**row, "_title_link": link, "aliases": _names([*row.get("aliases", []), *names])})
    return result


def fetch_media(ids):
    """按 AniList ID 查询，批次失败直接上报，不能把网络中断当成作品消失。"""
    ids = list(dict.fromkeys(i for i in ids if _positive(i)))
    found = {}
    for start in range(0, len(ids), 50):
        batch = ids[start:start+50]
        raw = kazumi.fetch("https://graphql.anilist.co", ["graphql.anilist.co"], "POST",
                           json={"query": QUERY, "variables": {"ids": batch}})
        response = json.loads(raw)
        if response.get("errors"):
            raise ValueError("AniList 批量身份查询失败")
        for item in response["data"]["Page"]["media"]:
            if _positive(item.get("id")) and item["id"] in batch:
                found[item["id"]] = item
    return found


def candidate(row, item):
    """只允许同时通过产地、年龄、首播年、原名和已播话数校验的条目。"""
    # 电影节、网络先行与日本公映、电视首播可能跨年。仅在核实过的身份对内核对两侧日期。
    # 系列、来源目录与详情页仍使用榜单年份，来源年份例外必须单独核定站点和条目 ID。
    media_year = (row.get("_review") or {}).get("anilist_year", row.get("year"))
    if (not item or not _positive(row.get("anilist")) or not _positive(item.get("id"))
            or item["id"] != row["anilist"] or item.get("type", "ANIME") != "ANIME"
            or item.get("countryOfOrigin") != "JP" or item.get("isAdult") is not False
            or item.get("status") not in ("FINISHED", "RELEASING")
            or not media_year or (item.get("startDate") or {}).get("year") != media_year):
        return None
    if row.get("archive") is not None or item.get("_origin") == ARCHIVE:
        if (row.get("archive") != ARCHIVE or item.get("_origin") != ARCHIVE
                or row.get("type") != 2 or row.get("country") != "JP" or row.get("nsfw") is not False
                or item.get("_subject") != row["id"] or item.get("_relation") not in ("exact", "linked")
                or item.get("_chapters") not in ("api", "archive")
                or item.get("_name") not in ("native", "subtitle", "mapping")
                or item.get("_relation") != "linked" and item.get("_name") != "native"
                or not isinstance(item.get("_seconds"), list) or len(item["_seconds"]) != item.get("episodes")
                or not all(_positive(v) and v<86400 for v in item["_seconds"])
                or item["status"] != "FINISHED" or item.get("title", {}).get("native") != row["native"]):
            return None
    title = item.get("title") or {}
    native = title.get("native")
    if not native or not _same_work(row, item) or not _format_agrees(row["native"], item):
        return None
    total = item.get("episodes")
    if item["status"] == "RELEASING":
        upcoming = (item.get("nextAiringEpisode") or {}).get("episode")
        if not _positive(upcoming):
            return None
        total = min(total, upcoming-1) if _positive(total) else upcoming-1
    if not _positive(total):
        return None
    if "duration" in item and item["duration"] is None and row["native"] == native and row["year"] == media_year:
        release = _RELEASE_MINUTES.get((row["id"], item["id"], media_year, item.get("format"), native))
        if release:
            item = dict(item, duration=release[0], _duration_source=release[1])
    if not _positive(item.get("duration")):
        return None
    broadcast = episode_match.BROADCASTS.get(row["id"])
    full_acts = (broadcast is not None and item["status"] == "FINISHED"
                 and (item["id"],row["year"],row["title"],native,item.get("format"),total,item["duration"])
                 == (broadcast.aid,broadcast.year,broadcast.title,broadcast.native,broadcast.format,
                     broadcast.parts,broadcast.minutes))
    if full_acts:
        total = len(broadcast.seconds)
    series = dict(slug=row["slug"], anilist_id=item["id"], title=row["title"],
                  native_title=native, year=row["year"], tags=["日漫", *row["tags"]],
                  synopsis=row["synopsis"] or native, credit="Bangumi · "+str(row["id"]),
                  homepage="https://bgm.tv/subject/"+str(row["id"]),
                  artwork=item.get("bannerImage") or (item.get("coverImage") or {}).get("large") or row["poster"])
    aliases = _names([row["native"], *row.get("aliases", []), title.get("romaji"), title.get("english")])
    link = row.get("_title_link")
    confirmed = (link["names"] if link and link["bangumi"] == row["id"]
                 and link["anilist"] == item["id"] else [])
    reviewed = _PROVIDER_ALIASES.get((row["id"],item["id"],row["year"],row["title"]), [])
    if item.get("_origin") == ARCHIVE:
        key = row["id"], item["id"], row["year"], row["title"], total
        reviewed = [*reviewed, *_ARCHIVE_ALIASES.get(key, ())]
    return {"series": series, "aliases": _names([*aliases,*reviewed]), "max_episode": total, "_identity": item,
            "full_acts": full_acts,
            "_reviewed": {_key(alias) for alias in reviewed},
            "_native": row["native"], "_confirmed": _names([*confirmed, title.get("romaji"), title.get("english")]),
            "id": row["id"], "position": row.get("position")}


def candidates(rows):
    rows = list(rows)
    found = fetch_media(r.get("anilist") for r in rows)
    return [entry for r in rows if (entry := candidate(r, found.get(r.get("anilist"))))]


_SEASON = re.compile(
    r"(?:season|シーズン)([0-9]+)|([0-9]+)(?:st|nd|rd|th)season|第?([一二三四五六七八九十0-9]+)(?:季|期|シリーズ)"
    r"|s([0-9]+)$"
)
_PART = re.compile(r"part([0-9]+)|第?([一二三四五六七八九十0-9]+)(?:部分?|クール)|([前後后])(?:半|篇|編)")
_CHAPTER = re.compile(r"第([一二三四五六七八九十0-9]+)章")


def _numbers(pattern, key):
    numbers = set()
    for match in pattern.finditer(key):
        value = next(g for g in match.groups() if g)
        if value in "前後后":
            numbers.add("1" if value == "前" else "2")
        elif value in "一二三四五六七八九十" and len(value) == 1:
            numbers.add(str("零一二三四五六七八九十".index(value)))
        else:
            numbers.add(value)
    return numbers


def _index_names(row):
    s = row["series"]
    originals = {_key(t) for t in (s["title"], s["native_title"], row.get("_native"))} - {""}
    seasons = set().union(*(_numbers(_SEASON, k) for k in originals))
    parts = set().union(*(_numbers(_PART, k) for k in originals))
    chapters = set().union(*(_numbers(_CHAPTER, k) for k in originals))
    # 已核对的两站原名和榜单中文名保留。其他译名若省略或改变明确的季号、分段，不参与新绑定。
    yield from originals
    yield from row.get("_reviewed", ())
    if any(re.search(r"赛段|賽段|stage$", k) for k in originals):
        return
    for alias in row.get("_confirmed", []):
        key = _key(alias)
        if not key or key in originals or _RECAP.search(key):
            continue
        if (_numbers(_SEASON, key) != seasons or _numbers(_PART, key) != parts
                or _numbers(_CHAPTER, key) != chapters):
            continue
        if any(re.search("[篇編]", k) for k in originals) and not re.search(r"[篇編]|arc$", key):
            continue
        yield key


def index(candidates, catalog=()):
    """保留全榜同名占位。未完成身份校验的另一季不能被当成不存在。"""
    names = defaultdict(dict)
    owners = defaultdict(set)
    for row in catalog:
        if row.get("anilist"):
            owners[row["anilist"]].add(row["slug"])
        for name in _names([row["title"], row["native"], *row.get("aliases", [])]):
            if key := _key(name):
                names[key][row["slug"]] = (row["year"], None)
    candidates = list(candidates)
    for row in candidates:
        owners[row["series"]["anilist_id"]].add(row["series"]["slug"])
    for row in candidates:
        s = row["series"]
        # 一季被错误地分配给多个 Bangumi ID 时交由人工核实，不能占用已有线路。
        unique = len(owners[s["anilist_id"]]) == 1
        for key in _index_names(row):
            names[key][s["slug"]] = (s["year"], row if unique else None)
    return dict(names)


def match(index, title, year=None, *, check_detail=False):
    """保留季数、篇章、配音、剧场版等标记，不按子串或相似度猜测。"""
    if not isinstance(title, str) or not title.strip():
        return None
    if year not in (None, ""):
        if not re.fullmatch(r"[0-9]{4}", str(year).strip()):
            return None
        year = int(year)
    hits = [row for y, row in index.get(_key(title), {}).values()
            if year in (None, "") or y == year]
    if len(hits) == 1 and hits[0] and _format_agrees(title, hits[0].get("_identity") or {}):
        row = hits[0]
        if not check_detail and year in (None, "") and (
                row["id"] in _LINKS or (row["id"], row["series"]["anilist_id"]) in _EQUIVALENTS
                or _key(title) in row.get("_reviewed", ())):
            return None
        return row
    return None


def reviewed_part(index, provider, external_id, title, year, *, check_detail=False):
    """特定外部 ID 必须同时符合复核过的片名和源站年份，不将合并标题用作通用别名。"""
    pin = _PINS.get((provider, external_id))
    part = _PARTS.get((provider, external_id), {})
    if not pin or title != pin[4]:
        return None
    # HTML 目录可能不带年份，详情页必须再验榜单年份、标题、地区和路径 ID。
    if year != part.get("source_year", pin[2]) and not (check_detail and year is None and "source_year" not in part):
        return None
    hits = [row for y, row in index.get(_key(pin[3]), {}).values()
            if y == pin[2] and row and row["id"] == pin[0]]
    if len(hits) != 1:
        return None
    row = hits[0]
    series = row["series"]
    if (row["id"], series["anilist_id"], series["year"], series["title"]) == pin[:4] and (
            row["_identity"].get("episodes") == row["max_episode"] == pin[5]):
        return row
    return None
