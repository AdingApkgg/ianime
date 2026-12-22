"""仅发现在线片源。只读取公开元数据和有限的 Range 探针，不缓存影片。"""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit

import requests


def request(url, *, headers=None, params=None):
    return requests.get(url, params=params, headers=headers, stream=True,
                        timeout=(6, 15), allow_redirects=False)


def metadata(url, params=None):
    with request(url, params=params) as response:
        if response.status_code != 200:
            raise ValueError(f"元数据 HTTP {response.status_code}")
        body = response.raw.read(4 * 1024 * 1024 + 1, decode_content=True)
        if len(body) > 4 * 1024 * 1024:
            raise ValueError("元数据过大")
        return json.loads(body)


def mirror(url, size):
    # 同一条目、摘要和长度之外，再比对两个节点的首尾样本。
    chunks = []
    for start in [0, size - 1024]:
        with request(url, headers={"Range": f"bytes={start}-{start+1023}",
                                   "Accept-Encoding": "identity"}) as response:
            if response.status_code != 206 or response.headers.get("Content-Range") != (
                    f"bytes {start}-{start+1023}/{size}"):
                raise ValueError(f"镜像 Range 不可用 HTTP {response.status_code}")
            chunk = response.raw.read(1025)
            if len(chunk) != 1024:
                raise ValueError("镜像返回长度异常")
            chunks.append(chunk)
    if chunks[0][4:8] != b"ftyp":
        raise ValueError("镜像没有返回 MP4")
    return chunks


def resolve(config, episode):
    item = episode["item"]
    if not re.fullmatch(r"[a-z0-9_.-]+", item):
        raise ValueError("条目标识无效")
    data = metadata("https://archive.org/metadata/" + item)
    info = data["metadata"]
    if info["identifier"] != item or info["licenseurl"] != config["series"]["license"]:
        raise ValueError("条目或授权已变更，需人工确认")
    file = next((f for f in data["files"] if f.get("sha1") == episode["sha1"]
                 and f["source"] == "original" and f["name"].lower().endswith(".mp4")), None)
    if not file or not re.fullmatch("[0-9a-f]{40}", file["sha1"]):
        raise ValueError("发行文件版本已变更，需人工确认")
    directory = data["dir"]
    if not re.fullmatch(r"/[0-9]+/items/" + re.escape(item), directory):
        raise ValueError("条目目录无效")
    urls = []
    for host in sorted({data.get("d1") or "", data.get("d2") or ""}):
        if host and re.fullmatch(r"[a-z0-9]+\.[a-z]{2}\.archive\.org", host):
            urls.append(f"https://{host}{directory}/{quote(file['name'], safe='')}")
    if len(urls) < 2:
        raise ValueError("不足两个独立镜像")
    size = int(file["size"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        samples = list(pool.map(lambda url: mirror(url, size), urls))
    if samples[0] != samples[1]:
        raise ValueError("镜像版本不一致")
    lines = [{"name": config["name"] + f" {i+1}", "manifest": url, "quality": str(file["height"]) + "P",
              "asset_key": "ia:" + file["sha1"], "byte_length": size,
              "origin": "https://archive.org/details/" + item, "license": info["licenseurl"]}
             for i, url in enumerate(urls)]
    return {**episode, "duration": round(float(file["length"])), "lines": lines,
            "thumbnail": "https://archive.org/services/img/" + item}


def maccms(config):
    """按授权方指定的作品 ID 发现更新，按原话号合并多组播放地址。"""
    url = config["endpoint"]
    if urlsplit(url).scheme != "https" or not str(config["vod_id"]).isdigit():
        raise ValueError("请使用 HTTPS 接口和数字 vod_id")
    records = metadata(url, {"ac": "detail", "ids": config["vod_id"]})["list"]
    record = next((x for x in records if str(x["vod_id"]) == str(config["vod_id"])), None)
    if not record or record["vod_name"].strip() != config["expected_title"]:
        raise ValueError("来源作品身份变化，需人工确认")
    if record.get("vod_area") and record["vod_area"].strip() not in ("日本", "JP", "Japan"):
        raise ValueError("来源产地与日本动画不符")
    by_number = {}
    for group, links in zip(record["vod_play_from"].split("$$$"),
                            record["vod_play_url"].split("$$$"), strict=True):
        if group not in config["groups"]:
            continue
        for entry in links.split("#"):
            label, _, media = entry.partition("$")
            found = re.fullmatch(r"(?:第)?(\d{1,5})(?:集|话)?", label.strip())
            if not found:
                continue
            part = urlsplit(media)
            if (part.scheme != "https" or part.hostname not in config["hosts"] or part.username
                    or not part.path.lower().endswith((".m3u8", ".mp4"))):
                continue
            number = int(found[1])
            lines = by_number.setdefault(number, [])
            if not any(l["manifest"] == media for l in lines):
                lines.append({"name": config["name"] + " · " + group, "manifest": media,
                              "quality": "在线", "origin": config["series"]["homepage"],
                              "license": config["series"].get("license")})
    if not by_number:
        raise ValueError("未识别到已允许的播放组和分集")
    for number, lines in sorted(by_number.items()):
        yield {"number": number, "title": config["series"]["title"] + f" 第 {number} 集",
               "synopsis": "", "thumbnail": config["series"]["artwork"],
               "duration": config.get("duration_by_episode", {}).get(str(number), config.get("duration_seconds")),
               "lines": lines}


def check_stream(line):
    with request(line["manifest"], headers={"Range": "bytes=0-1023"}) as r:
        if r.status_code not in (200, 206):
            raise ValueError(f"在线源 HTTP {r.status_code}")
        sample = r.raw.read(1024, decode_content=True)
        hls = urlsplit(line["manifest"]).path.lower().endswith(".m3u8")
        if not (sample.strip().startswith(b"#EXTM3U") if hls else sample[4:8] == b"ftyp"):
            raise ValueError("播放地址未返回媒体")
