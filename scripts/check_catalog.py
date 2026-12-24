"""在 smoke 测试库上加载三榜版首页，避免仅覆盖无快照的演示分支。"""
import json
import os
from pathlib import Path
from subprocess import Popen
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def check(page, site, slug):
    page.route("https://poster.invalid/**", lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42"/>'))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    for width in (1366, 390):
        page.set_viewport_size({"width": width, "height": 860})
        assert page.goto(site, wait_until="domcontentloaded").ok
        expect(page.locator(".picker button")).to_have_count(5)
        expect(page.locator(".week-tabs button")).to_have_count(7)
        expect(page.locator(".seasonal .poster")).to_have_count(1)
        expect(page.locator(".board-tabs a")).to_have_count(3)
        page.locator(".quick-episodes button").click()
        expect(page.locator(".quick-list a").first).not_to_have_attribute("href", "/anime/"+slug+"/1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".seasonal .sort").click()
        expect(page.locator(".poster")).to_have_count(1)
        page.locator(".library-search input[type=search]").fill("简介检索词")
        page.locator(".library-search button").click()
        page.wait_for_url("**/library?**q=*")
        expect(page.locator(".poster")).to_have_count(1)
        page.locator(".poster").click()
        page.wait_for_url(site+"/anime/"+slug)
        expect(page.locator(".native-title")).to_have_text("テスト")
        expect(page.locator(".anime-intro p")).to_have_text("简介检索词")
        expect(page.locator(".episodes a").nth(1)).to_be_visible()
        expect(page.locator(".anime-sheet .primary")).to_have_attribute("href", "/anime/"+slug+"/1")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator('.top a[href="/weekly"]').click()
        expect(page.locator(".week-days .slot")).to_have_count(1)
        assert not errors, errors


def main():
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
        env = dict(os.environ, IANIME_POPULAR=str(snapshot), PORT=port)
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
            with sync_playwright() as pw:
                browser = pw.chromium.launch(chromium_sandbox=True)
                try:
                    context = browser.new_context()
                    try:
                        check(context.new_page(), site, slug)
                    finally:
                        context.close()
                    assert not browser.contexts
                finally:
                    browser.close()
            print("三榜、排期、选集、简介检索、可播详情通过桌面与移动端检查")
        finally:
            server.terminate()
            server.wait(timeout=8)


if __name__ == "__main__":
    main()
