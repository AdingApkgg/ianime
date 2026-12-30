"""从受信任的 Bangumi 日漫快照原子发布三榜，目录位置只追加，榜单名次单独版本化。"""
import argparse
import hashlib
import json
from pathlib import Path
import re

from psycopg.types.json import Jsonb

import identity
import source_index


LIMITS = {"trends": 240, "rank": 1200, "collects": 1200}
IDENTITY = ("position", "id", "slug", "title", "native", "year", "anilist")
EXCLUDED = {"中国", "美国", "韩国", "里番", "R18", "成人"}


def _positive(value):
    return type(value) is int and value > 0


def _strings(values):
    return isinstance(values, list) and all(isinstance(s, str) for s in values)


def _validate(row):
    undated = (row.get("archive") == identity.ARCHIVE and "year" in row and row["year"] is None
               and row.get("country") == "JP" and row.get("type") == 2 and row.get("nsfw") is False
               and row.get("anilist") is None and row.get("_title_link") is None)
    if (not all(_positive(row.get(k)) for k in ("position", "id"))
            or not (_positive(row.get("year")) or undated)
            or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("slug", "title", "native"))
            or not re.fullmatch(r"[a-z0-9-]+", row["slug"])
            or row.get("anilist") is not None and not _positive(row["anilist"])
            or not _strings(row.get("tags")) or not _strings(row.get("aliases", []))
            or not all(isinstance(row.get(k), str) for k in ("synopsis", "poster"))
            or "_review" in row):
        raise ValueError("榜单条目字段无效")
    link = row.get("_title_link")
    if link is not None and (not isinstance(link, dict) or link.get("bangumi") != row["id"]
                             or link.get("anilist") != row.get("anilist") or not _strings(link.get("names"))):
        raise ValueError("目录别名关联与作品身份不一致")


def prepare(rows):
    """同一作品可分行提供多个榜单的名次，原始身份和各榜名次必须一致。"""
    if not isinstance(rows, list):
        raise ValueError("目录快照必须是数组")
    catalog = {}
    ranks = {name: {} for name in LIMITS}
    for raw in rows:
        if not isinstance(raw, dict) or not isinstance(raw.get("ranks", {}), dict):
            raise ValueError("目录或榜单格式不符")
        row = raw.copy()
        positions = row.pop("ranks", {})
        _validate(row)
        if row["year"] is None and positions:
            raise ValueError("无年份的占位条目不能进入榜单")
        if catalog.setdefault(row["id"], row) != row:
            raise ValueError(f"同一 Bangumi ID 的目录数据冲突 {row['id']}")
        for name, rank in positions.items():
            if name not in LIMITS or not _positive(rank) or rank > LIMITS[name]:
                raise ValueError("榜名或名次无效")
            if ranks[name].setdefault(row["id"], rank) != rank:
                raise ValueError(f"同一作品在 {name} 中存在多个名次")
    ordered = sorted(catalog.values(), key=lambda row: row["position"])
    if (any(row["position"] != n for n, row in enumerate(ordered, 1))
            or len({r["slug"] for r in ordered}) != len(ordered)):
        raise ValueError("目录位置不连续或 slug 重复")
    entries = []
    for name, size in LIMITS.items():
        if sorted(ranks[name].values()) != list(range(1, size+1)):
            raise ValueError(f"{name} 名次必须从 1 到 {size} 且不重复")
        entries.extend((name, rank, catalog[sid]["slug"])
                       for sid, rank in sorted(ranks[name].items(), key=lambda pair: pair[1]))
    return ordered, entries


def _ensure_tables(db):
    if db.execute("""SELECT to_regclass('chart_snapshot') IS NOT NULL
                     AND to_regclass('chart_entry') IS NOT NULL""").fetchone()[0]:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS chart_snapshot (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        digest text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS chart_entry (
        snapshot_id bigint NOT NULL REFERENCES chart_snapshot(id),
        chart text NOT NULL CHECK (chart IN ('trends','rank','collects')),
        rank integer NOT NULL CHECK (rank>0),
        slug text NOT NULL REFERENCES directory_title(slug),
        PRIMARY KEY (snapshot_id,chart,rank),
        UNIQUE (snapshot_id,chart,slug)
    )""")


def _append(db, cur, rows, media):
    previous = db.execute("""SELECT position,subject_id,slug,catalog,media
        FROM directory_title ORDER BY position""").fetchall()
    if len(previous) > len(rows):
        raise ValueError("快照缺少已有目录条目")
    pending = []
    verified = set()
    for i, row in enumerate(rows):
        if i < len(previous):
            position, sid, slug, old, item = previous[i]
            if ((position, sid, slug) != (row["position"], row["id"], row["slug"])
                    or any(old.get(k) != row.get(k) for k in IDENTITY)):
                raise ValueError(f"目录位置 {position} 与原始身份冲突")
            # 旧别名、复核关联和已刷新的媒体快照全部以数据库为准。
            effective = identity.reviewed(old)
        else:
            if (row.get("country") != "JP" or row.get("nsfw") is not False
                    or type(row.get("type")) is not int or row["type"] != 2 or EXCLUDED.intersection(row["tags"])):
                raise ValueError(f"新增目录缺少可信日漫证据 {row['id']}")
            effective = identity.reviewed(row)
            item = media.get(str(effective.get("anilist")))
        valid = identity.candidate(effective, item)
        if valid:
            if item["id"] in verified:
                raise ValueError(f"同一 AniList ID 指向多个作品 {item['id']}")
            verified.add(item["id"])
        if i >= len(previous):
            # 可信 Bangumi 日漫允许占位，未通过独立身份核验的媒体不能进入播放流程。
            pending.append((row["slug"], row["position"], row["id"], Jsonb(row), Jsonb(item) if valid else None))
    if pending:
        cur.executemany("""INSERT INTO directory_title(slug,position,subject_id,catalog,media,checked_at)
            VALUES (%s,%s,%s,%s,%s,now())""", pending)
    return len(pending), len(verified)


def publish(db, rows, media):
    ordered, entries = prepare(rows)
    if not isinstance(media, dict) or any(
            not isinstance(m, dict) or not _positive(m.get("id")) or str(m["id"]) != str(key)
            for key, m in media.items()):
        raise ValueError("AniList 快照键与媒体 ID 不一致")
    media = {str(k): v for k, v in media.items()}
    digest = hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()
    with db.transaction(), db.cursor() as cur:
        # 串行化发布与目录写入，读者在提交前仍能读取完整旧版。
        db.execute("LOCK TABLE directory_title IN SHARE ROW EXCLUSIVE MODE")
        added, verified = _append(db, cur, ordered, media)
        _ensure_tables(db)
        latest = db.execute("SELECT id,digest FROM chart_snapshot ORDER BY id DESC LIMIT 1").fetchone()
        changed = not latest or latest[1] != digest
        if changed:
            version = db.execute("INSERT INTO chart_snapshot(digest) VALUES (%s) RETURNING id",
                                 (digest,)).fetchone()[0]
            cur.executemany("INSERT INTO chart_entry(snapshot_id,chart,rank,slug) VALUES (%s,%s,%s,%s)",
                            [(version, *entry) for entry in entries])
        else:
            version = latest[0]
    return dict(version=version, added=added, verified=verified, changed=changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("media", type=Path)
    args = parser.parse_args()
    rows = json.loads(args.catalog.read_bytes())
    media = json.loads(args.media.read_bytes())
    with source_index.connect() as db:
        print(json.dumps(publish(db, rows, media), ensure_ascii=False))


if __name__ == "__main__":
    main()
