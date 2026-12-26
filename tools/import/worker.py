"""多来源在线采集。每个来源单独加锁，不向媒体目录写入文件。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
from threading import Lock
import time
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg.types.json import Jsonb

import kazumi
import season
from public_net import public_network
import webview
from archive_source import check_stream, maccms, resolve
from chapter_editions import probe_seconds


_paused_until = {}
_pause_lock = Lock()


def pause_if_blocked(cfg, exc):
    if isinstance(cfg, season.SeasonSource) and (
            isinstance(exc, webview.Blocked) or re.fullmatch(r"来源 HTTP (401|403|429|503)", reason(exc))):
        with _pause_lock:
            _paused_until[cfg["rule"]] = time.monotonic() + 3600
        return True
    return False


def register(db, cfg, enable_new):
    series = cfg["series"]
    for url in [series["homepage"], series["artwork"], series.get("license")]:
        if url and urlsplit(url).scheme != "https":
            raise ValueError("封面、署名与授权链接必须使用 HTTPS")
    if not re.fullmatch("[a-z0-9-]+", series["slug"]):
        raise ValueError("无效的番剧标识")
    row = db.execute("""
        INSERT INTO anime_source(id, name, kind, slug, enabled, interval_minutes, last_poll_at, rule_name, rule_indexed)
        VALUES (%s,%s,%s,%s,%s,%s,now(),%s,%s)
        ON CONFLICT (id) DO UPDATE SET name=excluded.name, interval_minutes=excluded.interval_minutes,
            last_poll_at=now(),rule_indexed=excluded.rule_indexed
        WHERE anime_source.slug=excluded.slug AND anime_source.kind=excluded.kind
            AND anime_source.rule_name IS NOT DISTINCT FROM excluded.rule_name
        RETURNING enabled, next_run_at <= now()
        """, (cfg["id"], cfg["name"], cfg["kind"], series["slug"], enable_new,
              cfg["interval_minutes"], cfg.get("rule"),
              bool(cfg["_entry"]) if cfg.get("discover") else None)).fetchone()
    if not row:
        raise ValueError("来源 ID 已绑定到其它作品或接口")
    return row


def line_expiry(cfg, manifest):
    # 对不公开有效期的临时地址设置本地复验上限，不能按永久线路处理。
    age = cfg.get("max_age_minutes")
    cutoff = None
    if age is not None:
        if type(age) is not int or age <= 15 or age > 1440:
            raise ValueError("线路复验期限无效")
        cutoff = int(time.time()) + age * 60
    key = cfg.get("expiry_param")
    if not key:
        return cutoff
    values = parse_qs(urlsplit(manifest).query, keep_blank_values=True).get(key, [])
    if len(values) != 1 or not re.fullmatch(r"[0-9]{10}", values[0]):
        raise ValueError("临时线路缺少有效的到期时间")
    expiry = int(values[0])
    if expiry <= time.time() + 120:
        raise ValueError("临时线路已过期或即将过期")
    return min(expiry, cutoff) if cutoff is not None else expiry


def publish(db, cfg, ep):
    sid, series, key = cfg["id"], cfg["series"], str(ep["number"])
    revision = hashlib.sha256(json.dumps(ep, sort_keys=True).encode()).hexdigest()
    if not ep["lines"] or not ep["duration"] or ep["duration"] <= 0:
        raise ValueError("缺少线路或时长")
    with db.transaction():
        if not db.execute("SELECT enabled FROM anime_source WHERE id=%s FOR UPDATE", (sid,)).fetchone()[0]:
            db.execute("UPDATE import_job SET state='pending' WHERE source_id=%s AND episode_key=%s", (sid, key))
            return
        if "indexed_episode_id" in cfg:
            # 目录已有正式分集。仅复核身份、时长和上架状态，保留手工维护的元数据。
            episode = db.execute("""
                SELECT e.id FROM episode e JOIN series s ON e.series_id=s.id
                JOIN anime_source a ON a.slug=s.slug AND a.id=%s
                WHERE e.id=%s AND e.episode_key=%s AND e.duration_seconds=%s
                  AND s.slug=%s AND s.country_code='JP' AND s.anilist_id=%s
                  AND s.published AND e.published FOR UPDATE OF e,s
                """, (sid, cfg["indexed_episode_id"], key, ep["duration"],
                      series["slug"], series["anilist_id"])).fetchone()
            if not episode:
                raise ValueError("已收录分集发生变更")
        else:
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
        if cfg.get("target_lines"):
            # 同集的签名、有效期或查询串变化不能充当另一条线路。
            existing = db.execute("""SELECT manifest FROM playback_line WHERE episode_id=%s
                AND provider IS DISTINCT FROM %s AND available AND enabled""", (eid, sid))
            def address(url):
                parts = urlsplit(url)
                return parts.hostname, parts.path
            occupied = {address(row[0]) for row in existing}
            if any(address(line["manifest"]) in occupied for line in ep["lines"]):
                raise ValueError("同集媒体地址重复")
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
                INSERT INTO playback_line(episode_id,provider,name,priority,manifest,quality,asset_key,byte_length,origin,license_url,expires_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,to_timestamp(%s))
                ON CONFLICT(episode_id,name) DO UPDATE SET
                    priority=excluded.priority, manifest=excluded.manifest, quality=excluded.quality,
                    asset_key=excluded.asset_key, byte_length=excluded.byte_length, available=true,
                    origin=excluded.origin, license_url=excluded.license_url, expires_at=excluded.expires_at
                WHERE playback_line.provider=excluded.provider
                """, (eid, sid, line["name"], cfg.get("priority", 100)+i, line["manifest"], line["quality"],
                      line.get("asset_key"), line.get("byte_length"), line["origin"], line.get("license"),
                      line_expiry(cfg, line["manifest"])))
            if not result.rowcount:
                raise ValueError("播放线路重名")
        db.execute("""UPDATE import_job SET state='ready', updated_at=now(), last_error=NULL,
            revision=%s, episode_id=%s WHERE source_id=%s AND episode_key=%s""",
                   (revision, eid, sid, key))


def reason(error):
    # 网络异常可能带签名和查询串，禁止写入公开日志或后台。
    return str(error)[:180] if type(error) in (ValueError, webview.Blocked) else type(error).__name__


def probe(cfg, rule, identity, report, exclude=()):
    with public_network() as (proxy, browser_proxy):
        token = kazumi.site_proxy.set(proxy)
        try:
            items = list(kazumi.episodes({"max_episode": 2, **cfg}, rule, identity))
            with webview.browser_session(browser_proxy) as browser:
                return webview.resolve(browser, cfg, rule, items, report, exclude)
        finally:
            kazumi.site_proxy.reset(token)


def publish_batch(db, cfg, items, report):
    sid = cfg["id"]
    with db.transaction():
        if not db.execute("SELECT enabled FROM anime_source WHERE id=%s FOR UPDATE", (sid,)).fetchone()[0]:
            return
        if not items or len(items) != cfg.get("max_episode", 2):
            raise ValueError("整批分集未通过验证")
        for ep in items:
            start_job(db, sid, ep)
            publish(db, cfg, ep)
        evidence = [{k: step[k] for k in ("episode", "mode", "height", "duration", "frames")}
                    for step in report[-len(items):]]
        db.execute("UPDATE anime_source SET playback_probe=%s WHERE id=%s", (Jsonb(evidence), sid))


def start_job(db, sid, ep):
    db.execute("""INSERT INTO import_job(source_id,episode_key,title,state,attempts)
        VALUES (%s,%s,%s,'running',1) ON CONFLICT(source_id,episode_key)
        DO UPDATE SET title=excluded.title,state='running',attempts=import_job.attempts+1,
            updated_at=now(),last_error=NULL""", (sid, str(ep["number"]), ep["title"]))


def apply_episode_duration(db, cfg, ep):
    """仅把自动采集的整季默认时长改成已核对的分集时长，保留人工修订。"""
    if not isinstance(cfg, season.SeasonSource):
        return
    key = str(ep["number"])
    expected = cfg.get("episode_info", {}).get(key, {}).get("duration_seconds")
    default = cfg["_identity"]["duration"] * 60
    if not expected or expected != ep["duration"] or expected == default:
        return
    row = db.execute("""SELECT e.id FROM episode e JOIN series s ON s.id=e.series_id
        WHERE s.slug=%s AND s.anilist_id=%s AND s.country_code='JP' AND s.source_id IS NOT NULL
          AND e.episode_key=%s AND e.duration_seconds=%s FOR UPDATE OF e""",
        (cfg["series"]["slug"], cfg["series"]["anilist_id"], key, default)).fetchone()
    if not row:
        return
    # 没有解码证据或存在不兼容版本时，仍由 publish 的时长冲突检查拦截。
    probes = db.execute("""SELECT a.playback_probe FROM playback_line l
        LEFT JOIN anime_source a ON a.id=l.provider WHERE l.episode_id=%s AND l.available""",
        (row[0],)).fetchall()
    if probes and all(any(p.get("episode") == ep["number"] and
                          webview.duration_matches(p.get("duration"), expected)
                          for p in evidence or []) for (evidence,) in probes):
        db.execute("UPDATE episode SET duration_seconds=%s WHERE id=%s", (expected, row[0]))


def publish_verified(db, cfg, ep, evidence):
    """分集原子发布。缺集、失败或暂停不影响其他集已发布的版本。"""
    sid, number = cfg["id"], ep["number"]
    if (number != evidence["episode"] or number < 1 or number > cfg["max_episode"]
            or evidence["height"] <= 0 or evidence["frames"] < 2
            or not webview.duration_matches(evidence["duration"], probe_seconds(cfg, ep, evidence))):
        raise ValueError("分集解码记录无效")
    with db.transaction():
        enabled, previous = db.execute(
            "SELECT enabled, playback_probe FROM anime_source WHERE id=%s FOR UPDATE", (sid,)).fetchone()
        if not enabled:
            return False
        start_job(db, sid, ep)
        apply_episode_duration(db, cfg, ep)
        publish(db, cfg, ep)
        passed = {p["episode"]: p for p in previous or []}
        passed[number] = {k: evidence[k] for k in ("episode","mode","height","duration","frames")}
        db.execute("UPDATE anime_source SET playback_probe=%s WHERE id=%s",
                   (Jsonb([passed[i] for i in sorted(passed)]), sid))
    return True


def incremental(db, cfg, rule, identity, exclude, force=False):
    sid = cfg["id"]
    ready = {} if force else dict(db.execute("""
        SELECT j.episode_key::int, j.episode_id FROM import_job j WHERE source_id=%s AND state='ready'
        AND updated_at > now() - interval '1 hour' * %s
        AND NOT EXISTS (SELECT 1 FROM playback_line l WHERE l.episode_id=j.episode_id
            AND l.provider=j.source_id AND l.available AND l.expires_at<=now()+interval '15 minutes')
        """, (sid, cfg.get("refresh_hours", 24))))
    own = dict(db.execute("""SELECT l.manifest,e.sort_order FROM playback_line l
        JOIN episode e ON l.episode_id=e.id WHERE l.provider=%s""", (sid,)))
    covered = set()
    if cfg.get("target_lines") and not force:
        covered = {row[0] for row in db.execute("""
            SELECT e.sort_order FROM playback_line l JOIN episode e ON e.id=l.episode_id
            JOIN series s ON s.id=e.series_id JOIN import_job j
              ON j.episode_id=e.id AND j.source_id=l.provider
            WHERE s.slug=%s AND l.enabled AND l.available AND j.state='ready'
              AND (l.expires_at IS NULL OR l.expires_at>now()+interval '15 minutes')
              AND j.updated_at > now()-interval '1 hour' * %s
            GROUP BY e.sort_order HAVING count(DISTINCT l.provider)>=%s
        """, (cfg["series"]["slug"], cfg.get("refresh_hours", 24), cfg["target_lines"]))}
        if all(n in covered or n in ready for n in range(1, cfg["max_episode"]+1)):
            return []
    errors = []
    with public_network() as (proxy, browser_proxy):
        token = kazumi.site_proxy.set(proxy)
        try:
            items = list(kazumi.episodes(cfg, rule, identity))
            order = items if cfg.get("oldest_first") else reversed(items)
            pending = [e for e in order if e["number"] not in ready and e["number"] not in covered]
            if not pending:
                return []
            with webview.browser_session(browser_proxy) as browser:
                for ep in pending:
                    if not db.execute("SELECT enabled FROM anime_source WHERE id=%s", (sid,)).fetchone()[0]:
                        break
                    number = ep["number"]
                    report = []
                    try:
                        used = exclude | {url for url, num in own.items() if num != number}
                        resolved = webview.resolve(browser, cfg, rule, [ep], report, used, episode_number=number)[0]
                        if not publish_verified(db, cfg, resolved, report[-1]):
                            break
                        own[resolved["lines"][0]["manifest"]] = number
                        print(sid, number, "decoded", flush=True)
                    except Exception as exc:
                        msg = reason(exc)
                        errors.append(f"{number} · {msg}")
                        with db.transaction():
                            start_job(db, sid, ep)
                            db.execute("""UPDATE import_job SET state='failed',last_error=%s,updated_at=now()
                                WHERE source_id=%s AND episode_key=%s""", (msg, sid, str(number)))
                        if pause_if_blocked(cfg, exc) or isinstance(exc, webview.Blocked):
                            break
        finally:
            kazumi.site_proxy.reset(token)
    return errors


def identity_for(cfg):
    return kazumi.verify_japan(cfg["series"], cfg["_identity"] if isinstance(cfg, season.SeasonSource) else None)


def sync(db, cfg, force=False):
    sid = cfg["id"]
    errors = []
    db.execute("""UPDATE anime_source SET last_run_at=now(),last_error=NULL,
        next_run_at=now()+interval '1 minute'*interval_minutes WHERE id=%s""", (sid,))
    try:
        identity = identity_for(cfg)
        if cfg["kind"] == "kazumi":
            rule, digest = kazumi.load_rule(cfg)
            db.execute("""UPDATE anime_source SET rule_version=%s,search_mode=%s,chapter_mode=%s,rule_digest=%s
                          WHERE id=%s""", (rule["version"], rule["searchMode"], rule["chapterMode"], digest, sid))
            if cfg.get("discover") or cfg.get("webview"):
                report = []
                used = db.execute("""SELECT l.manifest FROM playback_line l JOIN episode e ON l.episode_id=e.id
                    JOIN series s ON e.series_id=s.id WHERE s.slug=%s AND l.provider IS DISTINCT FROM %s""",
                                  (cfg["series"]["slug"], sid))
                exclude = {row[0] for row in used}
                if cfg.get("incremental"):
                    errors.extend(incremental(db, cfg, rule, identity, exclude, force))
                else:
                    items = probe(cfg, rule, identity, report, exclude)
                    publish_batch(db, cfg, items, report)
                    print(sid, len(items), "episodes decoded", flush=True)
                items = []
            else:
                items = kazumi.episodes(cfg, rule, identity)
        else:
            items = cfg["episodes"] if cfg["kind"] == "archive" else maccms(cfg)
        for ep in items:
            if not db.execute("SELECT enabled FROM anime_source WHERE id=%s", (sid,)).fetchone()[0]:
                break
            key = str(ep["number"])
            if identity.get("episodes") and ep["number"] > identity["episodes"]:
                continue
            start_job(db, sid, ep)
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
    except psycopg.errors.UniqueViolation:
        errors.append("媒体地址或条目重复，本轮未发布")
    except Exception as exc:
        pause_if_blocked(cfg, exc)
        errors.append(reason(exc))
    error = " / ".join(errors)[:500] or None
    db.execute("""UPDATE anime_source SET last_finish_at=now(), last_poll_at=now(), last_error=%s
                  WHERE id=%s""", (error, sid))
    if error:
        print(sid, error, flush=True)
    return not errors


def run(cfg, enable_new, once, recheck=False):
    if isinstance(cfg, season.SeasonSource):
        with _pause_lock:
            if _paused_until.get(cfg["rule"], 0) > time.monotonic():
                return False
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
            return sync(db, cfg, force=recheck)
    except Exception as exc:
        print(cfg.get("id"), reason(exc), flush=True)
        return False


def due_configs(configs):
    # 整仓检查只轮询一次数据库。仅新来源和到期任务需要单独连接并加锁。
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6) as db:
        idle = {row[0] for row in db.execute("""
            SELECT id FROM anime_source WHERE id=ANY(%s) AND (NOT enabled OR next_run_at>now())
        """, ([cfg["id"] for cfg in configs],))}
    return [cfg for cfg in configs if cfg["id"] not in idle]


def load_configs(path, preview=False, sweep=False):
    raw = path.read_text(encoding="utf-8-sig")
    if json.loads(raw).get("seasonal"):
        return season.discover(raw, int(time.time()//900), preview, sweep)
    return kazumi.expand(path)


def run_group(configs, enable_new, once, recheck):
    # 同一部新番依次核验优先级较高的来源。下一条规则能看到上一条刚写入的线路。
    return [run(cfg, enable_new, once, recheck)
            for cfg in sorted(configs, key=lambda c: c.get("priority", 100))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("configs", type=Path, nargs="*")
    parser.add_argument("--list-rules", action="store_true", help="列出 KazumiRules 已发布的规则")
    parser.add_argument("--preview", action="store_true", help="检查日漫身份和规则匹配结果，不入库")
    parser.add_argument("--audit", action="store_true", help="逐源检查日漫匹配和浏览器解码，不入库")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--sweep", action="store_true", help="季度配置全仓预检，按覆盖缺口补采")
    parser.add_argument("--recheck", action="store_true", help="单次采集时重新解码近期已通过的集数")
    parser.add_argument("--enable-new", action="store_true", help="只启用首次登记的来源")
    args = parser.parse_args()
    if args.recheck and not args.once:
        parser.error("--recheck 必须配合 --once 使用")
    if args.sweep and not (args.once or args.preview or args.audit):
        parser.error("全仓检查请配合 --once、--preview 或 --audit 使用")
    if args.list_rules:
        for entry in kazumi.catalog("main", 0).values():
            print(entry["name"], entry["version"])
        raise SystemExit(0)
    if not args.configs:
        parser.error("请指定来源配置文件")
    if args.preview or args.audit:
        failed = False
        for path in args.configs:
            seen = set()
            for cfg in load_configs(path, preview=True, sweep=args.sweep):
                try:
                    identity = identity_for(cfg)
                    rule, _ = kazumi.load_rule(cfg)
                    if args.audit:
                        report = []
                        items = probe(cfg, rule, identity, report, seen)
                        seen.update(ep["lines"][0]["manifest"] for ep in items)
                        print(cfg["rule"], "PASS", json.dumps(report[-len(items):], ensure_ascii=False), flush=True)
                        continue
                    counts = {}
                    with public_network() as (proxy, _):
                        token = kazumi.site_proxy.set(proxy)
                        try:
                            source = kazumi.match_source(cfg, rule)
                            for number, _, _ in kazumi.episode_links(cfg, rule, source):
                                if not identity["episodes"] or number <= identity["episodes"]:
                                    counts[number] = counts.get(number, 0) + 1
                        finally:
                            kazumi.site_proxy.reset(token)
                    if not counts:
                        raise ValueError("没有匹配到正片")
                    print(cfg["id"], rule["version"], rule["searchMode"], rule["chapterMode"],
                          identity["title"]["native"], counts)
                except Exception as exc:
                    print(cfg["id"], reason(exc), flush=True)
                    failed = True
        raise SystemExit(int(failed))
    with ThreadPoolExecutor(max_workers=4) as pool:
        retry_at = {}
        while True:
            configs = []
            ok = []
            for path in args.configs:
                if retry_at.get(path, 0) > time.monotonic():
                    continue
                try:
                    configs.extend(load_configs(path, sweep=args.sweep))
                except Exception as exc:
                    retry_at[path] = time.monotonic() + 900
                    print(path.name, reason(exc), flush=True)
                    ok.append(False)
            if configs and not args.once:
                try:
                    configs = due_configs(configs)
                except Exception as exc:
                    print(reason(exc), flush=True)
                    configs = []
            # 先让索引内的源取得相同的播放地址，再检查上游已弃用的规则。
            for indexed in (True, False):
                group = [cfg for cfg in configs if (cfg.get("_entry", True) is not None) == indexed]
                batches = {}
                for cfg in group:
                    key = cfg["series"]["slug"] if isinstance(cfg, season.SeasonSource) else cfg["id"]
                    batches.setdefault(key, []).append(cfg)
                for results in pool.map(lambda batch: run_group(batch, args.enable_new, args.once, args.recheck),
                                        batches.values()):
                    ok.extend(results)
            if args.once:
                raise SystemExit(0 if all(ok) else 1)
            time.sleep(10)
