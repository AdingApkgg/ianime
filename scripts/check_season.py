"""在隔离环境逐集实播，输出不含签名地址的验收记录。"""
from urllib.parse import urlsplit
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

BASE = "http://127.0.0.1:" + os.environ["PORT"]
OUT = Path(os.environ["EVIDENCE"])


def api(path):
    with urlopen(BASE + "/api/v1/series" + path, timeout=8) as response:
        return json.load(response)


def run(batch):
    proxy = os.getenv("BROWSER_PROXY")
    results = []
    with sync_playwright() as pw:
        network = {"server": proxy, "bypass": "127.0.0.1,localhost"} if proxy else None
        browser = pw.chromium.launch(chromium_sandbox=True, proxy=network)
        try:
            for slug, key in batch:
                ctx = browser.new_context(viewport={"width":1360,"height":900})
                page = ctx.new_page()
                try:
                    response = page.goto(f"{BASE}/anime/{slug}/{key}", wait_until="domcontentloaded")
                    assert response and response.ok, response.status if response else "未收到响应"
                    page.wait_for_function("""()=>{
                        const v=document.querySelector("video");
                        return v && v.videoHeight && !v.paused && v.currentTime>.45
                    }""",timeout=45000)
                    video = page.locator("video")
                    position = video.evaluate("v=>v.currentTime=Math.min(60,v.duration/2)")
                    page.wait_for_function("""t=>{
                        const v=document.querySelector("video");
                        return v && v.readyState>=2 && !v.seeking && !v.paused && v.currentTime>t+.6;
                    }""",arg=position,timeout=40000)
                    state = video.evaluate("""v=>({time:v.currentTime, duration:v.duration,
                         height:v.videoHeight, frames:v.getVideoPlaybackQuality().totalVideoFrames})""")
                    assert state["frames"]>1 and state["height"]>0 and state["duration"]>position
                    state.update(slug=slug, episode=key, line=page.locator(".sources button[aria-pressed=true]").inner_text(),
                                 lines=page.locator(".sources button").count())
                    results.append(state)
                    print("PLAY",state,flush=True)
                    if key in ("1","14","28") or slug!="frieren":
                        page.screenshot(path=OUT/f"{slug}-{key}.png")
                except Exception as exc:
                    print("FAIL",slug,key,type(exc).__name__,flush=True)
                    results.append({"slug":slug,"episode":key,"error":type(exc).__name__})
                finally:
                    ctx.close()
            assert not browser.contexts
        finally:
            browser.close()
    return results


def catalog(season):
    with sync_playwright() as pw:
        b = pw.chromium.launch(chromium_sandbox=True)
        try:
            for label,w,h in [("desktop",1440,950),("mobile",390,844)]:
                ctx=b.new_context(viewport={"width":w,"height":h},is_mobile=w<500,has_touch=w<500)
                try:
                    page=ctx.new_page()
                    page.goto(BASE,wait_until="domcontentloaded")
                    page.locator(".seasonal h2").wait_for()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.wait_for_timeout(1600)
                    page.screenshot(path=OUT/f"{label}-season.png",full_page=True)
                    page.get_by_role("link",name="全部新番").click()
                    page.wait_for_url("**/?season=current")
                    expect(page.locator(".result-count")).to_contain_text(f"共 {len(season)} 部")
                    expect(page.locator(".posters .poster")).to_have_count(min(36, len(season)))
                    page.goto(BASE+"/anime/frieren",wait_until="domcontentloaded")
                    expect(page.locator(".episodes a")).to_have_count(28)
                    page.get_by_role("button", name="正序").click()
                    expect(page.locator(".episodes a").first).to_have_attribute("href",urlsplit(page.url).path+"/28")
                finally:
                    ctx.close()
            assert not b.contexts
        finally:
            b.close()


if __name__ == "__main__":
    data=api("/frieren")
    assert [ep["episode_key"] for ep in data["episodes"]] == list(map(str,range(1,29)))
    from datetime import datetime, timedelta, timezone
    today = datetime.now(timezone(timedelta(hours=9)))
    name = f"{today.year}年{'冬春夏秋'[(today.month-1)//3]}季"
    season=[s for s in api("") if s.get("season_name")==name]
    assert season
    keys=os.getenv("CHECK_KEYS", ",".join(map(str,range(1,29)))).split(",")
    tasks=[("frieren",key) for key in keys]
    if not os.getenv("CHECK_KEYS"):
        catalog(season)
        tasks.extend((s["slug"],str(s["latest_episode"])) for s in sorted(
            season,key=lambda s:s["episode_count"],reverse=True)[:3])
    with ThreadPoolExecutor(3) as pool:
        results=sum(pool.map(run,[tasks[i::3] for i in range(3)]),[])
    (OUT/"playback.json").write_text(json.dumps(results,ensure_ascii=False,indent=2))
    assert all(not r.get("error") for r in results)
    print("PASS",len(results),"playbacks")
