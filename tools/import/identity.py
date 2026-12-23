"""热门榜身份校验与本地反向索引。片源标题只能指向唯一的已验证日漫。"""
from collections import defaultdict
import json
import re
import unicodedata

import kazumi

QUERY = """query($ids:[Int]){Page(perPage:50){media(id_in:$ids,type:ANIME,
 countryOfOrigin:"JP",isAdult:false,status_in:[FINISHED,RELEASING]){
 id title{native romaji english} countryOfOrigin isAdult duration episodes startDate{year}
 nextAiringEpisode{episode} format status bannerImage coverImage{large}
}}}"""


def _positive(value):
    return type(value) is int and value > 0


def _names(values):
    return list(dict.fromkeys(v.strip() for v in values if isinstance(v, str) and v.strip()))


_DASH = str.maketrans("‐‑‒–—―−", "-------")
_TV = re.compile(r"\(\s*TV\s*\)$", re.I)
_VERSION = re.compile(
    r"season\d+|\d+(?:st|nd|rd|th)season|第[一二三四五六七八九十〇零0-9]+(?:季|期|章|部分?|クール)"
    r"|part\d+|s?\d+$|劇場版|剧场版|映画|(?:ova|oad|ona)$|[!?]{2,}$"
)


def _key(value):
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).strip().translate(_DASH)
    text = _TV.sub("", text).rstrip()
    # K-ON! 和 K-ON!! 是两季，保留重复标点和名称内部的符号。
    text = re.sub(r"(?<![.。!?…])[.。!?]$", "", text)
    return kazumi.normalize(text)


def _format_agrees(value, media):
    if media.get("format") in (None, "TV", "TV_SHORT"):
        return True
    return not _TV.search(unicodedata.normalize("NFKC", value).strip())


def _same_work(row, title):
    source, native = _key(row.get("native")), _key(title.get("native"))
    if not source or not native:
        return False
    if source == native:
        return True
    # 同一对 ID 的跨语言标题也不能用共用译名覆盖季号、篇章或作品版本的差异。
    link = row.get("_title_link")
    if (not link or link["bangumi"] != row["id"] or link["anilist"] != row["anilist"]
            or _VERSION.findall(source) != _VERSION.findall(native)
            or re.search("[篇編]", source + native)):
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
    if (not item or not _positive(row.get("anilist")) or not _positive(item.get("id"))
            or item["id"] != row["anilist"] or item.get("type", "ANIME") != "ANIME"
            or item.get("countryOfOrigin") != "JP" or item.get("isAdult") is not False
            or item.get("status") not in ("FINISHED", "RELEASING")
            or not _positive(item.get("duration"))
            or (item.get("startDate") or {}).get("year") != row["year"]):
        return None
    title = item.get("title") or {}
    native = title.get("native")
    if not _same_work(row, title) or not _format_agrees(row["native"], item):
        return None
    total = item.get("episodes")
    if item["status"] == "RELEASING":
        upcoming = (item.get("nextAiringEpisode") or {}).get("episode")
        if not _positive(upcoming):
            return None
        total = min(total, upcoming-1) if _positive(total) else upcoming-1
    if not _positive(total):
        return None
    series = dict(slug=row["slug"], anilist_id=item["id"], title=row["title"],
                  native_title=native, year=row["year"], tags=["日漫", *row["tags"]],
                  synopsis=row["synopsis"] or native, credit="Bangumi · "+str(row["id"]),
                  homepage="https://bgm.tv/subject/"+str(row["id"]),
                  artwork=item.get("bannerImage") or (item.get("coverImage") or {}).get("large") or row["poster"])
    aliases = _names([row["native"], *row.get("aliases", []), title.get("romaji"), title.get("english")])
    return {"series": series, "aliases": aliases, "max_episode": total, "_identity": item,
            "id": row["id"], "position": row.get("position")}


def candidates(rows):
    rows = list(rows)
    found = fetch_media(r.get("anilist") for r in rows)
    return [entry for r in rows if (entry := candidate(r, found.get(r.get("anilist"))))]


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
        for name in _names([s["title"], s["native_title"], *row["aliases"]]):
            if key := _key(name):
                names[key][s["slug"]] = (s["year"], row if unique else None)
    return dict(names)


def match(index, title, year=None):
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
        return hits[0]
    return None
