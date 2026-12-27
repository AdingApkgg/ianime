"""仅交换逐条核对过的直链。停用旧线和上架新线在同一事务内完成，保留双方记录。"""
import argparse
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

import bangumi_episodes as chapters
from chapter_editions import CUTS, digest, media_host
from edition_playlists import SPECIALS, specials
import identity
import online_sources
import provider_feed
from public_net import public_url
import resolve_worker as resolver
import source_index
import webview


@dataclass(frozen=True)
class Review:
    subject: int
    number: int
    chapter: int
    old_id: int
    old_provider: str
    old_hash: str
    observed_chapter: int
    old_card: str
    provider: str
    external: str
    position: int
    new_card: str
    assembly: str | None = None

    def entry(self):
        cut = CUTS.get((self.provider, self.external))
        item = cut.entries.get(self.number) if cut else None
        if (not item or self.subject != cut.subject or self.chapter != item.chapter
                or self.position != item.position or self.observed_chapter == self.chapter
                or self.old_card == self.new_card or self.old_id <= 0
                or self.assembly != (cut.pairs[self.number].checksum if self.number in cut.pairs else None)
                or not all(re.fullmatch("[0-9a-f]{64}", v) for v in
                           (self.old_hash, self.old_card, self.new_card))):
            raise ValueError("缺少独立的错集与替代集复核证据")
        return cut, item


def fingerprint(url):
    return sha256(url.encode()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def receipt(path, record):
    # 提交前独占写入，避免 SSH 中断或重跑覆盖第一次的回滚凭据。
    raw = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    require(path.read_bytes() == raw, "回执复读不符")
    return sha256(raw).hexdigest()


def inspect(db, review, lock=False):
    cut, entry = review.entry()
    # 旧库存有复用 Kazumi 来源 ID 的 MacCMS 绑定。只接受现行目录的固定直链，
    # 不能把历史规则或播放页当成直链，亦不改写旧来源的类型。
    provider = next((p for p in provider_feed.load_providers() if p["id"] == review.provider), None)
    require(provider and provider["kind"] == "maccms", "不支持规则播放页切换")
    row = db.execute("""SELECT e.id, c.id, c.revision, c.descriptor, a.id, to_jsonb(l)
        FROM playback_line l JOIN episode e ON e.id=l.episode_id
        JOIN series s ON s.id=e.series_id AND s.published AND s.country_code='JP'
        JOIN anime_source old ON old.id=l.provider AND old.slug=s.slug AND old.enabled
        JOIN source_candidate c ON c.episode_id=e.id AND c.active
        JOIN anime_source a ON a.id=c.source_id AND a.enabled AND a.slug=s.slug AND a.rule_name=%s
                 AND (a.kind='maccms' OR (a.kind='kazumi' AND a.rule_indexed))
        JOIN source_binding b ON b.source_id=a.id AND b.anilist_id=s.anilist_id
        JOIN provider_cursor p ON p.provider=b.provider
        JOIN provider_item i ON i.provider=b.provider AND i.external_id=b.external_id AND i.status='bound'
        JOIN bangumi_chapter wrong ON wrong.subject_id=%s AND wrong.id=%s AND wrong.kind=0
                  AND wrong.state='matched' AND wrong.episode_id<>e.id
        WHERE l.id=%s AND l.provider=%s AND l.enabled AND l.available AND l.expires_at IS NULL
          AND l.asset_key IS NULL AND l.quality='HLS' AND e.published AND e.sort_order=%s
          AND s.slug=%s AND s.anilist_id=%s AND b.provider=%s AND b.external_id=%s
          AND e.duration_seconds=%s AND (p.paused_until IS NULL OR p.paused_until<=now())
          AND c.descriptor->'rule'='{}'::jsonb
          AND c.retry_at<=now() AND c.lease_id IS NULL AND c.requested_at IS NULL
          AND NOT EXISTS (SELECT 1 FROM playback_line another WHERE another.episode_id=e.id AND another.provider=a.id)
          AND NOT EXISTS (SELECT 1 FROM source_candidate other WHERE other.episode_id=e.id
                          AND (other.lease_until>now() OR other.requested_at IS NOT NULL))"""
        + (" FOR UPDATE OF e,l,c,a,old FOR SHARE OF b,i,wrong" if lock else ""),
        (provider["rule"], cut.subject, review.observed_chapter, review.old_id, review.old_provider,
         review.number, f"bgm-{cut.subject}", cut.anilist, review.provider, review.external, entry.seconds)).fetchone()
    require(row, "旧线路、分集、来源状态或任务租约已改变")
    eid, cid, revision, desc, sid, old = row
    actual = old["manifest"]
    require(public_url(actual) and actual == resolver.media_path(actual)
            and fingerprint(actual) == review.old_hash, "旧线路与复核地址不符")
    links = desc.get("links", [])
    require(len(links) == 1 and digest(links) == entry.signature and desc.get("edition")==asdict(entry)
            and desc.get("chapter")==cut.reference(review.number), "替代集入口或凭据发生变化")
    url = links[0][1]
    require(public_url(url) and url == resolver.media_path(url) and urlsplit(url).path.endswith(".m3u8")
            and urlsplit(url).hostname not in resolver.unresolved_hosts(), "替代线不是可用的固定公开清单")
    chapters.guard(db, dict(chapter=desc["chapter"], indexed_episode_id=eid,
                            series=dict(anilist_id=cut.anilist)), review.number, lock=lock)
    return eid, cid, revision, sid, old, url


@dataclass(frozen=True)
class FixedLine:
    old: dict
    source: str
    revision: str
    name: str
    priority: int
    origin: str
    url: str


def _fixed_links(db, cfg, item, show, cut, *, lock, pages):
    if cfg["id"] != "dytt":
        return source_index.links_for(cfg, item, show, {})

    # 电影天堂的目录是 HTML，但已核定的播放组直接给出固定 HLS。
    # 同一批只在未取写锁时读一次详情，锁内对照来源版本、身份和章节。
    key = (cfg["id"], item.source)
    snapshot = (cfg, item, show)
    if key not in pages:
        require(not lock, "缺少写入前的电影天堂目录快照")
        try:
            links = source_index.links_for(cfg, item, show, {})
        except ValueError as exc:
            if str(exc) in {f"来源 HTTP {code}" for code in (*webview.DENIED, 412)}:
                raise webview.Blocked("电影天堂详情页拒绝访问") from exc
            raise
        cut.align(show, item, links, chapters.references(db, show))
        pages[key] = (snapshot, links)
    previous, links = pages[key]
    require(snapshot == previous, "电影天堂来源或作品身份已变化")
    return links


def fixed_line(db, review, *, lock=False, pages=None):
    """从现有永久绑定只读取证。仅处理一条完整清单，不创建来源、分集或解析候选。"""
    cut, entry = review.entry()
    pair = cut.pairs.get(review.number)
    cfg = next((c for c in provider_feed.load_providers() if c["id"] == review.provider), None)
    dytt = review.provider == "dytt"
    if dytt:
        require(cfg and cfg["kind"] == "html" and cfg["rule"] == "dytt" and not pair,
                "电影天堂只允许已复核的整话直链")
    else:
        require(cfg and cfg["kind"] == "maccms" and review.provider not in online_sources.CHAPTER_SITES,
                "不支持规则播放页切换")
    require(not cut.story
            and (not pair or ((review.provider, review.external) == SPECIALS and pair.host))
            and not cut.inserts and entry.seconds == cut.previous_seconds(review.number),
            "只支持不改目录时长的已核实清单")
    row = db.execute("""SELECT to_jsonb(l), s.homepage, a.id, a.name, i.title, i.year,
                              i.revision, i.payload, d.catalog, d.media
        FROM playback_line l
        JOIN anime_source old ON old.id=l.provider AND old.enabled
        JOIN episode e ON e.id=l.episode_id AND e.published
        JOIN series s ON s.id=e.series_id AND s.slug=old.slug AND s.country_code='JP' AND s.published
        JOIN directory_title d ON d.slug=s.slug AND d.subject_id=%s
        JOIN bangumi_chapter other ON other.subject_id=d.subject_id AND other.kind=0
            AND other.id=%s AND other.episode_id<>e.id AND other.state='matched'
        JOIN source_binding b ON b.anilist_id=s.anilist_id AND b.provider=%s AND b.external_id=%s
        JOIN anime_source a ON a.id=b.source_id AND a.enabled AND a.slug=s.slug AND a.rule_name=%s
            AND (a.kind='maccms' OR (b.provider<>'dytt' AND a.kind='kazumi' AND a.rule_indexed))
        JOIN provider_cursor pc ON pc.provider=b.provider
        JOIN provider_item i ON i.provider=b.provider AND i.external_id=b.external_id AND i.status='bound'
        WHERE l.id=%s AND l.provider=%s AND l.enabled AND l.available AND l.quality='HLS'
          AND l.expires_at IS NULL AND l.asset_key IS NULL AND e.duration_seconds=%s
          AND e.sort_order=%s AND e.episode_key=%s AND s.slug=%s AND s.anilist_id=%s
          AND s.year=%s AND s.title=%s AND (pc.paused_until IS NULL OR pc.paused_until<=now())"""
        + (" FOR UPDATE OF e,l FOR SHARE OF old,s,d,other,b,a,pc,i" if lock else ""),
        (cut.subject, review.observed_chapter, review.provider, review.external, cfg["rule"],
         review.old_id, review.old_provider, entry.seconds, review.number, str(review.number),
         f"bgm-{cut.subject}", cut.anilist, cut.year, cut.title)).fetchone()
    require(row, "原线、作品或已绑定来源已变更")
    old, origin, sid, name, title, year, revision, payload, catalog, media = row
    eid = old["episode_id"]
    require(public_url(old["manifest"]) and resolver.media_path(old["manifest"]) == old["manifest"]
            and fingerprint(old["manifest"]) == review.old_hash, "旧线与复核地址不符")
    show = identity.candidate(identity.reviewed(catalog), media)
    item = provider_feed.FeedItem(review.external, title, year, revision=revision, **payload)
    require(cut.agrees(show, title, year) and item.area == "日本", "来源版本不符")
    chapters.guard(db, dict(chapter=cut.reference(review.number), indexed_episode_id=eid,
                            series=dict(anilist_id=cut.anilist)), review.number, lock=lock)
    links = _fixed_links(db, cfg, item, show, cut, lock=lock, pages={} if pages is None else pages)
    group = pair.group(links, entry) if pair else links.get(entry.position, [])
    require(len(group) == 1 and digest(group) == entry.signature, "替代集指纹不符")
    road, url = group[0]
    if dytt:
        require(road == "dyttm3u8" and urlsplit(url).hostname in online_sources.DYTT_HOSTS,
                "电影天堂播放组或媒体主机不符")
    # 全部组成段与合成清单共用路径锁。其他话占用了其中任何一段都不能切线。
    paths = [url]
    if pair:
        paths.extend(links[pos][0][1] for pos, _, _ in pair.sources)
    require(len(paths) == len(set(paths)), "组成段地址重复")
    for path in sorted(paths):
        require(public_url(path) and resolver.media_path(path) == path and urlsplit(path).path.endswith(".m3u8")
                and urlsplit(path).hostname not in resolver.unresolved_hosts(), "替代线不是固定公开清单")
        if lock:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (path,))
        require(not db.execute(resolver.Occupied.query, (path, eid, sid)).fetchone(), "替代线已被占用")
    candidates = db.execute("""SELECT lease_id,lease_until,requested_at,
            source_id=%s AND (NOT active OR last_error IS NOT NULL OR retry_at>now())
            FROM source_candidate WHERE episode_id=%s ORDER BY id""" + (" FOR SHARE" if lock else ""),
            (sid,eid)).fetchall()
    require(not any(any(r) for r in candidates), "该集正在解析、暂停或等待重试")
    label = name + " · " + road
    others = db.execute("""SELECT l.provider,l.name,l.manifest,l.id,l.enabled AND l.available,
            lower(coalesce(a.rule_name,b.provider,l.provider)),l.priority
        FROM playback_line l LEFT JOIN anime_source a ON a.id=l.provider
        LEFT JOIN source_binding b ON b.source_id=l.provider WHERE l.episode_id=%s""", (eid,)).fetchall()
    require(not any(owner == sid or key == label or
                    (lid != review.old_id and live and
                     (site == cfg["rule"].lower() or media_host(raw) == (pair.host if pair else media_host(url))))
                    for owner,key,raw,lid,live,site,_ in others), "该集已有同名或同源线路")
    priority = cfg["priority"]
    if pair:
        # 完整特别篇优先于尚未逐段核验的旧版。只设置本次新增行，不改其他线路的排序。
        priority = min([priority] + [rank-1 for _,_,_,lid,live,_,rank in others
                                    if live and lid != review.old_id])
        require(priority > 0, "没有可用的首选位置")
    return FixedLine(old, sid, revision, label, priority, origin, url)


def swap(db, browser, review, folder, *, slow=False, lines_only=False, pages=None):
    cut, entry = review.entry()
    pair = cut.pairs.get(review.number)
    require(not pair or lines_only, "多段节目只允许逐条替换")
    if lines_only:
        pages = {} if pages is None else pages
        first = fixed_line(db, review, pages=pages)
        eid, cid, revision = first.old["episode_id"], None, first.revision
        sid, old, url = first.source, first.old, first.url
    else:
        first = inspect(db, review)
        eid, cid, revision, sid, old, url = first
    # 先验播，再取写锁。任何失败都不切换。
    limits = dict(hosts=[pair.host, urlsplit(url).hostname], checksum=pair.checksum) if pair else {}
    state = webview.decode(browser, url, "HLS", cut.playback_reference(review.number), slow_retry=slow, **limits)
    require(state.get("height",0) > 0 and state.get("frames",0) >= 2
            and (not pair or state.get("checksum") == pair.checksum)
            and min(60, entry.seconds/2) < state.get("time", 0) <= state["duration"]
            and abs(state["duration"] * 1000 - entry.measured_ms) <= 1500,
            "替代片跳播或片长未通过")
    proof = dict(state, episode=review.number, mode="direct", host=urlsplit(url).hostname)
    prefix = folder / str(review.old_id)
    data = dict(review=asdict(review), episode_id=eid, old=old, candidate=cid, revision=revision,
                evidence=proof, replacement=sid, expected=fingerprint(url))
    before = receipt(prefix.with_suffix(".before.json"), data)
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='3s'; SET LOCAL statement_timeout='12s'")
        current = (fixed_line(db, review, lock=True, pages=pages) if lines_only
                   else inspect(db, review, lock=True))
        require(current == first, "验播期间旧线路或候选已变化")
        cur = db.execute("UPDATE playback_line l SET enabled=false WHERE id=%s AND to_jsonb(l)=%s",
                         (review.old_id,Jsonb(old)))
        require(cur.rowcount == 1, "旧线已变更")
        if lines_only:
            # 仅插入。任何名称冲突都中止本条事务，不覆盖、改绑或触发整部重新采集。
            row = db.execute("""INSERT INTO playback_line AS l
                    (episode_id,provider,name,priority,manifest,quality,origin)
                VALUES (%s,%s,%s,%s,%s,'HLS',%s) RETURNING to_jsonb(l)""",
                (eid,sid,first.name,first.priority,url,first.origin)).fetchone()
            require(row and db.execute("SELECT 1 FROM playable_line WHERE id=%s",
                                        (row[0]["id"],)).fetchone(), "替代线没有进入可播视图")
            after = receipt(prefix.with_suffix(".after.json"), dict(before=before, new=row[0]))
            return row[0]["id"], after
        task = resolver.claim(db, eid, candidate_id=cid)
        require(task and task.id == cid and task.revision == revision and task.cfg["id"] == sid,
                "指定候选暂时不能领取")
        require(cut.check(task.cfg, task.episode, proof) == entry.seconds, "验播记录与分集不符")
        road, link = task.episode["links"][0]
        require(link == url, "替代线已变化")
        line = dict(name=task.cfg["name"]+" · "+road, manifest=url, quality="HLS",
                    origin=task.cfg["series"]["homepage"])
        episode = dict(task.episode, lines=[line], duration=entry.seconds)
        require(resolver.finish(db, task, episode, dict(proof, road=road)), "替代线发布失败")
        new = db.execute("""SELECT to_jsonb(l) FROM playback_line l JOIN playable_line p USING(id)
                            WHERE l.provider=%s AND l.episode_id=%s AND l.manifest=%s""",
                         (sid, eid, url)).fetchone()
        require(new, "替代线没有进入可播视图")
        after = receipt(prefix.with_suffix(".after.json"), dict(before=before, new=new[0]))
    return new[0]["id"], after


def _rollback_pair(path, checksum):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == checksum, "切换回执摘要不符")
    after = json.loads(raw)
    require(path.name.endswith(".after.json"), "回执名错误")
    prev = path.with_name(path.name.removesuffix(".after.json")+".before.json").read_bytes()
    require(sha256(prev).hexdigest() == after["before"], "切换前的快照不符")
    old, new = json.loads(prev)["old"], after["new"]
    require(old["episode_id"] == new["episode_id"] and old["id"] != new["id"]
            and all(l["enabled"] and l["available"] for l in (old,new)), "回执关联不符")
    return old, new


def check_rollback(db, path, checksum):
    """在同一条只读查询内核对回执和当前状态。真正回滚时仍在写锁内重新检查。"""
    old, new = _rollback_pair(path, checksum)
    valid = db.execute("""SELECT 1 FROM episode e
        JOIN playback_line prior ON prior.episode_id=e.id AND prior.id=%s
        JOIN anime_source a ON a.id=prior.provider AND a.enabled
        JOIN playback_line current_line ON current_line.episode_id=e.id AND current_line.id=%s
        JOIN playable_line live ON live.id=current_line.id
        JOIN anime_source b ON b.id=current_line.provider AND b.enabled
        WHERE e.id=%s AND e.published AND prior.available
          AND (prior.expires_at IS NULL OR prior.expires_at>now())
          AND to_jsonb(prior)=%s AND to_jsonb(current_line)=%s""",
        (old["id"], new["id"], old["episode_id"], Jsonb(dict(old, enabled=False)), Jsonb(new)))
    require(valid.fetchone(), "回滚条件已改变，请重新核对回执和线上记录")


def rollback(db, path, checksum):
    old, new = _rollback_pair(path, checksum)
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='3s'; SET LOCAL statement_timeout='12s'")
        require(db.execute("SELECT 1 FROM episode WHERE id=%s AND published FOR UPDATE",
                           (old["episode_id"],)).fetchone(), "分集状态已改变")
        for line, enabled in ((new,False),(old,True)):
            # 必须逐字段匹配切换后的记录，拒绝覆盖期间的手工改动或新的修复。
            changed = db.execute("""UPDATE playback_line l SET enabled=%s
                 WHERE id=%s AND to_jsonb(l)=%s AND EXISTS
                 (SELECT 1 FROM anime_source a WHERE a.id=l.provider AND a.enabled)""",
                 (enabled, line["id"], Jsonb(dict(line,enabled=not enabled))))
            require(changed.rowcount == 1, "线上记录已改变，拒绝回滚")
        require(db.execute("SELECT 1 FROM playable_line WHERE id=%s", (old["id"],)).fetchone(),
                "回滚后旧线不可播")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="私有复核记录或切换回执")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", type=Path, help="提交并将每条切换前后的凭据写入新目录")
    mode.add_argument("--check-rollback", help="只读核对回滚条件，传入切换回执的 SHA-256")
    mode.add_argument("--rollback", help="逐条回滚，传入切换回执的 SHA-256")
    parser.add_argument("--slow", action="store_true", help="给冷分片更多加载时间，保持解码和跳播检查")
    parser.add_argument("--lines-only", action="store_true", help="只交换两条播放记录，不写来源、绑定或候选")
    parser.add_argument("--specials", type=Path, help="用私有快照复算组合清单，只能与 --lines-only 配合")
    args = parser.parse_args()
    with source_index.connect() as db:
        if args.check_rollback is not None:
            with db.transaction():
                db.execute("SET TRANSACTION READ ONLY")
                check_rollback(db, args.file, args.check_rollback)
            print("回滚条件核对通过，未写入")
            return
        if args.rollback is not None:
            rollback(db, args.file, args.rollback)
            return
        reviews = [Review(**r) for r in json.loads(args.file.read_bytes())]
        if args.specials:
            require(args.lines_only and all((r.provider, r.external) == SPECIALS and r.assembly
                                            for r in reviews), "特别篇只能用已复核的合并清单")
            # 仅限当前命令。禁止用这份表重新绑定整部、重置已有候选或修改目录时长。
            CUTS[SPECIALS], _ = specials(args.specials)
        require(reviews and len({r.old_id for r in reviews})==len(reviews)
                and len({(r.subject,r.number,r.provider) for r in reviews})==len(reviews),
                "复核记录为空或重复")
        pages = {}
        if not args.apply:
            for r in reviews:
                if args.lines_only:
                    fixed_line(db, r, pages=pages)
                else:
                    inspect(db, r)
            print("复核通过",len(reviews))
            return
        args.apply.mkdir(mode=0o700)
        failed = problems = 0
        with resolver.browser_session() as browser:
            for r in reviews:
                try:
                    print("切换",r.number,r.old_id,*swap(db,browser,r,args.apply,slow=args.slow,
                          lines_only=args.lines_only, pages=pages),flush=True)
                except webview.Blocked:
                    raise
                except ValueError as exc:
                    reason = str(exc) if "://" not in str(exc) else "媒体校验失败"
                    print("保留",r.number,r.old_id,reason,flush=True)
                    failed += 1
                    problems += 1
                    if failed >= 2:
                        raise
                else:
                    failed = 0
                time.sleep(2)
        require(not problems, f"有 {problems} 条复核未通过")


if __name__ == "__main__":
    main()
