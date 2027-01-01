"""Bangumi 章节目录。目录与站内分集分开保存，抓到章节不能发布播放线路。"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import math
from pathlib import Path
import re
import time

from psycopg.types.json import Jsonb
import requests

import kazumi
import online_sources
from public_net import public_network

JST = timezone(timedelta(hours=9))
API = "https://api.bgm.tv/v0/episodes"
AGENT = "AdingApkgg/ianime (https://github.com/AdingApkgg/ianime)"
_BROADCAST_DATES = json.loads(Path(__file__).with_name("broadcast_dates.json").read_bytes())


def ensure(db):
    # 与 provider_head_window 一样由采集器单独升级。旧 API 与回退版本不依赖新表。
    with db.transaction():
        db.execute("""CREATE TABLE IF NOT EXISTS bangumi_schedule(
            subject_id int PRIMARY KEY REFERENCES directory_title(subject_id),
            anilist_id int NOT NULL UNIQUE,
            origin text NOT NULL CHECK(origin IN ('archive','api')),
            checked_at timestamptz NOT NULL DEFAULT now(),
            next_at timestamptz NOT NULL,
            last_error text
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS bangumi_chapter(
            id int PRIMARY KEY CHECK(id>0),
            subject_id int NOT NULL REFERENCES bangumi_schedule(subject_id),
            kind smallint NOT NULL CHECK(kind BETWEEN 0 AND 6),
            number numeric NOT NULL,
            ep int,
            name text NOT NULL, name_cn text NOT NULL,
            air_date date, seconds int,
            episode_id int REFERENCES episode(id),
            state text NOT NULL CHECK(state IN ('reference','ready','matched','conflict','withdrawn')),
            CHECK (episode_id IS NULL OR kind=0),
            CHECK (state<>'matched' OR (episode_id IS NOT NULL AND ep IS NOT NULL))
        )""")
        db.execute("CREATE INDEX IF NOT EXISTS bgm_chapters ON bangumi_chapter(subject_id,kind,ep)")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS bgm_match ON bangumi_chapter(episode_id)
                      WHERE state='matched'""")
        db.execute("""CREATE TABLE IF NOT EXISTS bangumi_retry(
            subject_id int PRIMARY KEY REFERENCES directory_title(subject_id),
            next_at timestamptz NOT NULL, last_error text NOT NULL)""")


def _positive(n):
    return type(n) is int and 0 < n <= 2147483647


def _date(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass


def broadcast_day(subject, chapter):
    """原日期保留在目录里。只有确认过的同章、同号和同一错误日期才能使用核实日。"""
    original = chapter["air_date"]
    if original and chapter["kind"] == 0:
        change = _BROADCAST_DATES.get(f"bgm-{subject}", {}).get(str(chapter["id"]))
        if change and change[:3] == [chapter["ep"], chapter["number"], original]:
            return date.fromisoformat(change[3]).isoformat()
    return original


def seconds(e):
    n = e.get("duration_seconds")
    if _positive(n) and n < 86400:
        return n
    raw = str(e.get("duration", "")).strip()
    if m := re.fullmatch(r"([0-9]{1,2}):([0-5][0-9]):([0-5][0-9])",raw):
        n = int(m[1])*3600 + int(m[2])*60 + int(m[3])
    elif m := re.fullmatch(r"([0-9]{1,3})m",raw):
        n = int(m[1])*60
    return n if _positive(n) and n < 86400 else None


def normalize(row, items, origin, today):
    """保留官方累计号。归档只允许整季从 1 开始或已核对到章节 ID 的独立单片。"""
    s, meta = row["series"], row["_identity"]
    if (origin not in ("archive","api") or meta.get("countryOfOrigin") != "JP"
            or meta.get("isAdult") is not False or meta.get("id") != s["anilist_id"]
            or not _positive(row["id"]) or not _positive(row["max_episode"])):
        raise ValueError("未核定的日漫身份")
    if not isinstance(items,list) or not 0 < len(items) <= 10000:
        raise ValueError("章节为空或过长")
    result = {}
    for e in items:
        if (not isinstance(e,dict) or not _positive(e.get("id")) or e["id"] in result
                or not _positive(e.get("subject_id")) or e["subject_id"] != row["id"]
                or type(e.get("type")) is not int or not 0 <= e["type"] <= 6
                or type(e.get("sort")) not in (int,float) or not -10000 < e["sort"] < 100000
                or not math.isfinite(e["sort"])):
            raise ValueError("章节所属作品、ID、类型或序号无效")
        dt = _date(e.get("airdate"))
        result[e["id"]] = dict(id=e["id"], kind=e["type"], number=e["sort"],
            ep=e.get("ep") if origin=="api" and _positive(e.get("ep")) else None,
            name=str(e.get("name") or "")[:512], name_cn=str(e.get("name_cn") or "")[:512],
            air_date=dt.isoformat() if dt else None, seconds=seconds(e), state="reference")
    main = [e for e in result.values() if e["kind"]==0]
    single = meta.get("_single_main")
    if origin == "archive" and single is not None:
        if (not isinstance(single, dict) or meta.get("_origin") != "bangumi-archive-v1"
                or meta.get("_subject") != row["id"] or meta.get("_relation") != "linked"
                or meta.get("format") not in ("MOVIE", "OVA") or meta.get("status") != "FINISHED"
                or len(main) != 1 or row["max_episode"] != 1 or meta.get("episodes") != 1
                or single != {"chapter":main[0]["id"], "sort":main[0]["number"]}
                or type(main[0]["number"]) is not int or not 1 < main[0]["number"] <= 9999
                or not main[0]["air_date"] or main[0]["air_date"][:4] != str(s["year"])
                or not main[0]["seconds"] or [main[0]["seconds"]] != meta.get("_seconds")):
            raise ValueError("独立发行章节证据变化")
        main[0]["ep"] = 1
    counts = Counter(e["number"] for e in main)
    local = Counter(e["ep"] for e in main if e["ep"])
    ordinary = (origin=="archive" and len(main)==row["max_episode"]
                and set(counts)==set(range(1,len(main)+1)))
    for e in main:
        number = e["number"]
        if ordinary:
            e["ep"] = int(number)
        n = e["ep"]
        day = broadcast_day(row["id"], e)
        if counts[number] != 1 or (n and local[n]>1):
            e["state"] = "conflict"
        elif (n and n <= row["max_episode"] and number > 0 and int(number)==number
              and (day <= today.isoformat() if day else meta.get("status") == "FINISHED")):
            e["state"] = "eligible"
    return result


def fetch(subject_id, *, read=None):
    if not _positive(subject_id):
        raise ValueError("Bangumi 作品 ID 无效")
    if read is None:
        def read(params):
            return json.loads(kazumi.fetch(API,["api.bgm.tv"],params=params,
                                           headers={"User-Agent":AGENT}))
    items, total = [], None
    for offset in range(0,10000,100):
        if offset:
            time.sleep(1)
        page = read(dict(subject_id=subject_id,limit=100,offset=offset))
        if total is None:
            total = page.get("total")
        data = page.get("data")
        if (not _positive(total) or total>10000 or page.get("total")!=total
                or page.get("offset")!=offset or page.get("limit")!=100 or not isinstance(data,list)
                or len(data)!=min(total-offset,100)):
            raise ValueError("Bangumi 分页不完整")
        items.extend(data)
        if len(items)==total:
            return items
    raise ValueError("Bangumi 分页超出限制")


def store(db, row, items, origin):
    """一部一事务。旧章节失联只做标记，任何改号都不能换掉旧的站内分集。"""
    sid, s = row["id"], row["series"]
    now = datetime.now(JST)
    fresh = normalize(row,items,origin,now.date())
    hours = 6 if row["_identity"].get("status")=="RELEASING" else 24*30
    if origin=="archive" and not any(e["state"]=="eligible" for e in fresh.values()):
        # 只优先补查没有季内编号的归档。已完结且集合完整的正片不需要重新扫库。
        hours = 0
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1095649614,%s)",(s["anilist_id"],))
        if not db.execute("""SELECT 1 FROM directory_title WHERE subject_id=%s AND slug=%s
                          AND (media->>'id')::int=%s AND media->>'countryOfOrigin'='JP'
                          AND media->'isAdult'='false'::jsonb FOR SHARE""",
                          (sid,s["slug"],s["anilist_id"])).fetchone():
            raise ValueError("目录身份已变更")
        old = db.execute("""SELECT anilist_id,origin FROM bangumi_schedule
                            WHERE subject_id=%s FOR UPDATE""",(sid,)).fetchone()
        if old and old[0]!=s["anilist_id"]:
            raise ValueError("Bangumi 作品永久绑定冲突")
        if old and origin=="archive":
            return 0
        station = dict(db.execute("""SELECT e.sort_order,e.id FROM episode e JOIN series s ON s.id=e.series_id
            WHERE s.slug=%s AND s.anilist_id=%s AND s.country_code='JP' AND s.year=%s
              AND e.episode_key=e.sort_order::text""",(s["slug"],s["anilist_id"],s["year"])))
        past = {k:(n,link,kind,number) for k,n,link,kind,number in db.execute(
            "SELECT id,ep,episode_id,kind,number FROM bangumi_chapter WHERE subject_id=%s FOR UPDATE",(sid,))}
        owners = {link:k for k,(_,link,_,_) in past.items() if link}
        for k,e in fresh.items():
            prior = past.get(k)
            target = station.get(e["ep"]) if e["state"]=="eligible" else None
            if prior and prior[1] and (target!=prior[1] or prior[0]!=e["ep"]
                                        or prior[2]!=e["kind"] or prior[3]!=e["number"]):
                # 旧记录保留，不能将有历史绑定的 ID 改作另一章节。
                e.update(kind=prior[2],number=float(prior[3]),ep=prior[0],state="conflict")
                target = None
            if target and owners.get(target,k)!=k:
                e["state"], target = "conflict", None
            e["episode_id"] = target
            if e["state"]=="eligible":
                e["state"] = "matched" if target else "ready"
        db.execute("""INSERT INTO bangumi_schedule(subject_id,anilist_id,origin,next_at)
            VALUES(%s,%s,%s,%s) ON CONFLICT(subject_id) DO UPDATE SET origin=excluded.origin,
            checked_at=now(),next_at=excluded.next_at,last_error=NULL""",
            (sid,s["anilist_id"],origin,now+timedelta(hours=hours)))
        if missing := list(past.keys()-fresh.keys()):
            db.execute("UPDATE bangumi_chapter SET state='withdrawn' WHERE subject_id=%s AND id=ANY(%s)",
                       (sid,missing))
        saved = db.execute("""INSERT INTO bangumi_chapter AS old
            (id,subject_id,kind,number,ep,name,name_cn,air_date,seconds,episode_id,state)
            SELECT id,%s,kind,number,ep,name,name_cn,air_date,seconds,episode_id,state
            FROM jsonb_to_recordset(%s) AS x(id int,kind int,number numeric,ep int,name text,name_cn text,
                air_date date,seconds int,episode_id int,state text)
            ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,number=excluded.number,ep=excluded.ep,
                name=CASE WHEN excluded.state='conflict' THEN old.name ELSE excluded.name END,
                name_cn=CASE WHEN excluded.state='conflict' THEN old.name_cn ELSE excluded.name_cn END,
                air_date=CASE WHEN excluded.state='conflict' THEN old.air_date ELSE excluded.air_date END,
                seconds=CASE WHEN excluded.state='conflict' THEN old.seconds ELSE excluded.seconds END,
                episode_id=coalesce(old.episode_id,excluded.episode_id),state=excluded.state
            WHERE old.subject_id=excluded.subject_id""",(sid,Jsonb(list(fresh.values()))))
        if saved.rowcount!=len(fresh):
            raise ValueError("Bangumi 章节 ID 指向其他作品")
        db.execute("DELETE FROM bangumi_retry WHERE subject_id=%s",(sid,))
    return sum(e["state"]=="matched" for e in fresh.values())


def references(db, row):
    """只返回经核定的正篇。以季内号作键，累计号必须显式读取，不能推测偏移量。"""
    return {ep:dict(subject=row["id"], chapter=cid, sort=int(number), ep=ep)
            for ep,cid,number in db.execute("""SELECT c.ep,c.id,c.number
                FROM bangumi_chapter c JOIN bangumi_schedule b USING(subject_id)
                WHERE c.subject_id=%s AND b.anilist_id=%s AND c.kind=0
                AND c.state IN ('matched','ready') AND c.ep BETWEEN 1 AND %s""",
                (row["id"],row["series"]["anilist_id"],row["max_episode"]))}


def verified_seconds(db, cfg, n):
    """小新年度版使用已核定章节的片长。旧的拆条和其他来源不继承此例外。"""
    if online_sources.PARTS.get(cfg.get("binding"))!=online_sources.SHIN:
        return None
    if (not 1338<=n<=1366 or cfg["chapter"]["subject"]!=24823
            or cfg["chapter"]["sort"]!=n or cfg["series"]["anilist_id"]!=966):
        raise ValueError("分集编号待复核")
    row = db.execute("""SELECT c.seconds FROM bangumi_chapter c JOIN bangumi_schedule b USING(subject_id)
        WHERE b.origin='api' AND c.id=%s AND c.air_date BETWEEN '2026-06-06' AND '2026-12-19'
        AND c.kind=0 AND c.ep=c.number AND c.ep=%s AND c.state='matched' AND c.episode_id=%s""",
        (cfg["chapter"]["chapter"],n,cfg["indexed_episode_id"])).fetchone()
    if not row:
        raise ValueError("分集编号待复核")
    if row[0] is None and n==1338:
        return 1460  # 该话目录未填时长，同一发行版首尾清单与相邻话均为约 24 分钟。
    if not row[0] or not 1400<=row[0]<=1500:
        raise ValueError("分集编号待复核")
    return row[0]


def attach(db, row, series_id):
    # 为目录先到、播放入口后到的正片补关联。调用方已持有作品锁。
    db.execute("""UPDATE bangumi_chapter c SET state='matched',episode_id=e.id
        FROM episode e JOIN series s ON s.id=e.series_id JOIN directory_title d ON d.slug=s.slug
        JOIN bangumi_schedule b ON b.subject_id=d.subject_id AND b.anilist_id=s.anilist_id
        WHERE c.subject_id=b.subject_id AND b.subject_id=%s AND s.id=%s AND s.country_code='JP'
          AND s.anilist_id=%s AND s.year=%s AND c.kind=0 AND c.state='ready'
          AND c.episode_id IS NULL AND e.sort_order=c.ep AND e.episode_key=c.ep::text
          AND NOT EXISTS(SELECT 1 FROM bangumi_chapter x WHERE x.episode_id=e.id)""",
        (row["id"],series_id,row["series"]["anilist_id"],row["series"]["year"]))


def guard(db, cfg, n, *, lock=False):
    """新来源必须持有正篇凭据。领取时和发布事务内分别检查，旧来源保留专门的版本核对。"""
    ref = cfg.get("chapter")
    if ref is None and not online_sources.strict(cfg.get("binding") or (None,None)):
        return
    if (not isinstance(ref,dict) or any(not _positive(ref.get(k)) for k in ("subject","chapter","sort","ep"))
            or ref["ep"]!=n or not db.execute("""SELECT 1 FROM bangumi_chapter c
            JOIN bangumi_schedule b USING(subject_id) JOIN directory_title d USING(subject_id)
            JOIN episode e ON e.id=c.episode_id JOIN series s ON s.id=e.series_id
            WHERE c.id=%s AND c.subject_id=%s AND c.kind=0 AND c.number=%s AND c.ep=%s
              AND c.state='matched' AND e.id=%s AND e.sort_order=c.ep AND e.episode_key=c.ep::text
              AND s.anilist_id=b.anilist_id AND b.anilist_id=%s AND s.slug=d.slug AND s.country_code='JP'
              AND d.media->>'countryOfOrigin'='JP' AND d.media->'isAdult'='false'::jsonb
              AND (d.media->>'id')::int=s.anilist_id""" + (" FOR SHARE OF c,d" if lock else ""),
            (ref["chapter"],ref["subject"],ref["sort"],n,cfg["indexed_episode_id"],
             cfg["series"]["anilist_id"])).fetchone()):
        raise ValueError("分集编号待复核")


def seed(db, titles, archive, api=None):
    ensure(db)
    total, matched = 0, 0
    existing = {sid for sid, in db.execute("SELECT subject_id FROM bangumi_schedule")}
    for row in titles.values():
        name = str(row["id"])+".json.gz"
        origin,path = ("api",api/name) if api and (api/name).is_file() else ("archive",archive/name)
        if not path.is_file() or (origin=="archive" and row["id"] in existing):
            continue
        with gzip.open(path) as f:
            items = json.loads(f.read(16777217))
        matched += store(db,row,items,origin)
        total += 1
        if total%200==0:
            print("Bangumi 已处理",total,flush=True)
    print("Bangumi 作品",total,"本次关联",matched,flush=True)


def refresh(db, titles, limit):
    """限量追更，失败保留上一份完整目录。官方限流时整个来源退避。"""
    ensure(db)
    if not limit or not titles:
        return
    by_id = {row["id"]:row for row in titles.values()}
    db.execute("INSERT INTO provider_cursor(provider) VALUES('bangumi') ON CONFLICT DO NOTHING")
    if db.execute("SELECT paused_until>now() FROM provider_cursor WHERE provider='bangumi'").fetchone()[0]:
        return
    pending = db.execute("""SELECT d.subject_id FROM directory_title d
        LEFT JOIN bangumi_schedule b USING(subject_id) LEFT JOIN bangumi_retry r USING(subject_id)
        WHERE d.subject_id=ANY(%s) AND (b.next_at IS NULL OR b.next_at<=now())
        AND (r.next_at IS NULL OR r.next_at<=now())
        ORDER BY (d.media->>'status'='RELEASING') DESC, b.next_at NULLS FIRST,d.position LIMIT %s""",
        (list(by_id),limit)).fetchall()
    if not pending:
        return
    with public_network() as (proxy,_):
        token = kazumi.site_proxy.set(proxy)
        try:
            with kazumi.catalog_session():
                for i,(sid,) in enumerate(pending):
                    if i:
                        time.sleep(1)
                    try:
                        store(db,by_id[sid],fetch(sid),"api")
                    except (ValueError,requests.RequestException,OSError) as exc:
                        error = str(exc) if re.fullmatch(r"来源 HTTP [0-9]{3}",str(exc)) else type(exc).__name__
                        if isinstance(exc,ValueError) and not error.startswith("来源 HTTP "):
                            db.execute("""INSERT INTO bangumi_retry VALUES(%s,now()+interval '1 day',%s)
                                  ON CONFLICT(subject_id) DO UPDATE SET next_at=excluded.next_at,
                                  last_error=excluded.last_error""",(sid,error))
                            print("Bangumi 保留上次完整目录",sid,error,flush=True)
                            continue
                        db.execute("""UPDATE bangumi_schedule SET next_at=now()+interval '1 hour',last_error=%s
                                      WHERE subject_id=%s""",(error,sid))
                        db.execute("""UPDATE provider_cursor SET last_error=%s,checked_at=now(),
                                      paused_until=now()+interval '1 hour' WHERE provider='bangumi'""",(error,))
                        print("Bangumi 暂停",sid,error,flush=True)
                        return
            db.execute("""UPDATE provider_cursor SET checked_at=now(),last_error=NULL,paused_until=NULL
                          WHERE provider='bangumi'""")
            print("Bangumi 追更",len(pending),flush=True)
        finally:
            kazumi.site_proxy.reset(token)
