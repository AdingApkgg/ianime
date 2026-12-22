"""用日本当地季度发现新番。AniList 决定身份与放送进度，bangumi-data 只补译名。"""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import json
import os
import re
import time
import psycopg

import kazumi as k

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


def sources(doc, titles):
    ref = doc.get("ref", "main")
    indexed, files = k.snapshot(ref, int(time.time() // 600))
    configs = []
    for row in titles:
        ident = str(row["series"]["anilist_id"])
        aliases = doc.get("aliases", {}).get(ident, [])
        if aliases:
            row = {**row, "aliases": list(dict.fromkeys([*aliases, *row["aliases"]]))}
            if row["series"]["title"] == row["series"]["native_title"]:
                row["series"] = {**row["series"], "title": aliases[0]}
        for entry in doc["rules"]:
            name = entry["rule"]
            if name not in indexed:
                continue
            configs.append(SeasonSource({**entry, **row, "kind":"kazumi", "discover":"index", "incremental":True,
                            "episode_info": doc.get("episode_info", {}).get(ident, {}),
                            "id": row["series"]["slug"] + "-" + name.lower().replace("_", "-"),
                            "name":entry.get("name",name), "interval_minutes":doc["interval_minutes"],
                            "_raw":files[name], "_entry":indexed[name]}))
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
def discover(raw, slot, preview):
    doc = json.loads(raw)
    now = int(time.time())
    current = quarter(now)
    active = {current: None}
    if not preview:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6) as db:
            # 跨季连载持续检查。已完结但站内仍缺集的作品继续补采。
            for year, season, ident in db.execute("""
                    SELECT w.season_year, w.season, w.anilist_id FROM season_watch w
                    LEFT JOIN series s ON s.anilist_id=w.anilist_id
                    WHERE NOT w.finished OR (s.id IS NOT NULL AND w.aired >
                        (SELECT count(*) FROM episode e WHERE e.series_id=s.id))"""):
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
    return sources(doc, [row for row in rows if not row.get("skip")])
