"""在 smoke 测试库上加载三榜版首页，避免仅覆盖无快照的演示分支。"""
import json
import os
from pathlib import Path
from subprocess import Popen
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from playwright.sync_api import expect


def check(page, site, slug):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    for width in (1366, 390):
        page.set_viewport_size({"width": width, "height": 860})
        old = page.request.get(site+"/anime/"+slug+"/1?t=34", max_redirects=0)
        assert old.status == 308 and old.headers["location"] == "/1/1?t=34"
        assert page.request.get(site+"/"+str(9999999)).status == 404
        response = page.goto(site, wait_until="domcontentloaded")
        assert response.ok and response.headers.get("speculation-rules") == '"/navigation-rules.json"'
        assert page.request.get(site+"/navigation-rules.json").json() == {"prefetch":[]}
        expect(page.locator(".picker button")).to_have_count(5)
        expect(page.locator(".week-tabs button")).to_have_count(7)
        expect(page.locator(".seasonal .poster")).to_have_count(1)
        expect(page.locator(".board-tabs a")).to_have_count(3)
        order = page.locator(".quick-episodes button")
        first = page.locator(".quick-list a").first
        expect(first).to_have_attribute("href", "/1/1")
        order.click()
        expect(order).to_have_text("倒序")
        expect(first).to_have_attribute("href", "/1/2")
        order.click()
        expect(order).to_have_text("正序")
        expect(first).to_have_attribute("href", "/1/1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".seasonal .sort").click()
        expect(page.locator(".poster")).to_have_count(1)
        page.locator(".library-search input[type=search]").fill("简介检索词")
        page.locator(".library-search button").click()
        page.wait_for_url("**/?**q=*")
        expect(page.locator(".poster")).to_have_count(1)
        page.locator(".poster").click()
        page.wait_for_url(site+"/1")
        expect(page.locator(".native-title")).to_have_text("テスト")
        expect(page.locator(".anime-intro p")).to_have_text("简介检索词")
        expect(page.locator(".episodes a").nth(1)).to_be_visible()
        expect(page.locator(".anime-sheet .primary")).to_have_attribute("href", "/1/1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator('.top a[href="/schedule"]').click()
        expect(page.locator(".week-days .slot")).to_have_count(1)
        for path,selector in (("/genres",".facet-tiles a"),("/rankings",".podium a"),("/cast",".chips a")):
            assert page.goto(site+path,wait_until="domcontentloaded").ok
            expect(page.locator(selector).first).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".chips a").first.click()
        expect(page.locator(".page-intro h1")).to_have_text("声优一")
        expect(page.locator(".poster")).to_have_count(1)
        page.get_by_role("button", name="关注声优", exact=True).click()
        page.reload(wait_until="domcontentloaded")
        page.get_by_role("button", name="已关注", exact=True).click()
        expect(page.get_by_role("button", name="关注声优", exact=True)).to_be_visible()
        page.locator(".open-search").click()
        page.get_by_label("番名或标签").fill("测试作品 1")
        expect(page.locator(".suggestions a").first).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".search-dialog")).to_have_count(0)
        assert not errors, errors


def run(browser):
    port = str(int(os.environ["PORT"])+1)
    site = "http://127.0.0.1:"+port
    slug = "sea-train"
    now = int(time.time())
    rows = [dict(id=i, position=i, slug=slug if i == 1 else f"bgm-{i}", title=f"测试作品 {i}",
                 native="テスト", year=2025, synopsis="简介检索词", tags=["奇幻"], favorites=1, score=8,
                 poster="https://poster.invalid/cover.svg", ranks={"rank":i, "collects":i})
            for i in range(1, 1201)]
    rows[0].update(beginAt=now, weeklyAt=now, format="TV", platforms=["测试平台"])
    rows[0]["ranks"]["trends"] = 1
    with TemporaryDirectory() as folder:
        snapshot = Path(folder)/"popular.json"
        snapshot.write_text(json.dumps(rows))
        discovery = Path(folder)/"discovery.json"
        discovery.write_text(json.dumps({1:dict(studio="测试制作",votes=55,director="",cast=["声优一"],related=[],total=2)}))
        env = dict(os.environ, IANIME_POPULAR=str(snapshot), IANIME_DISCOVERY=str(discovery), PORT=port)
        server = Popen(["bun", "server.ts"], cwd="apps/web", env=env)
        try:
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError("三榜测试服务启动失败")
                try:
                    with urlopen(site+"/mark.svg", timeout=2):
                        break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("三榜测试服务未就绪")
            # 和播放验收共用浏览器，独立上下文只允许本地测试站和上方拦截的样例海报。
            context = browser.new_context(service_workers="block")
            try:
                def intercept(route):
                    if route.request.url.startswith(site+"/"):
                        route.continue_()
                    elif route.request.url == "https://poster.invalid/cover.svg":
                        route.fulfill(content_type="image/svg+xml",
                                      body='<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42"/>')
                    else:
                        route.abort()
                context.route("**/*", intercept)
                page = context.new_page()
                check(page, site, slug)
                page.goto("about:blank")
                context.unroute_all(behavior="wait")
            finally:
                context.close()
            print("三榜、排期、选集、简介检索、可播详情通过桌面与移动端检查")
        finally:
            server.terminate()
            server.wait(timeout=8)
