"""按站点翻页获取候选条目。这里只负责采集列表，作品身份和可播性需分别核验。"""
from dataclasses import dataclass, field
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from lxml import html

import kazumi
import online_sources
from public_net import public_network, public_url


@dataclass(frozen=True)
class FeedItem:
    source: str
    title: str
    year: int | None
    area: str
    updated: str
    revision: str
    data: dict = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class FeedPage:
    items: list[FeedItem]
    page: int
    page_count: int | None
    has_next: bool
    raw_count: int
    boundary: str = ""


def hourly(cfg):
    return cfg.get("kind") == "maccms" and cfg.get("incremental_hours") is True


def load_providers(path=None):
    providers = json.loads(Path(path or Path(__file__).with_name("providers.json")).read_bytes())
    if not isinstance(providers, list) or not providers:
        raise ValueError("缺少来源列表")
    ids = set()
    for cfg in providers:
        if (cfg.get("kind") not in ("maccms", "html")
                or not re.fullmatch(r"[a-z0-9-]+", cfg.get("id", ""))
                or not re.fullmatch(r"[A-Za-z0-9_-]+", cfg.get("rule", ""))
                or cfg["id"] in ids):
            raise ValueError("来源列表配置无效或重复")
        ids.add(cfg["id"])
        if cfg["kind"] == "maccms":
            names = cfg.get("type_names", [])
            if not isinstance(names, list) or not (cfg.get("type_id") or names):
                raise ValueError("请指定动画分类")
        _endpoint(cfg, 1)
        if cfg["kind"] == "html":
            if "{page}" not in cfg["endpoint"]:
                raise ValueError("分类地址缺少翻页参数")
            _endpoint(cfg, 2)
    # 同一站的剧场版与连载使用独立游标，共用规则名，不能为同一集凑两条线路。
    movies = [{**cfg, **cfg["film"], "id": cfg["id"]+"-film", "single": True}
              for cfg in providers if "film" in cfg]
    if any(m["id"] in ids or not m.get("type_id") for m in movies):
        raise ValueError("电影分类配置冲突")
    return [p for p in providers + movies if p.get("enabled", True) is True]


def _endpoint(cfg, page):
    url = cfg.get("first_endpoint") if page == 1 else None
    url = url or cfg["endpoint"].replace("{page}", str(page))
    if not public_url(url) or not kazumi.allowed(url, cfg["site_hosts"]):
        raise ValueError("目录地址不在站点白名单内")
    return url


def _text(value):
    # lxml 的 XPath 属性值是 str 的子类。
    return unescape(str(value)).strip() if isinstance(value, str) or type(value) is int else ""


def _number(value):
    raw = _text(value)
    if not re.fullmatch(r"[0-9]{1,10}", raw):
        raise ValueError("无效的目录分页数据")
    return int(raw)


def _year(value):
    year = _text(value)
    return int(year) if re.fullmatch(r"(?:19|20)[0-9]{2}", year) else None


def _revision(*parts):
    return sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


_PLAYER = re.compile(r"[A-Za-z0-9_-]{1,80}")


def _playback_fields(row):
    """将 MacCMS 的 dl 对象按原始键序展开，供摘要和数据库共用同一份播放字段。"""
    dl = row.get("dl")
    if not dl:
        return row
    if not isinstance(dl, dict) or any(
            not isinstance(name, str) or not _PLAYER.fullmatch(name)
            or not isinstance(group, str) or not group.strip("# \t\r\n") or "$$$" in group
            for name, group in dl.items()):
        raise ValueError("播放组对象格式无效")
    names, urls = "$$$".join(dl), "$$$".join(dl.values())
    if row.get("vod_play_from") or row.get("vod_play_url"):
        if row.get("vod_play_from") not in (names, ",".join(dl)) or row.get("vod_play_url") != urls:
            raise ValueError("播放组对象与播放字段冲突")
    return {**row, "vod_play_from": names, "vod_play_url": urls}


def _maccms_item(cfg, row):
    if not isinstance(row, dict):
        raise ValueError("目录条目格式无效")
    if cfg.get("type_id") and _text(row.get("type_id")) != str(cfg["type_id"]):
        return None
    if cfg.get("type_names") and _text(row.get("type_name")) not in cfg["type_names"]:
        return None
    area = _text(row.get("vod_area"))
    year = _year(row.get("vod_year"))
    source = _text(row.get("vod_id"))
    title = _text(row.get("vod_name"))
    if (area not in ("日本", "JP", "Japan") or not year or not title
            or not re.fullmatch(r"[1-9][0-9]{0,17}", source)):
        return None
    try:
        row = _playback_fields(row)
    except ValueError:
        # 坏条目不能阻断同页其他作品。
        return None
    updated = _text(row.get("vod_time"))
    revision = _revision(title, year, area, updated, row.get("vod_remarks"), row.get("vod_total"),
                         row.get("vod_play_from"), row.get("vod_play_url"))
    return FeedItem(source, title, year, area, updated, revision, row)


def _deduplicate(items):
    unique = {}
    for item in items:
        if item is not None:
            if item.source in unique and unique[item.source].revision != item.revision:
                raise ValueError("同一目录 ID 对应多个版本")
            unique[item.source] = item
    return list(unique.values())


def parse_maccms(cfg, raw, page=1, *, hours=None):
    response = json.loads(raw)
    # 如意无新增时可能省略 list 或返回 null。只接受增量首页明确报告零条、零页的成功响应。
    if (cfg.get("nullable_empty_window") is True and hourly(cfg) and hours is not None and page == 1
            and isinstance(response, dict) and _text(response.get("code")) == "1"
            and response.get("list") is None and _text(response.get("page")) == "1"
            and _text(response.get("total")) == "0" and _text(response.get("pagecount")) == "0"):
        response["list"] = []
    if (not isinstance(response, dict) or _text(response.get("code", 1)) not in ("1", "200")
            or not isinstance(response.get("list"), list)):
        raise ValueError("无效的 MacCMS 目录响应")
    rows = response["list"]
    if _number(response.get("page")) != page:
        raise ValueError("源站返回页码与请求不符")
    count = _number(response.get("pagecount"))
    # 部分目录总数包含已下架条目，末两页可能都为空。仅对定期回查尾页的源放行。
    sparse_tail = cfg.get("recheck_tail") is True and page > 1 and page == count - 1
    if (page > count and rows) or (page < count and not rows and not sparse_tail):
        raise ValueError("源站页数与条目数不符")
    items = _deduplicate(_maccms_item(cfg, row) for row in rows)
    # 本页未命中日本动画也要继续翻页。
    # 仅记录原始页的顺序和版本时间。非日漫也占页，不能用过滤后的条目判断翻页漂移。
    boundary = _revision([(r.get("vod_id"), r.get("vod_time")) for r in rows]) if hourly(cfg) else ""
    return FeedPage(items, page, count, page < count, len(rows), boundary)


_FEATURE = re.compile(r"(?:正片|HD|BD|蓝光|高清|超清|720P|1080P|4K)(?:日语|日文|双语)?(?:中字|中字幕|中文字幕|高清|完整版)?", re.I)


def _play_groups(item):
    fields = _playback_fields(item.data)
    players, urls = fields.get("vod_play_from"), fields.get("vod_play_url")
    if not isinstance(players, str) or not isinstance(urls, str):
        raise ValueError("缺少播放组或地址")
    # 官方接口按 from 筛选多组时，只有播放器编码改用逗号连接。
    delimiter = "," if "," in players else "$$$"
    names = [part.strip() for part in players.split(delimiter)]
    if "$$$$" in urls:
        raise ValueError("分集字段与组分隔符重叠")
    groups = urls.split("$$$")
    if len(names) != len(groups) or len(set(names)) != len(names):
        raise ValueError("播放组与地址组数不符")
    if any(not name or len(name) > 80 or re.search(r"[$#，]", name)
           or (delimiter == "," and not _PLAYER.fullmatch(name)) for name in names):
        raise ValueError("播放组编码无效")
    grouped = {}
    for name, group in zip(names, groups):
        entries = [entry for entry in group.split("#") if entry.strip()]
        if not entries:
            raise ValueError("存在空播放组")
        grouped[name] = entries
    return grouped


# 正篇以外的原始标签。按 Bangumi、AniList、发行年和正篇数限定，绝不丢弃整数话号。
_EXTRA_LABELS = {
    (20831, 2255, 1985, 38): {"OVA特别篇第1集", "OVA特别篇第2集", "OVA特别篇第3集"},
    (499169, 178052, 2025, 48): {"第12.5集", "第24.5集", "第28.5集", "第36.5集"},
    (315060, 124060, 2022, 24): {"第12.5集"},
    (5654, 8086, 2010, 24): {"第15.5集"},
    (3828, 1569, 2006, 12): {"SP"},
    (73016, 1244, 1990, 3): {"SP"},
    (129805, 21126, 2017, 12): {"第OVA集"},
    (240037, 102436, 2018, 10): {"第OVA集"},
}


def archive_main(item, row):
    """按标签分开正篇和特典，不移动任何正篇编号；随后仍逐组检查全季。"""
    total = row["max_episode"]
    key = row["id"], row["series"]["anilist_id"], item.year, total
    extras = _EXTRA_LABELS.get(key, ())
    raw = _play_groups(item)
    main, bonus, kept = {}, set(), set()
    changed = False
    for player, entries in raw.items():
        seen = set()
        group = []
        for entry in entries:
            original, sep, url = entry.partition("$")
            label = original.strip()
            path = url.strip().partition("?")[0].partition("$")[0]
            if label in extras:
                if label in seen or not public_url(url.strip()):
                    raise DetailConflict("特典标签重复或地址异常")
                seen.add(label)
                bonus.add(path)
                changed = True
                continue
            if total > 1 and label == f"第{total}集完结":
                entry = f"第{total}集" + sep + url
                changed = True
            elif (total == len(entries) == 1 and row["_identity"]["format"] == "OVA"
                  and label == f"OVA{item.year}"):
                entry = "第1集" + sep + url
                changed = True
            group.append(entry)
            kept.add(path)
        main[player] = "#".join(group)
    if bonus & kept:
        raise DetailConflict("特典和正篇共用地址")
    if not changed:
        return item
    return FeedItem(item.source, item.title, item.year, item.area, item.updated, item.revision,
                    {"vod_play_from": "$$$".join(main), "vod_play_url": "$$$".join(main.values())})


def special_item(item, label, source, title, year):
    """只为已复核的独立特别篇提取精确标签，正片的编号和播放表保持原样。"""
    if not label or item.area not in ("日本", "JP", "Japan") or not _year(year):
        raise ValueError("特别篇身份无效")
    selected = {}
    for name, entries in _play_groups(item).items():
        matches = [entry.partition("$")[2] for entry in entries if entry.partition("$")[0] == label]
        if len(matches) > 1:
            raise ValueError("同一播放组存在重复特别篇标签")
        if matches:
            link = matches[0].strip()
            if ("$" not in link.partition("?")[0] and public_url(link)
                    and kazumi.MEDIA.search(urlsplit(link).path)):
                selected[name] = "第1集$" + link
    if not selected:
        raise ValueError("缺少指定特别篇的有效直链")
    data = {"vod_play_from": "$$$".join(selected), "vod_play_url": "$$$".join(selected.values())}
    revision = _revision(item.source, label, source, title, year, item.area, data)
    return FeedItem(source, title, year, item.area, item.updated, revision, data)


def roads(item, max_episode, *, feature_label=None, reject_overflow=False, final_number=None):
    """只读 MacCMS 详情自带的正片直链。整季上限由已核对的作品身份提供。"""
    if type(max_episode) is not int or max_episode < 1:
        raise ValueError("无效的作品集数")
    groups = _play_groups(item)
    result = {name: [] for name in groups}
    for name, entries in groups.items():
        for entry in entries:
            label, _, link = entry.partition("$")
            label = "".join(unicodedata.normalize("NFKC", label).split())
            # 仅接受精确复核的末集号，不能把“完结篇”等独立条目当成正片。
            if final_number and label == f"第{final_number}集完结":
                label = f"第{final_number}集"
            if max_episode == 1 and len(entries) == 1:
                if (_FEATURE.fullmatch(label) or (feature_label and label == feature_label)
                        or (_year(item.year) and label == f"剧场版{item.year}")):
                    label = "第1集"
            number = re.fullmatch(kazumi.NUMBER, label)
            if reject_overflow and number and int(number[1]) > max_episode:
                raise DetailConflict("站点正片编号超过核定集数，需复核合并版或特别篇")
            if not number or not 1 <= int(number[1]) <= max_episode:
                continue
            link = link.strip()
            player = name
            # 查询串中的 $ 可以属于签名，不能拆分、解码或重新编码。
            if "$" in link.partition("?")[0]:
                if "?" in link:
                    continue
                link, _, player = link.partition("$")
                if not _PLAYER.fullmatch(player) or player not in result:
                    continue
            if public_url(link) and kazumi.MEDIA.search(urlsplit(link).path):
                result[player].append((label, link))
    return [(name, links) for name, links in result.items() if links]


def _first(node, selector):
    if not selector:
        return ""
    values = kazumi.relative(node, selector)
    if not isinstance(values, list):
        return _text(values)
    if not values:
        return ""
    value = values[0]
    return _text(value.text_content() if hasattr(value, "text_content") else value)


def _target(link):
    u = urlsplit(link)
    return u.path + ("?" + u.query if u.query else "")


class DetailConflict(ValueError):
    """站点标明的作品身份与待绑定条目冲突。"""


def html_links(cfg, item, row, *, archive=False, detail_html=None):
    """只有通过名称、产地、年份和详情 ID 复核后才返回本站播放页。"""
    selectors = cfg["detail_xpath"]
    hosts = cfg["site_hosts"]
    detail = urljoin(cfg["endpoint"], item.source)
    source = re.fullmatch(cfg["detail_pattern"], item.source)
    if not source or not kazumi.allowed(detail, hosts):
        raise DetailConflict("详情地址冲突")
    doc = html.fromstring(kazumi.fetch(detail,hosts) if detail_html is None else detail_html)
    title, area, year = (_first(doc, selectors[k]) for k in ("title","area","year"))
    if cfg["id"]=="age":
        year = year[:4] if re.fullmatch(r"\d{4}(?:-\d\d-\d\d)?",year) else ""
    if not title or not area or not _year(year):
        raise ValueError("详情页身份不完整")
    if (area not in ("日本","JP","Japan") or int(year) != row["series"]["year"]
            or kazumi.normalize(title) != kazumi.normalize(item.title)):
        raise DetailConflict("详情页身份不符")
    if cfg["id"]=="age":
        yield from online_sources.age_links(doc,source[1],row,_first(doc,selectors["native"]),
                                            _first(doc,selectors["format"]), archive=archive)
        return
    if cfg["id"]=="dytt":
        yield from online_sources.dytt_links(doc,_first(doc,selectors["genre"]),
                                            _first(doc,selectors["language"]))
        return
    total = row["_identity"].get("episodes")
    for i,road in enumerate(doc.xpath(selectors["roads"]),1):
        entries = kazumi.relative(road,selectors["play"])
        if archive:
            # 归档必须逐条核对原始集标和站点播放序号，不略过预告、特典或编号冲突。
            if cfg["id"] not in ("wydm", "dm84") or len(entries) != total:
                continue
            group = {}
            single = row["_identity"]["format"] if total == 1 else None
            for el in entries:
                value = "".join(unicodedata.normalize("NFKC",el.text_content()).split())
                n = online_sources.archive_label(value, single)
                if cfg["id"] == "dm84" and re.fullmatch(r"0*[1-9][0-9]{0,4}", value):
                    n = int(value)
                path = el.get("href", "")
                parsed = re.fullmatch(selectors["pattern"], path)
                link = urljoin(detail, path)
                if (not n or n in group or n>total or not parsed or parsed[1]!=source[1]
                        or not path.endswith(f"-{i}-{n}.html") or not public_url(link)
                        or not kazumi.allowed(link,hosts) or value.endswith("完结") and n!=total):
                    break
                group[n] = link
            else:
                for n,link in group.items():
                    yield n, str(i), link
            continue
        for el in entries:
            value = "".join(unicodedata.normalize("NFKC",el.text_content()).split())
            if total == 1 and _FEATURE.fullmatch(value):
                value = "第1集"
            number = re.fullmatch(kazumi.NUMBER,value)
            link = urljoin(detail,el.get("href",""))
            parsed = urlsplit(link)
            player = re.fullmatch(selectors["pattern"],parsed.path)
            if (not number or not player or player[1]!=source[1] or parsed.query or parsed.fragment
                    or not public_url(link) or not kazumi.allowed(link,hosts)):
                continue
            yield int(number[1]), str(i), link


def parse_html(cfg, raw, page=1):
    doc = html.fromstring(raw)
    if cfg["id"]=="age":
        # 站点返回的同站链接有 HTTP 和编码后的日本分类，始终重建为本地 HTTPS 地址。
        for a in doc.xpath("//a[@href]"):
            href = a.get("href")
            if href.startswith("http://www.agedm.io/"):
                href = href[len("http://www.agedm.io"):]
            a.set("href",href.replace("-%E6%97%A5%E6%9C%AC-all-all","-日本-all-all"))
    selectors = cfg["xpath"]
    entries = doc.xpath(selectors["items"])
    if not entries:
        raise ValueError("未找到目录条目，需检查分类页结构")
    base = _endpoint(cfg, page)
    items = []
    for entry in entries:
        href = _first(entry, selectors["source"])
        title = _first(entry, selectors["title"])
        if not href or not title:
            continue
        try:
            link = urljoin(base, href)
        except ValueError:
            continue
        if not public_url(link) or not kazumi.allowed(link, cfg["site_hosts"]):
            continue
        source = urlsplit(link).path
        if not re.fullmatch(cfg["detail_pattern"], source):
            continue
        area = _first(entry, selectors.get("area"))
        if area and area not in ("日本", "JP", "Japan"):
            continue
        value = _first(entry, selectors.get("year"))
        year = _year(value[:4] if cfg["id"]=="age" and re.fullmatch(r"\d{4}-\d\d-\d\d",value) else value)
        updated = _first(entry, selectors.get("updated"))
        status = _first(entry, selectors.get("status"))
        items.append(FeedItem(source, title, year, area, updated, _revision(title, year, area, updated, status)))
    # 仅使用站点的下一页提示。实际请求仍从本地配置生成，不跟随远端提供的任意链接。
    next_page = bool(doc.xpath(selectors["next"])) if selectors.get("next") else False
    count = None
    if selectors.get("last"):
        last = _first(doc, selectors["last"])
        prefix, suffix = _target(cfg["endpoint"]).split("{page}")
        match = re.fullmatch(re.escape(prefix) + r"([0-9]+)" + re.escape(suffix), last)
        if match:
            count = _number(match[1])
            if count < page or (page < count and not next_page):
                raise ValueError("分类页翻页信息不匹配")
            next_page = page < count
        if next_page and _first(doc, selectors["next"]) != _target(_endpoint(cfg, page + 1)):
            raise ValueError("分类页返回页码与请求不符")
    # HTML 同页可能出现指向同一详情的两个不同标题。只排除冲突 ID，不能卡死整站翻页。
    by_id, conflicts = {}, set()
    for item in items:
        if item.source in by_id and by_id[item.source].revision != item.revision:
            conflicts.add(item.source)
        by_id[item.source] = item
    valid = [item for key, item in by_id.items() if key not in conflicts]
    return FeedPage(valid, page, count, next_page, len(entries))


def fetch_page(cfg, page=1, hours=None):
    if type(page) is not int or page < 1 or (hours is not None and (type(hours) is not int or hours < 1)):
        raise ValueError("页码和增量窗口必须为正整数")
    endpoint = _endpoint(cfg, page)
    params = {}
    if cfg["kind"] == "maccms":
        params = {**cfg.get("params", {}), "ac": "detail", "pg": page}
        # 时间窗口由追更游标决定。历史回填和无时间限制的复查不得继承固定 h。
        params.pop("h", None)
        if cfg.get("type_id"):
            params["t"] = cfg["type_id"]
        if hours is not None:
            params["h"] = hours
    elif cfg["kind"] != "html":
        raise ValueError("未知的来源目录类型")
    if kazumi.site_proxy.get():
        raw = kazumi.fetch(endpoint, cfg["site_hosts"], params=params)
    else:
        with public_network() as (proxy, _):
            raw = kazumi.fetch(endpoint, cfg["site_hosts"], params=params, proxy=proxy)
    if cfg["kind"] == "maccms":
        return parse_maccms(cfg, raw, page, hours=hours)
    return parse_html(cfg, raw, page)
