"""仅在隔离的日漫验收库中运行。真实上游测试不进入公开 CI。"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

base = "http://127.0.0.1:" + os.environ["PORT"]
out = Path(os.environ["EVIDENCE"])
records = []


def api(path):
    with urlopen(base + "/api/v1/series/frieren" + path, timeout=5) as response:
        return json.load(response)


def play(page, number, position=0):
    button = page.locator(".sources button").nth(number)
    expect(button).to_have_attribute("aria-pressed", "true", timeout=30000)
    page.wait_for_function("""pos => {
      const v=document.querySelector("video");
      return v && !v.paused && v.readyState>=2 && v.videoHeight>0 && v.duration>1200 && v.currentTime>pos+.35;
    }""", arg=position, timeout=50000)
    video = page.locator("video")
    start = video.evaluate("v=>v.currentTime")
    page.wait_for_function("t=>document.querySelector('video').currentTime > t + .6", arg=start, timeout=20000)
    state = video.evaluate("""v=>({time:v.currentTime,duration:v.duration,height:v.videoHeight,
        decoded:v.getVideoPlaybackQuality().totalVideoFrames})""")
    assert state["decoded"] > 0 and state["time"] < position+8, state
    expect(button).to_have_attribute("aria-pressed", "true")
    state.update(episode=page.url.split("/")[-1], line=button.inner_text())
    print("PLAY", state)
    records.append(state)
    return state["time"]


def test(browser):
    mobile = os.getenv("MOBILE") == "1"
    viewport = {"width":390, "height":844} if mobile else {"width":1440, "height":960}
    context = browser.new_context(viewport=viewport, is_mobile=mobile, has_touch=mobile)
    page = context.new_page()
    page.set_default_timeout(16000)
    page.on("pageerror", lambda e: print("page error", type(e).__name__))
    page.on("requestfailed", lambda r: print("failed",r.resource_type,urlsplit(r.url).hostname,r.failure)
            if r.resource_type in ("media","xhr","fetch") and r.failure != "net::ERR_ABORTED" else None)
    page.on("response", lambda r: print("http", r.status, urlsplit(r.url).hostname)
            if r.status >= 400 else None)
    try:
        page.goto(base+"/dash/anime", wait_until="domcontentloaded")
        page.get_by_label("管理令牌").fill(os.environ["IANIME_ADMIN_TOKEN"])
        page.get_by_role("button",name="进入后台").click()
        expect(page.get_by_text("已入库", exact=True)).to_have_count(line_count * 2)
        assert context.request.get(base+"/api/admin/overview").status == 401
        if os.getenv("CHECK_CONTROLS"):
            first = page.locator(".admin > .row").first
            first.get_by_role("button", name="暂停采集").click()
            first.get_by_role("button", name="启用采集").click()
            expect(first.get_by_role("button", name="暂停采集")).to_be_visible()
            page.get_by_role("button", name="停用线路").first.click()
            expect(page.get_by_role("button", name="启用线路")).to_be_visible()
            assert len(api("/episodes/1/lines")) == line_count - 1
            page.get_by_role("button", name="启用线路").click()
            expect(page.get_by_role("button", name="停用线路")).to_have_count(line_count * 2)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=out/"admin.png",full_page=True)
        page.goto(base+"/anime/frieren",wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        assert page.evaluate("document.querySelector('.hero-art').naturalWidth>0"), "封面未加载"
        page.screenshot(path=out/"detail.png",full_page=True)
        page.get_by_role("link",name="立即播放").click()
        page.wait_for_url(base+"/anime/frieren/1")
        for ep in (1,2):
            if ep == 2:
                page.goto(base+"/anime/frieren/2",wait_until="domcontentloaded")
            play(page,0)
            position = 120 if ep == 1 else 180
            page.locator("video").evaluate("(v,t)=>v.currentTime=t",position)
            before = play(page,0,position)
            page.screenshot(path=out/f"ep{ep}-a.png",full_page=True)
            if ep == 1:
                page.locator(".sources button").nth(1).click()
            else:
                # 在已解码的 MP4 上模拟浏览器媒体错误，备用 HLS 仍从线上获取。
                page.locator("video").evaluate("v=>v.dispatchEvent(new Event('error'))")
            after = play(page,1,before-.3)
            assert after > before and after - before < 5
            page.screenshot(path=out/f"ep{ep}-b.png",full_page=True)
            for i in range(2,line_count):
                page.locator(".sources button").nth(i).click()
                after = play(page,i,after-.4)
                page.screenshot(path=out/f"ep{ep}-{i+1}.png",full_page=True)
        page.reload(wait_until="domcontentloaded")
        play(page,0,after-.5)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        (out/"playback.json").write_text(json.dumps(records,ensure_ascii=False,indent=2))
    except Exception:
        print(page.locator("body").inner_text()[:350])
        print(page.evaluate("""()=>{const v=document.querySelector('video');
          return v && [v.readyState,v.error?.code,v.currentTime,v.videoHeight,v.duration]}"""))
        page.screenshot(path=out/"failure.png")
        raise
    finally:
        context.close()


if __name__ == "__main__":
    show = api("")
    assert show["series"]["title"]=="葬送的芙莉莲"
    assert [e["episode_key"] for e in show["episodes"]]==["1","2"]
    line_count = len(api("/episodes/1/lines"))
    assert line_count >= 2
    for ep in ("1","2"):
        lines=api("/episodes/"+ep+"/lines")
        assert len(lines)==line_count and len({urlsplit(l["manifest"]).hostname for l in lines})>=2
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        try:
            test(browser)
        finally:
            browser.close()
    print("PASS two Japanese episodes,",line_count,"online sources")
