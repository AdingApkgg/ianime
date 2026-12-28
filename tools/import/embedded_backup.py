"""给已有确证正片追加站外备线。固定稿件和 CID，分篇必须整组核验、发布和回退。"""
import argparse
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import time

from psycopg.types.json import Jsonb

import chapter_editions as editions
import embedded
from reviewed_repair import receipt, require
import resolve_worker
import source_index


@dataclass(frozen=True)
class Part(embedded.Player):
    part: int
    cid: int

    @property
    def manifest(self):
        require(re.fullmatch(r"BV[0-9A-Za-z]{10}",self.id)
                and type(self.part) is int and 1 <= self.part <= 10000
                and type(self.cid) is int and 0 < self.cid < 10**14, "无效的分 P 标识")
        return (f"https://player.bilibili.com/player.html?bvid={self.id}&cid={self.cid}"
                f"&p={self.part}&autoplay=0&danmaku=0")

    @property
    def origin(self):
        return f"https://www.bilibili.com/video/{self.id}/?p={self.part}"

    def check(self, proof):
        super().check(proof)
        require(proof.get("cid")==self.cid, "播放器分 P 不符")


CUT = editions.CUTS["lzizy","64564"]


def catalog(groups):
    result = {}
    occupied, cids = set(), set()
    for g in groups:
        for entry in g["episodes"]:
            n = entry["episode"]
            require(type(n) is int and n not in result and g["subject"] == CUT.subject
                    and n in CUT.entries and entry["chapter"] == CUT.entries[n].chapter
                    and len(entry["parts"]) in (1,2) and entry["title"] and g["token"],
                    "正篇或主线未复核")
            parts = []
            for p, cid, seconds in entry["parts"]:
                clip = Part(g["subject"],entry["chapter"],n,entry["title"],g["token"],
                            g["id"],seconds,p,cid)
                require(clip.manifest and cid not in cids and (clip.id,p) not in occupied
                        and type(seconds) is int and 60 < seconds <= 7200
                        and (not parts or parts[-1].part + 1 == p), "重复、乱序或无效的分 P")
                occupied.add((clip.id,p))
                cids.add(cid)
                parts.append(clip)
            result[n] = tuple(parts)
    return result


BACKUPS = catalog(json.loads(Path(__file__).with_name("embedded_backups.json").read_bytes()))


def program_catalog(rows):
    """逐话核过剧情的独立整话，无须假定某个直连发行版已经正确。"""
    parts = {(CUT.subject, n) for n in BACKUPS} | {(p.subject, p.episode) for p in embedded.PLAYERS}
    used = {(p.id, p.part) for group in BACKUPS.values() for p in group}
    cids = {p.cid for group in BACKUPS.values() for p in group}
    chapters = set()
    result = {}
    for row in rows:
        clip = Part(**row)
        key = (clip.subject, clip.episode)
        require(all(type(v) is int and v > 0 for v in (clip.subject, clip.chapter, clip.episode, clip.seconds))
                and 60 <= clip.seconds <= 7200 and clip.title.strip() and clip.token.strip()
                and clip.manifest and key not in parts and clip.chapter not in chapters
                and (clip.id, clip.part) not in used and clip.cid not in cids, "整话条目无效或重复")
        parts.add(key)
        chapters.add(clip.chapter)
        used.add((clip.id, clip.part))
        cids.add(clip.cid)
        result[key] = clip
    return result


PROGRAMS = program_catalog(json.loads(Path(__file__).with_name("embedded_programs.json").read_bytes()))


@dataclass(frozen=True)
class MeasuredPart(Part):
    # 仅用于核实起播。片尾和验播回执永远按实际节目长度检查。
    directory_seconds: int


def calibrated(path, checksum):
    """仅用经过内容比对和三次独立观测的校时表，不改变分 P、正篇目录和既有回执格式。"""
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == checksum, "校时表摘要不符")
    entries = {}
    for r in json.loads(raw):
        n = r["episode"]
        require(n not in entries and n in BACKUPS and len(BACKUPS[n]) == 1, "校时记录重复或分篇")
        part, = BACKUPS[n]
        stop = r["seconds"]
        require(r["original"] == asdict(part) and type(stop) is int and 60 < stop <= 7200
                and 0 < abs(stop - part.seconds) <= 4 and r["primary"] == CUT.entries[n].signature,
                "校时记录不属于原节目")
        records = r["observations"]
        require(len(records) >= 3 and len({s["sha"] for s in records}) == len(records)
                and all(re.fullmatch("[0-9a-f]{64}", s["sha"]) for s in records)
                and re.fullmatch("[0-9a-f]{64}", r["comparison"]),
                "缺少独立的片尾观测和画面复核")
        for s in records:
            a, b, c = s["start"], s["duration"], s["buffered"]
            require(s["cid"] == part.cid and s["part"] == part.part
                    and all(type(t) in (float, int) and math.isfinite(t) for t in (a,b,c))
                    and min(abs(a - part.seconds), abs(a - stop)) < 1
                    and round(b) == stop and abs(b - c) < .65 and abs(c - stop) < 1,
                    "片长复核不一致")
        values = [s["duration"] for s in records]
        require(max(values)-min(values) < .3, "片尾实测时长漂移")
        entries[n] = (MeasuredPart(**{**asdict(part), "seconds":stop}, directory_seconds=part.seconds),)
    require(entries, "校时表为空")
    return entries


def inspect(db, n, *, lock=False, rollback_line=None):
    first = BACKUPS[n][0]
    eid, seconds = embedded.inspect(db,first,lock=lock)
    expected = CUT.entries[n]
    rows = [r[0] for r in db.execute("""SELECT to_jsonb(l) FROM playback_line l
        WHERE episode_id=%s ORDER BY id""" + (" FOR UPDATE" if lock else ""), (eid,))]
    if rollback_line is not None:
        require(rollback_line in rows and rollback_line["provider"]==first.provider
                and rollback_line["manifest"]==first.manifest and rollback_line["origin"]==first.origin
                and rollback_line["enabled"] and rollback_line["quality"]=="EMBED",
                "备线已变化，不能自动回滚")
        rows.remove(rollback_line)
    require(len(rows)==1 and seconds==expected.seconds, "主线数量或目录时长已变更")
    line = rows[0]
    require(line["provider"]==f"bgm-{first.subject}-lzizy" and line["quality"]=="HLS"
            and line["enabled"] and line["available"] and not line["asset_key"]
            and not line["expires_at"] and expected.chapter==first.chapter
            and editions.digest([("lzm3u8",line["manifest"])])==expected.signature
            and db.execute("""SELECT 1 FROM anime_source WHERE id=%s AND enabled AND slug=%s"""
                           + (" FOR SHARE" if lock else ""),
                           (line["provider"],f"bgm-{first.subject}")).fetchone(),
            "原有正片线路未通过校验")
    if rollback_line is None:
        require(not db.execute("SELECT 1 FROM playback_line WHERE manifest=ANY(%s)",
                               ([c.manifest for c in BACKUPS[n]],)).fetchone(), "站外地址已有绑定")
    return dict(episode=n,eid=eid,seconds=seconds,primary=line,parts=[asdict(c) for c in BACKUPS[n]])


def publish(db, before, proofs, folder):
    numbers = [r["episode"] for r in before]
    require(numbers and numbers==sorted(set(numbers)) and set(proofs)==set(numbers), "复核清单不完整")
    for n in numbers:
        require(len(proofs[n])==len(BACKUPS[n]),"分篇未全部验播")
        for part, proof in zip(BACKUPS[n],proofs[n]):
            part.check(proof)
    first = BACKUPS[numbers[0]][0]
    slug = f"bgm-{first.subject}"
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='4s'")
        require(before==[inspect(db,n,lock=True) for n in numbers], "验播后主线已变化")
        source = db.execute("""SELECT playback_probe FROM anime_source WHERE id=%s AND enabled
            AND slug=%s AND kind='archive' AND chapter_mode='embed' AND rule_name='bilibili'
            FOR UPDATE""", (first.provider,slug)).fetchone()
        history = source[0] if source else {}
        require(isinstance(history,dict) and not set(history).intersection(map(str,numbers)),
                "该集已有验播记录")
        receipt(folder/"before.json",dict(episodes=before,history=history))
        evidence = Jsonb({**history,**{str(n):proofs[n] for n in numbers}})
        if source:
            db.execute("""UPDATE anime_source SET playback_probe=%s,last_finish_at=now()
                          WHERE id=%s""", (evidence,first.provider))
        else:
            db.execute("""INSERT INTO anime_source(id,kind,name,slug,enabled,interval_minutes,rule_name,
                 chapter_mode,playback_probe,last_poll_at,last_run_at,last_finish_at)
                 VALUES(%s,'archive','哔哩哔哩',%s,true,43200,'bilibili','embed',%s,now(),now(),now())""",
                 (first.provider,slug,evidence))
        after = []
        for row in before:
            item = BACKUPS[row["episode"]][0]
            require(item.provider == first.provider, "跨作品备线")
            line = db.execute("""INSERT INTO playback_line AS l(episode_id,name,priority,manifest,
                 origin,provider,quality) VALUES(%s,'哔哩哔哩',900,%s,%s,%s,'EMBED')
                 RETURNING to_jsonb(l)""",(row["eid"],item.manifest,item.origin,item.provider)).fetchone()[0]
            after.append(dict(before=row,line=line))
        checksum = receipt(folder/"after.json",after)
    return checksum


def rollback(db, path, checksum):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest()==checksum, "回执摘要不符")
    rows = json.loads(raw)
    numbers = [row["before"]["episode"] for row in rows]
    require(numbers and numbers==sorted(set(numbers)), "回执不完整")
    with db.transaction():
        db.execute("SET LOCAL lock_timeout='4s'")
        for n, row in zip(numbers,rows):
            require(inspect(db,n,lock=True,rollback_line=row["line"])==row["before"],
                    "原线已变化，不能自动回滚")
            db.execute("UPDATE playback_line SET enabled=false WHERE id=%s",(row["line"]["id"],))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episodes",nargs="+",type=int)
    parser.add_argument("--timings",nargs=2,metavar=("RECEIPT","SHA256"),
                        help="按核验时使用的校时表重现验播和回滚")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply",type=Path)
    mode.add_argument("--rollback",nargs=2,metavar=("RECEIPT","SHA256"))
    mode.add_argument("--inspect",action="store_true")
    args = parser.parse_args()
    if args.timings:
        BACKUPS.update(calibrated(Path(args.timings[0]), args.timings[1]))
    with source_index.connect() as conn:
        if args.rollback:
            require(not args.episodes,"只能按原始回执回滚")
            rollback(conn,Path(args.rollback[0]),args.rollback[1])
        else:
            requested = sorted(args.episodes or [])
            require(requested and len(requested)==len(set(requested)) and set(requested)<=BACKUPS.keys(),
                    "请明确指定已核实的分集")
            snapshots = [inspect(conn,n) for n in requested]
            print("目录通过",len(snapshots))
            if not args.inspect:
                checks = {}
                with resolve_worker.browser_session() as browser:
                    for n in requested:
                        checks[n] = [embedded.probe(browser,c) for c in BACKUPS[n]]
                        print("验播通过",n,[round(p["duration"]) for p in checks[n]])
                        time.sleep(2)
                if args.apply:
                    args.apply.mkdir(mode=0o700)
                    print("新增",len(checks),publish(conn,snapshots,checks,args.apply))
