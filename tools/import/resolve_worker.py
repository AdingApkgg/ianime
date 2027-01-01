"""只消费已绑定分集。网络和浏览器工作在领取与发布两个短事务之间进行。"""
import argparse
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import os
from pathlib import Path
import re
from threading import Lock
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

import bangumi_episodes as chapters
from chapter_editions import CUTS, TRACKS, media_host
import episode_match
import kazumi
import online_sources
from probe_pool import ProbePool
from public_net import SEGMENT_TARGETS, public_network, unresolved_hosts
import webview
import worker


CANDIDATE_MODE = Path(__file__).with_name("candidate_mode.sql").read_text()
CANDIDATES = """
    FROM source_candidate c
    JOIN anime_source a ON a.id=c.source_id AND a.enabled
    JOIN source_binding b ON b.source_id=c.source_id
    JOIN provider_cursor p ON p.provider=b.provider
    JOIN episode e ON e.id=c.episode_id AND e.published
    JOIN series s ON s.id=e.series_id AND s.published AND s.slug=a.slug
                 AND s.country_code='JP' AND s.anilist_id=b.anilist_id
    CROSS JOIN LATERAL (SELECT (""" + CANDIDATE_MODE + """) AS mode) gate
"""
READY = """
    WHERE c.active AND c.retry_at<=now() AND gate.mode IS NOT NULL
      AND (p.paused_until IS NULL OR p.paused_until<=now()
           OR p.last_error IN ('SSLError','SSLCertVerificationError'))
      AND e.episode_key ~ '^[1-9][0-9]{0,5}$'
"""
# 旧线路可能早于 source_binding。优先按站点计数，再回退到旧规则名或来源 ID。
LINE_STATE = """
    SELECT l.episode_id,l.provider AS sid,lower(coalesce(lb.provider,la.rule_name)) AS site,
        lower(coalesce(lb.provider,la.rule_name,l.provider,l.name)) AS owner,
        lower(substring(l.manifest FROM '^https://([^/:?#]+)')) AS host,
        regexp_replace(lower(coalesce(la.rule_name,lb.provider,l.provider)),'-film$','') AS origin,
        l.enabled, l.enabled AND l.available AND
            (l.expires_at IS NULL OR l.expires_at>now()) AS live,
        coalesce(l.expires_at<=now()+interval '15 minutes',false) AS expiring
    FROM playback_line l
    LEFT JOIN source_binding lb ON lb.source_id=l.provider
    LEFT JOIN anime_source la ON la.id=l.provider
"""
# 这些主机在部分网络上拒绝播放或无法加载。保留已验线路，若全部集中在这里，再补一条。
REGIONAL = ("svip.jijiplay14.com", "ukzyvod3.ukubf5.com", "play.hhuus.com", "1080p.huyall.com",
            "svip.jijiplay18.com", "v.gsuus.com")
NEEDS_BACKUP = f"""bool_and(coalesce(host IN {REGIONAL},false))
                    FILTER (WHERE live)"""
# 只对已逐话核实的备用入口放宽数量。排队、领取和提交使用同一条件。
VERIFIED_BACKUP = """(c.descriptor->'verified_backup'='true'::jsonb AND c.descriptor ? 'edition')"""
# 对单入口直链在排队和领取时都跳过冷却中的主机；多入口和 WebView 仍逐条检查。
UNPAUSED = """
    AND NOT (a.kind='maccms' AND jsonb_array_length(c.descriptor->'links')=1
        AND coalesce(rtrim(lower(split_part(c.descriptor#>>'{links,0,1}','/',3)),'.')=ANY(%s::text[]),false))
"""
# 新备线要与已播线路独立。avoid 为该集已占用的主机，* 表示整站重复，续期不受此限。
ELIGIBLE = CANDIDATES + """
    CROSS JOIN LATERAL (
        SELECT count(DISTINCT owner) FILTER (WHERE live) AS total,
            """ + NEEDS_BACKUP + """ AS needs_backup,
            bool_or((sid=a.id OR site=b.provider) AND (NOT enabled OR (live AND NOT expiring))) AS skip,
            bool_or((sid=a.id OR site=b.provider) AND live AND expiring) AS refresh,
            CASE WHEN bool_or(sid=a.id AND enabled) THEN NULL
                 WHEN bool_or(live AND origin=regexp_replace(lower(coalesce(a.rule_name,b.provider)),'-film$',''))
                    THEN '*'
                 ELSE string_agg(DISTINCT host,',') FILTER (WHERE live) END AS avoid
        FROM (""" + LINE_STATE + """ WHERE l.episode_id=e.id) existing
    ) lines
""" + READY + """
      AND NOT coalesce(lines.skip,false)
      AND (lines.total<2 OR (lines.total=2 AND (lines.needs_backup OR """ + VERIFIED_BACKUP + """))
           OR lines.refresh)
"""
FREE = """
    AND NOT EXISTS (SELECT 1 FROM source_candidate busy
        WHERE busy.active AND busy.episode_id=e.id AND busy.lease_until>now())
"""
DEMAND = " AND c.requested_at IS NOT NULL AND lines.total=0 "
BACKGROUND = """ AND c.requested_at IS NULL AND NOT EXISTS (
    SELECT 1 FROM source_candidate queued WHERE queued.active AND queued.episode_id=e.id
        AND queued.requested_at IS NOT NULL AND queued.retry_at<=now()) """
# 后台整库排程只扫一次线路表。同集多候选复用汇总，点播、领取和发布仍按单集实时复核。
BACKGROUND_BATCH = """
    WITH states AS (""" + LINE_STATE + """), lines AS (
        SELECT episode_id, count(DISTINCT owner) FILTER (WHERE live) AS total,
            """ + NEEDS_BACKUP + """ AS needs_backup,
            array_agg(sid) FILTER (WHERE NOT enabled OR (live AND NOT expiring)) AS skip_ids,
            array_agg(site) FILTER (WHERE NOT enabled OR (live AND NOT expiring)) AS skip_sites,
            array_agg(sid) FILTER (WHERE live AND expiring) AS refresh_ids,
            array_agg(site) FILTER (WHERE live AND expiring) AS refresh_sites
        FROM states GROUP BY episode_id
    ), pool AS (
        SELECT e.id,e.sort_order,d.position,c.attempts,b.provider,coalesce(lines.total,0) AS total,
            coalesce(lines.needs_backup,false) OR
                coalesce(lines.total=2 AND """ + VERIFIED_BACKUP + """,false) AS needs_backup,
            coalesce(a.id=ANY(lines.refresh_ids) OR b.provider=ANY(lines.refresh_sites),false) AS refresh
        """ + CANDIDATES + """
        LEFT JOIN directory_title d ON d.slug=s.slug
        LEFT JOIN lines ON lines.episode_id=e.id
        """ + READY + FREE + BACKGROUND + UNPAUSED + """
        AND NOT coalesce(a.id=ANY(lines.skip_ids) OR b.provider=ANY(lines.skip_sites),false)
    )
    SELECT id FROM pool WHERE total<2 OR (total=2 AND needs_backup) OR refresh
    GROUP BY id,sort_order,position,total
    ORDER BY bool_or(refresh) DESC, min(attempts), bool_or(needs_backup) DESC,
        (sort_order-1)/4 + CASE WHEN max(coalesce((%s::jsonb->>provider)::float8,0.5))<0.25
            THEN 3 ELSE 0 END,
        sort_order,total,position NULLS LAST,id LIMIT 768
"""
MEDIA_ERRORS = ("跨站播放或视频解码失败", "视频解码或跳转超时")
SOURCE_ERRORS = (*MEDIA_ERRORS, "WebView 播放页加载失败", "未发现公开媒体")
# 这些结论只对本来源当前这一集有效。目录修订入口后会立即重置该候选的退避。
EPISODE_ERRORS = ("视频时长不符", "分集编号待复核", "与已有来源重复，未找到可用的独立线路",
                  "与已有线路共用来源或媒体主机",
                  "媒体地址已用于另一集或另一线路", "同集媒体地址重复",
                  "临时线路已过期或即将过期", "临时线路缺少有效的到期时间")


class Health:
    """进程内共享选源统计。仅目录 TLS 异常不阻塞独立 CDN，HTTP 拒绝仍由整源退避处理。"""
    def __init__(self):
        self.lock = Lock()
        self.rates = None
        self.latency = {}
        self.excluded = {s.lower().rstrip(".") for s in
                         re.split(r"[,\s]+", os.getenv("IANIME_EXCLUDE_MEDIA_HOSTS", "")) if s}
        self.failures = {}
        self.inflight = Counter()
        self.busy_media = Counter()
        self.preferred = {}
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

    @contextmanager
    def probing(self, provider, links=(), *, demand=False):
        # 魔都和电影天堂的长篇集中在同一主机。已有两集并行解码时，后台优先领别站。
        # 只影响下次领单，不占着租约等限流，也不阻断用户点播。
        host = None
        if provider in {"modu", "dytt"} and len(links) == 1:
            host = (urlsplit(links[0][1]).hostname or "").rstrip(".")
        with self.lock:
            # 多个线程可能在上一批查询结果中同时领到同一主机，入场时再原子检查。
            admitted = demand or not host or self.busy_media[host] < 2
            if admitted:
                self.inflight[provider] += 1
                if host:
                    self.busy_media[host] += 1
        if not admitted:
            yield False
            return
        try:
            yield True
        finally:
            with self.lock:
                self.inflight[provider] -= 1
                if not self.inflight[provider]:
                    del self.inflight[provider]
                if host:
                    self.busy_media[host] -= 1
                    if not self.busy_media[host]:
                        del self.busy_media[host]

    def background_rates(self, rates):
        # 只给后台排序。同样成功率时优先近期更快的站点，过期样本不妨碍恢复。
        # 保留健康站的下界，不让大量快速失败的请求挤走慢站。没有其他来源时仍可验播。
        adjusted = rates.copy()
        now = time.monotonic()
        with self.lock:
            for provider in self.inflight.keys() | self.latency.keys():
                rate = rates.get(provider, .5)
                floor = .25 if rate >= .25 else 0
                samples, seconds, updated = self.latency.get(provider, (0, 0, 0))
                cost = 1
                if samples >= 4 and now - updated < 600:
                    cost = min(3, max(1, seconds / 6))
                adjusted[provider] = floor + (rate-floor)/((self.inflight[provider]+1)*cost)
        return adjusted

    def prepare(self, task):
        # 只复用同一绑定上次成功的入口名。页面、媒体、解码结果都不能跨集复用。
        with self.lock:
            preferred = self.preferred.get(task.cfg["id"])
        roads = {}
        for road, link in task.episode["links"]:
            roads.setdefault(road, set()).add(link)
        unique = {}
        for road, links in roads.items():
            # 与 webview.resolve 一致，同名多地址存在歧义，不能先去重后误选其中一条。
            if len(links) == 1:
                unique.setdefault(next(iter(links)), road)
        # 同一地址始终沿用首个名称，避免复验时换别名触发线路唯一约束。
        ordered = [[road, link] for link, road in unique.items()]
        ordered.sort(key=lambda pair: pair[0] != preferred)
        return {**task.episode, "links": ordered}

    def allow_media(self, url):
        host = (urlsplit(url).hostname or "").rstrip(".")
        if host in self.excluded or host in unresolved_hosts():
            return False
        with self.lock:
            failures = self.failures.get(host, {})
            return len(failures) < 3 or max(failures.values()) <= time.monotonic()-900

    def paused_hosts(self, *, background=False):
        # 在领取前避开已暂停的单条直链。多入口与动态页面仍逐条交给 resolve 判断。
        with self.lock:
            threshold = time.monotonic()-900
            busy = {h for h, n in self.busy_media.items() if n >= 2} if background else set()
            return busy | self.excluded | unresolved_hosts() | {
                host for host, failures in self.failures.items()
                if len(failures) >= 3 and max(failures.values()) > threshold}

    def record(self, task, report, published, result, *, elapsed=None):
        with self.lock:
            now = time.monotonic()
            # 越近的真实播放结果权重越大，避免历史大样本让刚恢复的站点长时间排在末尾。
            unavailable = unresolved_hosts()
            dns_failure = any(host in unavailable for trace in report for host, _ in trace.get("failed_media", ()))
            if self.rates is not None and (published or (result in SOURCE_ERRORS and not dns_failure)):
                old = self.rates.get(task.provider, .5)
                self.rates[task.provider] = old * .9 + int(published) * .1
                if elapsed is not None and elapsed > 0:
                    count, mean, updated = self.latency.get(task.provider, (0, 0, 0))
                    # 单次超长超时不代表后续整站耗时。窗口重新开始时也重新积累样本。
                    count = min(8, count + 1) if now - updated < 600 else 1
                    mean += (min(36, elapsed) - mean) / count
                    self.latency[task.provider] = (count, mean, now)
            if published and report and report[-1].get("road"):
                self.preferred[task.cfg["id"]] = report[-1]["road"]
            if now >= self.next_cleanup:
                self.failures = {host: samples for host, samples in self.failures.items()
                                 if max(samples.values()) > now-900}
                self.next_cleanup = now+900
            for trace in report:
                for host, error in trace.get("failed_media", ()):
                    if not host or host in unavailable or error not in MEDIA_ERRORS:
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
    avoid: str | None = None


def pending(db, demand, rates=None, *, paused_hosts=()):
    if demand:
        # 运营暂停、来源退避或旧任务已补线时，释放 API 的有限排队名额。
        db.execute("""UPDATE source_candidate q SET requested_at=NULL
            WHERE q.active AND q.requested_at IS NOT NULL AND (q.lease_until IS NULL OR q.lease_until<=now())
              AND NOT EXISTS (SELECT 1 """ + ELIGIBLE + DEMAND + " AND c.id=q.id)")
        rows = db.execute("SELECT e.id " + ELIGIBLE + DEMAND + FREE + """
            GROUP BY e.id ORDER BY min(c.requested_at),e.id LIMIT 32""")
    else:
        # 每四集一组，仅剩低成功率来源的分集推迟三组，保留长尾的复验机会。
        # 整库排队会扫描大部分候选。只在本次后台读事务避免逐行嵌套循环，
        # 不改变点播、单集领取与外层事务的查询计划。
        params = (list(paused_hosts), Jsonb(rates or {}))
        if db.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
            with db.transaction():
                # 单核容器的 /dev/shm 只有 64 MiB。大目录的并行哈希会耗尽共享内存。
                db.execute("SET LOCAL max_parallel_workers_per_gather=0")
                db.execute("SET LOCAL enable_nestloop=off")
                db.execute("SET LOCAL jit=off")
                db.execute("SET LOCAL work_mem='32MB'")
                rows = db.execute(BACKGROUND_BATCH, params)
        else:
            rows = db.execute(BACKGROUND_BATCH, params)
    return [row[0] for row in rows]


def slow_probe(provider, last_error, kind, link_count, demand):
    # 魔都和电影天堂的冷清单、首个分片合计可能超过 14 秒。点播和多线路仍用短预算。
    if demand or kind != "maccms" or link_count != 1:
        return False
    if last_error is None:
        return provider in {"dytt", "modu"}
    return last_error in MEDIA_ERRORS and provider in {"dytt", "modu", "lzizy", "ryzy", "chang"}


def claim(db, eid, demand=False, rates=None, *, paused_hosts=(), candidate_id=None):
    with db.transaction():
        # 多个进程也只能给同集发一张租约。先锁分集，再用新快照检查其他来源的租约。
        if not db.execute("SELECT id FROM episode WHERE id=%s FOR UPDATE SKIP LOCKED", (eid,)).fetchone():
            return None
        lease = uuid4().hex
        # 同一个绑定已有多集时长偏差时优先试别站。可播记录能抵消惩罚，
        # 单一候选、续期和后续重试仍有机会，不改变任何分集校验或发布条件。
        row = db.execute("""WITH chosen AS (
            SELECT c.id,c.revision,c.descriptor,b.provider,a.id AS sid,a.name,a.kind,
                   s.slug,s.anilist_id,s.homepage,e.episode_key,e.title,e.duration_seconds,lines.avoid,b.external_id,
                   c.last_error
            """ + ELIGIBLE + FREE + (DEMAND if demand else BACKGROUND + UNPAUSED) + """
              AND c.episode_id=%s AND (%s::bigint IS NULL OR c.id=%s)
            ORDER BY coalesce(lines.refresh,false) DESC, coalesce(lines.avoid='*',false),
                CASE WHEN a.kind='maccms' AND jsonb_array_length(c.descriptor->'links')=1 THEN
                    coalesce(lower(substring(c.descriptor#>>'{links,0,1}' FROM '^https://([^/:?#]+)'))
                             =ANY(%s::text[]),false) ELSE false END,
                coalesce(c.last_error=ANY(%s),false),
                EXISTS (SELECT 1 FROM source_candidate bad
                    WHERE bad.source_id=c.source_id AND bad.active AND bad.episode_id<>c.episode_id
                    AND bad.last_error='视频时长不符' OFFSET 1)
                AND NOT EXISTS (SELECT 1 FROM source_candidate good
                    WHERE good.source_id=c.source_id AND good.active AND good.resolved_at IS NOT NULL
                    AND good.last_error IS NULL),
                coalesce((%s::jsonb->>b.provider)::float8,0.5) DESC, c.attempts,
                (c.descriptor->>'priority')::int, c.id
            LIMIT 1 FOR UPDATE OF c SKIP LOCKED
        )
        UPDATE source_candidate AS target SET lease_id=%s,lease_until=now()+interval '10 minutes'
        FROM chosen WHERE target.id=chosen.id RETURNING chosen.*""",
            (*(() if demand else (list(paused_hosts),)), eid, candidate_id, candidate_id,
             list(paused_hosts if demand else REGIONAL), list(EPISODE_ERRORS), Jsonb(rates or {}), lease)).fetchone()
        if not row:
            return None
        (cid, revision, desc, provider, sid, name, kind, slug, aid, home, key, title, duration, avoid,
         external, last_error) = row
        cfg = {"id": sid, "name": name, "kind": kind, "indexed_episode_id": eid,
               "binding": (provider,external),
               "series": {"slug": slug, "anilist_id": aid, "homepage": home},
               "target_lines": 2, "max_episode": int(key), "priority": desc.get("priority", 100),
               "site_hosts": desc.get("hosts", [])}
        episode = {"number": int(key), "title": title, "duration": duration, "links": desc["links"]}
        if slow_probe(provider, last_error, kind, len(desc["links"]), demand):
            cfg["slow_retry"] = True
        if "chapter" in desc:
            cfg["chapter"] = desc["chapter"]
            cfg["source_title"] = desc.get("source_title")
            cfg["source_numbers"] = desc.get("source_numbers",{})
            if desc.get("archive_page"):
                cfg["archive_page"] = True
                cfg["single_format"] = desc.get("single_format")
            if "edition" in desc:
                cfg["edition"] = desc["edition"]
        rule = desc.get("rule", {})
        if rule.get("baseURL"):
            # 分类页提供站点名单，CDN 未知。只从已限定站点的播放器观察实际媒体请求。
            rule = {**rule, "useWebview": True}
            cfg["max_age_minutes"] = 1440
        return Task(cid, revision, lease, provider, cfg, episode, rule, occupied_hosts(db, eid, avoid))


def occupied_hosts(db, eid, avoid):
    if avoid and "anime.saop.cc" in avoid.split(","):
        # 索引可能共用站内入口，只有已固定清单和分片主机的短篇可按上游去重。
        rows = db.execute("SELECT manifest FROM playable_line WHERE episode_id=%s", (eid,))
        return ",".join(sorted({media_host(url) or "" for url, in rows}))
    return avoid


def same_media_host(avoid, url):
    """不同的清单主机仍可能把所有分片交给同一台服务器。"""
    if not avoid:
        return False
    if avoid == "*":
        return True
    host = media_host(url)
    hosts = avoid.split(",")
    target = SEGMENT_TARGETS.get(host)
    return host in hosts or bool(target and any(SEGMENT_TARGETS.get(h) == target for h in hosts))


class Occupied:
    """预检帮助 resolve 改试其他道路。发布时再在路径锁内检查，覆盖并发写入。"""
    query = """
        SELECT 1 FROM playback_line
        WHERE split_part(split_part(manifest,'?',1),'#',1)=%s
          AND (episode_id<>%s OR provider IS DISTINCT FROM %s) LIMIT 1"""

    def __init__(self, db, cfg):
        self.db = db
        self.cfg = cfg

    def __contains__(self, url):
        return self.db.execute(self.query,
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


def age_duplicates(db, task):
    """同一真实上游不能借 AGE 变成第二条线。手工停用的上游也不能换入口重新发布。"""
    rows = db.execute("""SELECT lower(coalesce(b.provider,a.rule_name,l.provider)),l.name
        FROM playback_line l LEFT JOIN anime_source a ON a.id=l.provider
        LEFT JOIN source_binding b ON b.source_id=l.provider
        WHERE l.episode_id=%s AND l.provider<>%s
          AND (NOT l.enabled OR (l.available AND (l.expires_at IS NULL OR l.expires_at>now())))""",
        (task.cfg["indexed_episode_id"],task.cfg["id"]))
    return {online_sources.AGE_OWNER.get(name.removeprefix("AGE · "),"age")
            if provider=="age" else provider.removesuffix("-film") for provider,name in rows}


def renewal_name(db, cfg, lines):
    """无版本凭据的旧临时线只能换签。保留原行，禁止换主机、改媒体参数或发布多条。"""
    def identity(url):
        query = parse_qs(urlsplit(url).query, keep_blank_values=True)
        volatile = {"expire", "expires", "exp", "deadline", "signature", "sign", "token"}
        return media_path(url), {k:v for k,v in query.items() if k.lower() not in volatile}

    rows = db.execute("""SELECT name, manifest, quality, enabled AND available AND expires_at IS NOT NULL
        FROM playback_line WHERE episode_id=%s AND provider=%s FOR UPDATE""",
        (cfg["indexed_episode_id"], cfg["id"])).fetchall()
    if (len(lines)!=1 or len(rows)!=1 or not rows[0][3] or rows[0][2]!=lines[0]["quality"]
            or identity(rows[0][1])!=identity(lines[0]["manifest"])
            or not worker.line_expiry(cfg, lines[0]["manifest"])):
        raise ValueError("分集编号待复核")
    return rows[0][0]


def finish(db, task, ep, evidence):
    cfg = task.cfg
    with db.transaction():
        current = db.execute("SELECT lines.avoid,gate.mode,b.external_id " + ELIGIBLE + """
            AND c.id=%s AND c.revision=%s AND c.lease_id=%s AND c.lease_until>now()
            AND c.source_id=%s AND c.episode_id=%s AND b.provider=%s
            FOR UPDATE OF a,e,c FOR SHARE OF b""", (task.id, task.revision, task.lease, cfg["id"],
                                      cfg["indexed_episode_id"], task.provider)).fetchone()
        if not current:
            db.execute("""UPDATE source_candidate SET lease_until=NULL,lease_id=NULL
                WHERE id=%s AND lease_id=%s""", (task.id, task.lease))
            return False
        if cfg.get("binding") != (task.provider, current[2]):
            raise ValueError("分集编号待复核")
        chapters.guard(db,cfg,task.episode["number"],lock=True)
        number = task.episode["number"]
        cut = CUTS.get(cfg.get("binding"))
        if current[1]=="reviewed" and not cut:
            track = TRACKS.get(cfg["binding"])
            if not track or number not in track.entries:
                raise ValueError("分集编号待复核")
            track.check_track(cfg, task.episode, evidence)
        if cut:
            expected = cut.check(cfg, task.episode, evidence)
            previous, aid = cut.previous_seconds(number), cut.anilist
        else:
            expected = chapters.verified_seconds(db, cfg, number)
            previous, aid = 1260, 966
        if expected:
            if ep["duration"] != expected or task.episode["duration"] not in (previous, expected):
                raise ValueError("分集编号待复核")
            # 首条通过真实解码后，才允许同一事务纠正旧的自动默认值。
            if expected != previous:
                db.execute("""UPDATE episode e SET duration_seconds=%s FROM series s
                    WHERE e.id=%s AND s.id=e.series_id AND s.source_id IS NOT NULL AND s.country_code='JP'
                      AND s.anilist_id=%s AND e.duration_seconds=%s
                      AND NOT EXISTS(SELECT 1 FROM playback_line l WHERE l.episode_id=e.id)""",
                    (expected, cfg["indexed_episode_id"], aid, previous))
        if task.provider=="age":
            if online_sources.AGE_OWNER.get(evidence.get("road")) in age_duplicates(db,task) | {None}:
                raise ValueError("与已有线路共用来源或媒体主机")
        elif task.provider.removesuffix("-film") in online_sources.AGE_OWNER.values():
            if task.provider.removesuffix("-film") in age_duplicates(db,task):
                raise ValueError("与已有线路共用来源或媒体主机")
        url = ep["lines"][0]["manifest"]
        avoid = occupied_hosts(db, cfg["indexed_episode_id"], current[0])
        if same_media_host(avoid, url):
            raise ValueError("与已有线路共用来源或媒体主机")
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (media_path(url),))
        # 在取得路径锁后的新快照同时检查跨集冲突与本集旧名称。
        eid, sid = cfg["indexed_episode_id"], cfg["id"]
        occupied, name, enabled = db.execute("""WITH previous AS (
            SELECT name,enabled FROM playback_line
            WHERE episode_id=%s AND provider=%s AND manifest=%s FOR UPDATE
        ) SELECT EXISTS (""" + Occupied.query + """),
                 (SELECT name FROM previous),(SELECT enabled FROM previous)""",
            (eid, sid, url, media_path(url), eid, sid)).fetchone()
        if occupied:
            raise ValueError("媒体地址已用于另一集或另一线路")
        # 不同播放页可能解析到同一地址。发布按名称更新，只沿用本集本源该地址的旧名称。
        expiry(cfg, url)
        if current[1]=="renew":
            name = renewal_name(db, cfg, ep["lines"])
        elif name is not None and not enabled:
            raise ValueError("线路已暂停")
        if name is not None:
            ep = {**ep, "lines": [{**ep["lines"][0], "name": name}, *ep["lines"][1:]]}
        if not worker.publish_verified(db, cfg, ep, evidence):
            raise ValueError("来源已暂停")
        db.execute("""WITH done AS (
            UPDATE source_candidate SET resolved_at=now(),attempts=0,last_error=NULL,requested_at=NULL,
                retry_at=now()+interval '2 minutes',lease_until=NULL,lease_id=NULL WHERE id=%s
            RETURNING id,episode_id
        ) UPDATE source_candidate AS other SET requested_at=NULL FROM done
            WHERE other.episode_id=done.episode_id AND other.id<>done.id AND other.requested_at IS NOT NULL""",
            (task.id,))
    return True


def failed(db, task, exc):
    message = worker.reason(exc)
    blocked = isinstance(exc, webview.Blocked) or re.fullmatch(r"来源 HTTP (401|403|429|503)", message)
    minimum = 60 if blocked or message in EPISODE_ERRORS else 0
    if message == "分集编号待复核":
        minimum = 7*24*60
    with db.transaction():
        if blocked:
            db.execute("""UPDATE provider_cursor SET paused_until=greatest(paused_until,now()+interval '1 hour'),
                last_error=%s WHERE provider=%s""", (message, task.provider))
        # 同一版本反复时长不符，继续高频解码几乎没有收益。换版会重置 attempts 和退避。
        db.execute("""UPDATE source_candidate SET attempts=CASE
                WHEN %s AND last_error IS DISTINCT FROM '视频时长不符' THEN 1
                ELSE attempts+1 END,last_error=%s,
            requested_at=NULL,lease_until=NULL,lease_id=NULL,
            retry_at=now()+interval '1 minute'*greatest(%s,5*(1<<least(attempts,6)),
                CASE WHEN %s AND last_error='视频时长不符' THEN
                    CASE WHEN attempts>=2 THEN 1440 ELSE 360 END ELSE 0 END)
            WHERE id=%s AND lease_id=%s AND revision=%s""",
            (message == "视频时长不符", message, minimum, message == "视频时长不符",
             task.id, task.lease, task.revision))


def process(db, browser, task, health=None):
    started = time.monotonic()
    report = []
    health = health or Health()
    expired = None
    duplicate = False

    def allow_media(url):
        nonlocal expired, duplicate
        # 仅新备线避开本集已有媒体主机。换域的其他入口、旧线续期和其他集不受影响。
        if same_media_host(task.avoid, url):
            duplicate = True
            return False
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
        chapters.guard(db,task.cfg,task.episode["number"])
        reference = episode_match.check_episode(task.cfg, task.episode)
        if task.avoid == "*":
            raise ValueError("与已有线路共用来源或媒体主机")
        prepared = health.prepare(task)
        if expected := reference or chapters.verified_seconds(db,task.cfg,task.episode["number"]):
            prepared = {**prepared,"duration":expected}
        if task.provider=="age":
            used = age_duplicates(db,task)
            usable = [(road,link) for road,link in prepared["links"]
                      if road in online_sources.AGE_OWNER and online_sources.AGE_OWNER[road] not in used]
            if not usable:
                raise ValueError("与已有线路共用来源或媒体主机")
            prepared = {**prepared,"links":usable}
        ep, = webview.resolve(browser, task.cfg, task.rule, [prepared], report,
                              Occupied(db, task.cfg), episode_number=task.episode["number"],
                              allow_media=allow_media)
        published = finish(db, task, ep, report[-1])
        result = "已发布" if published else "租约或分集状态已变更"
    except Exception as exc:
        if type(exc) is ValueError and str(exc) == "媒体域名暂停验播":
            if expired:
                exc = expired
            elif duplicate:
                exc = ValueError("与已有线路共用来源或媒体主机")
        failed(db, task, exc)
        result = worker.reason(exc)
        published = False
    health.record(task, report, published, result, elapsed=time.monotonic()-started)
    fields = ()
    if result == "视频时长不符" and report:
        trace = report[-1]
        sample = webview.duration_sample(trace.get("actual_s"), trace.get("expected_s"))
        if sample and trace.get("error") == result and trace.get("episode") == task.episode["number"]:
            fields = (f"actual_s={sample[0]:.3f}", f"expected_s={sample[1]:.3f}")
    print(task.cfg["id"], task.episode["number"], result, *fields, flush=True)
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
                    self.ids.extend(pending(db, self.demand, rates,
                                            paused_hosts=self.health.paused_hosts(background=not self.demand)))
                    loaded = True
                    if not self.ids:
                        # 空批次只在后台线程间短暂共享，独立点播队列不等待。
                        if not self.demand:
                            self.empty_until = time.monotonic()+3
                        return None
                eid = self.ids.popleft()
            # PostgreSQL 分集锁负责互斥，其他线程可同时领取不同分集。
            scores = rates if self.demand else self.health.background_rates(rates)
            task = claim(db, eid, self.demand, scores,
                         paused_hosts=self.health.paused_hosts(background=not self.demand))
            if task:
                return task


@contextmanager
def browser_session():
    with public_network(playback=True) as (proxy, browser_proxy):
        token = kazumi.site_proxy.set(proxy)
        try:
            with webview.browser_session(browser_proxy) as browser:
                yield browser
        finally:
            kazumi.site_proxy.reset(token)


def run_claimed(db, browser, queue, task):
    with queue.health.probing(task.provider, task.episode["links"], demand=queue.demand) as admitted:
        if not admitted:
            # 只退还自己尚未开始的租约，不累计失败或覆盖用户点播和目录修订。
            db.execute("""UPDATE source_candidate SET lease_id=NULL,lease_until=NULL
                WHERE id=%s AND lease_id=%s AND revision=%s""", (task.id,task.lease,task.revision))
            return False
        if isinstance(browser, ProbePool) and (task.cfg["kind"] != "maccms" or task.rule.get("useWebview")):
            # 需要运行站点脚本的页面保持独立浏览器，不能占用前台点播的浏览器。
            with browser.webviews, browser_session() as private:
                process(db, private, task, queue.health)
        else:
            process(db, browser, task, queue.health)
        return True


def run(queue, limit=None, shared=None):
    count = 0
    while limit is None or count < limit:
        try:
            session = nullcontext(shared) if shared is not None else browser_session()
            with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=6) as db, \
                    session as browser:
                while limit is None or count < limit:
                    if shared is None and not browser.is_connected():
                        raise RuntimeError("浏览器连接中断")
                    task = queue.take(db)
                    if not task:
                        if limit is not None:
                            return
                        time.sleep(1 if queue.demand else 30)
                        continue
                    if run_claimed(db, browser, queue, task):
                        count += 1
        except Exception as exc:
            if limit is not None:
                raise
            print("解析进程重连", worker.reason(exc), flush=True)
            time.sleep(10)


@contextmanager
def background_browser(threads):
    if threads < 2:
        yield None
        return
    with public_network(playback=True) as (_, proxy):
        with ProbePool(webview.launch_options(proxy)).running() as shared:
            yield shared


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
    with background_browser(args.threads) as shared:
        with ThreadPoolExecutor(max_workers=args.threads+1) as pool:
            pool.submit(run, Queue(True, warm.health))
            for _ in range(args.threads):
                pool.submit(run, warm, shared=shared)


if __name__ == "__main__":
    main()
