"""按 KazumiRules 声明的 XPath 和 API 规则检索日漫。"""
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from functools import lru_cache
from html import unescape
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tarfile
import time
import unicodedata
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

from lxml import html
import regex
import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError
from public_net import public_url

site_proxy = ContextVar("site_proxy", default=None)
_catalog_session = ContextVar("catalog_session", default=None)
REPO = "https://raw.githubusercontent.com/Predidit/KazumiRules/"
MEDIA = re.compile(r"\.(?:mp4|m3u8)$", re.I)
NUMBER = r"(?i)(?:第|EP(?:ISODE)?\.?)?(\d{1,5})(?:\.0+)?(?:集|话|話)?"
JP_QUERY = """query($id:Int!){Media(id:$id,type:ANIME){
    id countryOfOrigin title{native} episodes startDate{year} duration
}}"""


def allowed(link, hosts):
    u = urlsplit(link)
    return (isinstance(hosts, list) and u.scheme == "https" and u.hostname in hosts
            and u.port is None and u.username is None
            and "\\" not in link and not any(c.isspace() for c in link))


@contextmanager
def catalog_session(budget=None):
    """每次目录扫描单独复用 CONNECT 和 TLS，不跨站、跨任务或带到播放请求。"""
    with requests.Session() as session:
        session.trust_env = False
        token = _catalog_session.set((session, budget))
        try:
            yield
        finally:
            _catalog_session.reset(token)


def fetch(link, hosts, method="GET", *, proxy=None, **options):
    if method not in ("GET", "POST") or not allowed(link, hosts):
        raise ValueError("请求地址或方法未获来源配置允许")
    proxy = proxy or site_proxy.get()
    proxies = {"https": proxy} if proxy else None
    catalog = _catalog_session.get() if method == "GET" and proxy else None
    if catalog is not None:
        session, budget = catalog
        with budget.page() if budget is not None else nullcontext():
            return _catalog_read(session, link, proxies, options, budget)
    return _read(requests.request, method, link, proxies, (7, 12), options)


def _catalog_read(session, link, proxies, options, budget):
    # 只重试一次传输故障。证书、HTTP 状态、内容校验失败保持原有停止策略。
    connect = budget.connect_timeout if budget is not None else 10
    delay = 1.2
    for attempt in range(2):
        read = 20
        if budget is not None:
            # CONNECT 和 TLS 也可能抛出 ReadTimeout。只给读操作剩余的整页时间。
            read = budget.remaining()
            if read <= connect:
                raise requests.ReadTimeout("目录页读取超时")
            budget.attempts += 1
            budget.headers_ms = None
        try:
            data = _read(session.request, "GET", link, proxies, (connect, read), options, budget)
        except (requests.Timeout, requests.ConnectionError, ProtocolError, ReadTimeoutError) as exc:
            if isinstance(exc, requests.exceptions.SSLError) and "UNEXPECTED_EOF_WHILE_READING" not in str(exc):
                raise
            if budget is not None and not budget.remaining():
                raise requests.ReadTimeout("目录页读取超时") from exc
            if attempt or (budget is not None and budget.remaining() <= connect + delay):
                raise
            time.sleep(delay)
        else:
            if budget is not None and not budget.remaining():
                raise requests.ReadTimeout("目录页读取超时")
            return data


def _read(request, method, link, proxies, timeout, options, budget=None):
    with request(method, link, stream=True, allow_redirects=False, timeout=timeout,
                 proxies=proxies, **options) as response:
        if budget is not None:
            budget.headers_ms = budget.elapsed_ms()
        if response.status_code != 200:
            raise ValueError(f"来源 HTTP {response.status_code}")
        limit = 4 * 1024 * 1024
        raw = response.raw.read(limit+1, decode_content=True)
        if len(raw) > limit:
            raise ValueError("页面或规则过大")
        return raw.decode("utf-8-sig")


@lru_cache(maxsize=256)
def lookup(anilist_id, hour):
    raw = fetch("https://graphql.anilist.co", ["graphql.anilist.co"], "POST",
                json={"query": JP_QUERY, "variables": {"id": anilist_id}})
    return json.loads(raw)["data"]["Media"]


def verify_japan(series, item=None):
    identity = series.get("anilist_id")
    if type(identity) is not int or identity <= 0 or not series.get("native_title"):
        raise ValueError("仅接收提供 AniList ID 和原名的日本动画")
    if item is None:
        item = lookup(identity, int(time.time() // 3600))
    if (not item or item["id"] != identity or item["countryOfOrigin"] != "JP"
            or item["startDate"]["year"] != series["year"]
            or item["title"]["native"] != series["native_title"]):
        raise ValueError("作品产地、原名或首播年份未通过日本动画校验")
    return item


def remote_file(ref, filename):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ref):
        raise ValueError("规则库版本无效")
    return fetch(REPO + ref + "/" + filename, ["raw.githubusercontent.com"],
                 proxy=os.getenv("IANIME_RULE_PROXY"))


@lru_cache(maxsize=16)
def catalog(ref, slot):
    return {r["name"]: r for r in json.loads(remote_file(ref, "index.json"))}


@lru_cache(maxsize=4)
def snapshot(ref, slot):
    """同一提交的一份快照，索引和规则不跨版本。只读根目录 JSON，不解包到磁盘。"""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ref):
        raise ValueError("规则库版本无效")
    url = "https://codeload.github.com/Predidit/KazumiRules/tar.gz/" + ref
    proxy = os.getenv("IANIME_RULE_PROXY")
    with requests.get(url, stream=True, timeout=(7, 20), allow_redirects=False,
                      proxies={"https": proxy} if proxy else None) as response:
        if response.status_code != 200:
            raise ValueError(f"规则库 HTTP {response.status_code}")
        buf = response.raw.read(4194305)
    return parse_snapshot(buf)


def parse_snapshot(buf):
    if len(buf) > 4194304:
        raise ValueError("规则快照过大")
    files = {}
    with tarfile.open(fileobj=BytesIO(buf), mode="r:gz") as archive:
        for item in archive:
            match = re.fullmatch(r"[^/]+/([A-Za-z0-9_-]{1,80})\.json", item.name)
            if item.isfile() and match:
                if item.size > 131072 or len(files) >= 512 or match[1] in files:
                    raise ValueError("快照包含过大或重复的规则")
                files[match[1]] = archive.extractfile(item).read().decode("utf-8-sig")
    indexed = {r["name"]: r for r in json.loads(files.pop("index"))}
    if not indexed or not indexed.keys() <= files.keys():
        raise ValueError("规则快照不完整")
    return indexed, files


# 上游两套旧 XPath 已经与实际页面不符。只修正这两份快照的选择器，
# 新版规则、用户编辑过的文件及网络访问限制均保持原样。
XPATH_FIXES = {
    # 9ciyuan 1.3
    "6ea22f740ac9be76328c9cbb828d489ffa48edf009262fcacd92940284b8739e": (
        "//div[contains(concat(' ',normalize-space(@class),' '),' module-card-item ')]",
        ".//div[@class='module-card-item-title']/a",
        "//div[@class='module-play-list']",
        ".//a[@class='module-play-list-link']",
    ),
    # brovod 1.1
    "8c7da9d3e44cdec03f649d07858f33520d5a4d8566a4a8eacea325d11e96705d": (
        "//div[contains(concat(' ',normalize-space(@class),' '),' search-box ')]",
        ".//div[contains(concat(' ',normalize-space(@class),' '),' thumb-txt ')]/a",
        "//ul[contains(concat(' ',normalize-space(@class),' '),' anthology-list-play ')]",
        ".//li/a",
    ),
}


def load_rule(cfg):
    name = cfg["rule"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", name):
        raise ValueError("规则名无效")
    entry = None
    if "_raw" in cfg:
        raw, entry = cfg["_raw"], cfg["_entry"]
    elif cfg.get("rule_file"):
        raw = Path(cfg["rule_file"]).read_text(encoding="utf-8-sig")
    else:
        ref = cfg.get("ref", "main")
        entry = catalog(ref, int(time.time() // 300)).get(name)
        if not entry:
            raise ValueError("规则未在 KazumiRules 当前索引发布")
        raw = remote_file(ref, name + ".json")
    rule = json.loads(raw)
    if rule.get("type") != "anime" or rule.get("name") != name or not 1 <= int(rule["api"]) <= 10:
        raise ValueError("规则身份或 API 版本不匹配")
    if entry and entry["version"] != rule["version"]:
        raise ValueError("规则与索引版本不一致")
    if ((entry or {}).get("antiCrawlerEnabled") or (rule.get("antiCrawlerConfig") or {}).get("enabled")
            or rule.get("antiCrawlerEnabled")):
        raise ValueError("来源需要交互验证，未启用")
    if "_raw" in cfg and "site_hosts" not in cfg:
        endpoints = [rule["baseURL"], rule.get("searchURL")]
        for key in ("searchApiConfig", "chapterApiConfig"):
            spec = rule.get(key) or {}
            endpoints.extend((spec.get(k) or {}).get("url") for k in ("request", "episodePage"))
        cfg["site_hosts"] = sorted({urlsplit(s).hostname for s in endpoints if s and public_url(s)})
    if not allowed(rule["baseURL"], cfg["site_hosts"]):
        raise ValueError("站点未通过 HTTPS 域名校验")
    for mode in ("searchMode", "chapterMode"):
        if rule.setdefault(mode, "xpath") not in ("xpath", "api"):
            raise ValueError("规则模式不支持")
    digest = hashlib.sha256(raw.encode()).hexdigest()
    if selectors := XPATH_FIXES.get(digest):
        rule["searchList"], rule["searchName"], rule["chapterRoads"], rule["chapterResult"] = selectors
        rule["searchResult"] = rule["searchName"]
    return rule, digest


def select(value, path):
    """仅允许字段、数组下标与 [*]，禁止表达式执行。"""
    if not re.fullmatch(r"\$(?:\.[\w-]+|\[(?:\d+|\*)\])*", path):
        raise ValueError("不支持此 JSON 路径")
    values = [value]
    for token in re.findall(r"\.[\w-]+|\[(?:\d+|\*)\]", path):
        if token.startswith("."):
            values = [v[token[1:]] for v in values if isinstance(v, dict) and token[1:] in v]
        elif token == "[*]":
            values = [item for v in values if isinstance(v, list) for item in v]
        else:
            i = int(token[1:-1])
            values = [v[i] for v in values if isinstance(v, list) and i < len(v)]
    return values


def scalar(value, path):
    items = select(value, path)
    return str(items[0]).strip() if items and isinstance(items[0], (str, int, float)) else ""


def substitute(value, variables, encode=False):
    if isinstance(value, dict):
        return {k: substitute(v, variables, encode) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, variables, encode) for v in value]
    if not isinstance(value, str):
        return value

    def resolve(match):
        text = str(variables[match[1]])
        return quote(text, safe="") if encode else text

    return re.sub(r"@([a-zA-Z]\w*)", resolve, value)


def api(spec, hosts, **variables):
    req = spec["request"]
    link = substitute(req["url"], variables, True)
    headers = {k: v for k, v in req.get("headers", {}).items()
               if k.lower() in ("accept", "content-type", "referer")}
    params = substitute(req.get("query", {}), variables)
    method = req.get("method", "GET").upper()
    body = {}
    if method == "POST":
        body["json" if req.get("bodyType") == "json" else "data"] = substitute(req.get("body", {}), variables)
    return json.loads(fetch(link, hosts, method, params=params, headers=headers, **body))


def relative(node, selector):
    # Kazumi 的 // 从当前结果或线路开始。XPath 联集中的每个分支都要保持这个作用域。
    query = re.sub(r"(^|\|)\s*//", r"\1.//", selector)
    return node.xpath(query)


def search(rule, hosts, keyword):
    if rule["searchMode"] == "api":
        spec = rule["searchApiConfig"]
        data = api(spec, hosts, keyword=keyword)
        for item in select(data, spec["listPath"]):
            source = scalar(item, spec["sourcePath"])
            if source:
                template = spec.get("sourceTemplate")
                yield scalar(item, spec["namePath"]), substitute(template, {"source": source}, True) if template else source
        return
    link = substitute(rule["searchURL"], {"keyword": keyword}, True)
    if rule.get("usePost"):
        parts = urlsplit(link)
        raw = fetch(parts._replace(query="").geturl(), hosts, "POST", data=parse_qsl(parts.query))
    else:
        raw = fetch(link, hosts)
    for item in html.fromstring(raw).xpath(rule["searchList"]):
        names = relative(item, rule["searchName"])
        links = relative(item, rule["searchResult"])
        if names and links:
            name = names[0]
            if isinstance(name, str):
                title = name
            elif rule.get("name") == "yishijie":
                # 该站把状态徽标放在标题链接内。只跳过标记元素，保留其后的片名及季数。
                title = "".join(name.xpath(
                    ".//text()[not(ancestor::span[@class='info_right' and normalize-space(.)='新番'])]"))
            else:
                title = name.text_content()
            href = links[0] if isinstance(links[0], str) else links[0].get("href")
            if href:
                yield title.strip(), href.strip()


def normalize(title):
    text = "".join(unicodedata.normalize("NFKC", unescape(title)).split()).casefold()
    # bangumi-data 给季度、分割放送标记加括号。保留标记及数字，避免混季。
    text = re.sub(r"\((第[一二三四五六七八九十\d]+(?:季|期|クール))\)", r"\1", text)
    def ordinal(m):
        raw = m[1]
        return "season" + (raw if raw.isdigit() else str("零一二三四五六七八九十".index(raw)))
    return re.sub(r"第(\d+|[一二三四五六七八九十])[季期](?=$|第\d+(?:クール|部分)$|part\d+$)", ordinal, text)


def match_source(cfg, rule):
    if "detail" in cfg:
        # 已逐部绑定的公开详情页，抓取分集时再核对同一响应中的作品身份。
        if rule["chapterMode"] != "xpath" or not rule.get("detailTitle"):
            raise ValueError("独立片源缺少详情页身份校验")
        return cfg["detail"]
    keyword = cfg.get("keyword") or cfg["series"]["title"]
    keywords = [keyword]
    if "_identity" in cfg and not cfg.get("keyword"):
        # 译名可能不同。仅检索两个不同关键词，结果仍要求完整标题唯一匹配。
        def term(title):
            return re.split(r"第[一二三四五六七八九十\d]+[季期]|[：:，,！!？?]| (?:[Ss]eason|Part) ", title)[0].strip() or title
        keywords = list(dict.fromkeys(term(t) for t in [keyword, *cfg.get("aliases", [])]
                       if t != cfg["series"]["native_title"] or t == keyword))[:2]
    titles = {normalize(t) for t in (cfg["series"]["title"], cfg["series"]["native_title"],
                                     *cfg.get("aliases", []))}
    if cfg.get("combined"):
        titles = {normalize(cfg["combined"]["title"])}
    for word in keywords:
        matches = {s for n, s in search(rule, cfg["site_hosts"], word)
                   if normalize(n) in titles and (not cfg.get("source") or s == str(cfg["source"]))}
        if len(matches) == 1:
            return matches.pop()
        if matches:
            break
    raise ValueError("未唯一匹配作品，请核对标题、季度及来源 ID")


def api_roads(spec, data):
    if spec["format"] == "delimited":
        names = scalar(data, spec["roadNamesPath"]).split(spec["roadSeparator"])
        groups = scalar(data, spec["roadEpisodesPath"]).split(spec["roadSeparator"])
        for i, group in enumerate(groups):
            entries = [e.partition(spec["fieldSeparator"]) for e in group.split(spec["episodeSeparator"])]
            yield names[i] if i < len(names) else "", [(n, v) for n, _, v in entries]
    elif spec["format"] == "nested":
        for road in select(data, spec["roadsPath"]) if spec.get("roadsPath") else [data]:
            name = scalar(road, spec["roadNamePath"]) if spec.get("roadNamePath") else ""
            entries = select(road, spec["episodesPath"])
            yield name, [(scalar(e, spec["episodeNamePath"]), scalar(e, spec["episodeUrlPath"])
                          if spec.get("episodeUrlPath") else "") for e in entries]
    else:
        raise ValueError("未知的分集格式")


def catalog_roads(cfg, rule, doc, source):
    """独立目录的详情和分集要来自同一作品，排除页面里的推荐、预告和评论链接。"""
    series = cfg["series"]
    titles = doc.xpath(rule["detailTitle"])
    expected = {normalize(t) for t in (series["title"], series["native_title"], *cfg.get("aliases", []))}
    if cfg.get("detail_name"):
        expected = {normalize(cfg["detail_name"])}
    if (len(titles) != 1 or normalize(titles[0].text_content()) not in expected
            or not doc.xpath(rule["detailYear"], year=str(series["year"]))):
        raise ValueError("独立片源的标题或年份不符")
    if rule["name"] in ("external-miruro", "external-anispy", "external-animotvslash",
                         "external-kadr", "external-fenix", "external-rumble"):
        canonical = urljoin(rule["baseURL"], source)
        ids = doc.xpath('//a[starts-with(@href,"https://anilist.co/anime/")]/@href')
        if (doc.xpath('//link[@rel="canonical"]/@href') != [canonical]
                or (ids and series["homepage"] not in ids)
                or doc.xpath('//dt[normalize-space(.)="Country"]/following-sibling::dd[1][normalize-space(.)!="Japan"]')):
            raise ValueError("独立片源的条目或产地不符")
        if rule["name"] in ("external-kadr", "external-fenix"):
            native = doc.xpath('//p[contains(@class,"text-sakura-200/80")]/text()')
            if len(native) != 1 or normalize(native[0]) != normalize(series["native_title"]):
                raise ValueError("独立片源的日文原名不符")
            entries = []
            for anchor in doc.xpath('//a[starts-with(@aria-label,"Episode ") and @href]'):
                number = anchor.text_content().strip()
                if (re.fullmatch(r"[1-9][0-9]{0,4}", number) and anchor.get("aria-label") == f"Episode {number}"
                        and anchor.get("href") == f"{canonical}/episode-{number}#player"):
                    entries.append((number, anchor.get("href")))
            yield "", entries
            return
        if rule["name"] in ("external-animotvslash", "external-rumble"):
            # 同一季的本篇、迷你剧和先导片有各自的详情页。分集链接沿用详情页的完整 slug。
            match = re.fullmatch(r"/anime/([a-z0-9-]+)/", source)
            aliases = {normalize(alias) for text in doc.xpath('//span[@class="alter"]/text()')
                       for alias in text.split(",")}
            if not match or normalize(cfg.get("detail_native") or series["native_title"]) not in aliases:
                raise ValueError("独立片源的原名或版本不符")
            prefix = urljoin(rule["baseURL"], match[1] + "-episode-")
            entries = []
            for anchor in doc.xpath('//li[@data-index]/a[@href]'):
                numbers = anchor.xpath('./div[@class="epl-num"]/text()')
                if len(numbers) != 1:
                    continue
                number = numbers[0].strip()
                if re.fullmatch(r"[1-9][0-9]{0,4}", number) and anchor.get("href") == f"{prefix}{number}/":
                    entries.append((number, anchor.get("href")))
            yield "", entries
            return
        if rule["name"] == "external-anispy":
            # 页面可能列出未播占位集。仅收同一作品、集号与链接完全对应的分集。
            entries = []
            for anchor in doc.xpath('//*[@class="ep-all-grid"]/a[@href]'):
                number = anchor.text_content().strip()
                if re.fullmatch(r"[1-9][0-9]{0,4}", number) and anchor.get("href") == f"{source}/episode/{number}":
                    entries.append((number, anchor.get("href")))
            yield "", entries
            return
        prefix = canonical.replace("/anime/", "/watch/") + "/ep-"
        entries = []
        for anchor in doc.xpath('//a[@data-num or @class="info-ep"][@href]'):
            url = anchor.get("href")
            if not url.startswith(prefix):
                continue
            number = url[len(prefix):]
            if number.isdecimal() and anchor.get("data-num", number) == number:
                entries.append((number, url))
        yield "", entries
        return
    if not doc.xpath(rule["detailJapan"]):
        raise ValueError("独立片源的产地不符")
    if rule["name"] == "external-dm7go" and titles[0].get("href") != source:
        raise ValueError("独立片源的条目不符")
    code = source.rsplit("/", 1)[-1].split(".")[0]
    for road in doc.xpath(rule["chapterRoads"]):
        yield "", [(el.text_content(), el.get("href")) for el in road.xpath(rule["chapterResult"], code=code)]


def chapters(cfg, rule, source):
    if rule["chapterMode"] == "api":
        spec = rule["chapterApiConfig"]
        data = api(spec, cfg["site_hosts"], source=source)
        for path in ("$.info", "$.list[0]", "$.data", "$"):
            for detail in select(data, path):
                if not isinstance(detail, dict):
                    continue
                area = str(detail.get("vod_area") or "").strip()
                year = str(detail.get("vod_year") or "").strip()
                # GiriGiri 的 vod_area 会填季度（如“十月”）。只在该站绑定的条目上
                # 把季度视作缺失的地区，产地仍须由 AniList 的 JP 标记确认。
                season = (rule.get("name") == "giriGiriLove" and path == "$.info"
                          and cfg.get("source") and str(detail.get("vod_id")) == str(cfg["source"])
                          and area in ("一月", "四月", "七月", "十月"))
                if ((area and not season and area not in ("日本", "JP", "Japan")) or
                        (year.isdigit() and int(year) != cfg["series"]["year"])):
                    raise ValueError("来源标明的产地或年份不匹配")
        for path, expected in cfg.get("checks", {}).items():
            if scalar(data, path) != str(expected):
                raise ValueError("来源详情的身份或产地不匹配")
        yield from api_roads(spec, data)
    else:
        page = fetch(urljoin(rule["baseURL"], source), cfg["site_hosts"])
        doc = html.fromstring(page)
        if "detail" in cfg:
            yield from catalog_roads(cfg, rule, doc, source)
            return
        # 旧版规则用 // 表示整页，@class*= 表示包含。
        query = re.sub(r"@class\*=(['\"][^'\"]+['\"])", r"contains(@class,\1)", rule["chapterRoads"])
        for road in [doc] if query == "//" else doc.xpath(query):
            yield "", [(el.text_content(), el.get("href", "")) for el in relative(road, rule["chapterResult"])]


def episode_links(cfg, rule, source):
    page = (rule.get("chapterApiConfig") or {}).get("episodePage")
    pattern = regex.compile(cfg.get("episode_pattern", NUMBER))
    for i, (name, entries) in enumerate(chapters(cfg, rule, source)):
        name = name.strip() or str(i+1)
        if cfg.get("roads") and name not in cfg["roads"]:
            continue
        numbered = []
        for j, (label, value) in enumerate(entries):
            label = "".join(unicodedata.normalize("NFKC", label).split())
            found = pattern.fullmatch(label[:160], timeout=.03) if len(label) <= 160 else None
            if found and int(found[1]) > 0:
                numbered.append((j, int(found[1]), value))
        # 仅针对已明确区分分割放送的作品和规则折算全剧话号。
        # 同一列表若混入前半季，整条线路留待复核。请求仍使用源站原始索引。
        offset = cfg.get("episode_offset", 0)
        if combined := cfg.get("combined"):
            # 已核对的合并季必须完整覆盖指定范围，不依赖数组下标或返回顺序。
            first, last = combined["first"], combined["last"]
            if not set(range(first, last+1)).issubset(n for _, n, _ in numbered):
                continue
            numbered = [row for row in numbered if first <= row[1] <= last]
            offset = first - 1
        elif offset and min((n for _, n, _ in numbered), default=0) != offset + 1:
            continue
        for j, raw_number, value in numbered:
            number = raw_number - offset
            if not 0 < number <= cfg.get("max_episode", 99999):
                continue
            if "catalog_episodes" in cfg and number not in cfg["catalog_episodes"]:
                continue
            link = urljoin(rule["baseURL"], value.strip()) if value else ""
            if "detail" in cfg and not allowed(link, cfg["site_hosts"]):
                continue
            if page and not MEDIA.search(urlsplit(link).path):
                variables = dict(source=source, episodeUrl=value, roadIndex=i, roadNumber=i+1,
                                 episodeIndex=j, episodeNumber=j+1)
                link = substitute(page["url"], variables, True)
                if page.get("query"):
                    link += ("&" if "?" in link else "?") + urlencode(substitute(page["query"], variables))
            if link:
                yield number, name, link


def media_link(cfg, link, depth=0):
    """仅提取可直接播放的公开媒体，最多跟一层已允许的内嵌页。"""
    if MEDIA.search(urlsplit(link).path):
        return link if allowed(link, cfg["media_hosts"]) else None
    if not allowed(link, cfg["site_hosts"]):
        return None
    raw = fetch(link, cfg["site_hosts"])
    page = html.fromstring(raw)
    candidates = page.xpath("//video/@src | //video/source/@src | //source/@src")
    # 站点可另配带一个捕获组的正则，限制执行时间，不执行页面脚本。
    if cfg.get("media_pattern"):
        found = regex.search(cfg["media_pattern"], raw, timeout=.05)
        if found:
            candidates.append(found[1])
    for script in page.xpath("//script/text()"):
        match = re.search(r"\bplayer_\w+\s*=\s*(\{)", script)
        if match:
            try:
                player, _ = json.JSONDecoder().raw_decode(script[match.start(1):])
                candidates.append(player.get("url", ""))
            except json.JSONDecodeError:
                continue
    for address in candidates:
        if not isinstance(address, str):
            continue
        media = urljoin(link, address.replace(r"\/", "/"))
        if MEDIA.search(urlsplit(media).path) and allowed(media, cfg["media_hosts"]):
            return media
    if depth == 0:
        for frame in page.xpath("//iframe/@src")[:3]:
            result = media_link(cfg, urljoin(link, frame), 1)
            if result:
                return result
    return None


def episodes(cfg, rule, identity):
    source = match_source(cfg, rule)
    if "_identity" in cfg:
        cfg = {**cfg, "source": source}
    by_number = defaultdict(list)
    for number, road, url in episode_links(cfg, rule, source):
        if identity["episodes"] and number > identity["episodes"]:
            continue
        if (road, url) not in by_number[number]:
            by_number[number].append((road, url))
    if not by_number:
        raise ValueError("未找到符合话号或线路筛选的正片")
    series = cfg["series"]
    for number, links in sorted(by_number.items()):
        text = cfg.get("episode_info", {}).get(str(number), {})
        thumb = text.get("thumbnail", series["artwork"])
        if urlsplit(thumb).scheme != "https":
            raise ValueError("分集封面必须使用 HTTPS")
        yield {"number": number, "title": text.get("title", f"{series['title']} 第 {number} 集"),
               "thumbnail": thumb, "synopsis": text.get("synopsis", ""),
               "duration": text.get("duration_seconds") or cfg.get("duration_seconds") or (identity.get("duration") or 0) * 60,
               "links": links}


def playable(cfg, episode):
    lines = []
    for road, link in episode["links"]:
        manifest = media_link(cfg, link)
        if not manifest or any(l["manifest"] == manifest for l in lines):
            continue
        name = cfg["name"] + " · " + road
        if any(l["name"] == name for l in lines):
            raise ValueError("同一线路和话号匹配到多个视频")
        lines.append({"name": name, "manifest": manifest, "origin": cfg["series"]["homepage"],
                      "quality": "HLS" if urlsplit(manifest).path.lower().endswith(".m3u8") else "MP4"})
    if not lines:
        raise ValueError("没有可直接播放的媒体，请核对域名或播放页解析方式")
    return {**episode, "lines": lines}


def check_hls(url, hosts):
    """检查主清单、子清单和首个分片，防止把图片页当作可播放视频。"""
    for _ in range(2):
        playlist = fetch(url, hosts).strip()
        if not playlist.startswith("#EXTM3U"):
            raise ValueError("播放地址没有返回 HLS 清单")
        uri = next((s.strip() for s in playlist.splitlines() if s.strip() and not s.startswith("#")), "")
        if not uri:
            raise ValueError("清单没有媒体地址")
        url = urljoin(url, uri)
        if not allowed(url, hosts):
            raise ValueError("HLS 子清单或分片域名未获允许")
        if "#EXT-X-STREAM-INF:" not in playlist:
            break
    else:
        raise ValueError("HLS 清单嵌套层级过深")
    with requests.get(url, headers={"Range":"bytes=0-1023"}, timeout=(6, 10),
                      allow_redirects=False, stream=True) as res:
        if res.status_code not in (200,206):
            raise ValueError(f"HLS 首分片 HTTP {res.status_code}")
        sample = res.raw.read(1024, decode_content=True)
        if (not sample or sample.startswith((b"\x89PNG", b"GIF8", b"\xff\xd8\xff", b"<"))
                or res.headers.get("Content-Type", "").lower().startswith(("text/", "image/"))):
            raise ValueError("HLS 首分片没有返回视频")


def expand(path):
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if "rules" not in document:
        return [document]
    rules = document.pop("rules")
    if document.get("discover"):
        scope = document["discover"]
        if scope not in ("index", "repository"):
            raise ValueError("未知的发现范围")
        if type(document.setdefault("max_episode", 2)) is not int or document["max_episode"] < 1:
            raise ValueError("验收集数必须为正整数")
        indexed, files = snapshot(document.get("ref", "main"), int(time.time() // 600))
        overrides = {r["rule"]: r for r in rules}
        names = list(indexed)
        if scope == "repository":
            names += sorted(files.keys() - indexed.keys())
        rules = [{"id": document["series"]["slug"] + "-kz-" + name.lower().replace("_", "-"),
                  **overrides.get(name, {}), "rule": name, "_raw": files[name],
                  "_entry": indexed.get(name)} for name in names]
    configs = []
    for entry in rules:
        cfg = {**document, **entry, "kind": "kazumi", "series": document["series"]}
        cfg.setdefault("name", cfg["rule"])
        if cfg.get("rule_file"):
            cfg["rule_file"] = str(path.parent / cfg["rule_file"])
        configs.append(cfg)
    if not configs or len({cfg["id"] for cfg in configs}) != len(configs):
        raise ValueError("规则列表不能为空或重复使用来源 ID")
    return configs
