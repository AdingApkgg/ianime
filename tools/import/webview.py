"""按需打开隔离的 Chromium，嗅探完成即销毁站点上下文。"""
from contextlib import ExitStack, contextmanager
from functools import lru_cache, wraps
from hashlib import sha256
from pathlib import Path
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, sync_playwright

import kazumi
import online_sources
from chapter_editions import probe_seconds
from probe_pool import ProbePool
from public_net import SEGMENT_TARGETS, media_segment, public_network, public_url

HLS_JS = Path(__file__).resolve().parents[2] / "apps/web/node_modules/hls.js/dist/hls.min.js"
PROBE = os.getenv("IANIME_PROBE_ORIGIN") or "https://ianime.invalid/"
PROBE_HTML = "<video muted playsinline></video>"
DENIED = (401, 403, 429, 503)


class Blocked(ValueError):
    """遇到来源拒绝或限流，结束本轮来源检查。"""


class NetworkChanged(ValueError):
    """Chromium 报告本机网络切换，当前连接已中断。"""


def retry_network_change(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NetworkChanged:
            # 同一个浏览器、同一路径只重试一次。HTTP 拒绝或普通解码失败不重试。
            return fn(*args, **kwargs)
    return run


def observe_network(page, hosts):
    changed = []

    def failed(req):
        if (req.failure == "net::ERR_NETWORK_CHANGED" and
                (req.resource_type == "document" or (hosts and kazumi.allowed(req.url, hosts)))):
            changed.append(True)

    page.on("requestfailed", failed)
    return changed


def launch_options(proxy):
    return dict(proxy=proxy, chromium_sandbox=True, executable_path=os.getenv("IANIME_CHROMIUM") or None,
                args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])


@contextmanager
def browser_session(proxy):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_options(proxy))
        try:
            yield browser
        finally:
            browser.close()


@lru_cache(maxsize=1)
def hls_probe():
    # 只缓存随发布部署的本地脚本。媒体地址通过 evaluate 参数单独传入，绝不拼进 HTML。
    script = HLS_JS.read_text(encoding="utf-8")
    if re.search(r"</script|<!--", script, re.I):
        # 未来版本若含 HTML 解析器的特殊序列，仍走独立脚本注入。
        return PROBE_HTML, script
    return PROBE_HTML + "<script>" + script + "\n</script>", None


@contextmanager
def isolated(browser, probe=False, hosts=None, *, hls=False, entry=None, age=False):
    document = hls_probe()[0] if probe and hls else PROBE_HTML
    segment_entry = entry if probe and hls and entry in SEGMENT_TARGETS else None
    with ExitStack() as stack:
        # 专用 CONNECT 通道与隔离页同生命周期。AGE 的子框架例外不能进入 HLS 验播页。
        options = {}
        if age and not probe:
            _, options["proxy"] = stack.enter_context(public_network(age_player=True))
        elif segment_entry:
            _, options["proxy"] = stack.enter_context(public_network(segment_entry=segment_entry))
        count = 0

        def guard(route):
            nonlocal count
            req = route.request
            count += 1
            if probe and req.url == PROBE and req.resource_type == "document":
                return route.fulfill(content_type="text/html; charset=utf-8", body=document)
            segment = (segment_entry and req.method in ("GET", "OPTIONS")
                       and req.resource_type in ("xhr", "fetch", "media") and media_segment(segment_entry, req.url)
                       and (hosts is None or urlsplit(req.url).hostname in hosts))
            embed = (age and not probe and req.method=="GET" and req.resource_type=="document"
                     and online_sources.age_embed(req.url) and req.frame.parent_frame==page.main_frame)
            if (count > 220 or not (public_url(req.url) or segment or embed) or req.method not in ("GET", "HEAD", "POST", "OPTIONS")
                    or req.resource_type in ("image", "font", "ping")
                    or (probe and (req.method == "POST" or (hosts and not segment and not kazumi.allowed(req.url, hosts))))):
                return route.abort()
            return route.continue_()

        if isinstance(browser, ProbePool):
            if not probe or age:
                raise ValueError("普通播放页不得进入直链验播池")
            with browser.probe(guard, options) as page:
                yield page
            return
        context = browser.new_context(accept_downloads=False, service_workers="block", **options)
        stack.callback(context.close)
        page = context.new_page()
        page.set_default_timeout(10000)
        context.route("**/*", guard)
        # 路由默认不连接上游。保持离线直到上下文销毁，避免在同步回调里等待关闭握手。
        context.route_web_socket("**/*", lambda _: None)
        page.on("popup", lambda popup: popup.close())
        yield page


def media_type(link, mime=""):
    path = urlsplit(link).path.lower()
    if path.endswith(".m3u8") or "mpegurl" in mime.lower():
        return "HLS"
    if path.endswith(".mp4") or mime.lower().startswith("video/mp4"):
        return "MP4"
    return None


def archive_player(page, link, expected):
    """播放页可能重排、重定向或回落到第 1 集。缺少当前选集证据时不采信媒体。"""
    site, name, number, single = expected
    if page.url != link:
        return False
    if site == "dm84":
        m = re.fullmatch(r"《(.+)》第0*([1-9]\d*)集免费在线观看-日本动漫-动漫巴士", page.title().strip())
        return bool(m and kazumi.normalize(m[1]) == kazumi.normalize(name) and int(m[2]) == number)
    if site != "wydm":
        return False
    titles = page.locator("h1.title").all_text_contents()
    active = page.locator("ul.stui-content__playlist li.active > a")
    return (len(titles)==1 and kazumi.normalize(titles[0]) == kazumi.normalize(name)
            and active.count()==1 and active.get_attribute("href") == urlsplit(link).path
            and online_sources.archive_label(active.text_content() or "", single) == number)


@retry_network_change
def sniff(browser, link, hosts=None, *, kadr_title=None, original=False, age=None, archive=None):
    found = {}
    refused = []

    def remember(url, mime=""):
        if public_url(url) and (hosts is None or kazumi.allowed(url, hosts)):
            if original and not urlsplit(url).path.endswith("/master.m3u8"):
                return
            kind = media_type(url, mime)
            if kind and len(found) < 8:
                found[url] = kind

    def response(res):
        mime = res.headers.get("content-type", "")
        if res.status in DENIED and (res.request.resource_type == "document" or media_type(res.url, mime)
                                     or (kadr_title and kazumi.allowed(res.url, hosts))):
            refused.append(res.status)
        if res.status in (200, 206):
            if archive and (res.request.method != "GET" or media_type(res.url, mime) != "HLS"):
                return
            if age and (not online_sources.age_embed(res.frame.url)
                        or res.frame.parent_frame!=page.main_frame
                        or res.request.method!="GET" or media_type(res.url,mime)!="HLS"):
                return
            remember(res.url, mime)

    if age and not re.fullmatch(r"https://www\.agedm\.io/play/\d{8}/[1-9]\d?/[1-9]\d{0,4}",link):
        raise ValueError("播放页未通过来源校验")
    with isolated(browser,age=bool(age)) as page:
        changed = observe_network(page, hosts)
        page.on("response", response)
        def request(req):
            # KADR 的代理链接没有后缀。media 请求也可能返回 HLS，等响应中的实际类型。
            if req.method == "GET" and not kadr_title and not age and not archive:
                remember(req.url, "video/mp4" if req.resource_type == "media" else "")

        page.on("request", request)
        end = time.monotonic() + 14
        try:
            page.goto(link, wait_until="domcontentloaded" if kadr_title or age or archive else "commit")
            if archive and not refused and not archive_player(page, link, archive):
                raise ValueError("分集播放按钮与标题或集号不符")
            if age and not refused:
                active = [v.strip() for v in page.locator("button.active[data-bs-target^='#playlist-source-']").all_text_contents()]
                if page.url!=link or not online_sources.age_page(page.title(),active,age):
                    raise ValueError("分集播放按钮与标题或集号不符")
            if kadr_title and not refused:
                # 目录会先列出未上线的集数。仅点击当前正片的播放按钮，排除预告与跳转。
                match = re.fullmatch(r"/en/anime/[a-z0-9-]+/episode-([1-9][0-9]*)", urlsplit(link).path)
                button = page.locator("#player button.kp-bigplay")
                if not match or page.url != link or not button.is_visible():
                    raise ValueError("当前分集未提供播放")
                label = f"Play: {kadr_title}, Episode {match[1]}"
                if not re.fullmatch(re.escape(label) + r"(?: of [0-9]+)?", button.get_attribute("aria-label") or ""):
                    raise ValueError("分集播放按钮与标题或集号不符")
                found.clear()
                button.click(timeout=3500)
                if original and not refused:
                    # 音轨面板异步加载。只选原声，切换前的默认配音不能当备用线路。
                    player = page.locator("#player")
                    player.hover(position={"x": 80, "y": 80}, timeout=2500)
                    player.locator('button[aria-label="Audio and subtitles"]').click(timeout=4500)
                    option = player.locator("button.kp-option").filter(has_text=re.compile(r"^(Original|Оригінал)$"))
                    option.wait_for(state="visible", timeout=4500)
                    if option.get_attribute("aria-checked") != "true":
                        found.clear()
                        option.click(timeout=3000)
                    end = time.monotonic() + 12
        except Error as exc:
            if refused:
                raise Blocked(f"WebView HTTP {refused[0]}") from None
            if changed or "net::ERR_NETWORK_CHANGED" in str(exc):
                raise NetworkChanged("播放页网络切换") from None
            if kadr_title or age or archive or not found:
                raise ValueError("WebView 播放页加载失败") from None
        while time.monotonic() < end and not refused and not found:
            page.wait_for_timeout(300)
            if kadr_title or age or archive:
                if changed:
                    break
                continue
            for frame in page.frames[:10]:
                try:
                    for url, tag in frame.evaluate("""() => Array.from(
                        document.querySelectorAll('video,video source,iframe'),
                        el => [el.currentSrc || el.src,el.tagName]).slice(0,10)"""):
                        if url:
                            remember(url, "" if tag == "IFRAME" else "video/mp4")
                except Error:
                    continue  # iframe 正在跳转
        if refused:
            raise Blocked(f"WebView HTTP {refused[0]}")
        if changed and not found:
            raise NetworkChanged("播放页网络切换")
    return found


def duration_matches(actual, expected):
    return bool(actual and expected and actual > 0 and expected > 0 and
                abs(actual - expected) <= max(45, expected * .08))


def duration_sample(actual, expected):
    """仅供诊断。按毫秒记录一天内的正数，不转换字符串、布尔值或非有限值。"""
    if all(type(v) in (int, float) and .001 <= v <= 86400 for v in (actual, expected)):
        return round(actual, 3), round(expected, 3)


@retry_network_change
def decode(browser, link, kind, duration, hosts=None, *, slow_retry=False, checksum=None):
    """在全新站点来源下检验 CORS、首帧、时长与跳转后的时间推进。"""
    if not public_url(link) or (hosts is not None and not kazumi.allowed(link, hosts)):
        raise ValueError("媒体域名未获允许")
    refused = []
    with isolated(browser, probe=True, hosts=hosts, entry=urlsplit(link).hostname, hls=kind == "HLS") as page:
        changed = observe_network(page, hosts or [urlsplit(link).hostname])
        manifests = []

        def observed(response):
            if response.status in DENIED or response.status == 412:
                refused.append(response.status)
            if checksum is not None and response.url == link:
                manifests.append(response)

        page.on("response", observed)
        page.goto(PROBE)
        if kind == "HLS" and (script := hls_probe()[1]) is not None:
            page.add_script_tag(content=script)
        page.evaluate("""([url, kind, slow]) => {
            const v=document.querySelector('video');
            window.failed=false;
            v.onerror=()=>window.failed=true;
            if (kind==='HLS') {
                const h=new Hls({enableWorker:false, maxBufferLength:2, maxMaxBufferLength:4, backBufferLength:0,
                    ...(slow ? {manifestLoadingTimeOut:24000,levelLoadingTimeOut:24000,fragLoadingTimeOut:30000} : {}),
                    fragLoadingMaxRetry:0, manifestLoadingMaxRetry:0, levelLoadingMaxRetry:0});
                h.on(Hls.Events.ERROR,(_,e)=>{if(e.fatal){window.failed=true;h.destroy()}});
                h.loadSource(url);
                h.attachMedia(v);
            } else {
                v.src=url;
            }
            // 只对静音验播页加速。两处都要实际解码并推进，线上播放器速度不变。
            v.defaultPlaybackRate = v.playbackRate = 4;
            v.play().catch(()=>window.failed=true);
        }""", [link, kind, slow_retry])
        try:
            for target in (0, min(60, duration / 2)):
                if target:
                    page.evaluate("t=>{document.querySelector('video').currentTime=t}", target)
                page.wait_for_function("""t=>{
                    const v=document.querySelector('video');
                    return window.failed || (!v.paused && v.videoHeight && v.readyState>=2 &&
                        !v.seeking && v.currentTime>t+.4 && v.getVideoPlaybackQuality().totalVideoFrames>1)
                }""", arg=target, timeout=34000 if slow_retry else 14000)
                # 同一次页面调用读取失败状态和证据，首帧与跳转后仍分别检查。
                state = page.evaluate("""()=>{
                    const v=document.querySelector('video');
                    return window.failed ? null : {height:v.videoHeight, duration:v.duration,
                        time:v.currentTime, frames:v.getVideoPlaybackQuality().totalVideoFrames};
                }""")
                if state is None:
                    if changed:
                        raise NetworkChanged("播放连接网络切换")
                    raise ValueError("跨站播放或视频解码失败")
                if not duration_matches(state["duration"], duration):
                    # 调度和退避依赖原异常类型和文本。保留数值供当前验播使用。
                    error = ValueError("视频时长不符")
                    error.duration_sample = duration_sample(state["duration"], duration)
                    raise error
            if checksum is not None:
                # 验证浏览器实际解码的那一次响应，不能另发一次请求替代。
                if (kind != "HLS" or len(manifests) != 1 or manifests[0].status != 200
                        or sha256(page.response_body(manifests[0]) if isinstance(browser, ProbePool)
                                  else manifests[0].body()).hexdigest() != checksum):
                    raise ValueError("实际播放的节目索引已变化")
                state["checksum"] = checksum
        except Error:
            if changed:
                raise NetworkChanged("播放连接网络切换") from None
            raise ValueError("视频解码或跳转超时") from None
        finally:
            if refused:
                raise Blocked(f"媒体 HTTP {refused[0]}")
        return state


def catalog_media(cfg, url, kind, *, episode=None):
    if cfg.get("rule") == "external-fenix":
        parts = urlsplit(url)
        query = parse_qs(parts.query, keep_blank_values=True)
        # 分片会跳转到 fanixplay，入口必须是该集的 Fenix 主清单。
        return (kind == "HLS" and kazumi.allowed(url, cfg["media_hosts"])
                and parts.hostname == "media.fenixplay.xyz" and not parts.fragment
                and episode is not None and bool(re.fullmatch(
                    rf"/anime/[\w-]+/ep{episode:03d}/[\w-]+/[\w-]+/video/[\w-]+/[\w-]+/master\.m3u8",
                    parts.path, flags=re.ASCII))
                and query.keys() == {"v", "token"} and all(len(v) == 1 and v[0] for v in query.values()))
    if cfg.get("rule") in ("external-animotvslash", "external-rumble"):
        parts = urlsplit(url)
        hosts = cfg.get("episode_hosts", {}).get(episode, cfg["media_hosts"])
        if not kazumi.allowed(url, hosts) or parts.query or parts.fragment:
            return False
        if parts.hostname == "cdn.videas.fr":
            return kind == "HLS" and "/hlsv1/" in parts.path and parts.path.endswith(".m3u8")
        return (parts.hostname == "hugh.cdn.rumble.cloud" and kind == "MP4"
                and parts.path.startswith("/video/") and parts.path.endswith(".mp4"))
    nested = {"external-anispy": ("/playlist.m3u8", "megavid.buzz"),
              "external-kadr": ("/api/proxy", "ashdi.vip")}.get(cfg.get("rule"))
    if not nested:
        return True
    # 只接收播放器实际请求的本站清单，排除广告、预告以及未知上游。
    parts = urlsplit(url)
    targets = parse_qs(parts.query, keep_blank_values=True).get("url", [])
    path, upstream = nested
    return (kind == "HLS" and kazumi.allowed(url, cfg["media_hosts"]) and parts.path == path
            and len(targets) == 1 and public_url(targets[0]) and kazumi.allowed(targets[0], [upstream]))


def resolve(browser, cfg, rule, episodes, report, exclude=(), *, episode_number=None, allow_media=None):
    """验证指定单集，或同一条路线上连续的全部目标集。"""
    required = [episode_number] if episode_number else list(range(1, cfg.get("max_episode", 2) + 1))
    if [ep["number"] for ep in episodes] != required:
        raise ValueError("目标正片不齐")
    roads = {}
    for ep in episodes:
        for road, link in ep["links"]:
            roads.setdefault(road, {}).setdefault(ep["number"], set()).add(link)
    # 不同播放页会返回相同地址。只在本次单集验播中按完整地址保留失败原因。
    decode_errors = {}
    for road, links in roads.items():
        if any(len(links.get(i, ())) != 1 for i in required):
            continue
        results = []
        seen = set()
        for ep in episodes:
            hosts = cfg.get("episode_hosts", {}).get(ep["number"], cfg.get("media_hosts"))
            link = next(iter(links[ep["number"]]))
            trace = {"road": road[:40], "episode": ep["number"]}
            report.append(trace)
            kind = media_type(link)
            candidates = {}
            if kind:
                candidates[link] = kind
                trace["mode"] = "direct"
            elif rule.get("useWebview") and kazumi.allowed(link, cfg["site_hosts"]):
                trace["mode"] = "webview"
                try:
                    if (cfg.get("binding") or (None,))[0]=="age":
                        expected = (cfg["source_title"], cfg["source_numbers"][road], road)
                        if cfg.get("single_format"):
                            expected += (cfg["single_format"],)
                        candidates = sniff(browser, link, hosts, age=expected)
                    elif cfg.get("archive_page"):
                        expected = (cfg["binding"][0], cfg["source_title"], cfg["source_numbers"][road],
                                    cfg.get("single_format"))
                        candidates = sniff(browser, link, hosts, archive=expected)
                    elif cfg.get("rule") in ("external-kadr", "external-fenix"):
                        candidates = sniff(browser, link, hosts, kadr_title=cfg["detail_name"],
                                           original=cfg["rule"] == "external-fenix")
                    else:
                        candidates = sniff(browser, link, hosts)
                except Blocked:
                    raise
                except ValueError as exc:
                    trace["error"] = "WebView 播放页加载失败"
                    if isinstance(exc, NetworkChanged) or str(exc) in ("当前分集未提供播放", "分集播放按钮与标题或集号不符"):
                        trace["error"] = str(exc)
                    break
            elif hosts:
                media = kazumi.media_link(cfg, link)
                trace["mode"] = "static"
                if media:
                    candidates[media] = media_type(media)
            trace["error"] = "未发现公开媒体"
            checked = 0
            sample = None
            for url, kind in candidates.items():
                if checked >= 3:
                    break
                if url in decode_errors:
                    if not checked:
                        trace["error"], sample = decode_errors[url]
                    continue
                if allow_media and not allow_media(url):
                    if not checked:
                        trace["error"] = "媒体域名暂停验播"
                    continue
                checked += 1
                if not catalog_media(cfg, url, kind, episode=ep["number"]):
                    if cfg.get("rule") == "external-fenix":
                        trace["error"] = "原声主清单与目标集号或来源不符"
                    continue
                if url in exclude:
                    trace["error"] = "与已有来源使用相同媒体"
                    continue
                if url in seen:
                    trace["error"] = "不同集返回同一媒体"
                    continue
                try:
                    options = {"slow_retry": True} if cfg.get("slow_retry") and kind == "HLS" else {}
                    state = decode(browser, url, kind, probe_seconds(cfg, ep), hosts, **options)
                except Blocked:
                    raise
                except ValueError as exc:
                    trace["error"] = str(exc)
                    sample = getattr(exc, "duration_sample", None)
                    if episode_number is not None:
                        decode_errors[url] = (str(exc), sample)
                    if allow_media:
                        # 只记录主机名，避免报告带入播放地址中的临时签名。
                        trace.setdefault("failed_media", []).append((urlsplit(url).hostname, str(exc)))
                    continue
                trace.pop("error")
                trace.update(state, quality=kind, host=urlsplit(url).hostname)
                seen.add(url)
                line = {"name": cfg["name"] + " · " + road, "manifest": url, "quality": kind,
                        "origin": cfg["series"]["homepage"]}
                results.append({**ep, "lines": [line]})
                break
            if "error" in trace:
                if trace["error"] == "视频时长不符" and sample:
                    trace["actual_s"], trace["expected_s"] = sample
                break
        if len(results) == len(required):
            return results
    errors = {item.get("error") for item in report}
    if "与已有来源使用相同媒体" in errors:
        raise ValueError("与已有来源重复，未找到可用的独立线路")
    raise ValueError(report[-1]["error"] if report else "没有完整且唯一的分集线路")
