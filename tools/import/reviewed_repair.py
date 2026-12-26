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
from chapter_editions import CUTS, digest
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

    def entry(self):
        cut = CUTS.get((self.provider, self.external))
        item = cut.entries.get(self.number) if cut else None
        if (not item or self.subject != cut.subject or self.chapter != item.chapter
                or self.position != item.position or self.observed_chapter == self.chapter
                or self.old_card == self.new_card or self.old_id <= 0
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


def swap(db, browser, review, folder, *, slow=False):
    cut, entry = review.entry()
    first = inspect(db, review)
    eid, cid, revision, sid, old, url = first
    # 先验播，再取写锁。任何失败都不切换。
    state = webview.decode(browser, url, "HLS", entry.seconds, slow_retry=slow)
    require(state.get("time", 0) > min(60, entry.seconds/2)
            and abs(state["duration"] * 1000 - entry.measured_ms) <= 1500,
            "替代片跳播或片长未通过")
    proof = dict(state, episode=review.number, mode="direct", host=urlsplit(url).hostname)
    prefix = folder / str(review.old_id)
    data = dict(review=asdict(review), episode_id=eid, old=old, candidate=cid, revision=revision,
                evidence=proof, replacement=sid, expected=fingerprint(url))
    before = receipt(prefix.with_suffix(".before.json"), data)
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='3s'; SET LOCAL statement_timeout='12s'")
        require(inspect(db, review, lock=True) == first, "验播期间旧线路或候选已变化")
        cur = db.execute("UPDATE playback_line SET enabled=false WHERE id=%s AND enabled AND available",
                         (review.old_id,))
        require(cur.rowcount == 1, "旧线已变更")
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


def rollback(db, path, checksum):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == checksum, "切换回执摘要不符")
    after = json.loads(raw)
    require(path.name.endswith(".after.json"), "回执名错误")
    prev = path.with_name(path.name.removesuffix(".after.json")+".before.json").read_bytes()
    require(sha256(prev).hexdigest() == after["before"], "切换前的快照不符")
    old, new = json.loads(prev)["old"], after["new"]
    require(old["episode_id"] == new["episode_id"] and old["id"] != new["id"]
            and all(l["enabled"] and l["available"] for l in (old,new)), "回执关联不符")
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
    mode.add_argument("--rollback", help="逐条回滚，传入切换回执的 SHA-256")
    parser.add_argument("--slow", action="store_true", help="给冷分片更多加载时间，保持解码和跳播检查")
    args = parser.parse_args()
    with source_index.connect() as db:
        if args.rollback:
            rollback(db, args.file, args.rollback)
            return
        reviews = [Review(**r) for r in json.loads(args.file.read_bytes())]
        require(len({r.old_id for r in reviews})==len(reviews), "重复的旧线")
        if not args.apply:
            for r in reviews:
                inspect(db, r)
            print("复核通过",len(reviews))
            return
        args.apply.mkdir(mode=0o700)
        failed = problems = 0
        with resolver.browser_session() as browser:
            for r in reviews:
                try:
                    print("切换",r.number,r.old_id,*swap(db,browser,r,args.apply,slow=args.slow),flush=True)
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
