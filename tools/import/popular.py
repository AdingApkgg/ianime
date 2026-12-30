"""用 Bangumi 官方条目归档生成按累计收藏排序的日本动画目录。"""
import argparse
import json
import zipfile
from pathlib import Path


def entry(subject, aid):
    """为已筛选的动画组装公开字段。未定档作品不填写虚构年份。"""
    ident = subject["id"]
    tags = subject.get("meta_tags") or []
    title = subject["name_cn"] or subject["name"]
    fav = subject["favorite"]
    popularity = sum(fav[key] for key in ("wish", "done", "doing", "on_hold", "dropped"))
    return dict(id=ident, slug="frieren" if ident == 400602 else f"bgm-{ident}",
                anilist=aid, title=title, native=subject["name"], score=subject["score"],
                year=int(subject["date"][:4]) if subject.get("date") else None, favorites=popularity,
                tags=[t for t in tags if t != "日本"][:5],
                synopsis=" ".join((subject["summary"] or "").split())[:420],
                poster=f"https://api.bgm.tv/v0/subjects/{ident}/image?type=large")


def ranking(subjects, mapping, count):
    links = {}
    for item in mapping["items"]:
        if item["lang"] != "ja":
            continue
        sites = {s["site"]: s["id"] for s in item["sites"] if str(s.get("id", "")).isdigit()}
        if "bangumi" in sites and str(sites.get("aniList", "")).isdigit():
            links[int(sites["bangumi"])] = int(sites["aniList"])
    rows = {}
    for subject in subjects:
        if subject["type"] != 2 or subject.get("nsfw") is not False:
            continue
        tags = subject.get("meta_tags") or []
        if "日本" not in tags or set(tags).intersection({"中国", "美国", "韩国", "里番", "R18", "成人"}):
            continue
        ident = subject["id"]
        title = subject["name_cn"] or subject["name"]
        if not title or not subject["date"] or not subject["date"][:4].isdigit():
            continue
        rows[ident] = entry(subject, links.get(ident))
    ordered = sorted(rows.values(), key=lambda x: (-x["favorites"], x["id"]))[:count]
    if len(ordered) != count:
        raise ValueError("可用的日漫条目不足，保留上次快照")
    return [dict(row, position=i) for i, row in enumerate(ordered, 1)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with zipfile.ZipFile(args.archive) as archive, archive.open("subject.jsonlines") as subjects:
        titles = ranking(map(json.loads, subjects), json.loads(args.mapping.read_bytes()), 1200)
    temp = args.output.with_suffix(".new")
    temp.write_text(json.dumps(titles, ensure_ascii=False, separators=(",", ":")))
    temp.replace(args.output)
    print(len(titles), "titles,", sum(bool(r["anilist"]) for r in titles), "AniList links")
