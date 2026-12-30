"""仅在独立还原库预演归档扩容。读现有来源快照，不访问上游，不改旧条目。"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path

import bangumi_episodes as chapters
import chart_index
import identity
import provider_feed as feed
import source_index as sources


def check_batch(rows, media, previous):
    ordered, entries = chart_index.prepare(rows)
    extra = ordered[previous:]
    if not extra or previous < 1:
        raise ValueError("缺少基线或新增目录")
    confirmed = set()
    for row in extra:
        if (row.get("archive") != identity.ARCHIVE or row.get("ranks")
                or row.get("region") not in ("bangumi", "production", "rensetsu")
                or row["slug"] != "bgm-" + str(row["id"]) or "year" not in row):
            raise ValueError("新增目录没有归档身份")
        if row.get("anilist") is not None:
            key = str(row["anilist"])
            if key in confirmed or not identity.candidate(row, media.get(key)):
                raise ValueError("作品对照重复或无效")
            confirmed.add(key)
    slugs = {r["slug"] for r in extra}
    if set(media) != confirmed or any(slug in slugs for _, _, slug in entries):
        raise ValueError("媒体或榜单范围越界")
    return extra, entries


def ensure_indexes(db):
    # 目录扩容后，按来源绑定以及检查其他章节是否已占用分集都不能逐条全表扫描。
    db.execute("CREATE INDEX IF NOT EXISTS anime_source_catalog_rule ON anime_source(slug,rule_name)")
    db.execute("""CREATE INDEX IF NOT EXISTS bgm_episode_owner ON bangumi_chapter(episode_id)
                  WHERE episode_id IS NOT NULL""")


def append_catalog(db, rows, media, previous):
    extra, entries = check_batch(rows, media, previous)
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='3s'")
        db.execute("LOCK TABLE directory_title IN SHARE ROW EXCLUSIVE MODE")
        if db.execute("SELECT count(*) FROM directory_title").fetchone()[0] != previous:
            raise ValueError("原始目录长度发生了变化")
        old = db.execute("""SELECT chart,rank,slug FROM chart_entry WHERE
            snapshot_id=(SELECT max(id) FROM chart_snapshot) ORDER BY chart,rank""").fetchall()
        if sorted(entries) != old:
            raise ValueError("原榜单发生了变化")
        if db.execute("""SELECT 1 FROM series WHERE slug=ANY(%s) OR anilist_id=ANY(%s)
                 UNION ALL SELECT 1 FROM anime_source WHERE slug=ANY(%s) LIMIT 1""",
                      (slugs := [r["slug"] for r in extra], list(map(int, media)), slugs)).fetchone():
            raise ValueError("新作品与现有绑定冲突")
        result = chart_index.publish(db, rows, media)
        if result["changed"] or result["added"] != len(extra):
            raise ValueError("榜单变更或目录不全")
    print("catalog", result, flush=True)


def add_chapters(db, folder, titles, media):
    total = 0
    for n, (key, item) in enumerate(media.items(), 1):
        row = titles[int(key)]
        if row["id"] != item["_subject"] or item["_chapters"] not in ("archive", "api"):
            raise ValueError("分集归属错误")
        with gzip.open(folder / "chapters" / f"{row['id']}.json.gz") as f:
            eps = json.load(f)
        if not eps or any(e.get("subject_id") != row["id"] for e in eps):
            raise ValueError("归档分集归属错误")
        with db.transaction():
            if db.execute("SELECT 1 FROM bangumi_schedule WHERE subject_id=%s", (row["id"],)).fetchone():
                raise ValueError("不能重写既有章节")
            chapters.store(db, row, eps, item["_chapters"])
            refs = chapters.references(db, row)
            if set(refs) != set(range(1, row["max_episode"] + 1)):
                raise ValueError("新增分集缺失")
        total += len(refs)
        if n % 1000 == 0:
            print("chapters", n, total, flush=True)
    print("ready", len(media), total, flush=True)


def matching(cfg, records, index, new, stats):
    by_work = defaultdict(list)
    for external, title, year, revision, payload in records:
        if ":range:" in external or (cfg["id"], external) in identity._PINS:
            continue
        row = identity.match(index, title, year)
        if not row or row["id"] not in new or (cfg.get("single") and row["max_episode"] != 1):
            continue
        item = feed.FeedItem(external, title, year, revision=revision, **payload)
        try:
            links = sources.links_for(cfg, item, row, {}, new_binding=True)
        except ValueError:
            stats["unverified"] += 1
            continue
        if set(links) == set(range(1, row["max_episode"] + 1)):
            by_work[row["id"]].append((row, item, links))
    for group in by_work.values():
        if len(group) == 1:
            yield group[0]
        else:
            stats["ambiguous"] += len(group)


def attach(db, index, new):
    stats = Counter()
    providers = sorted(feed.load_providers(), key=lambda cfg: (cfg.get("single", False), cfg["priority"], cfg["id"]))
    for cfg in providers:
        if cfg["kind"] != "maccms":
            continue
        pid = cfg["id"]
        records = db.execute("""SELECT p.external_id,p.title,p.year,p.revision,p.payload
            FROM provider_item p JOIN provider_cursor c USING(provider)
            LEFT JOIN source_binding b USING(provider,external_id)
            WHERE p.provider=%s AND p.status='unmatched' AND b.source_id IS NULL
            AND (c.paused_until IS NULL OR c.paused_until<=now()) ORDER BY p.external_id""", (pid,)).fetchall()
        for row, item, links in matching(cfg, records, index, new, stats):
            with db.transaction():
                if db.execute("SELECT 1 FROM anime_source WHERE slug=%s AND rule_name=%s",
                              (row["series"]["slug"], cfg["rule"])).fetchone():
                    stats["same_provider"] += 1
                    continue
                sources.bind(db, cfg, item, row, links, {})
            stats["bound"] += 1
            stats["candidates"] += len(links)
        print(pid, dict(stats), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--staging-database", required=True)
    p.add_argument("--previous", type=int, required=True)
    args = p.parse_args()
    rows = json.loads((args.folder / "catalog.json").read_bytes())
    media = json.loads((args.folder / "media.json").read_bytes())
    with sources.connect() as db:
        if (db.info.dbname != args.staging_database or db.info.dbname in ("ianime", "postgres", "template1")
                or not db.info.dbname.startswith(("exp", "stage_"))):
            raise ValueError("只允许在专用还原库中试跑")
        ensure_indexes(db)
        append_catalog(db, rows, media, args.previous)
        titles, index = sources.directory(db)
        add_chapters(db, args.folder, titles, media)
        attach(db, index, {m["_subject"] for m in media.values()})


if __name__ == "__main__":
    main()
