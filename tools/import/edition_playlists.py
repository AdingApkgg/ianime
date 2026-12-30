"""由已验收的公开 VOD 清单生成分集索引。仅处理带明确标记的同源明文 TS，不转存视频。"""
import argparse
from dataclasses import dataclass, replace
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from chapter_editions import CUTS, Entry, Pair, digest


SOURCE = ("lzizy", "64564")
ORIGIN = "https://vip.lz-cdn17.com"
MARKER = "# ppvod-ad-injected v1"
BOUNDARY = "#EXT-X-DISCONTINUITY"
EXTRA = (6000, 3000, 3000, 3000, 3000, 6000, 1760)
EXTRA_ID = "eb42a398935dbcc225e5af8d32eb81ce6598af57fb1032bf745763468d36eb7d"
SPECIALS = ("lzizy", "32475")
SPECIAL_MARKERS = {
    "https://vip1.lz-cdn.com": "70395a45c7676999808bed7396353c45d9f99adaa3668430ed0752648ffd8ea3",
    "https://lzcdnv8.com": "0e21c48b634e5ab1d6f0351d955186c01884a0db6b045637c0701cca901d32af",
}
# 读卖电视台首播日、Bangumi 正篇 ID、分段内嵌话号与上/下或（一）至（四）逐项对应。
# https://www.ytv.co.jp/conan/archive/  此表中的原始片长含已核过的插入段。
# 日版话号 -> (章节 ID, 海外版起始位置, 每段原始毫秒数)。私有清单不随仓库发布。
SPECIAL_EPISODES = {
    52: (840, 53, (1464040, 1617040)),
    129: (20234, 136, (1539040, 1200920, 1171520, 2413880)),
    162: (20267, 172, (1418240, 1727040)),
    174: (20279, 185, (987440, 1136560, 1983560, 2242760)),
    184: (20290, 198, (1428760, 1658280)),
    263: (20369, 282, (1184560, 1306080, 1641680, 2147920)),
    489: (20595, 534, (1744041, 1511271)),
}


def sha(data):
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class Part:
    entry: str
    rows: list
    ms: int
    target: int


@dataclass(frozen=True)
class ReviewedInterval:
    # 由逐话复核记录提供，不能从待处理的播放清单推断。
    base_sha: str
    playlist_sha: str
    count: int
    group: int  # 从第一个 DISCONTINUITY 起计，序号从 1 开始。
    start_ms: int
    durations_ms: tuple[int, ...]


def reviewed_vod(base: str, text: str, review: ReviewedInterval) -> str:
    """只省略人工核准的一组独立分片，保留其他转场和原站明文 TS 顺序。"""
    if (not re.fullmatch(r"https://cdn4\.ryplay4\.com/[0-9]{8}/[0-9]{5}_[a-f0-9]{8}/"
                         r"[0-9]{4}k/hls/index\.m3u8", base)
            or len(text) > 200000 or sha(base) != review.base_sha or sha(text) != review.playlist_sha):
        raise ValueError("复核版地址或清单已变化")
    rows = text.splitlines()
    if (len(rows) < 12 or rows[:4] != ["#EXTM3U", "#EXT-X-PLAYLIST-TYPE:VOD",
                                       "#EXT-X-VERSION:3", "#EXT-X-MEDIA-SEQUENCE:0"]
            or not re.fullmatch(r"#EXT-X-TARGETDURATION:[1-9][0-9]?", rows[4])
            or rows[5] != BOUNDARY or rows[-1] != "#EXT-X-ENDLIST"):
        raise ValueError("复核版清单格式不符")
    limit = Decimal(rows[4].split(":")[1]) + Decimal("0.5")
    bounds = [i for i, row in enumerate(rows) if row == BOUNDARY] + [len(rows)-1]
    if not 1 < review.group < len(bounds)-1 or len(review.durations_ms) != 5:
        raise ValueError("必须保留插入段前后的节目")

    output, seen, cursor = rows[:5], set(), Decimal(0)
    for group, (start, end) in enumerate(zip(bounds, bounds[1:]), 1):
        if end <= start+1 or (end-start-1) % 2:
            raise ValueError("复核版分片边界异常")
        keep = group != review.group
        if keep:
            output.append(BOUNDARY)
        times = []
        for i in range(start+1, end, 2):
            match = re.fullmatch(r"#EXTINF:([0-9]{1,2}(?:\.[0-9]{1,9})?),", rows[i])
            if not match or not 0 < (duration := Decimal(match[1])) < limit:
                raise ValueError("复核版分片时长异常")
            name = rows[i+1]
            if not re.fullmatch(r"[a-f0-9]{32}\.ts", name) or name in seen:
                raise ValueError("复核版分片地址异常或重复")
            seen.add(name)
            times.append(duration * 1000)
            if keep:
                output.extend([rows[i], urljoin(base, name)])
        if not keep and (abs(cursor-review.start_ms) > Decimal("0.5") or tuple(times) != review.durations_ms):
            raise ValueError("未命中核准的完整插入段")
        cursor += sum(times)
    if len(seen) != review.count:
        raise ValueError("复核版分片数量变化")
    return "\n".join([*output, "#EXT-X-ENDLIST", ""])


def read_part(snapshot, expected, *, source=SOURCE):
    """只接受本次核对过的语法和来源。变更时留给人工复核，绝不按固定秒数裁片。"""
    base, entry, text = snapshot["base"], snapshot["entry"], snapshot["playlist"]
    origin = "https://" + urlsplit(base).netloc
    if source == SOURCE and origin == ORIGIN:
        targets, offsets, marker_id = (7, 8), ((152,), (154,), (156,)), EXTRA_ID
    elif source == SPECIALS and origin in SPECIAL_MARKERS:
        targets, offsets, marker_id = (6,), ((124,), (124, 813)), SPECIAL_MARKERS[origin]
    else:
        raise ValueError("未复核的节目来源")
    if (not re.fullmatch(re.escape(origin) + r"/[A-Za-z0-9_/-]+\.m3u8", base)
            or ".." in base or not re.fullmatch(r"[0-9a-f]{64}", entry)
            or len(text) > 200000):
        raise ValueError("清单来源已变更")
    rows = text.splitlines()
    cuts = tuple(i for i, line in enumerate(rows) if line == MARKER)
    if (len(rows) < 185 or rows[:2] != ["#EXTM3U", "#EXT-X-VERSION:3"]
            or rows[2] not in {f"#EXT-X-TARGETDURATION:{v}" for v in targets}
            or rows[3] != "#EXT-X-MEDIA-SEQUENCE:0" or rows[-1] != "#EXT-X-ENDLIST"
            or cuts not in offsets or rows.count(BOUNDARY) != 2 * len(cuts)):
        raise ValueError("清单格式已变更")
    target = int(rows[2][-1])

    def segment(i):
        ext, uri = rows[i:i+2]
        m = re.fullmatch(r"#EXTINF:([0-9](?:\.[0-9]{1,9})?),", ext)
        # TARGETDURATION 的上限用于按最近整数取整后的时长。
        if not m or not 0 < (duration := Decimal(m[1])) < target + Decimal("0.5"):
            raise ValueError("分片时长异常")
        return duration, uri

    program, start, total = [], 4, Decimal(0)
    for cut in (*cuts, len(rows)-1):
        if cut <= start or (cut - start) % 2:
            raise ValueError("节目分片边界异常")
        for i in range(start, cut, 2):
            duration, uri = segment(i)
            if not re.fullmatch(r"[0-9a-f]{17}\.ts", uri):
                raise ValueError("节目包含非标准分片")
            program.extend([rows[i], urljoin(base, uri)])
            total += duration
        if cut == len(rows)-1:
            break
        if cut+17 >= len(rows)-1 or rows[cut+1] != BOUNDARY or rows[cut+16] != BOUNDARY:
            raise ValueError("插入段边界异常")
        extra = [segment(i) for i in range(cut+2, cut+16, 2)]
        if (tuple(t*1000 for t, _ in extra) != EXTRA
                or sha("\n".join(urljoin(base, uri) for _, uri in extra)) != marker_id):
            raise ValueError("插入段与复核记录不符")
        start = cut + 17
    raw_ms = total * 1000 + len(cuts) * sum(EXTRA)
    if abs(raw_ms - expected) > 300 or len(set(program[1::2]))*2 != len(program):
        raise ValueError("片长或插入段与复核记录不符")
    return Part(entry, program, round(total * 1000), target)


def assemble(parts):
    if not 1 <= len(parts) <= 5 or len(set(p.entry for p in parts)) != len(parts):
        raise ValueError("拆分片来源冲突")
    rows = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{max(p.target for p in parts)}",
            "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-PLAYLIST-TYPE:VOD"]
    seen = set()
    for i, p in enumerate(parts):
        if not p.rows or seen.intersection(p.rows[1::2]):
            raise ValueError("重复或空白片段")
        seen.update(p.rows[1::2])
        if i:
            rows.append(BOUNDARY)
        rows.extend(p.rows)
    return "\n".join([*rows, "#EXT-X-ENDLIST", ""])


def specials(folder):
    """从同一批实测快照生成索引和复核用记录。只用于显式指定的单次修复。"""
    original = CUTS[SPECIALS]
    occupied = {e.position for e in original.entries.values()}
    records, pairs, durations, programs = {}, {}, {}, {}
    for n, (chapter, first, lengths) in SPECIAL_EPISODES.items():
        if n in original.entries or not 2 <= len(lengths) <= 5:
            raise ValueError("特别篇与常规目录重复或段数异常")
        parts, sources = [], []
        for pos, ms in enumerate(lengths, first):
            if pos in occupied:
                raise ValueError("该分段已用于其他分集")
            occupied.add(pos)
            snapshot = json.loads((folder / f"{pos}.json").read_bytes())
            if (snapshot["subject"], snapshot["episode"], snapshot["chapter"], snapshot["position"]) != (
                    original.subject, n, chapter, pos):
                raise ValueError("分段快照与正篇目录不符")
            part = read_part(snapshot, ms, source=SPECIALS)
            parts.append(part)
            sources.append((pos, ms, part.entry))
        text = assemble(parts)
        hosts = {urlsplit(uri).hostname for part in parts for uri in part.rows[1::2]}
        code = sha(text)
        if len(hosts) != 1 or code in programs:
            raise ValueError("特别篇跨主机或清单重复")
        pair = Pair(tuple(sources), code, hosts.pop())
        length = sum(part.ms for part in parts)
        programs[code] = text
        records[n] = Entry(first, chapter, original.previous, length, digest([("lzm3u8", pair.playlist())]))
        durations[n] = round(length / 1000)
        pairs[n] = pair
    cut = replace(original, entries=original.entries | records, pairs=pairs,
                  playback_seconds=original.playback_seconds | durations)
    return cut, programs


def write_programs(output, data):
    output.mkdir(exist_ok=False, parents=True)
    for key, text in data.items():
        (output / (key+".m3u8")).write_text(text, encoding="ascii")


def program_index(cut):
    """只列出合并成一个节目的话。原有时长供采集复核，节目时长供播放和续播。"""
    return [
        dict(slug=f"bgm-{cut.subject}", key=str(n), checksum=pair.checksum,
             parts=len(pair.sources), baseline=cut.entries[n].seconds,
             ms=cut.entries[n].measured_ms)
        for n, pair in sorted(cut.pairs.items())
    ]


def generate(folder, output):
    cut = CUTS[SOURCE]
    data = {}
    used = set()
    for n, record in cut.entries.items():
        pair = cut.pairs.get(n)
        sources = pair.sources if pair else [(record.position, record.measured_ms, record.signature)]
        parts = []
        for pos, ms, _ in sources:
            if pos in used:
                raise ValueError("同一节目重复映射")
            used.add(pos)
            with gzip.open(folder / f"lzizy-64564-{pos}.json.gz") as f:
                parts.append(read_part(json.load(f), ms))
        text = assemble(parts)
        if pair:
            if sha(text) != pair.checksum or abs(sum(p.ms for p in parts) - record.measured_ms) > 2:
                raise ValueError("合并后的节目与复核结果不一致")
            key = pair.checksum
        else:
            key = sha(f"bgm-{cut.subject}/{n}/{parts[0].entry}")
        if key in data:
            raise ValueError("重复节目索引")
        data[key] = text
    write_programs(output, data)
    print("节目", len(data), "组成段", len(used))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--specials", action="store_true", help="核对已确认的多段特别篇快照")
    args = parser.parse_args()
    if args.specials:
        cut, programs = specials(args.folder)
        write_programs(args.output, programs)
        (args.output / "editionPrograms.json").write_text(json.dumps(program_index(cut))+"\n", encoding="ascii")
    else:
        generate(args.folder, args.output)
