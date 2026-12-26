"""由已验收的公开 VOD 清单生成分集索引。仅处理带明确标记的同源明文 TS，不转存视频。"""
import argparse
from dataclasses import dataclass
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from chapter_editions import CUTS


SOURCE = ("lzizy", "64564")
ORIGIN = "https://vip.lz-cdn17.com"
MARKER = "# ppvod-ad-injected v1"
BOUNDARY = "#EXT-X-DISCONTINUITY"
EXTRA = (6000, 3000, 3000, 3000, 3000, 6000, 1760)
EXTRA_ID = "eb42a398935dbcc225e5af8d32eb81ce6598af57fb1032bf745763468d36eb7d"


def sha(data):
    return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class Part:
    entry: str
    rows: list
    ms: int
    target: int


def read_part(snapshot, expected):
    """只接受本次核对过的语法和来源。变更时留给人工复核，绝不按固定秒数裁片。"""
    base, entry, text = snapshot["base"], snapshot["entry"], snapshot["playlist"]
    if (not re.fullmatch(re.escape(ORIGIN) + r"/[A-Za-z0-9_/-]+\.m3u8", base)
            or ".." in base or not re.fullmatch(r"[0-9a-f]{64}", entry)
            or len(text) > 200000):
        raise ValueError("清单来源已变更")
    rows = text.splitlines()
    if (len(rows) < 185 or rows[:2] != ["#EXTM3U", "#EXT-X-VERSION:3"]
            or rows[2] not in ("#EXT-X-TARGETDURATION:7", "#EXT-X-TARGETDURATION:8")
            or rows[3] != "#EXT-X-MEDIA-SEQUENCE:0" or rows[-1] != "#EXT-X-ENDLIST"
            or rows.count(MARKER) != 1 or rows.count(BOUNDARY) != 2):
        raise ValueError("清单格式已变更")
    cut = rows.index(MARKER)
    if (cut not in (152, 154, 156) or rows[cut+1] != BOUNDARY or rows[cut+16] != BOUNDARY
            or (len(rows) - 22) % 2):
        raise ValueError("插入段边界异常")
    extra, program = [], []
    target = int(rows[2][-1])
    raw = total = Decimal(0)
    for i in (*range(4, cut, 2), *range(cut+2, cut+16, 2), *range(cut+17, len(rows)-1, 2)):
        ext, uri = rows[i:i+2]
        m = re.fullmatch(r"#EXTINF:([0-9](?:\.[0-9]{1,9})?),", ext)
        # TARGETDURATION 的上限用于按最近整数取整后的时长。
        if not m or not 0 < (duration := Decimal(m[1])) < target + Decimal("0.5"):
            raise ValueError("分片时长异常")
        raw += duration
        if cut < i < cut + 16:
            extra.append((duration * 1000, urljoin(base, uri)))
            continue
        if not re.fullmatch(r"[0-9a-f]{17}\.ts", uri):
            raise ValueError("节目包含非标准分片")
        program.extend([ext, urljoin(base, uri)])
        total += duration
    if (tuple(ms for ms, _ in extra) != EXTRA or sha("\n".join(url for _, url in extra)) != EXTRA_ID
            or abs(raw*1000 - expected) > 300 or len(set(program[1::2]))*2 != len(program)):
        raise ValueError("片长或插入段与复核记录不符")
    return Part(entry, program, round(total * 1000), target)


def assemble(parts):
    if len(parts) not in (1, 2) or len(set(p.entry for p in parts)) != len(parts):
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
    output.mkdir(exist_ok=False, parents=True)
    for key, text in data.items():
        (output / (key+".m3u8")).write_text(text, encoding="ascii")
    print("节目", len(data), "组成段", len(used))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.folder, args.output)
