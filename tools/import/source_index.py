"""日漫目录增量同步。抓取游标、持久绑定和分集入口可独立重放，不在此处启动播放器。"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import time

import psycopg
from psycopg.types.json import Jsonb

import identity
import kazumi
import provider_feed as feed
from public_net import public_network, public_url


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=6, autocommit=True)


def bootstrap(db, rows, media):
    with db.transaction(), db.cursor() as cur:
        cur.executemany("""INSERT INTO directory_title(slug,position,subject_id,catalog,media,checked_at)
            VALUES (%s,%s,%s,%s,%s,now())
            ON CONFLICT(slug) DO UPDATE SET catalog=excluded.catalog,
              media=coalesce(excluded.media,directory_title.media), checked_at=now()
            WHERE directory_title.subject_id=excluded.subject_id
              AND directory_title.position=excluded.position
              AND directory_title.catalog->>'anilist' IS NOT DISTINCT FROM excluded.catalog->>'anilist'""",
            [(r["slug"], r["position"], r["id"], Jsonb(r),
              Jsonb(m) if (m := media.get(str(r["anilist"]))) else None) for r in rows])
        if cur.rowcount != len(rows):
            raise ValueError("榜单身份或排名与现有目录不符")


def refresh(db):
    rows = db.execute("""SELECT catalog,media FROM directory_title
        WHERE catalog->>'anilist' IS NOT NULL AND
        (checked_at IS NULL OR checked_at<now() - CASE WHEN media->>'status'='RELEASING'
            THEN interval '4 hours' ELSE interval '14 days' END)
        ORDER BY checked_at NULLS FIRST,position LIMIT 50""").fetchall()
    if not rows:
        return
    found = identity.fetch_media(r["anilist"] for r, _ in rows)
    with db.transaction():
        for r, old in rows:
            new = found.get(r["anilist"])
            valid = identity.candidate(r, new)
            db.execute("""UPDATE directory_title SET checked_at=now(), media=coalesce(%s,media)
                          WHERE slug=%s""", (Jsonb(new) if valid else None, r["slug"]))
            if valid and new != old:
                db.execute("""UPDATE provider_item p SET status='new', retry_at=now()
                    FROM source_binding b WHERE b.anilist_id=%s AND p.provider=b.provider
                    AND p.external_id=b.external_id AND p.status='bound'""", (r["anilist"],))


def directory(db):
    rows = db.execute("SELECT catalog,media FROM directory_title ORDER BY position").fetchall()
    if not rows:
        raise ValueError("请先导入已核对的热门目录")
    titles = {m["id"]: c for r, m in rows if (c := identity.candidate(r, m))}
    return titles, identity.index(titles.values(), [r for r, _ in rows])


def save_page(db, pid, page, head):
    # 单页事务。游标只能越过已保存的页。未变化的条目不重复排队。
    with db.transaction(), db.cursor() as cur:
        cur.executemany("""INSERT INTO provider_item(provider,external_id,title,year,revision,payload)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(provider,external_id) DO UPDATE SET title=excluded.title,year=excluded.year,
              payload=excluded.payload,revision=excluded.revision,seen_at=now(),
              status='new',retry_at=now(),error=NULL
            WHERE provider_item.revision<>excluded.revision""",
            [(pid, i.source, i.title, i.year, i.revision, Jsonb({
                "area": i.area, "updated": i.updated,
                "data": {k: v for k, v in i.data.items() if k in ("vod_play_url","vod_play_from")}}))
             for i in page.items])
        changed = cur.rowcount
        if head:
            more = page.has_next and (changed > 0 or not page.items)
            db.execute("""UPDATE provider_cursor SET head_page=%s,
                next_head_at=now()+%s*interval '1 minute',last_error=NULL,checked_at=now()
                WHERE provider=%s""", (page.page+1 if more else 1, 0 if more else 10, pid))
        else:
            db.execute("""UPDATE provider_cursor SET next_page=%s,
                backfill_finished_at=CASE WHEN %s THEN NULL ELSE now() END,
                checked_at=now(),last_error=NULL WHERE provider=%s""", (page.page+1,page.has_next,pid))
            more = page.has_next
        return changed, more


def scan(db, cfg, pages, spool):
    pid = cfg["id"]
    start, head, due, done = db.execute("""SELECT next_page,head_page,next_head_at<=now(),
        backfill_finished_at IS NOT NULL FROM provider_cursor WHERE provider=%s""", (pid,)).fetchone()
    total = 0
    for incremental, first, limit in [(True, head, min(4, pages)), (False, start, pages)]:
        if incremental and (not due or spool or start == 1) or not incremental and done:
            continue
        for n in range(first, first+limit):
            if spool:
                path = spool / f"{pid}-{n}.gz"
                if not path.exists():
                    break
                data = json.loads(gzip.decompress(path.read_bytes()))
                if data["page"] != n:
                    raise ValueError("快照页码不符")
                data["items"] = [feed.FeedItem(**i) for i in data["items"]]
                page = feed.FeedPage(**data)
            else:
                page = feed.fetch_page(cfg, n)
            changed, more = save_page(db, pid, page, incremental)
            total += changed
            if not spool:
                time.sleep(1.1)
            if not more:
                break
    return total


def links_for(cfg, item, row, rule):
    links = defaultdict(list)
    if cfg["kind"] == "html":
        if not re.fullmatch(cfg["detail_pattern"], item.source):
            raise ValueError("来源详情路径已改变")
        entries = kazumi.episode_links({**cfg, **row, "source":item.source}, rule, item.source)
    else:
        limit = row["_identity"].get("episodes") or max(2, row["max_episode"])
        entries = ((int(re.fullmatch(kazumi.NUMBER, label)[1]), name, url)
                   for name, group in feed.roads(item, limit) for label, url in group)
    for number, name, url in entries:
        if 1 <= number <= row["max_episode"] and public_url(url) and (name, url) not in links[number]:
            links[number].append((name, url))
    return links


class Conflict(ValueError):
    pass


def bind(db, cfg, item, row, links, rule):
    s = row["series"]
    pid, slug, aid = cfg["id"], s["slug"], s["anilist_id"]
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1095649614,%s)", (aid,))
        source = db.execute("""SELECT a.id FROM anime_source a LEFT JOIN source_binding b ON b.source_id=a.id
            WHERE a.slug=%s AND a.rule_name=%s
            ORDER BY (b.provider=%s AND b.external_id=%s) DESC NULLS LAST,a.enabled DESC,a.id LIMIT 1""",
            (slug,cfg["rule"],pid,item.source)).fetchone()
        sid = source[0] if source else slug+"-"+pid
        kind = "kazumi" if cfg["kind"] == "html" else "maccms"
        db.execute("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes,rule_name)
            VALUES (%s,%s,%s,%s,true,360,%s) ON CONFLICT DO NOTHING""",
            (sid,kind,cfg["name"],slug,cfg["rule"]))
        if not db.execute("""SELECT 1 FROM anime_source WHERE id=%s AND slug=%s AND rule_name=%s""",
                          (sid,slug,cfg["rule"])).fetchone():
            raise Conflict("来源标识冲突")
        ok = db.execute("""INSERT INTO source_binding(source_id,provider,external_id,anilist_id,last_indexed)
            VALUES (%s,%s,%s,%s,now()) ON CONFLICT (provider,external_id) DO UPDATE SET last_indexed=now()
            WHERE source_binding.source_id=excluded.source_id AND source_binding.anilist_id=excluded.anilist_id""",
            (sid,pid,item.source,aid))
        if not ok.rowcount:
            raise Conflict("已有永久绑定")
        db.execute("""INSERT INTO series(slug,title,year,tags,synopsis,artwork,source_id,credit,homepage,
            published,anilist_id,country_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s,'JP')
            ON CONFLICT DO NOTHING""", (slug,s["title"],s["year"],s["tags"],s["synopsis"],
            s["artwork"],sid,s["credit"],s["homepage"],aid))
        series = db.execute("""SELECT id FROM series WHERE slug=%s AND year=%s AND anilist_id=%s
            AND country_code='JP'""",(slug,s["year"],aid)).fetchone()
        if not series:
            raise Conflict("现有番剧身份冲突")
        numbers = sorted(links)
        db.execute("""INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,
            duration_seconds,published) SELECT %s,n::text,n,'第 '||n||' 集',%s::text||' 第 '||n||' 集',
            '',%s,%s,true FROM unnest(%s::int[]) n ON CONFLICT DO NOTHING""",
            (series[0],s["title"],s["artwork"],row["_identity"]["duration"]*60,numbers))
        batch = []
        for n in numbers:
            desc = dict(links=links[n], hosts=cfg["site_hosts"], priority=cfg["priority"],
                        rule={k: rule[k] for k in ("baseURL","useWebview") if k in rule})
            revision = hashlib.sha256(json.dumps(desc,sort_keys=True).encode()).hexdigest()
            batch.append(dict(num=n,descriptor=desc,revision=revision))
        db.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
            SELECT %s,e.id,x.revision,x.descriptor FROM jsonb_to_recordset(%s)
            AS x(num int,descriptor jsonb,revision text) JOIN episode e ON e.series_id=%s
            AND e.episode_key=x.num::text AND e.sort_order=x.num
            ON CONFLICT(source_id,episode_id) DO UPDATE SET descriptor=excluded.descriptor,
            revision=excluded.revision,retry_at=now(),attempts=0,active=true,
            last_error=NULL,lease_id=NULL,lease_until=NULL,resolved_at=NULL
            WHERE source_candidate.revision<>excluded.revision""",(sid,Jsonb(batch),series[0]))
        db.execute("""UPDATE provider_item SET status='bound',error=NULL WHERE provider=%s AND external_id=%s""",
                   (pid,item.source))

def blocked(error):
    return any(code in str(error) for code in ("HTTP 401", "HTTP 403", "HTTP 429", "HTTP 503"))


def reconcile(db, cfg, titles, index, rule_dir, detail_limit):
    pid = cfg["id"]
    pending = db.execute("""SELECT p.external_id,p.title,p.year,p.revision,p.payload,b.anilist_id
        FROM provider_item p LEFT JOIN source_binding b USING(provider,external_id)
        WHERE p.provider=%s AND p.status IN ('new','retry','unmatched') AND p.retry_at<=now()
        ORDER BY b.anilist_id IS NULL, p.retry_at, p.external_id""", (pid,)).fetchall()
    skipped, matched = [], []
    for source, title, year, revision, payload, aid in pending:
        if aid is not None:
            row = titles.get(aid)
            if row:
                s = row["series"]
                # 复用外部 ID；出现站点复用 ID、改季或改年时隔离增量，保留先前的绑定。
                known = [s["title"], s["native_title"], *row["aliases"]]
                if (year and year != s["year"]) or not any(
                        identity._key(title) == identity._key(name) for name in known):
                    row = None
            if not row:
                skipped.append(("conflict",pid,source))
                continue
        else:
            row = identity.match(index, title, year)
        if not row or (cfg.get("single") and row["_identity"].get("episodes") != 1):
            skipped.append(("unmatched",pid,source))
            continue
        matched.append((row,feed.FeedItem(source,title,year,revision=revision,**payload)))
    with db.transaction(), db.cursor() as cur:
        cur.executemany("""UPDATE provider_item SET status=%s,retry_at=now()+interval '7 days'
            WHERE provider=%s AND external_id=%s""", skipped)
    rule = {}
    if cfg["kind"] == "html":
        if not matched or not detail_limit:
            return 0
        opts = {**cfg}
        if rule_dir and (path := rule_dir / (cfg["rule"]+".json")).exists():
            opts["rule_file"] = path
        rule, _ = kazumi.load_rule(opts)
        matched = sorted(matched,key=lambda pair: pair[0]["position"])[:detail_limit]
    bound = 0
    for row, item in matched:
        try:
            links = links_for(cfg,item,row,rule)
            if not links:
                raise ValueError("未识别到正片入口")
            bind(db,cfg,item,row,links,rule)
            bound += 1
        except (Conflict, psycopg.errors.UniqueViolation):
            db.execute("""UPDATE provider_item SET status='conflict',error='身份或来源冲突'
                WHERE provider=%s AND external_id=%s""", (pid,item.source))
        except Exception as exc:
            if isinstance(exc, psycopg.Error) or blocked(exc):
                raise
            db.execute("""UPDATE provider_item SET status='retry',error=%s,
                retry_at=now()+interval '12 hours' WHERE provider=%s AND external_id=%s""",
                (type(exc).__name__,pid,item.source))
        if cfg["kind"] == "html":
            time.sleep(1.2)
    return bound


def collect(cfg, titles, index, args):
    pid = cfg["id"]
    with connect() as db, public_network() as (proxy, _):
        if not db.execute("SELECT pg_try_advisory_lock(1095649615,hashtext(%s))",(pid,)).fetchone()[0]:
            return
        db.execute("INSERT INTO provider_cursor(provider) VALUES (%s) ON CONFLICT DO NOTHING",(pid,))
        if db.execute("SELECT paused_until>now() FROM provider_cursor WHERE provider=%s",(pid,)).fetchone()[0]:
            return
        token = kazumi.site_proxy.set(proxy)
        try:
            changes = scan(db,cfg,args.pages,args.spool)
            bound = reconcile(db,cfg,titles,index,args.rules,args.details)
            print(pid,"changed",changes,"indexed",bound,flush=True)
        except Exception as exc:
            if isinstance(exc, psycopg.Error):
                raise
            msg = str(exc)[:30] if blocked(exc) else type(exc).__name__
            db.execute("""UPDATE provider_cursor SET last_error=%s,paused_until=now()+%s*interval '1 minute'
                WHERE provider=%s""",(msg,60 if blocked(exc) else 10,pid))
            print(pid,"paused",msg,flush=True)
        finally:
            kazumi.site_proxy.reset(token)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--media", type=Path)
    parser.add_argument("--popular", type=Path, default=Path("popular.json"))
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--rules", type=Path, default=Path("."))
    parser.add_argument("--providers", nargs="+")
    parser.add_argument("--pages",type=int, default=6)
    parser.add_argument("--threads",type=int, default=3)
    parser.add_argument("--details",type=int, default=15)
    args = parser.parse_args()
    if bool(args.catalog) != bool(args.media):
        parser.error("初始化时需提供榜单和身份快照")
    providers = [p for p in feed.load_providers() if not args.providers or p["id"] in args.providers]
    if not providers:
        parser.error("没有符合条件的提供方")
    with connect() as db:
        if args.catalog:
            rows = json.loads(args.catalog.read_bytes())
            if [{k:v for k,v in r.items() if k not in ("aliases","_title_link")} for r in rows] != json.loads(
                    args.popular.read_bytes()):
                raise ValueError("快照与发布的热门目录不同")
            bootstrap(db,rows,json.loads(args.media.read_bytes()))
        elif not args.spool:
            try:
                refresh(db)
            except Exception as exc:
                if isinstance(exc, psycopg.Error):
                    raise
                print("AniList 沿用既有身份缓存", type(exc).__name__, flush=True)
        titles, index = directory(db)
        print("verified",len(titles),flush=True)
    with ThreadPoolExecutor(max_workers=args.threads) as executor:
        list(executor.map(lambda cfg: collect(cfg,titles,index,args),providers))
    with connect() as db:
        print("indexed",db.execute("SELECT count(distinct series_id),count(*) FROM indexed_episode").fetchone())


if __name__ == "__main__":
    main()
