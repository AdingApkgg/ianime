"""为已筛选的日漫目录生成小尺寸海报缓存。仅访问已核对的 Bangumi 图片地址。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock, local
import time

MAX_BYTES = 800_000
# 这三部在官方图片接口重定向到其他条目编号，已逐张核对作品名与版本。
# 只认复核过的完整路径，其他跨编号地址仍然拒绝。
REVIEWED = {
    118335: "0e/ca/212293_J3Bv5.jpg",  # 进击的巨人 第二季
    203861: "23/21/174544_wMupg.jpg",  # 超自然9人组
    19051: "6f/58/106688_lzDAj.jpg",   # 剧场版 佛兰德斯的狗
}


def urls(folder, allowed):
    found = {}
    for prefix in ("subjectsrank", "searchheat", "kazumi"):
        for file in sorted(folder.glob(prefix+"*.json")):
            for row in json.loads(file.read_bytes())["data"]:
                sid = row.get("id")
                if sid not in allowed or sid in found:
                    continue
                url = (row.get("images") or {}).get("common") or ""
                if re.fullmatch(r"https://lain\.bgm\.tv/r/400/pic/cover/l/[0-9a-f]{2}/[0-9a-f]{2}/"
                                + str(sid) + r"(?:_[a-zA-Z0-9]+)?\.(?:jpg|png|jpeg|webp)", url):
                    found[sid] = url
    for sid, path in REVIEWED.items():
        if sid in allowed:
            found.setdefault(sid, "https://lain.bgm.tv/r/400/pic/cover/l/"+path)
    return found


def extension(data):
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[-8:-4] == b"IEND":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and int.from_bytes(data[4:8],"little")+8 == len(data):
        return "webp"
    return None


def main():
    import requests

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("charts", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--missing-only", action="store_true", help="仅补榜单缓存没有的封面，查询官方图片接口")
    parser.add_argument("--after", type=int, default=0, help="只缓存新增短号的海报")
    parser.add_argument("--stop-file", type=Path, help="与同源任务共用限流标记")
    parser.add_argument("--jobs", type=int, choices=(1,2,3), help="并行连接数，仍受统一发起频率限制")
    args = parser.parse_args()
    rows = json.loads(args.snapshot.read_bytes())
    if args.after:
        rows = [r for r in rows if r["position"] > args.after]
    ordered = sorted(rows, key=lambda r: ((r["year"] or 0) < 2026, min((r.get("ranks") or {"all":9999}).values())))
    candidates = urls(args.charts, {r["id"] for r in rows})
    directory = args.output
    directory.mkdir(parents=True, exist_ok=True)
    queue = [r["id"] for r in ordered if (r["id"] in candidates) != args.missing_only]
    print("eligible", len(queue), "of", len(rows),flush=True)
    stop, gate, state = Event(), Lock(), local()
    present = {p.stem:p for p in directory.iterdir() if p.suffix in (".jpg", ".png", ".webp")}
    next_start = 0.0

    def stopped():
        if args.stop_file and args.stop_file.exists():
            stop.set()
        return stop.is_set()

    def blocked(code):
        if code in (401,403,412,429,503):
            stop.set()
            print("upstream stop",code,flush=True)
            if args.stop_file:
                args.stop_file.touch()
            return True
        return False

    def cache(sid):
        nonlocal next_start
        url = candidates.get(sid, f"https://api.bgm.tv/v0/subjects/{sid}/image?type=common")
        key = str(sid)+"-"+hashlib.sha256(url.encode()).hexdigest()[:12]
        if path := present.get(key):
            if extension(path.read_bytes()) == path.suffix[1:]:
                return "cached"
        with gate:
            if stopped() or stop.wait(max(0, next_start - time.monotonic())):
                return "stopped"
            next_start = time.monotonic()+(.60 if args.missing_only else .26)
        if not hasattr(state,"session"):
            state.session = requests.Session()
            state.session.headers["User-Agent"] = "iAnime/1.0 (https://github.com/AdingApkgg/ianime)"
        try:
            if args.missing_only:
                with state.session.head(url, allow_redirects=False, timeout=(4,7)) as pointer:
                    if blocked(pointer.status_code):
                        return str(pointer.status_code)
                    url = pointer.headers.get("Location","")
                    if pointer.status_code != 302 or not re.fullmatch(
                            r"https://lain\.bgm\.tv/r/400/pic/cover/l/[0-9a-f]{2}/[0-9a-f]{2}/"
                            + str(sid) + r"(?:_[a-zA-Z0-9]+)?\.(?:jpg|png|jpeg|webp)", url):
                        return "unresolved"
                if stopped():
                    return "stopped"
            with state.session.get(url, stream=True, allow_redirects=False, timeout=(4,7)) as response:
                if blocked(response.status_code):
                    return str(response.status_code)
                if response.status_code != 200 or not response.headers.get("Content-Type","").startswith("image/"):
                    return str(response.status_code)
                data = bytearray()
                for chunk in response.iter_content(16384):
                    data.extend(chunk)
                    if len(data)>MAX_BYTES:
                        return "oversize"
                ext = extension(data)
                if not ext:
                    return "invalid"
                tmp = directory/(key+".part")
                tmp.write_bytes(data)
                tmp.replace(directory/(key+"."+ext))
                return "stored"
        except requests.exceptions.SSLError:
            stop.set()
            return "TLS"
        except requests.RequestException as error:
            return type(error).__name__

    stats = {}
    with ThreadPoolExecutor(args.jobs or (1 if args.missing_only else 3)) as pool:
        for i,result in enumerate(pool.map(cache, queue),1):
            stats[result] = stats.get(result,0)+1
            if i%100==0 and not stop.is_set():
                print(i,stats,flush=True)
    print(stats)
    if stop.is_set():
        raise SystemExit("upstream stop")


if __name__ == "__main__":
    main()
