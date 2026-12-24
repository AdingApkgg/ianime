"""从本地 bangumi-data 给日漫榜单补放送资料，不改变入选作品、身份和顺序。"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re


JST = timezone(timedelta(hours=9))
FORMATS = {"tv": "TV", "movie": "剧场版", "ova": "OVA", "web": "WEB"}
PLATFORMS = {
    "danime": "d 动画商店", "unext": "U-NEXT", "nicovideo": "Niconico",
    "bilibili": "哔哩哔哩", "bilibili_hk_mo_tw": "哔哩哔哩", "bilibili_tw": "哔哩哔哩",
    "bilibili_hk_mo": "哔哩哔哩", "gamer": "巴哈姆特动画疯", "gamer_hk": "巴哈姆特动画疯",
    "prime": "Prime Video", "abema": "ABEMA", "iqiyi": "爱奇艺", "qq": "腾讯视频",
    "youku": "优酷", "crunchyroll": "Crunchyroll", "netflix": "Netflix",
    "ani_one_asia": "Ani-One Asia", "ani_one": "Ani-One", "muse_tw": "木棉花",
    "muse_hk": "木棉花", "disneyplus": "Disney+", "mgtv": "芒果TV", "viu": "Viu",
    "acfun": "AcFun", "mytv": "myTV SUPER", "youtube": "YouTube",
}
FIELDS = ("beginAt", "endAt", "weeklyAt", "platforms", "format")


def _time(value):
    # 日期缺少明确时区时不能用运行机器的时区推算放送时刻。
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(JST)
    except (ValueError, OverflowError):
        return None


def _index(items):
    result = {}
    for item in items:
        if not isinstance(item, dict) or item.get("lang") != "ja" or not isinstance(item.get("sites"), list):
            continue
        sites = [s for s in item["sites"] if isinstance(s, dict) and s.get("site") == "bangumi"]
        if len(sites) != 1:
            continue
        value = sites[0].get("id")
        if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,11}", value):
            # 相同作品被拆成多条记录时，不能把某一段播期当成整季。
            sid = int(value)
            result[sid] = None if sid in result else item
    return result


def _fields(item, year):
    begin = _time(item.get("begin"))
    if not begin or begin.year != year:
        return {}
    fields = {"beginAt": int(begin.timestamp())}
    end = _time(item.get("end"))
    if end and end >= begin:
        fields["endAt"] = int(end.timestamp())
    # 只接受作品本身的周播规则。站点上架时间可能与首播不同，不能代替它。
    rule = item.get("broadcast")
    weekly = re.fullmatch(r"R/([^/]+)/P7D", rule) if isinstance(rule, str) else None
    first = _time(weekly[1]) if weekly else None
    if first and first >= begin and (not item.get("end") or end and first <= end):
        fields["weeklyAt"] = int(first.timestamp())
    kind = item.get("type")
    if isinstance(kind, str) and kind in FORMATS:
        fields["format"] = FORMATS[kind]
    platforms = list(dict.fromkeys(
        PLATFORMS[s["site"]] for s in item["sites"]
        if isinstance(s, dict) and isinstance(s.get("site"), str) and s["site"] in PLATFORMS
        and isinstance(s.get("id"), str) and s["id"].strip()
    ))
    if platforms:
        fields["platforms"] = platforms
    return fields


def enrich(rows, mapping):
    if not isinstance(rows, list) or not isinstance(mapping, dict) or not isinstance(mapping.get("items"), list):
        raise ValueError("榜单或放送资料格式不符")
    items = _index(mapping["items"])
    result = []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] < 1:
            raise ValueError("榜单缺少有效的 Bangumi ID")
        # 复核旧快照时清除过期的放送字段，绝不推算完结时间或写入当前连载状态。
        updated = {k: v for k, v in row.items() if k not in FIELDS}
        item = items.get(row["id"])
        if (item and row.get("country", "JP") == "JP" and row.get("nsfw", False) is False
                and row.get("type", 2) == 2):
            updated.update(_fields(item, row.get("year")))
        result.append(updated)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("popular", type=Path)
    parser.add_argument("mapping", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = enrich(json.loads(args.popular.read_bytes()), json.loads(args.mapping.read_bytes()))
    temp = args.output.with_suffix(args.output.suffix + ".new")
    temp.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(args.output)
    print("total", len(rows), {field: sum(field in row for row in rows) for field in FIELDS})


if __name__ == "__main__":
    main()
