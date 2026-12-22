"""在隔离预览库中测试真实在线发行版，CI 不访问第三方。"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

base = "http://127.0.0.1:" + os.environ["PORT"]
out = Path(os.environ["EVIDENCE"])
cut = Path(os.environ["CUT_FILE"])
hit = Path(str(cut)+".hit")


def status(page):
    return page.locator("video").evaluate("async v=>(await fetch(v.currentSrc+'?status')).json()")


def wait_line(page, line_id, failures=0):
    for _ in range(150):
        state = status(page)
        if state["active"] == line_id and state["failures"] >= failures:
            return state
        page.wait_for_timeout(200)
    raise AssertionError(f"没有切换到线路 {line_id}，当前状态 {state}")


def wait_play(page, after=1):
    page.wait_for_function("""t => {
        const v=document.querySelector('video');
        return v && !v.paused && v.videoHeight===1080 && v.currentTime>t && v.readyState>=2;
    }""", arg=after, timeout=65000)
    return page.locator("video").evaluate("v=>[v.currentTime,v.duration,v.videoHeight,v.buffered.length ? v.buffered.end(0):0]")


def test(browser):
    mobile = os.getenv("MOBILE") == "1"
    view = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 960}
    ctx = browser.new_context(viewport=view, is_mobile=mobile, has_touch=mobile)
    page = ctx.new_page()
    page.on("pageerror", lambda err: print("pageerror", str(err)[:200]))
    page.on("console", lambda msg: print("console",msg.text[:210]) if msg.type == "error" else None)
    page.on("response", lambda r: print("stream", r.status, r.headers.get("content-range"))
            if "/online/" in r.url and "?" not in r.url else None)
    page.set_default_timeout(15000)
    try:
        page.goto(base + "/dash/anime", wait_until="networkidle")
        page.get_by_label("管理令牌").fill(os.environ["IANIME_ADMIN_TOKEN"])
        page.get_by_role("button", name="进入后台").click()
        expect(page.get_by_text("地下的秘密", exact=False).first).to_be_visible()
        if os.getenv("CHECK_CONTROLS"):
            info = base + "/api/admin/overview"
            auth = {"authorization":"Bearer " + os.environ["IANIME_ADMIN_TOKEN"]}
            assert ctx.request.get(info).status == 401
            page.get_by_role("button",name="暂停采集").click()
            expect(page.get_by_role("button",name="启用采集")).to_be_visible()
            page.get_by_role("button",name="停用线路").first.click()
            expect(page.get_by_role("button",name="启用线路")).to_be_visible()
            lines = base + "/api/v1/series/morevna/episodes/3/lines"
            assert len(ctx.request.get(lines).json()) == 1
            last = ctx.request.get(info, headers=auth).json()["sources"][0]["last_finish_at"]
            page.get_by_role("button",name="启用采集").click()
            for _ in range(60):
                state = ctx.request.get(info, headers=auth).json()
                if state["sources"][0]["last_finish_at"] != last:
                    break
                page.wait_for_timeout(1000)
            else:
                raise AssertionError("worker 未收到启用指令")
            assert len(state["jobs"]) == 2 and all(j["state"] == "ready" for j in state["jobs"]), state["jobs"]
            assert len(ctx.request.get(lines).json()) == 1
            page.get_by_role("button",name="启用线路").click()
            expect(page.get_by_role("button",name="停用线路")).to_have_count(4)
            assert len(ctx.request.get(lines).json()) == 2
            print("PASS admin authentication, pause/enable, automatic refresh, line state preserved")
        page.screenshot(path=out/"admin.png", full_page=True)
        page.goto(base + "/anime/morevna", wait_until="domcontentloaded")
        page.wait_for_timeout(2400)
        page.screenshot(path=out/"detail.png", full_page=True)
        page.goto(base + "/anime/morevna/3", wait_until="domcontentloaded")
        print("ep3",wait_play(page))
        page.wait_for_function("""() => {const v=document.querySelector("video");
          return v.buffered.length && v.buffered.end(0) - v.currentTime > 6}""",timeout=60000)
        page.screenshot(path=out/"third.png")
        page.evaluate("""() => {
          window.initial = document.querySelector("video");
          window.events = [];
          for (const name of ["waiting","emptied","stalled","seeking","pause","error","loadstart"]) {
            initial.addEventListener(name,()=>events.push([name,initial.currentTime]));
          }
          window.maxGap=0; let last=performance.now();
          function frame(now) {window.maxGap=Math.max(maxGap,now-last); last=now; initial.requestVideoFrameCallback(frame)}
          initial.requestVideoFrameCallback(frame);
        }""")
        third=ctx.request.get(base+"/api/v1/series/morevna/episodes/3/lines").json()
        before=wait_play(page)
        state=status(page)
        host=next(urlsplit(l["manifest"]).hostname for l in third if l["id"]==state["active"])
        print("before cut",before,host,state)
        with cut.open("x") as marker:
            marker.write(host)
        other=next(l["id"] for l in third if l["id"]!=state["active"])
        switched=wait_line(page,other,state["failures"]+1)
        injection=json.loads(hit.read_text())
        assert injection["host"] == host and 0 < injection["offset"] < third[0]["byte_length"]*.9
        print("confirmed cut",injection,switched)
        # 继续播过断流前缓冲末端，证明新源真的送达。
        after=wait_play(page, before[3]+1)
        metrics=page.evaluate("""() => ({same:initial===document.querySelector("video"),
            events,maxGap,position:initial.currentTime})""")
        print("after cut",after,metrics)
        assert metrics["same"] and not any(x[0] in ("waiting","error","loadstart","emptied","pause","seeking") for x in metrics["events"])
        assert metrics["maxGap"] < 250, "换线期间画面中断"
        assert 615 < after[1] < 620
        page.screenshot(path=out/"switched.png")
        page.locator("video").evaluate("v => v.currentTime=v.duration-3")
        page.wait_for_url(base+"/anime/morevna/4",timeout=60000)
        print("ep4",wait_play(page))
        page.screenshot(path=out/"fourth.png")
        fourth=ctx.request.get(base+"/api/v1/series/morevna/episodes/4/lines").json()
        current=page.locator("video").evaluate("v=>[v.currentTime,v.buffered.end(0)]")
        active=status(page)["active"]
        target=next(i for i,l in enumerate(fourth) if l["id"]!=active)
        expect(page.locator(".sources button").nth(target)).to_have_attribute("aria-pressed","false")
        page.locator(".sources button").nth(target).click()
        wait_line(page,fourth[target]["id"])
        print("manual switch buffer", current)
        second=wait_play(page,max(current[0]+3,current[1]+1))
        assert 625 < second[1] < 631
        print("line2",second)
        page.screenshot(path=out/"fourth-b.png")
        page.reload(wait_until="domcontentloaded")
        print("resume",wait_play(page,second[0]-.6))
        (out/"playback.json").write_text(json.dumps({"third":after,"fourth":second,"before":before,
            "cut":injection,"switched":switched,"metrics":metrics,"before_manual":current,"target":fourth[target]["id"]},indent=2))
    except Exception:
        print(page.locator("body").inner_text()[:450])
        print(page.evaluate("""()=>{const v=document.querySelector('video');
          return v && [v.currentSrc,v.readyState,v.error?.message,v.currentTime,v.duration,window.events]}"""))
        page.screenshot(path=out/"failure.png")
        raise
    finally:
        ctx.close()


if __name__ == "__main__":
    with urlopen(base + "/api/v1/series/morevna") as r:
        assert len(json.load(r)["episodes"]) == 2
    with sync_playwright() as pw:
        options = {}
        if os.environ.get("IANIME_MEDIA_PROXY"):
            options["proxy"] = {"server":os.environ["IANIME_MEDIA_PROXY"], "bypass":"127.0.0.1,localhost"}
        browser=pw.chromium.launch(**options)
        try:
            test(browser)
        finally:
            browser.close()
    print("PASS real mirrors")
