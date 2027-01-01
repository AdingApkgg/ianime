"""在三榜目录后追加 Bangumi 归档中的日本动画，单独计算可进入选集流程的作品。"""
import argparse
from collections import Counter, defaultdict
import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path
import re
import statistics
import unicodedata
import zipfile

import bangumi_episodes as chapters
import chart_index
import episode_match
import identity
import popular
import schedule


# 按制作地区而非配音语种筛选。缺少产地或有合制争议时留在待核表。
FOREIGN = {"英国", "法国", "加拿大", "德国", "美国", "韩国", "香港", "台湾", "俄罗斯", "澳大利亚",
           "意大利", "中国大陆", "中国香港", "中国台湾", "欧美", "国产", "中日合作", "中日合拍", "美日合作",
           "国漫", "国产动画", "中国动画", "中国作品", "中国制作", "中日", "韩国动画", "美日合拍", "美日", "日美合作",
           "欧美动画", "西班牙", "印度", "泰国", "新加坡", "马来西亚", "波兰", "新西兰", "朝鲜", "瑞士", "荷兰"}
ADULT = {"R-18", "18禁", "18+", "R18+", "R-18G", "R18G", "成人向", "裏番", "色情", "H动画", "Hentai", "H", "18x", "エロアニメ", "エロ", "アダルト", "Hアニメ"}
EXCLUDE = frozenset(t.casefold() for t in chart_index.EXCLUDED | FOREIGN | ADULT)
SHORT_PROMO = {"CM", "MV", "PV", "广告", "广告片", "宣传片", "音乐视频"}
OTHER_ORIGIN = {"chinese production", "chinese animation", "korean animation", "south korean production",
                "taiwanese production", "chinese co-production", "sino-japanese co-production",
                "korean-japanese co-production", "donghua", "saudi arabian production"}
UNSAFE = {"adult audience only", "hentai", "erotica", "pornography", "borderline porn", "18+", "r18", "explicit sex"}
FORMATS = {"TV":"TV", "剧场版":"MOVIE", "OVA":"OVA", "WEB":"ONA"}
PROOF = identity.ARCHIVE
PLATFORMS = {1:"TV", 2:"OVA", 3:"剧场版", 5:"WEB"}
_EDITIONS = {r["id"]: r for r in json.loads(Path(__file__).with_name("archive_editions.json").read_bytes())}


def disputed(tags):
    # 发行平台也会被标成 co-production。产地矛盾只按地区或明确的非日制作标签判断。
    return bool(set(tags) & (UNSAFE | OTHER_ORIGIN)) or any(
        "japanese co-production" in tag or tag.startswith("japanese-") and tag.endswith(" co-production")
        for tag in tags)


def _text(value):
    return unicodedata.normalize("NFKC", value).strip().casefold() if isinstance(value, str) else ""


def _tag_names(tags):
    return {t if isinstance(t, str) else t.get("name", "") for t in tags or []
            if isinstance(t, (dict, str))}


ADULT_TAGS = {_text(t) for t in ADULT | {"里番", "R18", "成人", "成人动画", "成人向动画", "H番"}}


def _year(s):
    year = (s.get("date") or "")[:4]
    return int(year) if re.fullmatch("[0-9]{4}", year) else None


def _title(value):
    # 原文比对只折叠宽窄与空白，保留季号、叹号、篇名及数字。
    return "".join(_text(value).split())


def region_index(regions):
    index = {}
    for row in regions:
        sid = row["mappings"]["bangumi"]
        if sid in index:
            index[sid] = None
        else:
            index[sid] = row
    return index


def country_proof(s, regional, records):
    meta = _tag_names(s.get("meta_tags"))
    users = _tag_names(s.get("tags"))
    if regional and regional["country_of_origin"] not in (None, "JP"):
        return None
    if users & (FOREIGN | {"中国", "韩国", "美国", "美国动画"}):
        return None
    if "日本" in meta:
        return "bangumi"
    # 剧场版及 OVA 有时只标注载体。对照日本制作记录，不按配音语言推断产地。
    if (regional and regional["country_of_origin"]=="JP" and regional["year"] == _year(s)
            and _title(s["name"]) == _title(regional["title_native"])):
        return "rensetsu"
    if len(records)==1 and "japanese production" in records[0]["tags"]:
        return "production"


def exclusion(s):
    if s.get("type") != 2 or s.get("nsfw") is not False or s.get("locked"):
        return "类型或分级"
    if s.get("platform") not in (0,1,2,3,5):
        return "非动画载体"
    meta = _tag_names(s.get("meta_tags"))
    if {_text(t) for t in meta} & EXCLUDE:
        return "产地或分级冲突"
    tags = _tag_names(s.get("tags"))
    if {_text(t) for t in tags} & ADULT_TAGS:
        return "成人标签"
    if (meta & SHORT_PROMO or tags & SHORT_PROMO or re.search(
            r"プロモーションアニメ|予告[篇編]|CM[「『]|\b(?:PV|MV)\b|宣传动画|宣传片|广告片",
            (s.get("name") or "")+" "+(s.get("name_cn") or ""), re.I)):
        return "音乐或宣传"
    if (not _text(s.get("name")) or (s.get("date") and not 1900 <= (_year(s) or 0) <= 2100)
            or type(s.get("id")) is not int or s["id"] <= 0):
        return "身份或年份不全"


def load_mapping(mapping):
    links = defaultdict(set)
    owners = defaultdict(set)
    for item in mapping["items"]:
        if item.get("lang") != "ja":
            continue
        keys = defaultdict(set)
        for site in item.get("sites", ()):
            value = str(site.get("id", ""))
            if re.fullmatch("[1-9][0-9]{0,9}", value):
                keys[site["site"].lower()].add(int(value))
        for sid in keys["bangumi"]:
            for aid in keys["anilist"]:
                links[sid].add(aid)
                owners[aid].add(sid)
    return links, owners


def offline_index(database):
    by_link = defaultdict(list)
    by_title = defaultdict(set)
    for item in database["data"]:
        aids = {int(match[1]) for source in item["sources"] if (match := re.fullmatch(
            r"https://anilist\.co/anime/([1-9]\d*)/?", source))}
        if len(aids) != 1:
            continue
        aid, = aids
        by_link[aid].append(item)
        for name in (item["title"], *item.get("synonyms", [])):
            by_title[_title(name), item["animeSeason"].get("year")].add(aid)
    return by_link, by_title


def _name_proof(row, item, relation):
    names = {_title(n) for n in (item["title"], *item.get("synonyms", []))} - {""}
    native = _title(row["native"])
    if native in names:
        return "native"
    link = row.get("_title_link")
    if (relation != "linked" or not link or link["bangumi"] != row["id"]
            or link["anilist"] != row["anilist"]):
        return None
    # 只在双方 ID 唯一的情况下处理日文副标题分隔符，不忽略叹号、集数、章号或篇名。
    def subtitle(name):
        return re.sub(r"[:~―〜・‐—「」『』]", "", name)
    if len(subtitle(native)) >= 4 and any(subtitle(native)==subtitle(n) for n in names):
        return "subtitle"
    paired = {_title(n) for n in link["names"]} - {""}
    if native in paired and names & paired:
        return "mapping"


def _evidence(row, item, episodes, today, relation, origin, regional=None):
    """同年原名、发行类型、正篇全集、时长均需独立核实。OP、SP 和 PV 不参与配对。"""
    # 个别特别篇在两站分别归为 TV/OVA 和 SPECIAL。仅对复核过的完整记录使用
    # Bangumi 发行分类，保留对照库原值。禁止将这种差异变成任意条目间的类型互换。
    link = row.get("_title_link") or {}
    reviewed = (relation == "linked" and link.get("bangumi") == row["id"]
                and link.get("anilist") == row.get("anilist") and row.get("format") in FORMATS
                and _EDITIONS.get(row["id"]) == dict(
                    id=row["id"], anilist=row["anilist"], native=row["native"], year=row["year"],
                    format=row["format"], type=item["type"], reference=item["title"],
                    episodes=item.get("episodes")))
    name_proof = _name_proof(row, item, relation)
    if reviewed and not name_proof:
        name_proof = "mapping"
    if not name_proof or item["animeSeason"].get("year") != row["year"]:
        return "原名或年份"
    fmt = FORMATS[row["format"]] if reviewed else item["type"]
    if fmt not in FORMATS.values() or (row.get("format") and FORMATS.get(row["format"]) != fmt):
        return "类型冲突"
    verified_region = (regional and regional["country_of_origin"] == "JP"
                       and _title(regional.get("title_native")) == _title(row["native"])
                       and regional.get("year") == row["year"]
                       and (regional.get("media_sub_type") or "").upper() == fmt)
    if "japanese production" not in item["tags"] and relation != "linked" and not verified_region:
        return "产地待核"
    count = item.get("episodes")
    if (item.get("status") != "FINISHED" or type(count) is not int or not 0 < count <= 9999
            or row["year"] > today.year):
        return "未完结或话数不明"
    main = [ep for ep in episodes if ep.get("type") == 0]
    numbers = {e.get("ep") if origin=="api" else e.get("sort") for e in main}
    # 单独立项的电影续作和 OVA 有时沿用系列累计号。只接受已关联到唯一作品、
    # 且本身只有一条正篇的独立发行。电视季、分数话号和 API 明确的季内号不推算。
    single = (origin == "archive" and relation == "linked" and count == len(main) == 1
              and fmt in ("MOVIE", "OVA") and FORMATS.get(row.get("format")) == fmt
              and type(main[0].get("sort")) is int and 1 < main[0]["sort"] <= 9999
              and str(main[0].get("airdate", ""))[:4] == str(row["year"]))
    if len(main) != count or (numbers != set(range(1, count+1)) and not single):
        return "分集不完整或跨季"
    d = item.get("duration") or {}
    if d.get("unit") != "SECONDS" or type(d.get("value")) is not int or not 0 < d["value"] < 86400:
        return "无参考时长"
    secs = [chapters.seconds(e) for e in main]
    known = [n for n in secs if n]
    if single and (not known or abs(known[0] - d["value"]) > 90):
        return "独立发行时长待核"
    if known and abs(statistics.median(known) - d["value"]) > max(90, .10 * d["value"]):
        return "时长冲突"
    if relation != "linked" and (row.get("format") is None or not row.get("region")):
        return "缺少独立佐证"
    # 优先使用逐话官方片长。归档缺值时保留独立对照库的精确秒数，不采用来源自报的时长。
    numbered = sorted(main, key=lambda e: e["ep"] if origin == "api" else e["sort"])
    durations = [chapters.seconds(e) or d["value"] for e in numbered]
    # 使用原始字段名是为了兼容播放层。保留实际证据来源，不冒充 AniList 的接口响应。
    media = dict(id=row["anilist"], title={"native":row["native"]}, format=fmt, status="FINISHED",
                 episodes=count, isAdult=False, countryOfOrigin="JP", startDate={"year":row["year"]},
                 duration=max(1, round(d["value"]/60)), _origin=PROOF, _relation=relation,
                 _subject=row["id"], _chapters=origin, _name=name_proof, _seconds=durations)
    if single:
        media["_single_main"] = {"chapter": main[0]["id"], "sort": main[0]["sort"]}
    if reviewed:
        media["_edition"] = _EDITIONS[row["id"]]
    candidate = identity.candidate(row, media)
    if not candidate:
        return "身份冲突"
    try:
        refs = chapters.normalize(candidate, episodes, origin, today)
    except ValueError:
        return "章节无效"
    if sum(e["state"] == "eligible" for e in refs.values()) != count:
        return "章节未播或冲突"
    return media


def append(previous, web, subjects, episodes, mapping, database, today, regions=(), api_ids=()):
    if len(previous) != len(web) or any(a.get(k) != b.get(k) for a,b in zip(previous,web)
                                        for k in chart_index.IDENTITY):
        raise ValueError("原数据库与网页目录不一致")
    base = [dict(a, ranks=b.get("ranks", {})) for a,b in zip(previous,web)]
    _, charts = chart_index.prepare(base)
    seen = {r["id"] for r in previous}
    used = {identity.reviewed(r).get("anilist") for r in previous}
    links, owners = load_mapping(mapping)
    items, by_title = offline_index(database)
    reasons = Counter()
    skipped = {}
    fresh = {}
    countries = region_index(regions)
    proofs = {}
    for s in subjects:
        sid = s["id"]
        if sid in seen:
            continue
        if sid in fresh:
            raise ValueError(f"归档出现重复条目 {sid}")
        if reason := exclusion(s):
            reasons[reason] += 1
            continue
        matches = by_title.get((_title(s["name"]),_year(s)), set())
        matched = [item for aid in matches for item in items.get(aid, [])]
        if not (proof := country_proof(s,countries.get(sid),matched)):
            reasons["无日本产地或外部地区冲突"] += 1
            continue
        if any(disputed(item["tags"]) for item in matched):
            reasons["外部产地或分级冲突"] += 1
            continue
        proofs[sid] = proof
        fresh[sid] = s
    new = [popular.entry(s, next(iter(links[sid])) if len(links.get(sid, ()))==1 else None)
           for sid,s in fresh.items()]
    new.sort(key=lambda r:(-r["favorites"],r["id"]))
    new = schedule.enrich(identity.enrich(new, mapping), mapping)
    reserved = Counter((_title(r["native"]), r["year"]) for r in [*previous,*new])
    additions = []
    media = {}
    for row in new:
        sid = row["id"]
        key = (_title(row["native"]),row["year"])
        aids = links.get(sid) or by_title.get(key, set())
        aid = next(iter(aids)) if len(aids)==1 else None
        relation = "linked" if sid in links else "exact"
        refs = items.get(aid, [])
        record = refs[0] if len(refs)==1 else None
        if record and disputed(record["tags"]):
            reasons["外部产地或分级冲突"] += 1
            continue
        if not row.get("format"):
            kind = PLATFORMS.get(fresh[sid]["platform"]) or next((t for t in row["tags"] if t in FORMATS), None)
            if kind:
                row["format"] = kind
        row.update(country="JP", type=2, nsfw=False, position=len(base)+len(additions)+1,
                   anilist=aid, archive=PROOF, region=proofs[sid])
        if not row["year"]:
            proof = "未定年份"
        elif not record:
            proof = "缺少唯一对照"
        elif (aid in used or owners.get(aid,set())-{sid} or reserved[key]!=1
              or sid in identity._LINKS or sid in episode_match.BROADCASTS):
            proof = "同名或 ID 冲突"
        else:
            proof = _evidence(row,record,episodes.get(sid,[]),today,relation,"api" if sid in api_ids else "archive",
                              countries.get(sid))
        if isinstance(proof, str):
            skipped[sid] = proof
            row.update(anilist=None, _title_link=None)
        else:
            used.add(aid)
            media[str(aid)] = proof
        additions.append(row)
    rows = [*base, *additions]
    if chart_index.prepare(rows)[1] != charts:
        raise ValueError("扩充目录不能更改榜单名次")
    return rows, media, dict(excluded=dict(reasons), deferred=skipped)


def dump(path, value):
    with path.open("xb") as stream:
        stream.write(json.dumps(value, ensure_ascii=False,separators=(",",":")).encode())


def read_records(archive, name, cache):
    if cache:
        stream = (cache / (name+"s.ndjson")).open("rb")
    else:
        stream = archive.open(name+".jsonlines")
    with stream:
        yield from map(json.loads,stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("offline", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("web", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--date", type=dt.date.fromisoformat, required=True, help="日本当地验收日")
    parser.add_argument("--sha256", required=True, help="Bangumi Archive 发布页上对应文件的摘要")
    parser.add_argument("--regions", type=Path, help="Rensetsu 发布的 Bangumi 制作地区表")
    parser.add_argument("--episodes", type=Path, help="按 subject ID 缓存的完整 Bangumi 分集接口响应")
    parser.add_argument("--cache", type=Path, help="已验证的同批解压目录，复验时可复用")
    args = parser.parse_args()
    with args.archive.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest() != args.sha256:
            raise ValueError("归档摘要不符")
    previous = json.loads(args.previous.read_bytes())
    web = json.loads(args.web.read_bytes())
    mapping = json.loads(args.mapping.read_bytes())
    with zipfile.ZipFile(args.archive) as archive:
        records = [s for s in read_records(archive,"subject",args.cache)
                   if s.get("type")==2 and s.get("nsfw") is False]
        ids = {r["id"] for r in records}
        episodes = defaultdict(list)
        for e in read_records(archive,"episode",args.cache):
            if e["subject_id"] in ids:
                e.pop("description",None)
                episodes[e["subject_id"]].append(e)
        api_ids = set()
        if args.episodes:
            for path in args.episodes.glob("*.json.gz"):
                sid = int(path.name.split(".")[0])
                if sid not in ids:
                    continue
                with gzip.open(path) as f:
                    api = json.loads(f.read(16777217))
                if not api or any(ep.get("subject_id") != sid for ep in api):
                    raise ValueError("章节补充文件不属于该作品")
                # 对照归档里的官方章节 ID 和累计号，拒绝同名改编、撤回和重排。
                def identities(data):
                    return {(ep["id"],ep["sort"]) for ep in data if ep.get("type")==0}
                if identities(episodes[sid]) == identities(api):
                    episodes[sid] = api
                    api_ids.add(sid)
        rows,media,report = append(previous,web,records,episodes,mapping,
                                   json.loads(args.offline.read_bytes()),args.date,
                                   json.loads(args.regions.read_bytes()) if args.regions else [],api_ids)
    additions = rows[len(previous):]
    public = [*web, *[{k:v for k,v in r.items() if k not in (
        "archive","country","region","nsfw","type","_title_link","aliases")} for r in additions]]
    args.output.mkdir(mode=0o700)
    chapter_dir = args.output/"chapters"
    chapter_dir.mkdir(mode=0o700)
    for m in media.values():
        sid = m["_subject"]
        with gzip.GzipFile(str(chapter_dir/f"{sid}.json.gz"),"wb",compresslevel=2,mtime=0) as f:
            f.write(json.dumps(episodes[sid],ensure_ascii=False,separators=(",",":")).encode())
    dump(args.output/"catalog.json",rows)
    dump(args.output/"media.json",media)
    dump(args.output/"popular.json",public)
    dump(args.output/"decisions.json",report)
    summary = dict(previous=len(previous), added=len(additions), total=len(rows), confirmed=len(media),
                   episodes=sum(m["episodes"] for m in media.values()), archive=args.sha256,
                   validated=args.date.isoformat(), excluded=report["excluded"],
                   deferred=Counter(report["deferred"].values()),
                   countries=Counter(r["region"] for r in additions),
                   chapter_sources=Counter(m["_chapters"] for m in media.values()),
                   relation=Counter(m["_relation"] for m in media.values()),
                   names=Counter(m["_name"] for m in media.values()),
                   formats=Counter(r.get("format","unknown") for r in additions))
    dump(args.output/"counts.json",summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
