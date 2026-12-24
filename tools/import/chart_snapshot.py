"""按站点返回顺序筛选日漫，复用旧目录位置，三组名次相互独立。"""
import argparse
import json
from pathlib import Path

import identity
import schedule
from chart_index import EXCLUDED, LIMITS
from popular import ranking


def pages(folder, prefix, step):
    offset = 0
    while True:
        page = folder / (prefix + (f"-{offset}" if offset else "") + ".json")
        if not page.is_file():
            return
        obj = json.loads(page.read_bytes())
        if obj.get("offset", offset) != offset or obj.get("limit", step) != step or len(obj["data"]) != step:
            raise ValueError(f"分页不符 {page.name}")
        yield from obj["data"]
        offset += step


def collect(name, items, archive):
    ranked = {}
    for item in items:
        sid = item["id"]
        info = archive.get(sid)
        if not info or item.get("nsfw") is not False or item.get("type") != 2:
            continue
        tags = set(info.get("meta_tags") or [])
        current = set(item.get("meta_tags") or item.get("metaTags") or [])
        if ("日本" not in tags or EXCLUDED & (tags | current) or not (info.get("date") or "")[:4].isdigit()
                or not info.get("name") or info.get("type") != 2 or info.get("nsfw") is not False):
            continue
        if item.get("locked") or name == "rank" and not (item.get("rating") or {}).get("rank"):
            continue
        if sid not in ranked:
            ranked[sid] = len(ranked)+1
        if len(ranked) == LIMITS[name]:
            return ranked
    raise ValueError(f"{name} 仅找到 {len(ranked)} 条有效日漫，保留旧版")


def merge(previous, charts, archive, mapping):
    ordered = {}
    for row in previous:
        if row["position"] != len(ordered)+1 or row["id"] in ordered:
            raise ValueError("旧目录顺序无效")
        ordered[row["id"]] = {k:v for k,v in row.items() if k != "ranks"}
    ids = list(dict.fromkeys(i for group in charts.values() for i in group if i not in ordered))
    selected = ranking((archive[i] for i in ids), mapping, len(ids))
    new = {r["id"]:r for r in identity.enrich(selected, mapping)}
    # 一个 AniList 条目可能覆盖多个分别上榜的分季。禁止新条目覆盖原有绑定。
    owners = {identity.reviewed(r).get("anilist") for r in previous}
    for sid in ids:
        row = new[sid]
        aid = identity.reviewed(row).get("anilist")
        if aid and aid in owners:
            row.update(anilist=None, aliases=[], _title_link=None)
        elif aid:
            owners.add(aid)
        ordered[sid] = dict(row, position=len(ordered)+1, country="JP", type=2, nsfw=False)
    for name, ranks in charts.items():
        for sid, pos in ranks.items():
            ordered[sid].setdefault("ranks", {})[name] = pos
    return schedule.enrich(list(ordered.values()), mapping)


def main():
    parse = argparse.ArgumentParser()
    parse.add_argument("previous", type=Path)
    parse.add_argument("mapping", type=Path)
    parse.add_argument("folder", type=Path)
    parse.add_argument("--archive-collects", action="store_true",
                       help="按完整 Bangumi 归档的五类收藏总数重排全榜，不拼接分页来源")
    args = parse.parse_args()
    root = args.folder
    archive = {s["id"]:s for s in json.loads((root/"subjects.json").read_bytes())}
    charts = {name:collect(name, pages(root, prefix, step), archive)
              for name, prefix, step in (("trends","kazumi",24),("rank","subjectsrank",50))}
    previous = json.loads(args.previous.read_bytes())
    mapping = json.loads(args.mapping.read_bytes())
    if args.archive_collects:
        full = ranking(archive.values(), mapping, LIMITS["collects"])
        charts["collects"] = {r["id"]:r["position"] for r in full}
    else:
        charts["collects"] = collect("collects", pages(root, "searchheat", 20), archive)
    rows = merge(previous, charts, archive, mapping)
    public = [{k:v for k,v in r.items() if not k.startswith("_") and k != "aliases"} for r in rows]
    for file, items in (("catalog",rows),("popular",public)):
        (root/(file+".json")).write_text(json.dumps(items,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    for name, group in charts.items():
        print(name, len(group), list(group)[:5])
    print("total", len(rows), "new", len(rows)-len(previous), "new links",
          sum(bool(identity.reviewed(r).get("anilist")) for r in rows[len(previous):]))


if __name__ == "__main__":
    main()
