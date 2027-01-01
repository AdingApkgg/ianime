"""日漫目录增量同步。抓取游标、持久绑定和分集入口可独立重放，不在此处启动播放器。"""
import argparse
from collections import defaultdict
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time

import psycopg
from psycopg.types.json import Jsonb

import bangumi_episodes as chapters
from chapter_editions import CUTS, TRACKS
import episode_match
import identity
import kazumi
import online_sources
import provider_feed as feed
from public_net import CatalogBudget, public_network, public_url


EDITION_PENDING = "等待分集版本复核"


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
              Jsonb(m) if (m := media.get(str(identity.reviewed(r)["anilist"]))) else None) for r in rows])
        if cur.rowcount != len(rows):
            raise ValueError("榜单身份或排名与现有目录不符")


def refresh(db, reviewed_media=None):
    # 被核定为错版且无替代 ID 的旧指向只作占位，不能抢走其他版本的映射。
    reviewed_ids = [sid for sid, link in identity._LINKS.items() if link["anilist"]]
    if reviewed_media is not None:
        # 补查错配及新获得已播集数的条目，绝不以离线快照覆盖有效的现有身份。
        rows = []
        for catalog, old in db.execute("SELECT catalog,media FROM directory_title ORDER BY position").fetchall():
            r = identity.reviewed(catalog)
            if not r.get("anilist") or identity.candidate(r, old):
                continue
            if r.get("_review") or identity.candidate(r, reviewed_media.get(r["anilist"])):
                rows.append((r, old))
        return update_media(db, rows, reviewed_media)
    rows = db.execute("""SELECT catalog,media FROM directory_title
        WHERE NOT (catalog ? 'archive') AND (catalog->>'anilist' IS NOT NULL OR subject_id=ANY(%s)) AND
            (checked_at IS NULL OR checked_at<now() - CASE WHEN media->>'status'='RELEASING'
            THEN interval '4 hours' ELSE interval '14 days' END)
        ORDER BY checked_at NULLS FIRST,position LIMIT 50""",
        (reviewed_ids,)).fetchall()
    rows = [(identity.reviewed(r), old) for r, old in rows]
    update_media(db, rows)


def update_media(db, rows, reviewed_media=None):
    if not rows:
        return
    found = reviewed_media if reviewed_media is not None else identity.fetch_media(r["anilist"] for r, _ in rows)
    with db.transaction():
        for r, old in rows:
            new = found.get(r["anilist"])
            valid = identity.candidate(r, new)
            if reviewed_media is not None and not valid:
                raise ValueError("复核映射与 AniList 快照不一致")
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
    rows = [(identity.reviewed(r), m) for r, m in rows]
    titles = {m["id"]: c for r, m in rows if (c := identity.candidate(r, m))}
    return titles, identity.index(titles.values(), [r for r, _ in rows])


@dataclass(frozen=True)
class HeadWindow:
    since: datetime | None
    last_full: datetime | None
    started: datetime
    hours: int | None
    first: int
    boundary: str | None


def ensure_window_table(db):
    # 独立于 Rust 迁移。旧库首次启用时才建表，并发启动的进程不能同时执行 DDL。
    if db.execute("SELECT to_regclass('provider_head_window') IS NOT NULL").fetchone()[0]:
        return
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1095649616, 0)")
        db.execute("""CREATE TABLE IF NOT EXISTS provider_head_window (
            provider text PRIMARY KEY REFERENCES provider_cursor(provider),
            last_success_at timestamptz, last_full_at timestamptz, started_at timestamptz,
            hours integer CHECK (hours>0), next_page integer NOT NULL CHECK (next_page>=1),
            boundary text
        )""")


def head_window(db, pid):
    ensure_window_table(db)
    now, since, full, started, hours, first, boundary, error = db.execute("""
        SELECT now(),w.last_success_at,w.last_full_at,w.started_at,w.hours,w.next_page,w.boundary,c.last_error
        FROM provider_cursor c LEFT JOIN provider_head_window w USING(provider)
        WHERE c.provider=%s""", (pid,)).fetchone()
    # h 相对每次请求的当前时间。续跑时向上取整并保留一小时重叠，不能沿用上次的固定 h。
    # 接口格式异常时等暂停结束再走普通目录，不在失败当轮重试。
    if error in ("ValueError", "JSONDecodeError"):
        return HeadWindow(since, full, now, None, 1, None)
    if started is None or started <= now - timedelta(days=1):
        # 已完成窗口的 hours 仅供后台展示，下一轮按最新成功时间重新计算。
        first, started, boundary = 1, now, None
        hours = 1 if since and full and since <= now and full <= now < full + timedelta(days=1) else None
    if hours is not None:
        hours = max(hours, 1 + math.ceil((now - since).total_seconds() / 3600))
    return HeadWindow(since, full, started, hours, first, boundary)


def save_window(cur, pid, window, page, more):
    # 成功时间取整轮开始时刻。扫描期间移到前页的新条目仍落在下一轮窗口内。
    cur.execute("""INSERT INTO provider_head_window
        (provider,last_success_at,last_full_at,started_at,hours,next_page,boundary)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(provider) DO UPDATE SET last_success_at=excluded.last_success_at,
          last_full_at=excluded.last_full_at,started_at=excluded.started_at,hours=excluded.hours,
          next_page=excluded.next_page,boundary=excluded.boundary""",
        (pid, window.since if more else window.started,
         window.last_full if more or window.hours else window.started,
         window.started if more else None, window.hours,
         page.page+1 if more else 1, page.boundary if more else None))


def save_page(db, pid, page, head, *, recheck=False, window=None):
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
        changed = max(cur.rowcount, 0)
        if recheck:
            return changed, page.has_next
        if head:
            # h 结果须读到末页，同一时间更新的条目可分布在未变化页之后。
            # 每日无 h 时至少回查最新四页，之后沿用普通追更的停止条件。
            sweep = window and (window.hours is not None or page.page < 4)
            more = page.has_next and (sweep or changed > 0 or not page.items)
            if window:
                save_window(cur, pid, window, page, more)
            db.execute("""UPDATE provider_cursor SET head_page=%s,
                next_head_at=now()+%s*interval '1 minute',checked_at=now(),
                last_error=CASE WHEN paused_until>now() THEN last_error END
                WHERE provider=%s""", (page.page+1 if more and not window else 1, 0 if more else 10, pid))
        else:
            db.execute("""UPDATE provider_cursor SET next_page=%s,
                backfill_finished_at=CASE WHEN %s THEN NULL ELSE now() END,
                checked_at=now(),last_error=CASE WHEN paused_until>now() THEN last_error END
                WHERE provider=%s""", (page.page+1,page.has_next,pid))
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
        window = None
        if incremental and feed.hourly(cfg):
            window = head_window(db, pid)
            first = window.first
            if first > 1:
                # h 扩大本身不会改变已读页。复查上一页，只有边界漂移才退回首页。
                previous = feed.fetch_page(cfg, first-1, hours=window.hours)
                time.sleep(1.1)
                if previous.boundary != window.boundary or not previous.has_next:
                    first = 1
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
            elif window and window.hours:
                page = feed.fetch_page(cfg, n, hours=window.hours)
            else:
                page = feed.fetch_page(cfg, n)
            changed, more = save_page(db, pid, page, incremental, window=window)
            total += changed
            if not spool:
                time.sleep(1.1)
            if not more:
                break
        # 回填完成后仍重查原末两页，补回迟到记录。单独写入，不能推进或回退两个游标。
        if incremental and first == 1 and done and cfg.get("recheck_tail") and pages >= 2:
            for n in range(max(2, start-2), start):
                page = feed.fetch_page(cfg, n)
                total += save_page(db, pid, page, True, recheck=True)[0]
                time.sleep(1.1)
    return total


def reviewed_sequence(cfg, item, row, part):
    """缺尾集的合季版和两话一卷的发行版，只按复核时原样的整张播放表切分。"""
    key = cfg["id"], item.source
    series = row["series"]
    count, total = row["max_episode"], part.get("total")
    first = part.get("first", 1)
    if (cfg["kind"] != "maccms" or item.area not in ("日本", "JP", "Japan")
            or item.year != part.get("source_year", series["year"])
            or identity._PINS.get(key) != (row["id"], series["anilist_id"], series["year"],
                                           series["title"], item.title, count)
            or row["_identity"].get("episodes") != count or part.get("episodes") != count
            or any(type(n) is not int or n < 1 for n in (first, count, total))):
        raise Conflict("分集表与复核身份不符")
    fields = {"name", "ids", "episodes", "total", "source_year"}
    if "missing_tail" in part:
        missing, width = part["missing_tail"], part.get("label_width")
        if (set(part) - fields - {"first", "missing_tail", "label_width"}
                or type(missing) is not int or not 0 < missing < count or first <= 1
                or first + count - 1 != total + missing or width not in (2, 3)):
            raise Conflict("缺尾分集区间无效")
        labels = [f"第{n:0{width}d}集" for n in range(1, total+1)]
    else:
        labels = part["volume_labels"]
        if (set(part) - fields - {"volume_labels"} or total != count
                or labels != [f"第{2*n-1:02d}-{2*n:02d}集" for n in range(1, count+1)]):
            raise Conflict("合卷标签与复核记录不符")
    # 先核对每组的全部原始标签，防止常规解析跳过 SP、混入其他剪辑版或拼组补洞。
    try:
        raw = feed._play_groups(item)
        urls = []
        for entries in raw.values():
            if [s.partition("$")[0] for s in entries] != labels:
                raise Conflict("分集表已变更")
            urls.append("#".join(f"第{n}集${s.partition('$')[2]}" for n, s in enumerate(entries, 1)))
        numbered = replace(item, data={"vod_play_from": "$$$".join(raw), "vod_play_url": "$$$".join(urls)})
        groups = complete_roads(numbered, total)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    links = defaultdict(list)
    for name, entries in groups:
        for label, url in entries:
            number = int(re.fullmatch(kazumi.NUMBER, label)[1])
            if number >= first:
                links[number-first+1].append((name, url))
    return links


def archive_provider(cfg, row):
    if row.get("_identity", {}).get("_origin") == identity.ARCHIVE:
        return cfg["kind"] == "maccms" or (cfg["kind"] == "html" and
            cfg["id"] in online_sources.ARCHIVE_SITES and bool(cfg.get("detail_xpath")))
    return not cfg.get("archive_only")


def links_for(cfg, item, row, rule, *, new_binding=False, detail_html=None):
    links = defaultdict(list)
    key = (cfg["id"], item.source)
    if not archive_provider(cfg, row):
        raise Conflict("来源不适用于该目录")
    if row.get("_identity", {}).get("_origin") == identity.ARCHIVE:
        # 归档扩充的条目只接入同年日本发行的完整正片，来源缺号不得按数组下标补齐。
        if (key in identity._PINS or key in TRACKS
                or key in CUTS or key in online_sources.PARTS or key in episode_match.EDITIONS
                or online_sources.requires_edition(row)):
            raise Conflict("归档来源缺少同版正片证据")
        if cfg["kind"] == "html":
            if (item.year and item.year != row["series"]["year"]) or item.area not in ("", "JP", "日本", "Japan"):
                raise Conflict("归档来源地区或年份冲突")
            for n, name, url in feed.html_links(cfg, item, row, archive=True, detail_html=detail_html):
                links[n].append((name, url))
            return links
        if item.area not in ("日本", "JP", "Japan") or item.year != row["series"]["year"]:
            raise Conflict("归档来源地区或年份冲突")
        total = row["max_episode"]
        main = feed.archive_main(item, row)
        for name, entries in complete_roads(main, total, feature=total == 1):
            for label, url in entries:
                links[int(re.fullmatch(kazumi.NUMBER, label)[1])].append((name, url))
        return links
    if (track := TRACKS.get(key)) and track.observed:
        if cfg["kind"] != "maccms" or not track.agrees(row, item.title, item.year):
            raise ValueError("分集版本身份不符")
        try:
            groups = feed.roads(item, track.total, reject_overflow=True)
        except feed.DetailConflict as exc:
            raise ValueError("来源版本集数已变化") from exc
        for road, group in groups:
            for label, url in group:
                links[int(re.fullmatch(kazumi.NUMBER, label)[1])].append((road, url))
        return links
    if cfg["id"] in online_sources.CHAPTER_SITES:
        # 保留所有原始话号和重复标签，在作品锁内对照官方章节，不按 max_episode 截掉跨季号。
        for number,name,url in feed.html_links(cfg,item,row):
            links[number].append((name,url))
        return links
    if key in CUTS:
        if cfg["kind"] != "maccms":
            raise ValueError("未复核的来源类型")
        cut = CUTS[key]
        total = (cut.group_size(max(map(len, feed._play_groups(item).values()), default=0))
                 if cut.ongoing else cut.total)
        for name, group in complete_roads(item, total):
            for label, url in group:
                links[int(re.fullmatch(kazumi.NUMBER, label)[1])].append((name, url))
        return links
    if key in online_sources.PARTS:
        for name,group in feed.roads(item,99999,reject_overflow=True):
            for label,url in group:
                links[int(re.fullmatch(kazumi.NUMBER,label)[1])].append((name,url))
        return links
    if (row.get("id"), *key) in episode_match.SPLIT:
        raise ValueError("拆条版待复核")
    edition = episode_match.EDITIONS.get(key)
    if edition:
        if cfg["kind"] != "maccms" or not edition.matches(item, row):
            raise ValueError("分集版本身份不符")
        for name, entries in complete_roads(item, edition.source_total):
            for label, url in entries:
                links[int(re.fullmatch(kazumi.NUMBER, label)[1])].append((name, url))
        return edition.reviewed_links(links)
    broadcast = episode_match.BROADCASTS.get(row.get("id"))
    if broadcast:
        # 完整话和前后篇编号不兼容，不能先截短再比较。
        if (not row.get("full_acts") or cfg["kind"] != "maccms" or item.area not in ("日本", "JP", "Japan")
                or item.year != broadcast.year or item.title != broadcast.title
                or key not in broadcast.bindings or row["max_episode"] != len(broadcast.seconds)):
            raise Conflict("未复核的分篇版本")
        try:
            groups = complete_roads(item, len(broadcast.seconds))
        except ValueError as exc:
            raise Conflict("完整话播放组不符") from exc
        for name, entries in groups:
            for label, url in entries:
                links[int(re.fullmatch(kazumi.NUMBER, label)[1])].append((name, url))
        return links
    pinned = key in identity._PINS
    part = identity._PARTS.get(key, {})
    if "missing_tail" in part or "volume_labels" in part:
        return reviewed_sequence(cfg, item, row, part)
    start = part.get("first", 1)
    total = part.get("total", row["max_episode"])
    number_from = part.get("number_from", 1)
    if "target_first" in part:
        # 短篇单独收录时，只填入它在原版中的位置，不能扩成整季。
        target_first = part["target_first"]
        series = row["series"]
        if (cfg["kind"] != "maccms" or not pinned or "first" in part or "target_episode" in part
                or type(total) is not int or type(target_first) is not int
                or not 1 <= total <= row["max_episode"] or not 1 <= target_first <= row["max_episode"]-total+1
                or item.year != part.get("source_year", series["year"])
                or row["_identity"].get("episodes") != row["max_episode"]
                or identity._PINS[key] != (row["id"], series["anilist_id"], series["year"], series["title"],
                                           item.title, row["max_episode"])):
            raise Conflict("篇章区间与复核记录不符")
    if "target_episode" in part:
        # 只允许逐条复核的单话条目。上游每组必须恰好一条，不能把合集的第一话移作他用。
        target = part["target_episode"]
        s = row["series"]
        if (cfg["kind"] != "maccms" or not pinned
                or type(target) is not int or not 1 <= target <= row["max_episode"]
                or type(total) is not int or total != 1 or "first" in part or "number_from" in part
                or part.get("episodes") != row["max_episode"] or row["_identity"].get("episodes") != row["max_episode"]
                or item.year != part.get("source_year", s["year"])
                or identity._PINS[key] != (row["id"], s["anilist_id"], s["year"], s["title"],
                                           item.title, row["max_episode"])):
            raise Conflict("单话映射与复核记录不符")
    if cfg["kind"] == "html":
        if not re.fullmatch(cfg["detail_pattern"], item.source):
            raise ValueError("来源详情路径已改变")
        if cfg.get("detail_xpath"):
            entries = feed.html_links(cfg,item,row)
        else:
            opts = {**cfg, **row, "source":item.source}
            if new_binding and not pinned:
                opts["max_episode"] = 99999
            entries = kazumi.episode_links(opts, rule, item.source)
    else:
        limit = row["_identity"].get("episodes") or max(2, row["max_episode"])
        if pinned:
            # 防止对站点重新合并后的整季先截断再当成前半季。
            if total == 1:
                if any(len([v for v in g.split("#") if v.strip()]) != 1
                       for g in item.data["vod_play_url"].split("$$$")):
                    raise Conflict("单集条目已合并")
                limit = 1
            else:
                limit = 999999
        # 首次绑定不能先截短合集再当作单季。保留已核定的范围映射与旧绑定。
        groups = feed.roads(item, limit, feature_label=part.get("feature_label"),
                            final_number=total if pinned and part.get("final_suffix") else None,
                            reject_overflow=new_binding and not pinned)
        entries = ((int(re.fullmatch(kazumi.NUMBER, label)[1]), name, url)
                   for name, group in groups for label, url in group)
    for number, name, url in entries:
        number -= number_from - 1
        if new_binding and not pinned and number > (row["_identity"].get("episodes") or total):
            raise Conflict("来源集数超过已核定集数")
        if pinned and not 1 <= number <= total:
            raise Conflict("来源已合并分季")
        if 1 <= number <= total and public_url(url) and (name, url) not in links[number]:
            links[number].append((name, url))
    if pinned:
        if "target_first" in part:
            if len(links) != total:
                raise Conflict("独立篇章集数不符")
            return {target_first+n-1: links[n] for n in range(1, total+1)}
        if "target_episode" in part:
            if set(links) != {1}:
                raise Conflict("单话条目缺少唯一正片")
            return {target: links[1]}
        if len(links) != total or not 1 <= start <= total - row["max_episode"] + 1:
            raise Conflict("分季集数不符")
        return {n: links[start+n-1] for n in range(1, row["max_episode"]+1)}
    return links


class Conflict(ValueError):
    pass


def bind(db, cfg, item, row, links, rule):
    s = row["series"]
    pid, slug, aid = cfg["id"], s["slug"], s["anilist_id"]
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(1095649614,%s)", (aid,))
        # 新的在线来源只能接入已核定的正篇。先取锁再读取章节，避免跨版本绑定。
        key = (pid,item.source)
        strict = online_sources.strict(key) or row.get("_identity", {}).get("_origin") == identity.ARCHIVE
        indexed = strict or db.execute("SELECT to_regclass('bangumi_chapter') IS NOT NULL").fetchone()[0]
        tracks = TRACKS.get(key)
        refs = chapters.references(db,row) if strict or tracks else {}
        if tracks:
            if strict:
                raise ValueError("分集版本身份不符")
            links = tracks.tracked_links(row, item, links, refs)
            if not links:
                # 只有错位观测也可保留原绑定，不把错误位置当作新候选或新绑定。
                if not tracks.entries and db.execute("""UPDATE provider_item i SET status='bound',error=NULL
                    FROM source_binding b WHERE i.provider=b.provider AND i.external_id=b.external_id
                      AND i.provider=%s AND i.external_id=%s AND b.anilist_id=%s AND i.revision=%s""",
                    (pid, item.source, aid, item.revision)).rowcount == 1:
                    return
                raise ValueError("分集编号待复核")
        if strict:
            labels = {(name,url):n for n,group in links.items() for name,url in group}
            entries = ((n,name,url) for n,group in links.items() for name,url in group)
            if key in CUTS:
                links = CUTS[key].align(row, item, links, refs)
                for n in links:
                    # 合并和拆分后的地址不存在于原始目录，保留核定的来源话号。
                    labels[tuple(links[n][0])] = CUTS[key].entries[n].position
            elif key in online_sources.PARTS:
                links = online_sources.part_links(online_sources.PARTS[key],row,item,entries,refs)
            else:
                links = online_sources.align(row,entries,refs)
            if not links:
                raise ValueError("分集编号待复核")
        source = db.execute("""SELECT a.id FROM anime_source a LEFT JOIN source_binding b ON b.source_id=a.id
            WHERE a.slug=%s AND a.rule_name=%s AND a.id !~ '-part-[0-9]+$'
            ORDER BY (b.provider=%s AND b.external_id=%s) DESC NULLS LAST,a.enabled DESC,a.id LIMIT 1""",
            (slug,cfg["rule"],pid,item.source)).fetchone()
        # 每个单话条目独立持有永久绑定，提供方仍是原站。与同站整季互斥，不能重复计线。
        part = identity._PARTS.get(key, {})
        prefix = f"{slug}-{pid}-oad-"
        if key in online_sources.PARTS:
            # 同站旧版已经永久绑定；另建来源 ID，线路去重仍按同一 provider 计算。
            sid = f"{slug}-{pid}-part-"+re.search(r"[0-9]+",item.source)[0]
        elif "target_episode" in part:
            target = part["target_episode"]
            if key not in identity._PINS or set(links) != {target} or (source and not source[0].startswith(prefix)):
                raise Conflict("单话与已有来源冲突")
            sid = prefix + str(target)
        else:
            if source and source[0].startswith(prefix):
                raise Conflict("同站已按单话绑定")
            sid = source[0] if source else slug+"-"+pid
        kind = "kazumi" if cfg["kind"] == "html" and pid!="dytt" else "maccms"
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
        durations = identity.episode_seconds(row)
        if durations is not None and (len(durations) != row["max_episode"]
                                     or not all(type(v) is int and v > 0 for v in durations)):
            raise Conflict("复核时长与分集不符")
        seconds = [durations[n-1] if durations else row["_identity"]["duration"]*60 for n in numbers]
        if key in CUTS:
            seconds = [CUTS[key].entries[n].seconds for n in numbers]
        elif key in episode_match.EDITIONS:
            seconds = [episode_match.EDITIONS[key].seconds]*len(numbers)
        db.execute("""INSERT INTO episode(series_id,episode_key,sort_order,label,title,synopsis,thumbnail,
            duration_seconds,published) SELECT %s,n::text,n,'第 '||n||' 集',%s::text||' 第 '||n||' 集',
            '',%s,duration,true FROM unnest(%s::int[],%s::int[]) AS ep(n,duration) ON CONFLICT DO NOTHING""",
            (series[0],s["title"],s["artwork"],numbers,seconds))
        if indexed:
            chapters.attach(db,row,series[0])
        batch = []
        for n in numbers:
            desc = dict(links=links[n], hosts=cfg["site_hosts"], priority=cfg["priority"],
                        rule={k: rule[k] for k in ("baseURL","useWebview") if k in rule})
            if tracks and n in tracks.entries:
                desc.update(chapter=refs[n], source_title=item.title,
                            source_numbers={name:tracks.entries[n].position for name, _ in links[n]},
                            edition=asdict(tracks.entries[n]))
            if strict:
                desc["chapter"] = refs[n]
                desc["source_title"] = item.title
                desc["source_numbers"] = {name:labels[name,url] for name,url in links[n]}
                if cfg["kind"] == "html" and row["_identity"].get("_origin") == identity.ARCHIVE:
                    desc["archive_page"] = True
                    if row["max_episode"] == 1:
                        desc["single_format"] = row["_identity"]["format"]
                if key in CUTS:
                    # 每条独立修订。未改动的分集不重排，不用整部的时间戳重置退避。
                    desc["edition"] = asdict(CUTS[key].entries[n])
                    if n in CUTS[key].backups:
                        desc["verified_backup"] = True
            revision = hashlib.sha256(json.dumps(desc,sort_keys=True).encode()).hexdigest()
            batch.append(dict(num=n,descriptor=desc,revision=revision))
        db.execute("""INSERT INTO source_candidate(source_id,episode_id,revision,descriptor)
            SELECT %s,e.id,x.revision,x.descriptor FROM jsonb_to_recordset(%s)
            AS x(num int,descriptor jsonb,revision text) JOIN episode e ON e.series_id=%s
            AND e.episode_key=x.num::text AND e.sort_order=x.num
            ON CONFLICT(source_id,episode_id) DO UPDATE SET descriptor=excluded.descriptor,
            revision=excluded.revision,retry_at=now(),attempts=0,active=true,
            last_error=NULL,lease_id=NULL,lease_until=NULL,resolved_at=NULL
            WHERE source_candidate.revision<>excluded.revision OR NOT source_candidate.active""",
            (sid,Jsonb(batch),series[0]))
        db.execute("""UPDATE provider_item SET status='bound',error=NULL WHERE provider=%s AND external_id=%s""",
                   (pid,item.source))

def recheck_duration(db, subject, *, compatible_single=False):
    """默认只纠正无线路的默认片长。可另行复核有一条兼容线路且其他站点时长不符的集数。"""
    with db.transaction():
        info = db.execute("SELECT catalog,media FROM directory_title WHERE subject_id=%s FOR SHARE",
                          (subject,)).fetchone()
        row = identity.candidate(identity.reviewed(info[0]),info[1]) if info else None
        if not row or row["id"] != subject:
            raise ValueError("作品身份未核定")
        s = row["series"]
        seconds = identity.episode_seconds(row)
        if (not seconds or len(seconds) != row["max_episode"]
                or not all(type(v) is int and v > 0 for v in seconds)):
            raise ValueError("没有完整的分集时长复核记录")
        default = row["_identity"]["duration"]*60
        locked = db.execute("""SELECT e.id FROM episode e JOIN series s ON s.id=e.series_id
            WHERE s.slug=%s AND s.anilist_id=%s AND s.country_code='JP' AND s.year=%s AND s.title=%s AND s.published
            AND e.duration_seconds=%s AND e.episode_key=e.sort_order::text AND e.published
            ORDER BY e.id FOR UPDATE OF e""", (s["slug"],s["anilist_id"],s["year"],s["title"],default)).fetchall()
        # 先锁分集，再用新快照检查并发领取与发布。只重新排队因片长被拒的候选。
        changed = db.execute("""UPDATE episode e SET duration_seconds=d.seconds
            FROM unnest(%s::int[]) WITH ORDINALITY AS d(seconds,n)
            WHERE e.id=ANY(%s) AND e.sort_order=d.n AND e.duration_seconds<>d.seconds
              AND NOT EXISTS (SELECT FROM playback_line WHERE episode_id=e.id)
              AND NOT EXISTS (SELECT FROM source_candidate WHERE episode_id=e.id AND lease_until>now())
            RETURNING e.id""", (seconds,[i for i, in locked])).fetchall()
        db.execute("""UPDATE source_candidate SET attempts=0,last_error=NULL,retry_at=now()
            WHERE episode_id=ANY(%s) AND active AND last_error='视频时长不符'""", ([i for i, in changed],))
        if not compatible_single:
            return len(changed)

        from webview import duration_matches
        # 计入下架和过期的历史行，确保本集只有一条线路。锁住证据、开关和待复验候选，
        # 遇到正在更新的数据则跳过。站点别名、同站电影分类不能作为独立备选。
        singles = db.execute("""SELECT e.id,e.sort_order,c.id,
                (SELECT jsonb_agg(probe) FROM jsonb_array_elements(
                    CASE WHEN jsonb_typeof(a.playback_probe)='array' THEN a.playback_probe ELSE '[]' END
                ) AS probes(probe) WHERE probe->>'episode'=e.episode_key)
            FROM episode e JOIN series s ON s.id=e.series_id
            JOIN playback_line l ON l.episode_id=e.id AND l.enabled AND l.available
            JOIN anime_source a ON a.id=l.provider AND a.slug=s.slug AND a.enabled
            JOIN source_binding b ON b.source_id=a.id AND b.anilist_id=s.anilist_id
            JOIN source_candidate c ON c.episode_id=e.id AND c.active AND c.last_error='视频时长不符'
            JOIN anime_source alt ON alt.id=c.source_id AND alt.slug=s.slug AND alt.enabled
            JOIN source_binding ab ON ab.source_id=alt.id AND ab.anilist_id=s.anilist_id
            WHERE e.id=ANY(%s) AND e.duration_seconds=%s AND e.sort_order BETWEEN 1 AND %s
              AND s.slug=%s AND s.anilist_id=%s AND s.year=%s AND s.title=%s AND s.country_code='JP'
              AND s.source_id IS NOT NULL AND s.published
              AND regexp_replace(lower(b.provider),'-film$','')<>regexp_replace(lower(ab.provider),'-film$','')
              AND regexp_replace(lower(coalesce(a.rule_name,b.provider)),'-film$','')
                  <>regexp_replace(lower(coalesce(alt.rule_name,ab.provider)),'-film$','')
              AND NOT EXISTS (SELECT FROM playback_line x WHERE x.episode_id=e.id AND x.id<>l.id)
              AND NOT EXISTS (SELECT FROM source_candidate WHERE episode_id=e.id AND lease_until>now())
            ORDER BY e.id,c.id FOR SHARE OF s,l,a,b,alt,ab SKIP LOCKED FOR UPDATE OF c SKIP LOCKED""",
            ([i for i, in locked],default,len(seconds),s["slug"],s["anilist_id"],s["year"],s["title"]))
        compatible = defaultdict(list)
        for eid, n, cid, probes in singles:
            if seconds[n-1] == default or not probes or len(probes) != 1:
                continue
            probe = probes[0]
            if (type(probe.get("episode")) is int and probe["episode"] == n
                    and type(probe.get("height")) is int and probe["height"] > 0
                    and type(probe.get("frames")) is int and probe["frames"] >= 2
                    and type(probe.get("duration")) in (int, float)
                    and duration_matches(probe["duration"], default)
                    and duration_matches(probe["duration"], seconds[n-1])):
                compatible[eid].append(cid)
        if not compatible:
            return len(changed)
        # 只重排已锁定的其他站候选。临期线路在真正更新时再核一次。
        retried = db.execute("""WITH corrected AS (
            UPDATE episode e SET duration_seconds=d.seconds
            FROM unnest(%s::int[]) WITH ORDINALITY AS d(seconds,n)
            WHERE e.id=ANY(%s) AND e.sort_order=d.n
              AND EXISTS (SELECT FROM playback_line l WHERE l.episode_id=e.id
                          AND (l.expires_at IS NULL OR l.expires_at>clock_timestamp()))
            RETURNING e.id)
            UPDATE source_candidate c SET attempts=0,last_error=NULL,retry_at=now()
            FROM corrected WHERE c.episode_id=corrected.id AND c.id=ANY(%s)
            RETURNING c.episode_id""", (seconds,list(compatible),
                [cid for ids in compatible.values() for cid in ids])).fetchall()
        return len(changed) + len(set(retried))


def blocked(error):
    return any(code in str(error) for code in ("HTTP 401", "HTTP 403", "HTTP 429", "HTTP 503"))


def isolate(db, pid, external_id):
    # 冲突只冻结待解析入口。已有验播记录、手工开关和绑定留在原处。
    with db.transaction():
        db.execute("""UPDATE provider_item SET status='conflict',error='身份或来源冲突'
            WHERE provider=%s AND external_id=%s""", (pid,external_id))
        db.execute("""UPDATE source_candidate c SET active=false,requested_at=NULL,
                lease_id=NULL,lease_until=NULL FROM source_binding b
            WHERE b.source_id=c.source_id AND b.provider=%s AND b.external_id=%s""",
            (pid,external_id))


def complete_roads(item, total, *, feature=False):
    # 不允许不同播放组互补缺口，也不允许忽略无法识别的标签后重新计数。
    raw = feed._play_groups(item)
    groups = feed.roads(item, total, reject_overflow=True)
    if not groups:
        raise ValueError("派生来源缺少可用播放组")
    # MacCMS 常同时返回网页播放器和 HLS。两组的编号都要完整，只有直链参与验播。
    for entries in raw.values():
        if feature and total == 1 and len(entries) == 1:
            # 单集的 HD、正片等名称由 feed.roads 识别，不能让其他标签进入候选。
            continue
        numbers = [re.fullmatch(kazumi.NUMBER, entry.partition("$")[0].strip()) for entry in entries]
        if (len(numbers) != total or not all(numbers)
                or {int(m[1]) for m in numbers} != set(range(1,total+1))):
            raise ValueError("派生来源的播放组编号不完整")
    paths = {}
    for name, entries in groups:
        if len(raw[name]) != total or len(entries) != total:
            raise ValueError("派生来源的播放组集数不符")
        seen = set()
        for label, url in entries:
            number = int(re.fullmatch(kazumi.NUMBER, label)[1])
            path = url.partition("?")[0]
            if number in seen or paths.setdefault(path, number) != number:
                raise ValueError("派生来源重复集号或跨集重复地址")
            seen.add(number)
    return groups


def range_item(item, source, part, pin, parent_end):
    """只复用完整连续的播放表，保留原集号交给 links_for 按已核准的范围切分。"""
    total, first, count = part.get("total"), part.get("first"), part.get("episodes")
    if (item.area not in ("日本", "JP", "Japan") or not item.year
            or part.get("parent_anilist") in (None, pin[1]) or pin[5] != count
            or any(type(n) is not int or n <= 0 for n in (total, first, count, parent_end))
            or first <= parent_end or first + count - 1 > total
            or any(k in part for k in ("number_from", "target_episode", "special_label", "feature_label"))):
        raise ValueError("派生分集区间无效或与母条目重叠")
    complete_roads(item, total)
    revision = feed._revision(source, item.revision, pin, first, total, part["parent_anilist"])
    return feed.FeedItem(source, item.title, item.year, item.area, item.updated, revision, item.data)


def index_specials(db, pid):
    """保留原剧绑定，从同站正片派生有独立身份的特别篇或连续分集。"""
    valid_ranges = set()
    for (provider, source), part in identity._PARTS.items():
        ranged = ":range:" in source
        if provider != pid or not (ranged or "special_label" in part):
            continue
        pin = identity._PINS[provider, source]
        origin, _, subject = source.partition(":range:" if ranged else ":special:")
        if not origin.isdecimal() or subject != str(pin[0]) or (not ranged and pin[5] != 1):
            if ranged:
                isolate(db, pid, source)
                continue
            raise ValueError("派生来源标识无效")
        parent = db.execute("""SELECT p.title,p.year,p.revision,p.payload,p.status,b.anilist_id,a.enabled,
                (SELECT max(e.sort_order) FROM source_candidate c JOIN episode e ON e.id=c.episode_id
                 WHERE c.source_id=b.source_id)
            FROM provider_item p JOIN source_binding b USING(provider,external_id)
            JOIN anime_source a ON a.id=b.source_id
            JOIN series s ON s.slug=a.slug AND s.anilist_id=b.anilist_id AND s.country_code='JP'
            WHERE p.provider=%s AND p.external_id=%s""", (pid,origin)).fetchone()
        if not parent or parent[4] in ("new","retry"):
            if ranged:
                isolate(db, pid, source)
            continue
        try:
            name, year, revision, payload, status, aid, enabled, parent_end = parent
            if (name != part["name"] or year != part.get("source_year",pin[2]) or status != "bound"
                    or aid != part.get("parent_anilist") or not enabled):
                raise ValueError("正片身份或状态不符")
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
                raise ValueError("母条目缺少播放表")
            item = feed.FeedItem(origin, name, year, payload.get("area"), payload.get("updated", ""),
                                 revision, payload["data"])
            if ranged:
                if not parent_end:
                    raise ValueError("母条目尚未完成分集绑定")
                base = identity._PARTS.get((pid, origin), {})
                parent_end = base.get("first", 1) - 1 + max(base.get("episodes", 0), parent_end)
                special = range_item(item, source, part, pin, parent_end)
            else:
                special = feed.special_item(item, part["special_label"], source, name, year)
        except ValueError:
            isolate(db, pid, source)
            continue
        # 使用与目录回填相同的版本检查，不推进父来源的页码和追更时间。
        with db.transaction():
            save_page(db, pid, feed.FeedPage([special],1,1,False,1), True, recheck=True)
            # 原标签消失后又以同一地址恢复，只有同一作品才允许重新校验。
            db.execute("""UPDATE provider_item p SET status='new',retry_at=now(),error=NULL
                FROM source_binding b WHERE p.provider=%s AND p.external_id=%s AND p.status='conflict'
                AND (b.provider,b.external_id)=(p.provider,p.external_id) AND b.anilist_id=%s""",
                (pid, source, pin[1]))
        if ranged:
            valid_ranges.add(source)
    return valid_ranges


def ambiguous_archives(db, cfg, index, matched):
    """同站同一作品有多个未绑定版本时，不能让先翻到的条目抢占永久绑定。"""
    wanted = {row["id"] for row, _, fresh in matched
              if fresh and row.get("_identity", {}).get("_origin") == identity.ARCHIVE}
    if not wanted:
        return set()
    # 详情额度和 retry_at 会把不同版本分到不同批次，查本地完整目录再判断。
    sources = defaultdict(set)
    for external, title, year in db.execute("""SELECT external_id,title,year FROM provider_item
            WHERE provider=%s AND status IN ('new','unmatched','retry')
            AND external_id NOT LIKE '%%:range:%%'""", (cfg["id"],)):
        candidate = identity.match(index, title, year, check_detail=bool(cfg.get("detail_xpath")))
        if candidate and candidate["id"] in wanted:
            sources[candidate["id"]].add(external)
    return {sid for sid, ids in sources.items() if len(ids) > 1}


def reconcile(db, cfg, titles, index, rule_dir, detail_limit, revisit=False):
    pid = cfg["id"]
    reviewed = [key for provider, key in identity._PINS if provider == pid and key.isdecimal()] if revisit else []
    chapter_site = pid in online_sources.CHAPTER_SITES
    editions = {key for provider,key in (*CUTS, *online_sources.PARTS)
                if provider == pid} if chapter_site else set()
    valid_ranges = index_specials(db, pid) if cfg["kind"] == "maccms" else set()
    pending = db.execute("""SELECT p.external_id,p.title,p.year,p.revision,p.payload,b.anilist_id
        FROM provider_item p LEFT JOIN source_binding b USING(provider,external_id)
        WHERE p.provider=%s AND (
            (p.status IN ('new','retry','unmatched') AND p.retry_at<=now())
            OR (%s AND p.status='unmatched' AND b.source_id IS NULL)
            OR (p.status='unmatched' AND p.error=%s
                AND b.source_id IS NULL AND p.external_id=ANY(%s))
            OR (p.status IN ('conflict','retry') AND b.source_id IS NULL AND p.external_id=ANY(%s)))
        ORDER BY b.anilist_id IS NULL, p.retry_at, p.external_id""",
        (pid,revisit,EDITION_PENDING,list(editions),reviewed)).fetchall()
    skipped, waiting, matched = [], [], []
    for source, title, year, revision, payload, aid in pending:
        if ":range:" in source and source not in valid_ranges:
            continue
        if (pid,source) in online_sources.PARTS or (pid,source) in CUTS:
            part = CUTS.get((pid,source)) or online_sources.PARTS[pid,source]
            row = titles.get(part.anilist)
            if not part.agrees(row,title,year) or (aid is not None and aid!=part.anilist):
                isolate(db,pid,source)
                continue
        elif (pid,source) in identity._PINS:
            row = identity.reviewed_part(index,pid,source,title,year,
                                         check_detail=cfg["kind"] == "html" and bool(cfg.get("detail_xpath")))
            if not row or (aid is not None and row["series"]["anilist_id"] != aid):
                isolate(db,pid,source)
                continue
        elif aid is not None:
            row = titles.get(aid)
            if row:
                s = row["series"]
                # 复用外部 ID；出现站点复用 ID、改季或改年时隔离增量，保留先前的绑定。
                known = [s["title"], s["native_title"], *row["aliases"]]
                if (year and year != s["year"]) or not identity._format_agrees(title,row["_identity"]) or not any(
                        identity._key(title) == identity._key(name) for name in known):
                    row = None
            if not row:
                isolate(db,pid,source)
                continue
        else:
            row = identity.match(index, title, year, check_detail=bool(cfg.get("detail_xpath")))
        # 剧场版分类内也有逐话上映的 OVA，仅允许精确到站点 ID 的单集映射。
        if not row or not archive_provider(cfg, row) or (cfg.get("single") and row["_identity"].get("episodes") != 1
                       and "target_episode" not in identity._PARTS.get((pid,source), {})):
            skipped.append(("unmatched",pid,source))
            continue
        # 这些入口不能自动按号对齐。先让出详情额度，登记该来源的版本后再按正常流程验明身份。
        if aid is None and chapter_site and source not in editions and online_sources.requires_edition(row):
            waiting.append((EDITION_PENDING,pid,source,revision))
            continue
        matched.append((row,feed.FeedItem(source,title,year,revision=revision,**payload),aid is None))
    ambiguous = ambiguous_archives(db, cfg, index, matched)
    if ambiguous:
        skipped.extend(("unmatched", pid, item.source) for row, item, fresh in matched
                       if fresh and row["id"] in ambiguous)
        matched = [(row, item, fresh) for row, item, fresh in matched
                   if not fresh or row["id"] not in ambiguous]
    with db.transaction(), db.cursor() as cur:
        cur.executemany("""UPDATE provider_item p SET status='unmatched',error=%s,
            retry_at=now()+interval '7 days'
            WHERE provider=%s AND external_id=%s AND revision=%s AND status IN ('new','retry','unmatched')
              AND NOT EXISTS (SELECT 1 FROM source_binding b
                  WHERE b.provider=p.provider AND b.external_id=p.external_id)""", waiting)
        cur.executemany("""UPDATE provider_item SET status=%s,retry_at=now()+interval '7 days'
            WHERE provider=%s AND external_id=%s""", skipped)
        if matched and cfg["kind"] == "html":
            db.execute("""UPDATE provider_item SET status='new',retry_at=now(),error=NULL
                WHERE provider=%s AND status='unmatched' AND external_id=ANY(%s)""",
                (pid,[item.source for _,item,_ in matched]))
    rule = {}
    if cfg["kind"] == "html":
        if not matched or not detail_limit:
            return 0
        opts = {**cfg}
        if rule_dir and (path := rule_dir / (cfg["rule"]+".json")).exists():
            opts["rule_file"] = path
        if pid=="dytt":
            # 目录虽是 HTML，正片组直接提供 HLS，沿用直链冷却和过期检查。
            rule = {}
        elif cfg.get("detail_xpath"):
            rule = {"baseURL":"https://"+cfg["site_hosts"][0]+"/","useWebview":True}
        else:
            rule, _ = kazumi.load_rule(opts)
        covered = {r[0] for r in db.execute("""SELECT DISTINCT s.anilist_id FROM series s
            JOIN episode e ON e.series_id=s.id JOIN source_candidate c ON c.episode_id=e.id
            JOIN anime_source a ON a.id=c.source_id AND a.enabled WHERE c.active""")}
        matched = sorted(matched,key=lambda pair: (
            pair[0]["series"]["anilist_id"] in covered,pair[0]["position"]))[:detail_limit]
    bound = 0
    for row, item, new_binding in matched:
        try:
            links = links_for(cfg,item,row,rule,new_binding=new_binding)
            if not links:
                raise ValueError("未识别到正片入口")
            bind(db,cfg,item,row,links,rule)
            bound += 1
        except (Conflict, feed.DetailConflict, psycopg.errors.UniqueViolation):
            isolate(db,pid,item.source)
        except Exception as exc:
            if isinstance(exc, psycopg.Error) or blocked(exc):
                raise
            db.execute("""UPDATE provider_item SET status='retry',error=%s,
                retry_at=now()+interval '12 hours' WHERE provider=%s AND external_id=%s""",
                (type(exc).__name__,pid,item.source))
        if cfg["kind"] == "html":
            time.sleep(1.2)
    return bound


def feed_proxy(cfg):
    # 只路由指定来源的目录。并发线程之间不共享代理设置，播放页及 CDN 不受影响。
    names = {v.strip() for v in os.getenv("IANIME_FEED_PROXY_FOR","").split(",")}
    if cfg["kind"] == "maccms" and cfg["id"].removesuffix("-film") in names:
        return os.getenv("IANIME_FEED_PROXY") or None


def collect(cfg, titles, index, args):
    pid = cfg["id"]
    upstream = feed_proxy(cfg)
    # 目录传输重试与上游代理分开选择。直连的慢目录仍通过本地公网校验通道。
    budget = CatalogBudget() if not args.spool and cfg.get("catalog_retry") is True else None
    retry = not args.spool and (bool(upstream) or budget is not None)
    with connect() as db, public_network(upstream, catalog=budget) as (proxy, _):
        if not db.execute("SELECT pg_try_advisory_lock(1095649615,hashtext(%s))",(pid,)).fetchone()[0]:
            return
        db.execute("INSERT INTO provider_cursor(provider) VALUES (%s) ON CONFLICT DO NOTHING",(pid,))
        paused, error = db.execute("SELECT paused_until>now(),last_error FROM provider_cursor WHERE provider=%s",
                                   (pid,)).fetchone()
        # 回放本地已成功采集的分页不访问上游。保留网络退避、手动停用与 HTTP 拒绝。
        offline = args.spool and cfg["kind"] == "maccms" and args.details == 0
        if paused and not (offline and error in ("ValueError", "JSONDecodeError", "SSLError",
                                                "ReadTimeout", "ConnectTimeout", "ProxyError")):
            return
        token = kazumi.site_proxy.set(proxy)
        try:
            with kazumi.catalog_session(budget) if retry else nullcontext():
                changes = scan(db,cfg,args.pages,args.spool)
            bound = reconcile(db,cfg,titles,index,args.rules,args.details,args.revisit_unmatched)
            print(pid,"changed",changes,"indexed",bound,flush=True)
        except Exception as exc:
            if isinstance(exc, psycopg.Error):
                raise
            msg = str(exc) if re.fullmatch(r"来源 HTTP [0-9]{3}", str(exc)) else type(exc).__name__
            db.execute("""UPDATE provider_cursor SET
                last_error=CASE WHEN paused_until>now() AND NOT %s THEN last_error ELSE %s END,
                paused_until=greatest(paused_until,now()+%s*interval '1 minute')
                WHERE provider=%s""",(blocked(exc),msg,60 if blocked(exc) else 10,pid))
            print(pid,"paused",msg,flush=True)
        finally:
            kazumi.site_proxy.reset(token)
            if budget is not None and budget.last_ms is not None:
                print(pid, "catalog last page ms", budget.last_ms, "attempts", budget.attempts,
                      "last headers ms", budget.headers_ms if budget.headers_ms is not None else "-", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--media", type=Path)
    parser.add_argument("--reviewed-media", type=Path, help="只为已核定的 ID 修正导入 AniList 快照")
    parser.add_argument("--popular", type=Path, default=Path("popular.json"))
    parser.add_argument("--spool", type=Path)
    parser.add_argument("--rules", type=Path, default=Path("."))
    parser.add_argument("--providers", nargs="+")
    parser.add_argument("--pages",type=int, default=6)
    parser.add_argument("--threads",type=int, default=3)
    parser.add_argument("--chapter-archive", type=Path, help="只导入按 Bangumi 作品 ID 分组的官方归档")
    parser.add_argument("--chapter-api", type=Path, help="用同批完整 API 快照覆盖归档中缺失的季内号")
    parser.add_argument("--chapter-limit", type=int, default=6, help="每次增量更新的 Bangumi 作品数")
    parser.add_argument("--details",type=int, default=15)
    parser.add_argument("--revisit-unmatched", action="store_true",
                        help="仅在更新身份映射时提前复查未绑定条目，保留失败退避和已有绑定")
    parser.add_argument("--recheck-duration", type=int, metavar="BANGUMI_ID",
                        help="只校正指定作品尚未发布线路的默认片长，然后退出")
    parser.add_argument("--compatible-single", action="store_true",
                        help="配合 --recheck-duration，另校正有兼容单线且其他站点时长不符的集数")
    args = parser.parse_args()
    if args.chapter_api and not args.chapter_archive:
        parser.error("--chapter-api 需要同时指定 --chapter-archive")
    if args.chapter_archive:
        with connect() as db:
            titles,_ = directory(db)
            chapters.seed(db,titles,args.chapter_archive,args.chapter_api)
        return
    if args.compatible_single and args.recheck_duration is None:
        parser.error("--compatible-single 需要同时指定 --recheck-duration")
    if args.recheck_duration is not None:
        with connect() as db:
            print("corrected", recheck_duration(db,args.recheck_duration,compatible_single=args.compatible_single))
        return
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
        elif args.reviewed_media:
            refresh(db, {int(k): v for k, v in json.loads(args.reviewed_media.read_bytes()).items()})
        elif not args.spool:
            try:
                refresh(db)
            except Exception as exc:
                if isinstance(exc, psycopg.Error):
                    raise
                print("AniList 沿用既有身份缓存", type(exc).__name__, flush=True)
        titles, index = directory(db)
        print("verified",len(titles),flush=True)
        if not args.spool and not args.providers:
            chapters.refresh(db,titles,args.chapter_limit)
        elif any(p["id"] in online_sources.CHAPTER_SITES or
                 any(key[0]==p["id"] for key in online_sources.PARTS) for p in providers):
            chapters.ensure(db)
    with ThreadPoolExecutor(max_workers=args.threads) as executor:
        list(executor.map(lambda cfg: collect(cfg,titles,index,args),providers))
    with connect() as db:
        print("indexed",db.execute("SELECT count(distinct series_id),count(*) FROM indexed_episode").fetchone())


if __name__ == "__main__":
    main()
