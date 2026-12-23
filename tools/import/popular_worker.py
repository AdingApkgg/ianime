"""逐批给 Bangumi 热门目录配源。目录排名不能替代播放身份或浏览器验播。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time

import psycopg
import kazumi
import season
import worker

HERE = Path(__file__).parent
QUERY = """query($ids:[Int]){Page(perPage:50){media(id_in:$ids,type:ANIME,
 countryOfOrigin:"JP",isAdult:false,status_in:[FINISHED,RELEASING]){
 id title{native} countryOfOrigin isAdult duration episodes startDate{year}
 nextAiringEpisode{episode} status bannerImage coverImage{large}
}}}"""


def candidates(chunk):
    ids = [r["anilist"] for r in chunk if r["anilist"] and r["slug"] != "frieren"]
    if not ids:
        return []
    raw = kazumi.fetch("https://graphql.anilist.co", ["graphql.anilist.co"], "POST",
                       json={"query": QUERY, "variables": {"ids": ids}})
    found = {m["id"]: m for m in json.loads(raw)["data"]["Page"]["media"]}
    result = []
    for r in chunk:
        item = found.get(r["anilist"])
        if not item or item["countryOfOrigin"] != "JP" or item["isAdult"] is not False:
            continue
        native = item["title"]["native"]
        if (not native or not item["duration"] or item["startDate"]["year"] != r["year"]
                or kazumi.normalize(native) != kazumi.normalize(r["native"])):
            continue
        total = item["episodes"] if item["status"] == "FINISHED" else (
            (item["nextAiringEpisode"] or {}).get("episode", 1) - 1)
        if not total:
            continue
        series = dict(slug=r["slug"], anilist_id=item["id"], title=r["title"],
                      native_title=native, year=r["year"], tags=["日漫", *r["tags"]],
                      synopsis=r["synopsis"] or native, credit="Bangumi · "+str(r["id"]),
                      homepage="https://bgm.tv/subject/"+str(r["id"]),
                      artwork=item["bannerImage"] or item["coverImage"]["large"] or r["poster"])
        result.append({"series": series, "aliases": [r["native"]], "max_episode": total, "_identity": item})
    return result


def batch(rows, first, threads, providers):
    settings = json.loads((HERE / "season.json").read_text())
    settings["interval_minutes"] = 360
    settings["rules"] = [r for r in settings["rules"] if r["rule"] in providers]
    configs = season.sources(settings, candidates(rows))
    print("positions", rows[0]["position"], rows[-1]["position"], "sources", len(configs), flush=True)
    with ThreadPoolExecutor(threads) as pool:
        for rule in providers:
            group = [c for c in configs if c["rule"] == rule]
            for config in group:
                config["oldest_first"] = True
                config["refresh_hours"] = 24 * 7
                if first:
                    config["max_episode"] = 1
            list(pool.map(lambda cfg: worker.run(cfg, True, True), group))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog", type=Path)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--threads", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--first", action="store_true")
    parser.add_argument("--providers", nargs="+", default=["lzizy", "giriGiriLove", "DM84", "WYDM"])
    parser.add_argument("--cursor", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.catalog.read_text())
    start = args.start - 1
    if args.cursor and args.cursor.exists():
        start = int(args.cursor.read_text())
    if not 0 <= start < len(rows) or args.limit <= 0:
        parser.error("无效的采集范围")
    stop = min(len(rows), start + args.limit)
    for i in range(start, stop, 25):
        chunk = rows[i:min(stop,i+25)]
        batch(chunk, args.first, args.threads, args.providers)
        if args.cursor:
            temp = args.cursor.with_suffix(".new")
            temp.write_text(str((i + len(chunk)) % len(rows)))
            temp.replace(args.cursor)
        if i+25 < stop:
            time.sleep(3)
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6) as db:
        print("playable", db.execute("SELECT count(distinct series_id), count(*) FROM playable_episode").fetchone())


if __name__ == "__main__":
    main()
