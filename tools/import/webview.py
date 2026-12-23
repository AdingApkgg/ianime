"""按需打开隔离的 Chromium，嗅探完成即销毁站点上下文。"""
from contextlib import contextmanager
from pathlib import Path
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error, sync_playwright

import kazumi
from public_net import public_url

HLS_JS = Path(__file__).resolve().parents[2] / "apps/web/node_modules/hls.js/dist/hls.min.js"
PROBE = "https://ianime.invalid/"
DENIED = (401, 403, 429, 503)


class Blocked(ValueError):
    """遇到来源拒绝或限流，结束本轮来源检查。"""


@contextmanager
def browser_session(proxy):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(proxy=proxy, chromium_sandbox=True,
                                     args=["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def isolated(browser, probe=False, hosts=None):
    context = browser.new_context(accept_downloads=False, service_workers="block")
    try:
        page = context.new_page()
        page.set_default_timeout(10000)
        count = 0

        def guard(route):
            nonlocal count
            req = route.request
            count += 1
            if probe and req.url == PROBE and req.resource_type == "document":
                return route.fulfill(content_type="text/html", body="<video muted playsinline></video>")
            if (count > 220 or not public_url(req.url) or req.method not in ("GET", "HEAD", "POST", "OPTIONS")
                    or req.resource_type in ("image", "font", "ping")
                    or (probe and (req.method == "POST" or (hosts and not kazumi.allowed(req.url, hosts))))):
                return route.abort()
            return route.continue_()

        context.route("**/*", guard)
        # 路由默认不连接上游。保持离线直到上下文销毁，避免在同步回调里等待关闭握手。
        context.route_web_socket("**/*", lambda _: None)
        page.on("popup", lambda popup: popup.close())
        yield page
    finally:
        context.close()


def media_type(link, mime=""):
    path = urlsplit(link).path.lower()
    if path.endswith(".m3u8") or "mpegurl" in mime.lower():
        return "HLS"
    if path.endswith(".mp4") or mime.lower().startswith("video/mp4"):
        return "MP4"
    return None


def sniff(browser, link, hosts=None):
    found = {}
    refused = []

    def remember(url, mime=""):
        if public_url(url) and (hosts is None or kazumi.allowed(url, hosts)):
            kind = media_type(url, mime)
            if kind and len(found) < 8:
                found[url] = kind

    def response(res):
        mime = res.headers.get("content-type", "")
        if res.status in DENIED and (res.request.resource_type == "document" or media_type(res.url, mime)):
            refused.append(res.status)
        if res.status in (200, 206):
            remember(res.url, mime)

    with isolated(browser) as page:
        page.on("response", response)
        def request(req):
            if req.method == "GET":
                remember(req.url, "video/mp4" if req.resource_type == "media" else "")

        page.on("request", request)
        end = time.monotonic() + 14
        try:
            page.goto(link, wait_until="commit")
        except Error:
            if not found:
                raise ValueError("WebView 播放页加载失败") from None
        while time.monotonic() < end and not refused and not found:
            page.wait_for_timeout(300)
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
    return found


def duration_matches(actual, expected):
    return bool(actual and expected and actual > 0 and expected > 0 and
                abs(actual - expected) <= max(45, expected * .08))


def decode(browser, link, kind, duration, hosts=None):
    """在全新站点来源下检验 CORS、首帧、时长与跳转后的时间推进。"""
    if not public_url(link) or (hosts is not None and not kazumi.allowed(link, hosts)):
        raise ValueError("媒体域名未获允许")
    refused = []
    with isolated(browser, probe=True, hosts=hosts) as page:
        page.on("response", lambda r: refused.append(r.status) if r.status in DENIED else None)
        page.goto(PROBE)
        if kind == "HLS":
            page.add_script_tag(path=HLS_JS)
        page.evaluate("""([url, kind]) => {
            const v=document.querySelector('video');
            window.failed=false;
            v.onerror=()=>window.failed=true;
            if (kind==='HLS') {
                const h=new Hls({enableWorker:false, maxBufferLength:6, maxMaxBufferLength:12,
                    fragLoadingMaxRetry:0, manifestLoadingMaxRetry:0, levelLoadingMaxRetry:0});
                h.on(Hls.Events.ERROR,(_,e)=>{if(e.fatal){window.failed=true;h.destroy()}});
                h.loadSource(url);
                h.attachMedia(v);
            } else {
                v.src=url;
            }
            v.play().catch(()=>window.failed=true);
        }""", [link, kind])
        try:
            for target in (0, min(60, duration / 2)):
                if target:
                    page.evaluate("t=>{document.querySelector('video').currentTime=t}", target)
                page.wait_for_function("""t=>{
                    const v=document.querySelector('video');
                    return window.failed || (!v.paused && v.videoHeight && v.readyState>=2 &&
                        !v.seeking && v.currentTime>t+.4 && v.getVideoPlaybackQuality().totalVideoFrames>1)
                }""", arg=target, timeout=14000)
                if page.evaluate("window.failed"):
                    raise ValueError("跨站播放或视频解码失败")
                state = page.locator("video").evaluate("""v=>({height:v.videoHeight,
                    duration:v.duration, time:v.currentTime, frames:v.getVideoPlaybackQuality().totalVideoFrames})""")
                if not duration_matches(state["duration"], duration):
                    raise ValueError("视频时长不符")
        except Error:
            raise ValueError("视频解码或跳转超时") from None
        finally:
            if refused:
                raise Blocked(f"媒体 HTTP {refused[0]}")
        return state


def catalog_media(cfg, url, kind):
    if cfg.get("rule") != "external-anispy":
        return True
    # 只接收播放器实际请求的本站清单，排除广告、预告以及未知上游。
    parts = urlsplit(url)
    targets = parse_qs(parts.query, keep_blank_values=True).get("url", [])
    return (kind == "HLS" and kazumi.allowed(url, cfg["media_hosts"]) and parts.path == "/playlist.m3u8"
            and len(targets) == 1 and public_url(targets[0]) and kazumi.allowed(targets[0], ["megavid.buzz"]))


def resolve(browser, cfg, rule, episodes, report, exclude=(), *, episode_number=None):
    """验证指定单集，或同一条路线上连续的全部目标集。"""
    required = [episode_number] if episode_number else list(range(1, cfg.get("max_episode", 2) + 1))
    if [ep["number"] for ep in episodes] != required:
        raise ValueError("目标正片不齐")
    hosts = cfg.get("media_hosts")
    roads = {}
    for ep in episodes:
        for road, link in ep["links"]:
            roads.setdefault(road, {}).setdefault(ep["number"], set()).add(link)
    for road, links in roads.items():
        if any(len(links.get(i, ())) != 1 for i in required):
            continue
        results = []
        seen = set()
        for ep in episodes:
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
                    candidates = sniff(browser, link, hosts)
                except Blocked:
                    raise
                except ValueError:
                    trace["error"] = "WebView 播放页加载失败"
                    break
            elif hosts:
                media = kazumi.media_link(cfg, link)
                trace["mode"] = "static"
                if media:
                    candidates[media] = media_type(media)
            trace["error"] = "未发现公开媒体"
            for url, kind in list(candidates.items())[:3]:
                if not catalog_media(cfg, url, kind):
                    continue
                if url in exclude:
                    trace["error"] = "与已有来源使用相同媒体"
                    continue
                if url in seen:
                    trace["error"] = "不同集返回同一媒体"
                    continue
                try:
                    state = decode(browser, url, kind, ep["duration"], hosts)
                except Blocked:
                    raise
                except ValueError as exc:
                    trace["error"] = str(exc)
                    continue
                trace.pop("error")
                trace.update(state, quality=kind, host=urlsplit(url).hostname)
                seen.add(url)
                line = {"name": cfg["name"] + " · " + road, "manifest": url, "quality": kind,
                        "origin": cfg["series"]["homepage"]}
                results.append({**ep, "lines": [line]})
                break
            if "error" in trace:
                break
        if len(results) == len(required):
            return results
    errors = {item.get("error") for item in report}
    if "与已有来源使用相同媒体" in errors:
        raise ValueError("与已有来源重复，未找到可用的独立线路")
    raise ValueError(report[-1]["error"] if report else "没有完整且唯一的分集线路")
