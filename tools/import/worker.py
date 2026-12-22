"""多来源在线采集。每个来源单独加锁，不向媒体目录写入文件。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import psycopg

import kazumi
from archive_source import check_stream, maccms, resolve


def register(db, cfg, enable_new):
    series = cfg["series"]
    for url in [series["homepage"], series["artwork"], series.get("license")]:
        if url and urlsplit(url).scheme != "https":
            raise ValueError("封面、署名与授权链接必须使用 HTTPS")
    if not re.fullmatch("[a-z0-9-]+", series["slug"]):
        raise ValueError("无效的番剧标识")
    row = db.execute("""
        INSERT INTO anime_source(id, name, kind, slug, enabled, interval_minutes, last_poll_at, rule_name)
        VALUES (%s,%s,%s,%s,%s,%s,now(),%s)
        ON CONFLICT (id) DO UPDATE SET name=excluded.name, interval_minutes=excluded.interval_minutes,
            last_poll_at=now()
        WHERE anime_source.slug=excluded.slug AND anime_source.kind=excluded.kind
            AND anime_source.rule_name IS NOT DISTINCT FROM excluded.rule_name
        RETURNING enabled, next_run_at <= now()
        """, (cfg["id"], cfg["name"], cfg["kind"], series["slug"], enable_new,
              cfg["interval_minutes"], cfg.get("rule"))).fetchone()
    if not row:
        raise ValueError("来源 ID 已绑定到其它作品或接口")
    return row


def publish(db, cfg, ep):
    sid, series, key = cfg["id"], cfg["series"], str(ep["number"])
    revision = hashlib.sha256(json.dumps(ep, sort_keys=True).encode()).hexdigest()
    if not ep["lines"] or not ep["duration"] or ep["duration"] <= 0:
        raise ValueError("缺少线路或时长")
    with db.transaction():
        if not db.execute("SELECT enabled FROM anime_source WHERE id=%s FOR UPDATE", (sid,)).fetchone()[0]:
            db.execute("UPDATE import_job SET state='pending' WHERE source_id=%s AND episode_key=%s", (sid, key))
            return
        # 同一 slug 必须由运营明确映射。已有发布状态与人工下架操作优先。
        row = db.execute("""
            INSERT INTO series(slug,title,year,tags,synopsis,artwork,source_id,credit,homepage,license_url,published,
                anilist_id,country_code)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s,'JP')
            ON CONFLICT (slug) DO UPDATE SET anilist_id=excluded.anilist_id,country_code=excluded.country_code,
                artwork=excluded.artwork, synopsis=excluded.synopsis, tags=excluded.tags, credit=excluded.credit,
                homepage=excluded.homepage, license_url=excluded.license_url
            WHERE series.source_id IS NOT NULL AND series.title=excluded.title AND series.year=excluded.year
                AND (series.anilist_id IS NULL OR series.anilist_id=excluded.anilist_id)
            RETURNING id
            """, (series["slug"], series["title"], series["year"], series["tags"], series["synopsis"],
                  series["artwork"], sid, series["credit"], series["homepage"], series.get("license"),
                  series["anilist_id"])).fetchone()
        if not row:
            raise ValueError("站内番剧映射冲突，需人工确认")
        episode = db.execute("""
            INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,duration_seconds,published)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true)
            ON CONFLICT (series_id,episode_key) DO UPDATE SET thumbnail=excluded.thumbnail,
                title=excluded.title, synopsis=excluded.synopsis
            WHERE abs(episode.duration_seconds - excluded.duration_seconds) <= 2
            RETURNING id
            """, (row[0], key, ep["number"], f"第 {key} 集", ep["title"], ep["synopsis"],
                  ep["thumbnail"], ep["duration"])).fetchone()
        if not episode:
            raise ValueError("同集版本时长不符，需人工确认")
        eid = episode[0]
        if cfg["kind"] == "archive":
            # 上游返回的镜像顺序会变化，保留已登记节点与人工停用状态的对应关系。
            previous = dict(db.execute("""SELECT manifest, name FROM playback_line
                WHERE episode_id=%s AND provider=%s""", (eid, sid)).fetchall())
            slots = {line["name"]: i for i, line in enumerate(ep["lines"])}
            fixed = {l["manifest"]: slots[previous[l["manifest"]]] for l in ep["lines"]
                     if previous.get(l["manifest"]) in slots}
            free = iter(i for i in range(len(slots)) if i not in fixed.values())
            def position(line):
                return fixed[line["manifest"]] if line["manifest"] in fixed else next(free)
            ordered = sorted(ep["lines"], key=position)
            ep = {**ep, "lines": [{**line, "name": name} for name, line in zip(slots, ordered)]}
        db.execute("UPDATE playback_line SET available=false WHERE episode_id=%s AND provider=%s", (eid, sid))
        for i, line in enumerate(ep["lines"]):
            result = db.execute("""
                INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality,asset_key,byte_length,origin,license_url)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(episode_id,name) DO UPDATE SET
                    priority=excluded.priority, manifest=excluded.manifest, quality=excluded.quality,
                    asset_key=excluded.asset_key, byte_length=excluded.byte_length, available=true,
                    origin=excluded.origin, license_url=excluded.license_url
                WHERE playback_line.provider=excluded.provider
                """, (eid, sid, line["name"], cfg.get("priority", 100)+i, line["manifest"], line["quality"],
                      line.get("asset_key"), line.get("byte_length"), line["origin"], line.get("license")))
            if not result.rowcount:
                raise ValueError("播放线路重名")
        db.execute("""UPDATE import_job SET state='ready', updated_at=now(), last_error=NULL,
            revision=%s, episode_id=%s WHERE source_id=%s AND episode_key=%s""",
                   (revision, eid, sid, key))


def reason(error):
    # 网络异常可能带签名和查询串，禁止写入公开日志或后台。
    return str(error)[:180] if type(error) is ValueError else type(error).__name__


def sync(db, cfg):
    sid = cfg["id"]
    errors = []
    db.execute("""UPDATE anime_source SET last_run_at=now(),last_error=NULL,
        next_run_at=now()+interval '1 minute'*interval_minutes WHERE id=%s""", (sid,))
    try:
        identity = kazumi.verify_japan(cfg["series"])
        if cfg["kind"] == "kazumi":
            rule, digest = kazumi.load_rule(cfg)
            db.execute("""UPDATE anime_source SET rule_version=%s,search_mode=%s,chapter_mode=%s,rule_digest=%s
                          WHERE id=%s""", (rule["version"], rule["searchMode"], rule["chapterMode"], digest, sid))
            items = kazumi.episodes(cfg, rule, identity)
        else:
            items = cfg["episodes"] if cfg["kind"] == "archive" else maccms(cfg)
        for ep in items:
            if not db.execute("SELECT enabled FROM anime_source WHERE id=%s", (sid,)).fetchone()[0]:
                break
            key = str(ep["number"])
            if identity.get("episodes") and ep["number"] > identity["episodes"]:
                continue
            db.execute("""INSERT INTO import_job(source_id,episode_key,title,state,attempts)
                VALUES (%s,%s,%s,'running',1) ON CONFLICT(source_id,episode_key)
                DO UPDATE SET title=excluded.title,state='running',attempts=import_job.attempts+1,
                    updated_at=now(),last_error=NULL""", (sid, key, ep["title"]))
            try:
                if cfg["kind"] == "archive":
                    ep = resolve(cfg, ep)
                else:
                    if cfg["kind"] == "kazumi":
                        ep = kazumi.playable(cfg, ep)
                    for line in ep["lines"]:
                        if cfg["kind"] == "kazumi" and line["quality"] == "HLS":
                            kazumi.check_hls(line["manifest"], cfg["media_hosts"])
                        else:
                            check_stream(line)
                publish(db, cfg, ep)
                print(sid, key, len(ep["lines"]), "lines checked", flush=True)
            except Exception as exc:
                msg = reason(exc)
                errors.append(f"{key} · {msg}")
                db.execute("""UPDATE import_job SET state='failed', last_error=%s, updated_at=now()
                    WHERE source_id=%s AND episode_key=%s""", (msg, sid, key))
                if "429" in msg or "503" in msg:
                    break
    except Exception as exc:
        errors.append(reason(exc))
    error = " / ".join(errors)[:500] or None
    db.execute("""UPDATE anime_source SET last_finish_at=now(), last_poll_at=now(), last_error=%s
                  WHERE id=%s""", (error, sid))
    if error:
        print(sid, error, flush=True)
    return not errors


def run(cfg, enable_new, once):
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=6) as db:
            enabled, due = register(db, cfg, enable_new)
            if not enabled or not (once or due):
                return True
            # 会话级锁，进程崩溃或连接中断后自动释放。
            if not db.execute("SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (cfg["id"],)).fetchone()[0]:
                return True
            if not once and not db.execute("SELECT enabled AND next_run_at<=now() FROM anime_source WHERE id=%s",
                                           (cfg["id"],)).fetchone()[0]:
                return True
            return sync(db, cfg)
    except Exception as exc:
        print(cfg.get("id"), reason(exc), flush=True)
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("configs", type=Path, nargs="*")
    parser.add_argument("--list-rules", action="store_true", help="列出 KazumiRules 已发布的规则")
    parser.add_argument("--preview", action="store_true", help="检查日漫身份和规则匹配结果，不入库")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--enable-new", action="store_true", help="只启用首次登记的来源")
    args = parser.parse_args()
    if args.list_rules:
        for entry in kazumi.catalog("main", 0).values():
            print(entry["name"], entry["version"])
        raise SystemExit(0)
    if not args.configs:
        parser.error("请指定来源配置文件")
    if args.preview:
        failed = False
        for path in args.configs:
            for cfg in kazumi.expand(path):
                try:
                    identity = kazumi.verify_japan(cfg["series"])
                    rule, _ = kazumi.load_rule(cfg)
                    source = kazumi.match_source(cfg, rule)
                    counts = {}
                    for number, _, _ in kazumi.episode_links(cfg, rule, source):
                        if not identity["episodes"] or number <= identity["episodes"]:
                            counts[number] = counts.get(number, 0) + 1
                    if not counts:
                        raise ValueError("没有匹配到正片")
                    print(cfg["id"], rule["version"], rule["searchMode"], rule["chapterMode"],
                          identity["title"]["native"], counts)
                except Exception as exc:
                    print(cfg["id"], reason(exc))
                    failed = True
        raise SystemExit(int(failed))
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            configs = []
            ok = []
            for path in args.configs:
                try:
                    configs.extend(kazumi.expand(path))
                except Exception as exc:
                    print(path.name, reason(exc), flush=True)
                    ok.append(False)
            ok.extend(pool.map(lambda cfg: run(cfg, args.enable_new, args.once), configs))
            if args.once:
                raise SystemExit(0 if all(ok) else 1)
            time.sleep(10)
