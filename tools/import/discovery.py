"""为现有日漫目录生成声优、制作公司、评分人数和同系列关联。只读本地 Bangumi 归档。"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import zipfile


def field(box, label):
    m = re.search(r"^\|"+label+r"\s*=[ \t]*([^\r\n{}]+)", box or "", re.MULTILINE)
    return m[1].strip() if m else ""


def discovery(rows, subjects, records):
    # 仅对已审定的同一作品扩展信息。不会把关联条目加进目录。
    titles = {row["id"]:row for row in rows}
    info = {}
    for s in subjects:
        sid = s["id"]
        if sid not in titles or s.get("nsfw") is not False or s.get("type") != 2:
            continue
        if s.get("name") != titles[sid]["native"]:
            continue
        box = s.get("infobox")
        count = field(box, "话数")
        info[sid] = dict(votes=sum((s.get("score_details") or {}).values()),
                         studio=field(box, "动画制作")[:100], director=field(box, "导演")[:80],
                         total=int(count) if re.fullmatch(r"[1-9][0-9]{0,3}", count) else None,
                         cast=[], related=[])
    cast = defaultdict(list)
    actors = set()
    for item in records("person-characters"):
        sid = item["subject_id"]
        # 只展示原配音条目，不混入另行登记的配音版本。
        if sid not in info or item.get("type") != 0:
            continue
        actor = item["person_id"]
        actors.add(actor)
        cast[sid].append((item["character_id"], actor))
    order = {(r["subject_id"],r["character_id"]):(r["type"],r["order"]) for r in records("subject-characters")
             if r["subject_id"] in info}
    people = {}
    studios = defaultdict(list)
    for r in records("subject-persons"):
        if r.get("position")==67 and r["subject_id"] in info:
            studios[r["person_id"]].append(r["subject_id"])
    companies = defaultdict(list)
    for person in records("person"):
        if person.get("name") and person["id"] in studios:
            for sid in studios[person["id"]]:
                companies[sid].append(person["name"])
        if person["id"] not in actors or "seiyu" not in (person.get("career") or []):
            continue
        if not person.get("name") or re.search(r"[/\\?#]",person["name"]):
            continue
        people[person["id"]] = person["name"]
    for sid,names in companies.items():
        info[sid]["studio"] = "、".join(dict.fromkeys(names))
    for sid, credits in cast.items():
        credits.sort(key=lambda pair:order.get((sid,pair[0]),(99,99)))
        info[sid]["cast"] = list(dict.fromkeys(people[pid] for _,pid in credits if pid in people))
    for rel in records("subject-relations"):
        a,b = rel["subject_id"],rel["related_subject_id"]
        if a in info and b in info and a != b and b not in info[a]["related"]:
            info[a]["related"].append(b)
    return info


def merge_catalog(rows, info, previous):
    """旧条目保留原署名，关联项限已选目录。搜索译名不参与跨源身份确认。"""
    ids = {r["id"] for r in rows}
    result = {}
    for row in rows:
        sid = row["id"]
        item = info.get(sid)
        existing = previous.get(str(sid))
        if not (item or existing):
            continue
        current = dict(existing or item)
        current["related"] = list(dict.fromkeys(
            i for source in (existing, item) if source for i in source.get("related", [])
            if i != sid and i in ids))
        names = [*current.get("aliases", []), *row.get("aliases", [])]
        if names:
            current["aliases"] = list(dict.fromkeys(
                s.strip() for s in names if isinstance(s, str) and s.strip() and len(s) <= 256
                and s not in (row["title"], row["native"])))
        result[sid] = current
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot",type=Path)
    p.add_argument("subjects",type=Path)
    p.add_argument("archive",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--previous", type=Path, help="旧版 discovery.json，保留已发布声优和制作信息")
    args = p.parse_args()
    rows = json.loads(args.snapshot.read_bytes())
    with zipfile.ZipFile(args.archive) as archive:
        def read(name):
            with archive.open(name+".jsonlines") as f:
                yield from map(json.loads, f)
        if args.subjects.suffix == ".ndjson":
            with args.subjects.open("rb") as subjects:
                info = discovery(rows, map(json.loads, subjects), read)
        else:
            info = discovery(rows, json.loads(args.subjects.read_bytes()), read)
    previous = json.loads(args.previous.read_bytes()) if args.previous else {}
    info = merge_catalog(rows, info, previous)
    out = args.output.with_suffix(".new")
    out.write_text(json.dumps(info,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    out.replace(args.output)
    print("titles",len(info),"with cast",sum(bool(s["cast"]) for s in info.values()),
          "actors",len({a for s in info.values() for a in s["cast"]}),
          "studio",sum(bool(s["studio"]) for s in info.values()))


if __name__ == "__main__":
    main()
