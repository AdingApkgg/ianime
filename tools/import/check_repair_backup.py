"""在原机离线核验分集修复归档。只读内存，不提取文件，不访问数据库。"""
import argparse
import csv
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import tarfile
import zlib


MB = 1024 * 1024
INDEX = {"audit.tsv", "original.jsonl.gz", "说明.txt", "regular-after-48.json", "files.sha256"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return sha256(raw).hexdigest()


def bounded(stream, size):
    raw = stream.read(size + 1)
    check(len(raw) <= size, "文件超过上限")
    return raw


def inflate(raw, limit):
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        return bounded(stream, limit)


def contents(path, expected):
    with path.open("rb") as stream:
        raw = bounded(stream, 32 * MB)
    check(digest(raw) == expected, "归档摘要不符")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(inflate(raw, 64 * MB)), mode="r:") as archive:
        for member in archive:
            name = member.name
            check(name in INDEX or re.fullmatch(r"batch[0-9]+[a-z]*/[1-9][0-9]*\.(before|after)\.json", name),
                  "归档成员名异常")
            check(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and member.sparse is None
                  and member.mode == 0o600 and not member.linkname and 0 < member.size <= 8 * MB
                  and name not in files and len(files) < 8192, "归档成员重复、类型或权限异常")
            files[name] = archive.extractfile(member).read()
    check(INDEX <= files.keys(), "缺少索引文件")
    sums = files.pop("files.sha256")
    check(sums == "".join(f"{digest(b)}  {p}\n" for p, b in sorted(files.items())).encode(),
          "包内文件清单或摘要不符")
    return files


def check_delta(changes, review, duration, number):
    source = review["provider"] + "-" + review["external"]
    position, chapter, seconds, measured, signature = changes[source].pop(number)
    check(not review.get("assembly") and position == review["position"] and chapter == review["chapter"]
          and seconds > 0 and measured > 0 and abs(duration * 1000 - measured) <= 1500
          and re.fullmatch("[0-9a-f]{64}", signature), "版本增量与切换回执不符")


def verify(path, expected, baseline):
    files = contents(path, expected)
    delta = json.loads(files.pop("regular-after-48.json"))
    with baseline.open("rb") as stream:
        check(delta["baseline"] == digest(bounded(stream, 8 * MB)), "基础版本不符")
    changes = delta["entries"]
    check(isinstance(changes, dict) and all(isinstance(x, dict) and x for x in changes.values()),
          "版本增量格式错误")
    originals = {}
    for line in io.BytesIO(inflate(files.pop("original.jsonl.gz"), 16 * MB)):
        old = json.loads(line)
        check(old["id"] not in originals, "旧快照行重复")
        originals[old["id"]] = old
    files.pop("说明.txt")
    rows = csv.reader(io.StringIO(files.pop("audit.tsv").decode()), delimiter="\t", strict=True)
    replaced, added = set(), set()
    for row in rows:
        check(len(row) == 14, "索引列数错误")
        (number, prior, provider, observed, current, site, pos, chapter, length,
         height, playback, stage, checksum, batch) = row
        match = re.fullmatch(r"repair([0-9]+)[a-z]*", stage)
        check(match and batch == "batch" + stage[6:], "批次不匹配")
        old_id, new_id = int(prior), int(current)
        check(old_id not in replaced and new_id not in added and new_id not in originals, "线路重复")
        prefix = f"{batch}/{prior}"
        before = files.pop(prefix + ".before.json")
        after = files.pop(prefix + ".after.json")
        first, last = json.loads(before), json.loads(after)
        check(digest(after) == checksum and digest(before) == last["before"], "前后回执摘要不符")
        old, new, review = first["old"], last["new"], first["review"]
        check(old == originals[old_id] and old_id == review["old_id"] and new_id == new["id"]
              and old["episode_id"] == new["episode_id"] == first["episode_id"]
              and old["provider"] == review["old_provider"] == provider
              and new["provider"] == first["replacement"]
              and all(x["enabled"] is True and x["available"] is True for x in (old, new)),
              "线路或旧快照不符")
        check(digest(old["manifest"].encode()) == review["old_hash"]
              and digest(new["manifest"].encode()) == first["expected"], "入口摘要不符")
        check(review["subject"] == delta["subject"] and review["provider"] == site
              and review["number"] == int(number) != int(observed) and review["position"] == int(pos)
              and review["chapter"] == int(chapter) != review["observed_chapter"]
              and review["old_card"] != review["new_card"], "章节、复核记录与索引不符")
        proof = first["evidence"]
        check(proof["episode"] == review["number"] and proof["frames"] >= 2
              and proof["height"] == int(height) > 0 and 60 < proof["time"] <= proof["duration"]
              and round(proof["duration"], 2) == float(length) and round(proof["time"], 1) == float(playback),
              "验播证据与索引不符")
        if int(match[1]) > 48:
            check_delta(changes, review, proof["duration"], number)
        replaced.add(old_id)
        added.add(new_id)
    check(replaced and not files and not any(changes.values()), "缺少记录或有多余回执、增量")
    return len(originals), len(replaced)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("sha256", help="事先核对过的归档 SHA-256")
    parser.add_argument("--baseline", type=Path, default=Path(__file__).with_name("chapter_editions.json"))
    args = parser.parse_args()
    try:
        original, switched = verify(args.archive, args.sha256, args.baseline)
    except (OSError, EOFError, zlib.error, tarfile.TarError, csv.Error, ValueError,
            KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        # 错误中可能带有原文件内容或地址，禁止回显。
        parser.exit(1, "归档未通过离线校验，请在原机核对备份、摘要及基础版本。\n")
    print(f"离线核对通过，原始快照 {original} 条，切换回执 {switched} 对。未核对线上状态。")


if __name__ == "__main__":
    main()
