"""公开站外播放器。只处理已逐篇核实的静态目录，不提取、代理或缓存平台的视频地址。"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

from psycopg.types.json import Jsonb

import bangumi_episodes as chapters
from reviewed_repair import receipt, require
import resolve_worker
import source_index
import webview


@dataclass(frozen=True)
class Player:
    subject: int
    chapter: int
    episode: int
    title: str
    token: str
    id: str
    seconds: int

    @property
    def manifest(self):
        require(re.fullmatch(r"av[1-9][0-9]{0,15}|BV[0-9A-Za-z]{10}", self.id), "无效的播放器编号")
        query = "aid=" + self.id[2:] if self.id.startswith("av") else "bvid=" + self.id
        return "https://player.bilibili.com/player.html?" + query + "&p=1&autoplay=0&danmaku=0"

    @property
    def origin(self):
        return f"https://www.bilibili.com/video/{self.id}/"

    @property
    def provider(self):
        return f"bgm-{self.subject}-bilibili"

    def check(self, proof):
        duration = proof.get("duration")
        require(proof.get("mode") == "embed" and proof.get("episode") == self.episode
                and proof.get("chapter") == self.chapter
                and proof.get("manifest") == self.manifest and proof.get("token") == self.token
                and type(duration) in (float, int) and math.isfinite(duration)
                and duration > 20 and abs(duration - self.seconds) < 1
                and proof.get("height", 0) >= 180 and proof.get("frames", 0) >= 2
                and .53 < proof.get("middle", 0) / duration < .60
                and 0 < duration - proof.get("time", 0) < 20, "站外播放器验播不符")


PLAYERS = tuple(Player(**item) for item in json.loads(
    Path(__file__).with_name("embedded_players.json").read_bytes()))


def _check_status(item, blocked):
    if blocked:
        raise webview.Blocked(f"站外播放器第 {item.episode} 集 HTTP {blocked[0]}") from None


@contextmanager
def _watch_refusals(item):
    blocked = []
    try:
        yield blocked
    finally:
        _check_status(item, blocked)


def _duration(video, item, blocked, *, initial=False, tail=False):
    # 同一个播放器可能到最后一个媒体段才修正目录时长。分 P 读到片尾后，时长和
    # 缓冲终点都要符合实测值。普通单集的起播校验仍只等待 durationchange。
    # 个别分 P 最后一段要等播放到片尾才会追加。最多等 5 秒，不能放宽时长误差。
    for attempt in range(26 if initial or tail else 1):
        _check_status(item, blocked)
        if attempt:
            video.page.wait_for_timeout(200)
            _check_status(item, blocked)
        if tail:
            seconds, end = video.evaluate("""v=>[v.duration,
                v.buffered.length ? v.buffered.end(v.buffered.length - 1) : null]""")
        else:
            seconds = end = video.evaluate("v=>v.duration")
        _check_status(item, blocked)
        if (all(type(t) in (int, float) and math.isfinite(t)
                and abs(t - item.seconds) < 1 for t in (seconds, end))
                and abs(seconds - end) < .65):
            return seconds
    detail = f"，缓冲终点 {end} 秒" if tail else ""
    raise ValueError(f"站外播放器第 {item.episode} 集片长不符，预期 {item.seconds} 秒，实测 {seconds} 秒{detail}")


def _targets(video, item, blocked, cids):
    if not getattr(item, "cid", None):
        duration = _duration(video, item, blocked, initial=True)
        return duration * .55, duration - 15
    _check_status(item, blocked)
    require(cids == {item.cid}, "播放器分 P 不符")
    # 目录整秒只用于决定能否试播。不能写进验收记录。
    start = video.evaluate("v=>v.duration")
    _check_status(item, blocked)
    directory = getattr(item, "directory_seconds", None)
    require(type(start) in (int, float) and math.isfinite(start)
            and (abs(start - item.seconds) <= 2 if directory is None
                 else min(abs(start - directory), abs(start - item.seconds)) < 1),
            "站外播放器初始时长异常")
    return item.seconds * .55, item.seconds - 15, item.seconds - 5


def probe(browser, item):
    """只让官方 iframe 自行加载。按真实母页的来源、沙箱和权限验证跳播。"""
    with browser.new_context(viewport={"width":1280,"height":800}, accept_downloads=False,
                             service_workers="block") as context, _watch_refusals(item) as blocked:
        page = context.new_page()
        page.set_default_timeout(25000)
        origin = "https://anime.saop.cc/"
        page.route(origin, lambda route: route.fulfill(content_type="text/html", body="<!doctype html><body>"))
        cids = set()

        def observe(response):
            if response.status in webview.DENIED or response.status == 412:
                blocked.append(response.status)
            # 只核对播放器自身使用的公开分 P 编号。不要记录完整请求、签名或媒体地址。
            elif response.status == 200 and response.request.resource_type in ("xhr","fetch"):
                url = urlsplit(response.url)
                if url.scheme == "https" and url.hostname in ("api.bilibili.com","player.bilibili.com"):
                    cids.update(int(v) for v in parse_qs(url.query).get("cid",[])
                                if re.fullmatch(r"[1-9][0-9]{0,13}",v))

        page.on("response", observe)
        page.goto(origin)
        page.evaluate("""src=>{
          const f=document.createElement('iframe');
          f.sandbox='allow-scripts allow-same-origin';
          f.width=960; f.height=540; f.allow='autoplay; fullscreen; picture-in-picture';
          f.referrerPolicy='strict-origin-when-cross-origin';f.src=src;document.body.append(f);
        }""", item.manifest)
        frame = page.locator("iframe").element_handle().content_frame()
        video = frame.locator("video").first
        video.wait_for()
        require(not blocked and frame.url == item.manifest, "站外播放器发生重定向")
        video.evaluate("v=>{v.muted=true;v.play().catch(()=>{})}")
        frame.wait_for_function("""()=>{const v=document.querySelector("video");
          return !v.paused && v.currentTime > 1 && v.videoHeight > 0 && v.readyState>=2}""")
        video.hover()
        frame.wait_for_function("t=>document.body.textContent.normalize('NFKC').includes(t)",
                                arg=unicodedata.normalize("NFKC", item.token))
        targets = _targets(video, item, blocked, cids)
        points = []
        for target in targets:
            video.evaluate("(v,t)=>{v.currentTime=t}",target)
            frame.wait_for_function("""t=>{let v=document.querySelector("video");
              return !v.paused && !v.seeking && v.currentTime>t+.6 && v.readyState>=2}""",arg=target)
            points.append(video.evaluate("v=>v.currentTime"))
            require(not blocked and frame.url == item.manifest and target < points[-1] < target+6,
                    "站外播放器跳转未通过")
            if len(targets) == 2:
                duration = _duration(video, item, blocked)
        if len(targets) == 3:
            duration = _duration(video, item, blocked, tail=True)
        height, frames = video.evaluate("v=>[v.videoHeight,v.getVideoPlaybackQuality().totalVideoFrames]")
        proof = dict(episode=item.episode, chapter=item.chapter, manifest=item.manifest, mode="embed",
                     token=item.token, height=height, frames=frames, duration=duration,
                     middle=points[0], time=points[-1])
        if len(cids)==1:
            proof["cid"]=next(iter(cids))
        require(not blocked, "站外播放器拒绝访问")
        item.check(proof)
        return proof


def inspect(db, item, *, lock=False):
    result = db.execute("""SELECT e.id,s.anilist_id,e.duration_seconds FROM bangumi_chapter c
        JOIN episode e ON e.id=c.episode_id JOIN series s ON s.id=e.series_id
        WHERE c.id=%s AND c.name=%s AND s.slug=%s AND s.published AND e.published"""
        + (" FOR UPDATE OF e FOR SHARE OF s,c" if lock else ""),
        (item.chapter,item.title,f"bgm-{item.subject}")).fetchone()
    require(result, "正篇未匹配")
    eid,aid,old = result
    cfg = dict(series=dict(anilist_id=aid), indexed_episode_id=eid,
               chapter=dict(subject=item.subject,chapter=item.chapter,ep=item.episode,sort=item.episode))
    chapters.guard(db,cfg,item.episode,lock=lock)
    if lock:
        pending = db.execute("""SELECT lease_id,lease_until,requested_at FROM source_candidate
             WHERE episode_id=%s ORDER BY id FOR UPDATE""",(eid,)).fetchall()
        require(all(lid is None and until is None and at is None for lid,until,at in pending),
                "该集正在解析或已排队")
    return eid,old


def publish(db, entries, proofs, folder):
    """本入口仅补空缺。其他现有线路、人工片长、在途任务和已停用来源都不得覆盖。"""
    require(entries == PLAYERS and len(entries)==len(proofs)>0, "复核清单不完整")
    provider = entries[0].provider
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='4s'")
        require(not db.execute("SELECT 1 FROM anime_source WHERE id=%s",(provider,)).fetchone(),
                "该播放器已登记")
        before = []
        for item, proof in zip(entries,proofs):
            item.check(proof)
            eid,old = inspect(db,item,lock=True)
            require(item.provider == provider and old == 1500 and not db.execute("""
                SELECT 1 FROM playback_line WHERE episode_id=%s OR manifest=%s""",
                (eid,item.manifest)).fetchone(), "分集非空或片长已变更")
            before.append(dict(eid=eid,previous=old,item=asdict(item)))
        receipt(folder/"before.json",before)
        db.execute("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes,rule_name,
             chapter_mode,playback_probe,last_poll_at,last_run_at,last_finish_at)
             VALUES(%s,'archive','哔哩哔哩',%s,true,43200,'bilibili','embed',%s,now(),now(),now())""",
             (provider,f"bgm-{entries[0].subject}",Jsonb(proofs)))
        after = []
        for item, row in zip(entries,before):
            eid = row["eid"]
            db.execute("UPDATE episode SET duration_seconds=%s WHERE id=%s",(item.seconds,eid))
            line = db.execute("""INSERT INTO playback_line AS l(episode_id,name,priority,manifest,
                 origin,provider,quality) VALUES(%s,'哔哩哔哩',900,%s,%s,%s,'EMBED')
                 RETURNING to_jsonb(l)""",(eid,item.manifest,item.origin,provider)).fetchone()[0]
            after.append(dict(**row,line=line))
        checksum = receipt(folder/"after.json",after)
    return checksum


def rollback(db, path, checksum):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest()==checksum, "回执摘要不符")
    rows = json.loads(raw)
    require(len(rows)==len(PLAYERS), "回执不完整")
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='4s'")
        for item,row in zip(PLAYERS,rows):
            eid,seconds = inspect(db,item,lock=True)
            actual = db.execute("""SELECT to_jsonb(l) FROM playback_line l
                WHERE episode_id=%s FOR UPDATE""",(eid,)).fetchall()
            require(row["eid"]==eid and row["previous"]==1500 and seconds==item.seconds
                    and row["item"]==asdict(item) and actual==[(row["line"],)]
                    and row["line"]["provider"]==item.provider and row["line"]["manifest"]==item.manifest,
                    "线路已变化，不能自动回滚")
            db.execute("UPDATE playback_line SET enabled=false WHERE id=%s",(row["line"]["id"],))
            db.execute("UPDATE episode SET duration_seconds=%s WHERE id=%s",(row["previous"],eid))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply",type=Path)
    mode.add_argument("--rollback",nargs=2,metavar=("RECEIPT","SHA256"))
    args = parser.parse_args()
    with source_index.connect() as conn:
        if args.rollback:
            rollback(conn,Path(args.rollback[0]),args.rollback[1])
        else:
            for entry in PLAYERS:
                inspect(conn,entry)
            with resolve_worker.browser_session() as engine:
                checks = [probe(engine,entry) for entry in PLAYERS]
            print("验播通过",[(p["episode"],p["height"],round(p["duration"])) for p in checks])
            if args.apply:
                args.apply.mkdir(mode=0o700)
                print("新增",len(checks),publish(conn,PLAYERS,checks,args.apply))
