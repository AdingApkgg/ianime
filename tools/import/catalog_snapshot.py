"""为已发布热门榜生成可重放的身份快照。网络失败时不替换上一份文件。"""
import argparse
import json
from pathlib import Path
import time

import identity


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("popular", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = identity.enrich(json.loads(args.popular.read_bytes()),json.loads(args.mapping.read_bytes()))
    effective = [identity.reviewed(r) for r in rows]
    media = {}
    for start in range(0,len(rows),50):
        if start:
            time.sleep(2.5)
        media.update(identity.fetch_media(r.get("anilist") for r in effective[start:start+50]))
    checked = sum(bool(identity.candidate(r,media.get(r.get("anilist")))) for r in effective)
    if not checked:
        raise ValueError("没有通过校验的日本动画")
    args.output.mkdir(parents=True,exist_ok=False)
    for name, data in [("catalog", rows), ("media", media)]:
        (args.output/(name+".json")).write_text(json.dumps(data,ensure_ascii=False),encoding="utf-8")
    print("verified",checked,"of",len(rows))


if __name__ == "__main__":
    main()
