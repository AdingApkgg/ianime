"""用日本当地季度发现新番。AniList 决定身份与放送进度，bangumi-data 只补译名。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import os
import re
import time
import psycopg
import requests

import kazumi as k
from public_net import public_network

JST = timezone(timedelta(hours=9))
SEASONS = ("WINTER", "SPRING", "SUMMER", "FALL")
QUERY = """query($page:Int!,$year:Int!,$season:MediaSeason!){Page(page:$page,perPage:50){
pageInfo{hasNextPage}
media(type:ANIME,season:$season,seasonYear:$year,countryOfOrigin:"JP",format_in:[TV,TV_SHORT,ONA],isAdult:false,status_in:[RELEASING,FINISHED],sort:POPULARITY_DESC){
 id countryOfOrigin season seasonYear startDate{year month day} format status isAdult title{native romaji} synonyms
 coverImage{large} bannerImage siteUrl episodes duration nextAiringEpisode{episode airingAt}
 airingSchedule(perPage:50,notYetAired:false){nodes{episode airingAt}}
}}}"""


def quarter(now):
    day = datetime.fromtimestamp(now, JST)
    return day.year, SEASONS[(day.month-1)//3]


@lru_cache(maxsize=12)
def listings(year, season, slot):
    items = []
    for page in range(1, 11):
        variables = {"page": page, "year": year, "season": season}
        raw = k.fetch("https://graphql.anilist.co", ["graphql.anilist.co"], "POST",
                      json={"query": QUERY, "variables": variables})
        batch = json.loads(raw)["data"]["Page"]
        items.extend(batch["media"])
        if not batch["pageInfo"]["hasNextPage"]:
            return items
    raise ValueError("季度分页超出预期")


@lru_cache(maxsize=24)
def translations(year, season, day):
    items = []
    first = year*12 + SEASONS.index(season)*3
    for month in range(first-1, first+3):
        y, m = divmod(month, 12)
        path = f"https://raw.githubusercontent.com/bangumi-data/bangumi-data/master/data/items/{y}/{m+1:02}.json"
        try:
            items.extend(json.loads(k.fetch(path, ["raw.githubusercontent.com"],
                                            proxy=os.getenv("IANIME_RULE_PROXY"))))
        except ValueError as exc:
            if str(exc) != "来源 HTTP 404":
                raise
    return items


def released(item, now):
    total = item.get("episodes")
    upcoming = item.get("nextAiringEpisode")
    aired = [node["episode"] for node in item["airingSchedule"]["nodes"]
             if node["airingAt"] <= now and node["episode"] > 0]
    if upcoming and upcoming["airingAt"] > now:
        aired.append(upcoming["episode"] - 1)
    last = max(aired, default=0)
    return min(total, last) if total else last


def names(item, records):
    native = item["title"]["native"]
    linked = []
    same = []
    for row in records:
        if row.get("lang") != "ja":
            continue
        ids = {str(s["id"]) for s in row.get("sites", []) if s["site"].lower() == "anilist"}
        if str(item["id"]) in ids:
            linked.append(row)
        elif not ids and k.normalize(row["title"]) == k.normalize(native):
            same.append(row)
    choices = linked or same
    if len(choices) != 1:
        return [native]
    trans = choices[0].get("titleTranslate", {})
    return list(dict.fromkeys([*trans.get("zh-Hans", []), native, *trans.get("zh-Hant", [])]))


def candidates(media, records, year, season, now):
    rows = {}
    tag = f"{year}年{'冬春夏秋'[SEASONS.index(season)]}季"
    for item in media:
        if (item.get("countryOfOrigin") != "JP" or item.get("isAdult") is not False
                or item.get("format") not in ("TV", "TV_SHORT", "ONA")
                or item.get("seasonYear") != year or item.get("season") != season
                or item.get("status") not in ("RELEASING", "FINISHED")
                or not item.get("title", {}).get("native") or not item.get("duration")
                or not item.get("startDate", {}).get("year")):
            continue
        count = released(item, now)
        if not count:
            continue
        titles = names(item, records)
        ident = item["id"]
        series = {"slug": f"anilist-{ident}", "anilist_id": ident, "title": titles[0],
                  "native_title": item["title"]["native"], "year": item["startDate"]["year"],
                  "homepage": f"https://anilist.co/anime/{ident}", "credit": f"AniList · {ident}",
                  "artwork": item["bannerImage"] or item["coverImage"]["large"],
                  "tags": ["日漫", tag, "连载中" if item["status"] == "RELEASING" else "已完结"],
                  "synopsis": item["title"]["native"]}
        if series["artwork"] and series["artwork"].startswith("https://"):
            rows[ident] = {"series": series, "aliases": titles[1:], "max_episode": count,
                           "_identity": item, "season": season, "season_year": year}
    return sorted(rows.values(), key=lambda row: row["_identity"]["status"] == "FINISHED")


class SeasonSource(dict):
    """仅本模块构造的配置才能复用从 AniList 批量取回的身份信息。"""


def survey(indexed, files, terms):
    """每套规则只做一次搜索预检。命中不等于可播放，仍须逐部和逐集验收。"""
    def check(name):
        cfg = {"rule": name, "_entry": indexed.get(name), "_raw": files[name]}
        try:
            rule, _ = k.load_rule(cfg)
            with public_network() as (proxy, _):
                token = k.site_proxy.set(proxy)
                try:
                    for word in terms:
                        if next(k.search(rule, cfg["site_hosts"], word), None):
                            print(name, "搜索可用", flush=True)
                            return name
                finally:
                    k.site_proxy.reset(token)
            print(name, "未命中检索词", flush=True)
        except Exception as exc:
            reason = str(exc) if type(exc) is ValueError else type(exc).__name__
            print(name, "预检未通过", reason[:120], flush=True)
        return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        passed = set(filter(None, pool.map(check, files)))
    print("规则预检", len(passed), "/", len(files), flush=True)
    return passed


def independent_sources(doc, row, target):
    """站外来源只读取本地审核过的条目，不从远端规则仓库扩充映射。"""
    ident = str(row["series"]["anilist_id"])
    for name, catalog in doc.get("catalogs", {}).items():
        item = catalog["titles"].get(ident)
        if not item:
            continue
        if item["native"] != row["series"]["native_title"] or item["year"] != row["series"]["year"]:
            raise ValueError("独立片源的原名或首播年份与追踪记录冲突")
        rule_name = "external-" + name
        rule = {**catalog["definition"], "name": rule_name, "type": "anime", "api": 1}
        cfg = SeasonSource({**row, "id": row["series"]["slug"] + "-" + rule_name,
                            "kind": "kazumi", "rule": rule_name, "name": catalog["name"],
                            "webview": True, "incremental": True, "target_lines": target,
                            "priority": catalog.get("priority", 80),
                            "interval_minutes": catalog.get("interval_minutes", doc["interval_minutes"]),
                            "max_age_minutes": catalog.get("max_age_minutes"),
                            "expiry_param": catalog.get("expiry_param"), "detail_name": item.get("title"),
                            "detail_native": item.get("native_alias"),
                            "site_hosts": catalog["site_hosts"], "media_hosts": catalog["media_hosts"],
                            "detail": item["path"], "episode_info": doc.get("episode_info", {}).get(ident, {}),
                            "_entry": None, "_raw": json.dumps(rule, ensure_ascii=False, sort_keys=True)})
        # 同一详情页可能提供不同媒体服务。只分开采集已核实的集数，保留各自的刷新和暂停状态。
        alt = catalog.get("alternate", {})
        numbers = alt.get("episodes", {}).get(ident)
        if numbers:
            if not isinstance(numbers, list) or not all(type(n) is int and n > 0 for n in numbers):
                raise ValueError("独立备用线路集号无效")
            primary_hosts = [h for h in cfg["media_hosts"] if h not in alt["media_hosts"]]
            if not primary_hosts or not alt["media_hosts"]:
                raise ValueError("备用线路需要不同的媒体域名")
            cfg["episode_hosts"] = {n: primary_hosts for n in numbers}
            alt_rule = "external-" + alt["id"]
            yield SeasonSource({**cfg, "id": row["series"]["slug"] + "-" + alt_rule,
                                "rule": alt_rule, "name": alt["name"], "priority": alt["priority"],
                                "media_hosts": alt["media_hosts"], "episode_hosts": {},
                                "catalog_episodes": numbers,
                                "_raw": json.dumps({**rule, "name": alt_rule}, ensure_ascii=False, sort_keys=True)})
        yield cfg


def sources(doc, titles, sweep=False, previous=None):
    target = doc.get("target_lines", 2)
    if type(target) is not int or target < 1:
        raise ValueError("目标线路数必须为正整数")
    configs = [cfg for row in titles for cfg in independent_sources(doc, row, target)]
    ref = doc.get("ref", "main")
    try:
        indexed, files = k.snapshot(ref, int(time.time() // 600)) if doc["rules"] or sweep else ({}, {})
    except (requests.RequestException, ValueError, OSError) as exc:
        if not configs:
            raise
        print("规则仓库不可用，本轮仅核验独立片源", type(exc).__name__, flush=True)
        indexed, files = {}, {}
    rules = {entry["rule"]: entry for entry in doc["rules"]}
    if sweep:
        active = survey(indexed, files, doc.get("probe_titles", ["芙莉莲", "海贼王"]))
        if not active and not configs:
            raise ValueError("没有通过搜索预检的规则")
        rules = {name: entry for name, entry in rules.items() if name in active}
        for name in sorted(active):
            rules.setdefault(name, {"rule": name, "unlisted": True})
    for row in titles:
        ident = str(row["series"]["anilist_id"])
        aliases = doc.get("aliases", {}).get(ident, [])
        if aliases:
            row = {**row, "aliases": list(dict.fromkeys([*aliases, *row["aliases"]]))}
            if row["series"]["title"] == row["series"]["native_title"]:
                row["series"] = {**row["series"], "title": aliases[0]}
        selected = dict(rules)
        if previous and not sweep:
            for name in sorted(previous.get(int(ident), ())):
                selected.setdefault(name, {"rule": name, "unlisted": True})
        for entry in selected.values():
            name = entry["rule"]
            if name.startswith("external-") or name not in files or (name not in indexed and not entry.get("unlisted")):
                continue
            offset = doc.get("episode_offsets", {}).get(ident, {}).get(name, 0)
            if type(offset) is not int or offset < 0:
                raise ValueError("分集偏移必须为非负整数")
            combined = doc.get("combined", {}).get(ident)
            if combined and name not in combined["rules"]:
                combined = None
            if combined and (combined["first"] < 1 or
                    combined["last"] - combined["first"] + 1 != row["_identity"]["episodes"]):
                raise ValueError("合并季话号范围与 AniList 总集数不符")
            configs.append(SeasonSource({**entry, **row, "kind":"kazumi", "discover":"repository", "incremental":True,
                            "target_lines": target, "episode_offset": offset,
                            "combined": combined, "duration_seconds": doc.get("duration_seconds", {}).get(ident),
                            "keyword": doc.get("keywords", {}).get(ident),
                            "episode_info": doc.get("episode_info", {}).get(ident, {}),
                            "id": row["series"]["slug"] + "-" + name.lower().replace("_", "-"),
                            "name":entry.get("name",name), "interval_minutes":doc["interval_minutes"],
                            "_raw":files[name], "_entry":indexed.get(name)}))
    if len(configs) != len({cfg["id"] for cfg in configs}):
        raise ValueError("季度规则生成了重复的来源 ID")
    return configs


def track(db, titles):
    for row in titles:
        item = row["_identity"]
        series = row["series"]
        k.verify_japan(series, item)
        next_air = (item.get("nextAiringEpisode") or {}).get("airingAt")
        tracked = db.execute("""INSERT INTO season_watch
            (anilist_id,native_title,season_year,season,season_name,aired,total_episodes,next_air_at,finished)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (anilist_id) DO UPDATE SET
                aired=excluded.aired,total_episodes=excluded.total_episodes,next_air_at=excluded.next_air_at,
                finished=excluded.finished,checked_at=now()
            WHERE season_watch.native_title=excluded.native_title AND season_watch.aired<=excluded.aired
            RETURNING anilist_id""",
                   (item["id"], series["native_title"], row["season_year"], row["season"],
                    series["tags"][1], row["max_episode"], item["episodes"], next_air,
                    item["status"] == "FINISHED")).fetchone()
        if not tracked:
            row["skip"] = True
            continue
        # 译名数据更新时保持同一个 AniList ID 的站内标题和历史记录稳定。
        existing = db.execute("SELECT slug,title FROM series WHERE anilist_id=%s", (item["id"],)).fetchone()
        if existing:
            row["aliases"] = list(dict.fromkeys([series["title"], *row["aliases"]]))
            series["slug"], series["title"] = existing


@lru_cache(maxsize=12)
def discover(raw, slot, preview, sweep=False):
    doc = json.loads(raw)
    now = int(time.time())
    current = quarter(now)
    active = {current: None}
    previous = {}
    if not preview:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6) as db:
            for ident, name in db.execute("""
                    SELECT s.anilist_id, a.rule_name FROM anime_source a JOIN series s ON s.slug=a.slug
                    WHERE a.playback_probe IS NOT NULL AND a.rule_name IS NOT NULL AND s.country_code='JP'"""):
                previous.setdefault(ident, set()).add(name)
            # 跨季连载持续检查。已完结但站内仍缺集的作品继续补采。
            for year, season, ident in db.execute("""
                    SELECT w.season_year, w.season, w.anilist_id FROM season_watch w
                    LEFT JOIN series s ON s.anilist_id=w.anilist_id
                    WHERE NOT w.finished OR (s.id IS NOT NULL AND (w.aired >
                        (SELECT count(*) FROM episode e WHERE e.series_id=s.id)
                        OR EXISTS (SELECT FROM playback_line l JOIN episode e ON l.episode_id=e.id
                                   WHERE e.series_id=s.id AND l.enabled AND l.available
                                     AND l.expires_at IS NOT NULL)))"""):
                if (year, season) != current:
                    active.setdefault((year, season), set()).add(ident)
    rows = []
    for (year, season), continuing in active.items():
        try:
            media = listings(year, season, slot)
            records = translations(year, season, now//86400)
        except Exception as exc:
            print(year, season, "季度元数据暂不可用", type(exc).__name__, flush=True)
            continue
        if continuing:
            media = [item for item in media if item["id"] in continuing]
        rows.extend(candidates(media, records, year, season, now))
    if not rows:
        raise ValueError("尚无已播且通过产地、时间和时长检查的当季日漫")
    if not preview:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6) as db:
            track(db, rows)
    return sources(doc, [row for row in rows if not row.get("skip")], sweep, previous)
