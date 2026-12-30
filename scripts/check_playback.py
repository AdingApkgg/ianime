"""在独立测试库验证 SSR、双线路 HLS 真播、续播、连播与慢网。"""
import json
import os
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

import check_catalog

OUT = Path(os.environ["EVIDENCE"])
WEB = os.environ["WEB_URL"]
SHOW = "/sea-train"
API = WEB + "/api/v1/series/sea-train"
results = []


def get(url):
    with urlopen(url, timeout=10) as response:
        return json.load(response)


def validate_api():
    detail = get(API)
    assert detail["series"]["episode_count"] == 2
    assert [e["episode_key"] for e in detail["episodes"]] == ["1", "2"]
    manifests = set()
    for key in [1, 2]:
        lines = get(f"{API}/episodes/{key}/lines")
        assert len(lines) == 2
        manifests.update(line["manifest"] for line in lines)
    assert len(manifests) == 4
    with urlopen(WEB + SHOW, timeout=10) as response:
        assert "海风列车" in response.read().decode()


def playing(page, height, minimum=0.5):
    page.wait_for_function("""([h, t]) => {
      const v = document.querySelector('video');
      return v && !v.paused && v.videoHeight === h && v.currentTime > t && v.readyState >= 2;
    }""", arg=[height, minimum], timeout=30000)
    start = page.locator("video").evaluate("v => v.currentTime")
    page.wait_for_function("t => document.querySelector('video').currentTime > t + .5", arg=start, timeout=12000)
    end = page.locator("video").evaluate("v => v.currentTime")
    assert end < start + 5
    record = [page.url, height, round(start, 2), round(end, 2)]
    print("PLAY", record, flush=True)
    results.append(record)
    return end


def check(browser, mobile):
    kind = "mobile" if mobile else "desktop"
    view = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 960}
    context = browser.new_context(viewport=view, is_mobile=mobile, has_touch=mobile)
    page = context.new_page()
    page.set_default_timeout(12000)
    errors, segments = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: print("console:", msg.text[:300]) if msg.type == "error" else None)
    page.on("response", lambda r: segments.append(r.url) if ".ts" in r.url and r.ok else None)
    try:
        page.goto(WEB, wait_until="networkidle")
        page.screenshot(path=OUT / f"{kind}-home.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="追番", exact=True).click()
        expect(page.get_by_role("button", name="已追番")).to_be_visible()
        page.get_by_role("link", name="查看番剧详情").click()
        page.wait_for_url(WEB + SHOW)
        page.get_by_role("link", name="立即播放").click()
        page.wait_for_url(WEB + SHOW + "/1")
        playing(page, 720)
        page.screenshot(path=OUT / f"{kind}-player.png", full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("video").evaluate("v => v.currentTime = 7")
        before = playing(page, 720, 7)
        page.get_by_role("button", name="线路 2").click()
        after = playing(page, 480, before - .35)
        assert after - before < 4, "切线时间异常"
        page.locator("video").evaluate("v => v.pause()")
        page.reload()
        resumed = playing(page, 720, after - .35)
        assert resumed - after < 4, "刷新续播时间异常"
        page.locator("video").evaluate("v => v.currentTime = v.duration - 1.5")
        page.wait_for_url(WEB + SHOW + "/2")
        playing(page, 720)
        page.get_by_role("button", name="线路 2").click()
        playing(page, 480)
        for key in [1, 2]:
            for line in ["a", "b"]:
                assert any(f"/sea-train/{key}/{line}/" in s for s in segments)
        page.locator("video").evaluate("v => v.currentTime = v.duration - 1")
        page.wait_for_function("() => document.querySelector('video').ended")
        assert page.url == WEB + SHOW + "/2"
        page.get_by_role("button", name="收藏本集", exact=True).click()
        page.get_by_role("button", name="点赞", exact=True).click()
        for tab in ("favorites","likes"):
            page.goto(WEB+"/"+tab, wait_until="domcontentloaded")
            expect(page.locator(".saved-episodes a")).to_have_attribute("href", SHOW+"/2")
            page.locator(".saved-episodes button").click()
            expect(page.locator(".saved-episodes a")).to_have_count(0)
        assert not errors, errors
    except Exception:
        print("errors", errors, "segments", segments[-5:])
        print(page.locator("body").inner_text()[:450])
        page.screenshot(path=OUT / f"{kind}-failure.png", full_page=True)
        raise
    finally:
        context.close()


def cold_manifest(browser, manual):
    """第二路在旧的 4.5 秒截止后才发回清单，手动切换和最后可用线路均应播出。"""
    context = browser.new_context()
    try:
        page = context.new_page()
        requests = []

        def delayed(route):
            requests.append(1)
            response = route.fetch()
            time.sleep(5.5)
            route.fulfill(response=response)

        page.route("**/1/b/index.m3u8", delayed)
        if not manual:
            page.route("**/1/a/index.m3u8", lambda r: r.fulfill(status=403))
        page.goto(WEB + SHOW + "/1", wait_until="domcontentloaded")
        second = page.get_by_role("button", name="线路 2")
        before = .5
        if manual:
            playing(page, 720)
            page.locator("video").evaluate("v => v.currentTime=8")
            before = playing(page, 720, 8)
            second.click()
        after = playing(page, 480, before - .25)
        assert after - before < 5 and len(requests) == 1
        expect(second).to_have_attribute("aria-pressed", "true")
    finally:
        context.close()


def timeout_last_manifest(browser):
    """第一条明确拒绝，第二条首次无响应。仅给最后一条清单一次超时恢复机会。"""
    context = browser.new_context()
    pending = []
    try:
        page = context.new_page()
        calls = []

        def respond(route):
            first = route.request.url.endswith("/a/index.m3u8")
            calls.append("a" if first else "b")
            if first:
                route.fulfill(status=403)
            elif calls.count("b") > 1:
                route.continue_()
            else:
                # 先让播放器自己超时。断言结束后再显式释放测试拦截器。
                pending.append(route)

        page.route("**/1/a/index.m3u8", respond)
        page.route("**/1/b/index.m3u8", respond)
        page.goto(WEB + SHOW + "/1", wait_until="domcontentloaded")
        playing(page, 480)
        assert calls == ["a", "b", "b"], calls
        for route in pending:
            route.abort()
        page.unroute_all(behavior="wait")
    finally:
        context.close()


def paused_fallback(browser, mobile, *, stalled=False):
    """暂停后拖到还没加载的分片。被拒或卡住时换线，只有用户能继续播放。"""
    context = browser.new_context(is_mobile=mobile, has_touch=mobile)
    try:
        page = context.new_page()
        pending = []
        page.route("**/1/a/index6.ts", lambda route: pending.append(route))
        with page.expect_request("**/1/a/index6.ts", timeout=15000):
            page.goto(WEB + SHOW + "/1", wait_until="domcontentloaded")
            playing(page, 720)
        video = page.locator("video")
        if stalled:
            # 预加载卡住，但用户只是在暂停，超过一轮卡顿时限也不能换线。
            video.evaluate("v => v.pause()")
            page.wait_for_timeout(11000)
            assert video.evaluate("v => v.paused && !v.seeking && v.videoHeight === 720")
        video.evaluate("""v => {
          v.muted = true;
          v.playbackRate = 1.25;
          v.pause();
          v.currentTime = 13;
        }""")
        if not stalled:
            pending[0].fulfill(status=403)  # 留下引用以校验请求次数
        page.wait_for_function("""() => {
          const v = document.querySelector("video");
          return v && v.videoHeight === 480 && v.readyState >= 2 && !v.seeking;
        }""", timeout=15000 if stalled else 12000)
        expect(page.get_by_role("button", name="线路 2")).to_have_attribute("aria-pressed", "true")
        page.wait_for_timeout(650)
        assert video.evaluate("""v => v.paused && !v.played.length && Math.abs(v.currentTime - 13) < .15
          && v.muted && v.playbackRate === 1.25"""), "暂停时自动换线改变了播放状态或进度"
        video.evaluate("v => v.play()")
        playing(page, 480, 13)
        if not stalled:
            assert len(pending) == 1
        else:
            for route in pending:
                route.abort()
        page.unroute_all(behavior="wait")
    finally:
        context.close()


def slow_and_offline(browser):
    context = browser.new_context()
    page = context.new_page()
    session = context.new_cdp_session(page)
    session.send("Network.enable")
    session.send("Network.emulateNetworkConditions", {
        "offline": False, "latency": 70, "downloadThroughput": 300*1024, "uploadThroughput": 300*1024})
    requests = []
    page.on("request", lambda r: requests.append(r.url) if r.url.endswith(".ts") else None)
    started = time.monotonic()
    page.goto(WEB + SHOW + "/1")
    playing(page, 720)
    assert requests and requests.count(requests[0]) == 1, requests
    print("300 KB/s, first segment requests: 1, elapsed:", round(time.monotonic()-started, 2), flush=True)
    context.close()
    context = browser.new_context()
    page = context.new_page()
    page.on("pageerror", lambda e: print("page error", e, flush=True))
    page.on("response", lambda r: print(r.status, r.url, flush=True) if ".m3u8" in r.url else None)
    page.route("**/1/a/index.m3u8", lambda r: r.fulfill(status=404))
    page.goto(WEB + SHOW + "/1")
    playing(page, 480)
    expect(page.get_by_role("button", name="线路 2")).to_have_attribute("aria-pressed", "true")
    page.route("**/1/b/index.m3u8", lambda r: r.fulfill(status=404))
    page.reload()
    expect(page.get_by_text("所有线路暂时不可用")).to_be_visible(timeout=20000)
    page.unroute("**/1/a/index.m3u8")
    page.get_by_role("button", name="重试", exact=True).click()
    playing(page, 720)
    page.unroute("**/1/b/index.m3u8")
    page.locator("video").evaluate("v => {v.muted=true; v.playbackRate=1.25; v.currentTime=9}")
    before = playing(page, 720, 9)
    page.locator("video").evaluate("v => v.dispatchEvent(new Event('error'))")
    after = playing(page, 480, before-.35)
    assert after - before < 4
    assert page.locator("video").evaluate("v => v.muted && v.playbackRate===1.25")
    context.close()


if __name__ == "__main__":
    validate_api()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM_PATH"))
        try:
            check(browser, False)
            check(browser, True)
            slow_and_offline(browser)
            paused_fallback(browser, False)
            paused_fallback(browser, True)
            paused_fallback(browser, True, stalled=True)
            cold_manifest(browser, True)
            cold_manifest(browser, False)
            timeout_last_manifest(browser)
            check_catalog.run(browser)
            assert not browser.contexts
        finally:
            browser.close()
    (OUT / "playback.json").write_text(json.dumps(results, indent=2))
    print("PASS: playback, resume, switch, autoplay, throttling, fallback")
