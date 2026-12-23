"""只消费已绑定分集。网络和浏览器工作在领取与发布两个短事务之间进行。"""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
import os
import re
from threading import Lock
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

import kazumi
from public_net import public_network
import webview
import worker


# 旧线路可能早于 source_binding。优先按站点计数，再回退到旧规则名或来源 ID。
ELIGIBLE = """
    FROM source_candidate c
    JOIN anime_source a ON a.id=c.source_id AND a.enabled
    JOIN source_binding b ON b.source_id=c.source_id
    JOIN provider_cursor p ON p.provider=b.provider
    JOIN episode e ON e.id=c.episode_id AND e.published
    JOIN series s ON s.id=e.series_id AND s.published AND s.slug=a.slug
                 AND s.country_code='JP' AND s.anilist_id=b.anilist_id
    LEFT JOIN directory_title d ON d.slug=s.slug
    CROSS JOIN LATERAL (
        SELECT count(DISTINCT owner) FILTER (WHERE live) AS total,
            bool_or(own AND (NOT enabled OR (live AND NOT expiring))) AS skip,
            bool_or(own AND live AND expiring) AS refresh
        FROM (
            SELECT lower(coalesce(lb.provider,la.rule_name,l.provider,l.name)) AS owner,
                (l.provider=a.id OR lower(coalesce(lb.provider,la.rule_name))=b.provider) AS own,
                l.enabled, l.enabled AND l.available AND
                    (l.expires_at IS NULL OR l.expires_at>now()) AS live,
                coalesce(l.expires_at<=now()+interval '15 minutes',false) AS expiring
            FROM playback_line l
            LEFT JOIN source_binding lb ON lb.source_id=l.provider
            LEFT JOIN anime_source la ON la.id=l.provider
            WHERE l.episode_id=e.id
        ) existing
    ) lines
    WHERE c.active AND c.retry_at<=now()
      AND (p.paused_until IS NULL OR p.paused_until<=now()
           OR p.last_error IN ('SSLError','SSLCertVerificationError'))
      AND NOT coalesce(lines.skip,false) AND (lines.total<2 OR lines.refresh)
      AND e.episode_key ~ '^[1-9][0-9]{0,5}$'
"""
FREE = """
    AND NOT EXISTS (SELECT 1 FROM source_candidate busy
        WHERE busy.active AND busy.episode_id=e.id AND busy.lease_until>now())
"""
DEMAND = " AND c.requested_at IS NOT NULL AND lines.total=0 "
BACKGROUND = """ AND c.requested_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM source_candidate queued WHERE queued.active AND queued.episode_id=e.id
        AND queued.requested_at IS NOT NULL AND queued.retry_at<=now()) """
MEDIA_ERRORS = ("跨站播放或视频解码失败", "视频解码或跳转超时")
SOURCE_ERRORS = (*MEDIA_ERRORS, "WebView 播放页加载失败", "未发现公开媒体", "媒体域名暂停验播")
# 这些结论只对本来源当前这一集有效。目录修订入口后会立即重置该候选的退避。
EPISODE_ERRORS = ("视频时长不符", "与已有来源重复，未找到可用的独立线路",
                  "媒体地址已用于另一集或另一线路", "同集媒体地址重复",
                  "临时线路已过期或即将过期", "临时线路缺少有效的到期时间")


class Health:
    """进程内共享选源统计。仅目录 TLS 异常不阻塞独立 CDN，HTTP 拒绝仍由整源退避处理。"""
    def __init__(self):
        self.lock = Lock()
        self.rates = None
        self.excluded = {s.lower().rstrip(".") for s in
                         re.split(r"[,\s]+", os.getenv("IANIME_EXCLUDE_MEDIA_HOSTS", "")) if s}
        self.failures = {}
        self.next_cleanup = 0

    def snapshot(self, db):
        with self.lock:
            if self.rates is None:
                # 只在进程首次领取时聚合。时长、重复地址、运营开关等不计作网络故障。
                rows = db.execute("""SELECT b.provider,count(*) FILTER (WHERE c.last_error IS NULL),count(*)
                    FROM source_candidate c JOIN source_binding b ON b.source_id=c.source_id
                    WHERE c.active AND ((c.resolved_at IS NOT NULL AND c.last_error IS NULL)
                        OR c.last_error=ANY(%s)) GROUP BY b.provider""", (list(SOURCE_ERRORS),))
                self.rates = {provider: (good+1)/(total+2) for provider, good, total in rows}
            return self.rates.copy()

    def allow_media(self, url):
        host = (urlsplit(url).hostname or "").rstrip(".")
        if host in self.excluded:
            return False
        with self.lock:
            failures = self.failures.get(host, {})
            return len(failures) < 3 or max(failures.values()) <= time.monotonic()-900

    def record(self, task, report, published, result):
        with self.lock:
            # 越近的真实播放结果权重越大，避免历史大样本让刚恢复的站点长时间排在末尾。
            if self.rates is not None and (published or result in SOURCE_ERRORS):
                old = self.rates.get(task.provider, .5)
                self.rates[task.provider] = old * .9 + int(published) * .1
            now = time.monotonic()
            if now >= self.next_cleanup:
                self.failures = {host: samples for host, samples in self.failures.items()
                                 if max(samples.values()) > now-900}
                self.next_cleanup = now+900
            for trace in report:
                for host, error in trace.get("failed_media", ()):
                    if not host or error not in MEDIA_ERRORS:
                        continue
                    # 镜像站可能共用一个 CDN。只统计不同分集，跨域失败和超时连续出现才暂停。
                    host = host.rstrip(".")
                    samples = self.failures.get(host, {})
                    samples = {eid: t for eid, t in samples.items() if t > now-900}
                    samples[task.cfg["indexed_episode_id"]] = now
                    self.failures[host] = samples
                if trace.get("host") and "frames" in trace:
                    self.failures.pop(trace["host"].rstrip("."), None)


@dataclass
class Task:
    id: int
    revision: str
    lease: str
    provider: str
    cfg: dict
    episode: dict
    rule: dict


def pending(db, demand, rates=None):
    if demand:
        # 运营暂停、来源退避或旧任务已补线时，释放 API 的有限排队名额。
        db.execute("""UPDATE source_candidate q SET requested_at=NULL
            WHERE q.active AND q.requested_at IS NOT NULL AND (q.lease_until IS NULL OR q.lease_until<=now())
              AND NOT EXISTS (SELECT 1 """ + ELIGIBLE + DEMAND + " AND c.id=q.id)")
        rows = db.execute("SELECT e.id " + ELIGIBLE + DEMAND + FREE + """
            GROUP BY e.id ORDER BY min(c.requested_at),e.id LIMIT 32""")
    else:
        # 每四集一组，优先有健康来源的分集。低成功率站仍能轮到，长番也不会独占队列。
        rows = db.execute("SELECT e.id " + ELIGIBLE + FREE + BACKGROUND + """
            GROUP BY e.id,d.position,lines.total
            ORDER BY bool_or(coalesce(lines.refresh,false)) DESC, min(c.attempts),
                (e.sort_order-1)/4, max(coalesce((%s::jsonb->>b.provider)::float8,0.5))<0.25,
                e.sort_order,lines.total,d.position NULLS LAST,e.id LIMIT 256""", (Jsonb(rates or {}),))
    return [row[0] for row in rows]


def claim(db, eid, demand=False, rates=None):
    with db.transaction():
        # 多个进程也只能给同集发一张租约。先锁分集，再用新快照检查其他来源的租约。
        if not db.execute("SELECT id FROM episode WHERE id=%s FOR UPDATE SKIP LOCKED", (eid,)).fetchone():
            return None
        row = db.execute("""
            SELECT c.id,c.revision,c.descriptor,b.provider,a.id,a.name,a.kind,
                   s.slug,s.anilist_id,s.homepage,e.episode_key,e.title,e.duration_seconds
            """ + ELIGIBLE + FREE + (DEMAND if demand else BACKGROUND) + """
              AND c.episode_id=%s
            ORDER BY coalesce(lines.refresh,false) DESC, coalesce(c.last_error=ANY(%s),false),
                coalesce((%s::jsonb->>b.provider)::float8,0.5) DESC, c.attempts,
                (c.descriptor->>'priority')::int, c.id
            LIMIT 1 FOR UPDATE OF c SKIP LOCKED""", (eid, list(EPISODE_ERRORS), Jsonb(rates or {}))).fetchone()
        if not row:
            return None
        cid, revision, desc, provider, sid, name, kind, slug, aid, home, key, title, duration = row
        lease = uuid4().hex
        db.execute("""UPDATE source_candidate SET lease_id=%s, lease_until=now()+interval '10 minutes'
            WHERE id=%s""", (lease, cid))
        cfg = {"id": sid, "name": name, "kind": kind, "indexed_episode_id": eid,
               "series": {"slug": slug, "anilist_id": aid, "homepage": home},
               "target_lines": 2, "max_episode": int(key), "priority": desc.get("priority", 100),
               "site_hosts": desc.get("hosts", [])}
        episode = {"number": int(key), "title": title, "duration": duration, "links": desc["links"]}
        rule = desc.get("rule", {})
        if rule.get("baseURL"):
            # 分类页提供站点名单，CDN 未知。只从已限定站点的播放器观察实际媒体请求。
            rule = {**rule, "useWebview": True}
            cfg["max_age_minutes"] = 1440
        return Task(cid, revision, lease, provider, cfg, episode, rule)


class Occupied:
    """预检帮助 resolve 改试其他道路。发布时再在路径锁内检查，覆盖并发写入。"""
    def __init__(self, db, cfg):
        self.db = db
        self.cfg = cfg

    def __contains__(self, url):
        return self.db.execute("""
            SELECT 1 FROM playback_line
            WHERE split_part(split_part(manifest,'?',1),'#',1)=%s
              AND (episode_id<>%s OR provider IS DISTINCT FROM %s) LIMIT 1""",
            (media_path(url), self.cfg["indexed_episode_id"], self.cfg["id"])).fetchone() is not None


def media_path(url):
    return url.split("#", 1)[0].split("?", 1)[0]


def expiry(cfg, manifest):
    query = parse_qs(urlsplit(manifest).query, keep_blank_values=True)
    if query:
        cfg["max_age_minutes"] = 1440
        dates = [key for key in query if key.lower() in {"expire", "expires", "exp", "deadline"}
                 and any(re.fullmatch(r"[0-9]{10}", v) for v in query[key])]
        if dates:
            cfg["expiry_param"] = min(dates, key=lambda key: min(query[key]))


def finish(db, task, ep, evidence):
    cfg = task.cfg
    with db.transaction():
        current = db.execute("SELECT 1 " + ELIGIBLE + """
            AND c.id=%s AND c.revision=%s AND c.lease_id=%s AND c.lease_until>now()
            AND c.source_id=%s AND c.episode_id=%s AND b.provider=%s
            FOR UPDATE OF a,e,c""", (task.id, task.revision, task.lease, cfg["id"],
                                      cfg["indexed_episode_id"], task.provider)).fetchone()
        if not current:
            db.execute("""UPDATE source_candidate SET lease_until=NULL,lease_id=NULL
                WHERE id=%s AND lease_id=%s""", (task.id, task.lease))
            return False
        url = ep["lines"][0]["manifest"]
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (media_path(url),))
        if url in Occupied(db, cfg):
            raise ValueError("媒体地址已用于另一集或另一线路")
        expiry(cfg, url)
        if not worker.publish_verified(db, cfg, ep, evidence):
            raise ValueError("来源已暂停")
        db.execute("""UPDATE source_candidate SET resolved_at=now(),attempts=0,last_error=NULL,
            retry_at=now()+interval '2 minutes',lease_until=NULL,lease_id=NULL WHERE id=%s""", (task.id,))
        db.execute("""UPDATE source_candidate SET requested_at=NULL
            WHERE episode_id=%s AND requested_at IS NOT NULL""", (cfg["indexed_episode_id"],))
    return True


def failed(db, task, exc):
    message = worker.reason(exc)
    blocked = isinstance(exc, webview.Blocked) or re.fullmatch(r"来源 HTTP (401|403|429|503)", message)
    minimum = 60 if blocked or message in EPISODE_ERRORS else 0
    with db.transaction():
        if blocked:
            db.execute("""UPDATE provider_cursor SET paused_until=greatest(paused_until,now()+interval '1 hour'),
                last_error=%s WHERE provider=%s""", (message, task.provider))
        db.execute("""UPDATE source_candidate SET attempts=attempts+1,last_error=%s,
            requested_at=NULL,lease_until=NULL,lease_id=NULL,
            retry_at=now()+interval '1 minute'*greatest(%s,5*(1<<least(attempts,6)))
            WHERE id=%s AND lease_id=%s AND revision=%s""",
            (message, minimum, task.id, task.lease, task.revision))


def process(db, browser, task, health=None):
    report = []
    health = health or Health()
    expired = None

    def allow_media(url):
        nonlocal expired
        # 在解码前复用发布时的签名有效期检查，过期链接不占解码次数，继续试其他入口。
        if "?" in url:
            cfg = {}
            expiry(cfg, url)
            if cfg.get("expiry_param"):
                try:
                    worker.line_expiry(cfg, url)
                except ValueError as exc:
                    expired = exc
                    return False
        return health.allow_media(url)

    try:
        ep, = webview.resolve(browser, task.cfg, task.rule, [task.episode], report,
                              Occupied(db, task.cfg), episode_number=task.episode["number"],
                              allow_media=allow_media)
        published = finish(db, task, ep, report[-1])
        result = "已发布" if published else "租约或分集状态已变更"
    except Exception as exc:
        if expired and type(exc) is ValueError and str(exc) == "媒体域名暂停验播":
            exc = expired
        failed(db, task, exc)
        result = worker.reason(exc)
        published = False
    health.record(task, report, published, result)
    print(task.cfg["id"], task.episode["number"], result, flush=True)
    return published


class Queue:
    def __init__(self, demand, health=None):
        self.demand = demand
        self.health = health or Health()
        self.ids = deque()
        self.lock = Lock()
        self.empty_until = 0

    def take(self, db):
        rates = self.health.snapshot(db)
        loaded = False
        while True:
            with self.lock:
                if not self.ids:
                    if loaded or time.monotonic() < self.empty_until:
                        return None
                    self.ids.extend(pending(db, self.demand, rates))
                    loaded = True
                    if not self.ids:
                        # 空批次只在后台线程间短暂共享，独立点播队列不等待。
                        if not self.demand:
                            self.empty_until = time.monotonic()+3
                        return None
                eid = self.ids.popleft()
            # PostgreSQL 分集锁负责互斥，其他线程可同时领取不同分集。
            task = claim(db, eid, self.demand, rates)
            if task:
                return task


@contextmanager
def browser_session():
    with public_network(ikun_segments=True) as (proxy, browser_proxy):
        token = kazumi.site_proxy.set(proxy)
        try:
            with webview.browser_session(browser_proxy) as browser:
                yield browser
        finally:
            kazumi.site_proxy.reset(token)


def run(queue, limit=None):
    count = 0
    while limit is None or count < limit:
        try:
            with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=6) as db, \
                    browser_session() as browser:
                while limit is None or count < limit:
                    if not browser.is_connected():
                        raise RuntimeError("浏览器连接中断")
                    task = queue.take(db)
                    if not task:
                        if limit is not None:
                            return
                        time.sleep(1 if queue.demand else 30)
                        continue
                    process(db, browser, task, queue.health)
                    count += 1
        except Exception as exc:
            if limit is not None:
                raise
            print("解析进程重连", worker.reason(exc), flush=True)
            time.sleep(10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--demand", action="store_true")
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()
    if args.limit < 1 or args.threads < 1:
        parser.error("批次和并发数必须为正数")
    if args.once:
        return run(Queue(args.demand), args.limit)
    if args.demand:
        return run(Queue(True))
    warm = Queue(False)
    with ThreadPoolExecutor(max_workers=args.threads+1) as pool:
        pool.submit(run, Queue(True, warm.health))
        for _ in range(args.threads):
            pool.submit(run, warm)


if __name__ == "__main__":
    main()
