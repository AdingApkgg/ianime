"""隔离验收独立账号、续播、评论、推送显示和离线下载。禁止连接线上 API 或用户库。"""
import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

out = Path(os.environ.get("EVIDENCE", "verification")).resolve()
out.mkdir(parents=True, exist_ok=True)
slug = "sea-train"
guide_slug = "bgm-900009"
warning_slug = "bgm-900010"
boundary_slug = "bgm-900011"
repaired_slug = "bgm-2166"
repaired_clip = dict(id=3, name="已核正篇", quality="EMBED",
                     origin="https://www.bilibili.com/video/BV1pW411H7hb/?p=8",
                     manifest="https://player.bilibili.com/player.html?bvid=BV1pW411H7hb&cid=32722587&p=8&autoplay=0&danmaku=0")
base = "/anime/"+slug
episode = base+"/1"
admin = secrets.token_urlsafe()
series = dict(slug=slug, title="海风列车", year=2026, tags=["日漫"], episode_count=2, total_episodes=2,
              latest_episode=2, artwork="/mark.svg", synopsis="测试用静音短片")
episodes = [dict(episode_key=str(i), label=f"第 {i} 集", title="海风列车", thumbnail="/mark.svg",
                 synopsis="", duration_seconds=20) for i in (1, 2)]
lines = [dict(id=i, manifest="/media/"+f, quality=q, name=f"线路 {i}")
         for i, f, q in ((1, "index.m3u8", "HLS"), (2, "clip.mp4", "MP4"))]


class Api(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/api/v1/series/"+slug+"/episodes/2/resolve":
            return self.send_error(404)
        self.server.requests += 1
        self.send_response(self.server.result)
        self.end_headers()

    def do_GET(self):
        path = self.path
        kind = "application/json"
        if path.startswith("/media/") and Path(path).name in files:
            file = media/Path(path).name
            kind = {".mp4":"video/mp4",".ts":"video/mp2t",".m3u8":"application/vnd.apple.mpegurl"}[file.suffix]
            data = file.read_bytes()
        else:
            if path == "/api/admin/stats" and self.headers.get("Authorization") == "Bearer "+admin:
                value = {}
            elif path == "/api/v1/series":
                value = [series]
            elif path == "/api/v1/series/"+warning_slug:
                value = dict(series=dict(series,slug=warning_slug),episodes=episodes)
            elif path == "/api/v1/series/"+warning_slug+"/episodes/1/lines":
                value = lines[:1]
            elif path == "/api/v1/series/"+boundary_slug:
                value = dict(series=dict(series,slug=boundary_slug,total_episodes=3,latest_episode=3,episode_count=3),
                             episodes=[*episodes,dict(episodes[1],episode_key="3",label="第 3 集")])
            elif path == "/api/v1/series/"+boundary_slug+"/episodes/2/lines":
                value = lines[:1]
            elif path == "/api/v1/series/"+boundary_slug+"/chapters":
                value = [dict(chapter_id=4000+n,number=n,episode_key=str(n),title=f"第{n}集") for n in range(1,4)]
            elif path == "/api/v1/series/"+repaired_slug:
                value = dict(series=dict(series,slug=repaired_slug),
                             episodes=[dict(episodes[0],episode_key="189",label="第 189 集")])
            elif path == "/api/v1/series/"+repaired_slug+"/episodes/189/lines":
                # 故意让旧错线排第一，检验首选、下载和页面返回路径。
                value = [lines[0], repaired_clip]
            elif path == "/api/v1/series/"+guide_slug:
                value = dict(series=dict(series,slug=guide_slug,total_episodes=4,latest_episode=3),
                             episodes=[episodes[0],dict(episodes[1],episode_key="3",label="第 3 集")])
            elif path == "/api/v1/series/"+guide_slug+"/indexed":
                value = ["4"]
            elif path == "/api/v1/series/"+guide_slug+"/chapters":
                value = [dict(chapter_id=3000+n,number=28+n,episode_key=str(n),
                              title="仿真第"+str(n)+"集",air_date="2026-01-01") for n in range(1,5)]
            elif path.endswith("/indexed"):
                value = ["2"] if self.server.pending else []
            elif path == "/api/v1/series/"+slug:
                if self.server.pending:
                    # 中间一集尚未验播，第三集已有线路。连播和续播都不应跳过第二集。
                    third = dict(episodes[1],episode_key="3",label="第 3 集")
                    value = dict(series=dict(series,total_episodes=3,latest_episode=3),episodes=[episodes[0],third])
                else:
                    value = dict(series=series, episodes=episodes)
            elif path.endswith("/lines"):
                if self.server.pending and path.endswith("/2/lines"):
                    return self.send_error(404)
                value = lines
            else:
                return self.send_error(404)
            data = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def check_replacement(browser, site, mobile):
    """模拟已有外嵌正篇，手选旧错集后不能写回历史或加入下载。"""
    ctx = browser.new_context(viewport={"width":390 if mobile else 1366,"height":844},
                              is_mobile=mobile,has_touch=mobile,service_workers="block")
    path = "/anime/"+repaired_slug+"/189"
    try:
        page = ctx.new_page()
        page.set_default_timeout(15000)
        def offline(route):
            url = route.request.url
            if url == repaired_clip["manifest"]:
                return route.fulfill(content_type="text/html",body="<body>已核正篇</body>")
            if url.startswith((site+"/","blob:","data:")):
                return route.continue_()
            return route.abort()
        page.route("**/*",offline)
        assert page.goto(site+path,wait_until="domcontentloaded").ok
        frame = page.locator("iframe.embedded-video")
        expect(frame).to_have_attribute("src",repaired_clip["manifest"])
        expect(page.locator(".episode-warning")).to_have_count(0)
        expect(page.locator(".episode-totals")).to_contain_text("1 集可播")
        expect(page.locator(".ep-manual")).to_have_count(0)
        expect(page.locator("video")).to_have_count(0)
        page.locator(".sources button").filter(has_text="错集").click()
        v = page.locator("video")
        page.wait_for_function("()=>document.querySelector('video')?.readyState>=2")
        assert v.evaluate("v=>v.paused && !v.played.length")
        expect(page.locator(".embed-note")).to_contain_text("旧线与本话不符")
        expect(page.get_by_role("button",name="下载")).to_have_count(0)
        v.evaluate("v=>{v.muted=true;v.currentTime=10;return v.play()}")
        page.wait_for_function("()=>document.querySelector('video').currentTime>10.5")
        page.get_by_role("button", name="返回正篇").click()
        expect(frame).to_have_attribute("src",repaired_clip["manifest"])
        assert not page.evaluate("p=>JSON.parse(localStorage.getItem('ianime:library:v1'))?.episodes[p]",path)
    finally:
        ctx.close()


def check_manual_history(browser, site, mobile):
    """手选旧线既不能读正篇续播点，也不能在切集卸载时覆盖已有历史。"""
    ctx = browser.new_context(viewport={"width":390 if mobile else 1366,"height":844},
                              is_mobile=mobile,has_touch=mobile,service_workers="block")
    path = "/anime/"+warning_slug+"/1"
    old = dict(key="1",time=4,ended=False,updated=1)
    saved = dict(history={warning_slug:old},episodes={path:old},follows=[])
    try:
        page = ctx.new_page()
        page.set_default_timeout(15000)
        page.add_init_script("localStorage.setItem('ianime:library:v1',JSON.stringify("+json.dumps(saved)+"))")
        assert page.goto(site+path,wait_until="domcontentloaded").ok
        expect(page.locator(".episode-warning")).to_contain_text("正篇待补")
        expect(page.locator(".sources button")).to_contain_text("错集")
        expect(page.get_by_label("自动连播")).to_have_count(0)
        v = page.locator("video")
        page.wait_for_function("()=>document.querySelector('video')?.readyState>=2")
        assert v.evaluate("v=>v.paused && !v.played.length && v.currentTime===0")
        v.evaluate("v=>{v.muted=true; v.currentTime=11; return v.play()}")
        page.wait_for_function("()=>document.querySelector('video').currentTime>11.5")
        v.evaluate("v=>v.pause()")
        page.evaluate("window.sameDocument=true")
        page.locator(".playback-steps a").click()
        page.wait_for_url(site+path[:-1]+"2")
        expect(page.locator(".episode-warning")).to_have_count(0)
        expect(page.get_by_label("自动连播")).to_be_visible()
        page.wait_for_function("()=>document.querySelector('video')?.currentTime>0.1")
        assert page.evaluate("window.sameDocument")
        assert page.evaluate("p=>JSON.parse(localStorage.getItem('ianime:library:v1')).episodes[p]",path)==old
    finally:
        ctx.close()


def check_manual_boundary(browser, site, mobile):
    """第二集只剩旧错线。连播停在第一集，保留手选，不把第三集提前。"""
    ctx = browser.new_context(viewport={"width":320 if mobile else 1366,"height":844},
                              is_mobile=mobile,has_touch=mobile,service_workers="block")
    path = "/anime/"+boundary_slug
    try:
        page = ctx.new_page()
        page.set_default_timeout(15000)
        assert page.goto(site+path+"/1",wait_until="domcontentloaded").ok
        expect(page.get_by_label("自动连播")).to_have_count(0)
        expect(page.locator(".playback-steps a")).to_have_text("下集手选")
        expect(page.locator(".episode-totals")).to_contain_text("2 集可播 · 1 集需手选")
        v = page.locator("video")
        page.wait_for_function("()=>document.querySelector('video')?.readyState>=2")
        v.evaluate("v=>{v.muted=true;v.currentTime=v.duration-.45;return v.play()}")
        page.wait_for_function("()=>document.querySelector('video')?.ended")
        page.wait_for_function("k=>JSON.parse(localStorage.getItem('ianime:library:v1'))?.history?.[k]?.ended",
                               arg=boundary_slug)
        assert page.url==site+path+"/1"
        assert page.goto(site+path,wait_until="networkidle").ok
        expect(page.locator(".anime-sheet a.primary")).to_have_attribute("href","#episodes")
        expect(page.locator(".episodes .ep-manual")).to_have_attribute("href",path+"/2")
        guide = page.locator(".chapter-guide")
        guide.locator("summary").click()
        guide.get_by_role("button",name="只看待补和手选").click()
        expect(guide.locator(".chapter-entry")).to_have_count(1)
        expect(guide.get_by_role("link",name="第 2 集仅手选")).to_have_attribute("href",path+"/2")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        guide.get_by_role("link",name="第 2 集仅手选").click()
        page.wait_for_url(site+path+"/2")
        expect(page.locator(".episode-warning")).to_contain_text("正篇待补")
        expect(page.locator(".ep-manual[aria-current=page]")).to_have_attribute("aria-label","第 2 集 · 仅手选")
        page.wait_for_function("()=>document.querySelector('video')?.readyState>=2")
        assert v.evaluate("v=>v.paused && !v.played.length")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    finally:
        ctx.close()


def check_chapters(browser, site, mobile):
    ctx = browser.new_context(viewport={"width":320 if mobile else 1366,"height":844},
                              is_mobile=mobile,has_touch=mobile,service_workers="block")
    page = ctx.new_page()
    page.set_default_timeout(12000)
    guide = page.locator(".chapter-guide")
    path = "/anime/"+guide_slug
    queries, resolves = [], []
    def received(req):
        if req.url.endswith("/chapters"):
            queries.append(req.url)
        if req.url.endswith("/resolve"):
            resolves.append(req.url)
    page.on("request",received)
    try:
        assert page.goto(site+path,wait_until="networkidle").ok
        assert not queries
        guide.locator("summary").click()
        rows = guide.locator(".chapter-entry")
        expect(rows).to_have_count(4)
        expect(rows.first).to_contain_text("总第 29 话")
        expect(rows.first.locator('a[href^="/"]')).to_have_attribute("href",path+"/1")
        expect(rows.last.get_by_role("button")).to_have_text("解析第 4 集")
        guide.get_by_role("button",name="只看暂无入口").click()
        expect(rows).to_have_count(1)
        expect(rows.locator("a")).to_have_attribute("href","https://bgm.tv/ep/3002")
        expect(rows.get_by_role("button")).to_have_count(0)
        guide.get_by_role("button",name="查看全部").click()
        page.locator(".episode-picker .sort").click()
        expect(rows.first).to_contain_text("总第 32 话")
        assert len(queries)==1 and not resolves
        assert page.evaluate("document.documentElement.scrollWidth<=screen.width+1")
        guide.locator('a[href="'+path+'/1"]').click()
        page.wait_for_url(site+path+"/1")
        expect(page.locator(".playback-steps a,.playback-steps button")).to_have_count(0)
        guide.locator("summary").click()
        expect(rows.first.locator('[aria-current="page"]')).to_have_attribute("href",path+"/1")
        assert len(queries)==2 and not resolves
        assert page.evaluate("document.documentElement.scrollWidth<=screen.width+1")
        # 模拟首屏 HTML 已出现、React 尚未接管时点击原生展开按钮。
        page.add_init_script("""(() => {
          const observer = new MutationObserver(() => {
            const el = document.querySelector('details.chapter-guide summary');
            if (!el) return;
            observer.disconnect();
            el.click();
            window.earlyGuide = el.parentElement.open;
          });
          observer.observe(document, {childList:true, subtree:true});
        })()""")
        assert page.goto(site+path,wait_until="networkidle").ok
        assert page.evaluate("window.earlyGuide === true")
        expect(rows).to_have_count(4)
        assert len(queries)==3 and not resolves
    finally:
        ctx.close()


def check_next(browser, site, mobile, temp, mock):
    name = "mobile" if mobile else "desktop"
    ctx = browser.new_context(viewport={"width":360 if mobile else 1366,"height":844},
                              is_mobile=mobile,has_touch=mobile,accept_downloads=True)
    p = ctx.new_page()
    p.set_default_timeout(15000)
    p.add_init_script("Object.defineProperty(window,'showSaveFilePicker',{value:undefined})")
    errors,held,dialogs = [],[],[]
    p.on("pageerror",lambda e:errors.append(str(e)[:120]))
    p.on("dialog",lambda d:(dialogs.append(d.message),d.dismiss()))
    def button(label):
        return p.get_by_role("button",name=label,exact=True)
    def first_episode():
        assert p.goto(site+episode,wait_until="domcontentloaded").ok
        p.wait_for_function("()=>document.querySelector('video')?.currentTime>0.05")
        p.locator("video").evaluate("v=>v.pause()")
        expect(p.get_by_label("自动连播")).to_be_checked()
    def end():
        p.locator("video").evaluate("v=>{v.currentTime=v.duration-.6;return v.play()}")
        p.wait_for_function("()=>document.querySelector('video')?.ended")
    try:
        # 只挂起离线包最后一段，播放器的媒体请求照常通过。
        p.route("**/media/index9.ts",lambda r:held.append(r) if
                r.request.resource_type=="fetch" and "referer" not in r.request.headers else r.continue_())
        for cancel in (True, False):
            first_episode()
            button("下载").click()
            button("下载离线包").click()
            expect(p.locator(".download-box")).to_contain_text("已打包 9")
            button("关闭下载").click()
            expect(p.locator(".episode-actions")).to_contain_text("打包中")
            end()
            expect(p.get_by_text("本集打包完成后自动播放下一集")).to_be_visible()
            assert p.url==site+episode and len(held)==1
            if cancel:
                with p.expect_event("dialog",timeout=5000):
                    p.locator(".playback-steps a").click()
                assert len(dialogs)==1 and "取消下载" in dialogs[0] and p.url==site+episode, (dialogs,p.url)
                button("下载").click()
                button("取消下载").click()
                expect(p.locator(".download-box [role=status]")).to_have_text("已取消")
                held.pop().abort()
                expect(p.get_by_text("本集打包完成后自动播放下一集")).to_have_count(0)
                assert p.url==site+episode
            else:
                p.screenshot(path=out/(name+"-deferred.jpg"),quality=78)
                with p.expect_download() as download:
                    held.pop().continue_()
                download.value.save_as(temp/(name+"-deferred.zip"))
                with zipfile.ZipFile(temp/(name+"-deferred.zip")) as z:
                    assert z.testzip() is None and len(z.namelist())==11
                p.wait_for_url(site+base+"/2")
        print(name,"deferred autoplay, guarded navigation, cancellation, complete ZIP passed",flush=True)
        mock.pending, mock.requests, mock.result = True, 0, 429
        first_episode()
        end()
        shortcut = p.locator(".playback-steps button")
        expect(shortcut).to_have_text("解析第 2 集")
        assert p.url==site+episode and mock.requests==0
        shortcut.click()
        expect(p.locator(".playback-steps [role=status]")).to_contain_text("请稍后再试")
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        mock.result = 202
        shortcut.click()
        expect(p.locator(".request-grid button")).to_be_disabled()
        expect(shortcut).to_have_text("停止等待")
        shortcut.click()
        expect(p.locator(".request-grid button")).to_be_enabled()
        assert p.goto(site+base,wait_until="domcontentloaded").ok
        resume = p.locator(".anime-sheet .actions").get_by_role("button",name="解析第 2 集")
        expect(resume).to_be_visible()
        assert mock.requests==2
        p.screenshot(path=out/(name+"-next.jpg"),quality=78)
        # 两种成功响应。202 等待浏览器查到线路，204 直接进入。
        mock.result = 204 if mobile else 202
        with p.expect_response("**/episodes/2/resolve") as accepted:
            if mobile:
                mock.pending = False
            resume.click()
        assert accepted.value.status==mock.result
        if not mobile:
            with p.expect_response("**/episodes/2/lines") as pending:
                expect(p.locator(".request-grid button")).to_be_disabled()
            assert pending.value.status==404
            mock.pending = False
        p.wait_for_url(site+base+"/2")
        p.wait_for_function("()=>document.querySelector('video')?.currentTime>0.05")
        assert mock.requests==3 and not errors,errors
        print(name,"pending next, no skip, 429, cancel and resolve",mock.result,"passed",flush=True)
    finally:
        mock.pending = False
        for route in held:
            route.abort()
        ctx.close()
        assert not ctx.pages


def run(browser, site, mobile, temp):
    name = "mobile" if mobile else "desktop"
    width, height = (390,844) if mobile else (1366,900)
    ctx = browser.new_context(viewport={"width":width,"height":height}, is_mobile=mobile,
                              has_touch=mobile, accept_downloads=True)
    other = browser.new_context(viewport={"width":390 if not mobile else 1366,"height":860})
    errors=[]
    p=ctx.new_page()
    p.on("pageerror",lambda e:errors.append(str(e)[:120]))
    b=other.new_page()
    b.on("pageerror",lambda e:errors.append(str(e)[:120]))
    for page in (p,b):
        page.set_default_timeout(12000)
        if mobile:
            page.add_init_script("Object.defineProperty(window,'showSaveFilePicker',{value:undefined})")
        else:
            page.add_init_script("window.showSaveFilePicker=async()=>{throw new DOMException('cancel','AbortError')}")
    password=secrets.token_urlsafe(22)
    who="reader_"+name
    def visit(page,path):
        r=page.goto(site+path, wait_until="domcontentloaded",timeout=28000)
        assert r.ok, path
        page.wait_for_timeout(330)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"),path
    def button(page,label):
        return page.get_by_role("button",name=label,exact=True).first
    def submit(page,action):
        page.locator('.account-form [name="name"]').fill(who)
        page.locator('.account-form [name="password"]').fill(password)
        page.locator(".account-form .primary").click()
        expect(page.locator("h1")).to_have_text(who)
    try:
        visit(p,base)
        button(p,"追番").click()
        visit(p,"/account")
        p.screenshot(path=out/(name+"-signin.jpg"),quality=78)
        button(p,"注册").click()
        submit(p,"register")
        assert len(p.get_by_label("恢复码",exact=True).input_value())>=40
        button(p,"已保存").click()
        with p.expect_response("**/api/user/sync") as sync:
            button(p,"合并访客记录").click()
        assert sync.value.ok
        p.screenshot(path=out/(name+"-account.jpg"),quality=78)
        print(name,"registered, guest merged",flush=True)
        # 在登录态返回前，追番不能写入另一份访客记录。
        held=[]
        p.route("**/api/user/me", lambda r:held.append(r))
        visit(p,base)
        for _ in range(100):
            if held:break
            p.wait_for_timeout(50)
        assert held
        mark=p.locator(".anime-sheet button[aria-pressed]").first
        print("before profile, enabled",mark.is_enabled(),flush=True)
        if mark.is_enabled():
            before=p.evaluate('localStorage.getItem("ianime:library:v1")')
            mark.click()
            print("visitor record changed",before!=p.evaluate('localStorage.getItem("ianime:library:v1")'),flush=True)
        ok=mark.is_disabled()
        held[0].continue_()
        p.unroute("**/api/user/me")
        assert ok
        expect(button(p,"已追番")).to_be_enabled()
        visit(p,episode)
        p.wait_for_function("()=>{const v=document.querySelector('video');return v&&v.videoWidth>0&&v.currentTime>0.5}",timeout=26000)
        p.locator("video").evaluate("v=>{v.pause();v.currentTime=6}")
        button(p,"收藏本集").click()
        button(p,"点赞").click()
        p.get_by_label("本集评论").fill("测试评论 "+name)
        button(p,"发表评论").click()
        expect(p.locator(".comments article small")).to_have_text("待审核")
        visit(b,episode)
        expect(b.locator(".comments article").filter(has_text="测试评论 "+name)).to_have_count(0)
        token={"Authorization":"Bearer "+admin,"Origin":site}
        rows=ctx.request.get(site+"/api/user/moderation",headers=token).json()["items"]
        row=next(r for r in rows if r["name"]==who)
        assert ctx.request.post(site+"/api/user/moderation",headers=token,
            data=dict(id=row["id"],state="public",updated=row["updated"])).ok
        button(b,"刷新评论").click()
        expect(b.locator(".comments article").filter(has_text="测试评论 "+name)).to_be_visible()
        p.reload(wait_until="domcontentloaded")
        button(p,"回复").first.click()
        p.get_by_label("本集评论").fill("仅隔离环境可见")
        button(p,"提交回复").click()
        expect(p.locator(".comments article small").first).to_have_text("待审核")
        p.locator(".comments").scroll_into_view_if_needed()
        p.screenshot(path=out/(name+"-thread.jpg"),quality=78)
        print(name,"moderation and replies",flush=True)
        button(p,"下载").click()
        download=button(p,"下载离线包")
        if not mobile:
            download.click()
            expect(p.locator(".download-box [role=status]")).to_have_text("已取消")
            download=button(p,"改用浏览器下载（上限 160 MB）")
        with p.expect_download(timeout=25000) as task:
            download.click()
        target=temp/(name+".zip")
        task.value.save_as(target)
        with zipfile.ZipFile(target) as z:
            assert z.testzip() is None
            index=z.read("index.m3u8").decode()
            names=[k for k in index.splitlines() if not k.startswith("#") and k]
            assert len(names)>2 and all(z.read(k)[0]==71 for k in names)
            assert "http" not in index
        p.get_by_label("下载线路").select_option("1")
        with p.expect_download(timeout=15000) as direct:
            p.get_by_role("link",name="下载 MP4").click()
        direct.value.save_as(temp/(name+".mp4"))
        assert (temp/(name+".mp4")).read_bytes()==(media/"clip.mp4").read_bytes()
        print(name,"ZIP offline segments",len(names),"MP4 bytes match",flush=True)
        visit(b,"/account")
        submit(b,"login")
        expect(b.locator(".account-stat b").first).to_have_text("1")
        visit(b,"/library?tab=favorites")
        expect(b.locator(".saved-episodes a")).to_have_attribute("href",episode)
        visit(b,"/library?tab=likes")
        expect(b.locator(".saved-episodes a")).to_have_attribute("href",episode)
        visit(b,"/library?tab=history")
        expect(b.locator(".watch-history a").first).to_have_attribute("href",episode)
        # 第二个会话写入进度，原会话重开时让第一次身份请求断网。
        visit(p,"/account")
        visit(b,episode)
        b.wait_for_function("()=>document.querySelector('video')?.currentTime>0.05",timeout=20000)
        b.locator("video").evaluate("v=>{v.pause();v.currentTime=8.5}")
        for _ in range(50):
            saved=ctx.request.get(site+"/api/user/me").json()["library"]["episodes"].get(episode,{}).get("time",0)
            if abs(saved-8.5)<.25:break
            b.wait_for_timeout(160)
        assert abs(saved-8.5)<.25
        p.route("**/api/user/me",lambda route:route.abort("internetdisconnected"),times=1)
        visit(p,episode)
        p.wait_for_function("()=>document.querySelector('video')?.videoWidth>0",timeout=18000)
        at=p.locator("video").evaluate("v=>{v.pause();return v.currentTime}")
        print(name,"network interruption, saved",saved,"resumed",at,flush=True)
        assert 8.2<=at<11
        expect(button(p,"已收藏")).to_be_visible()
        visit(b,"/account")
        button(b,"退出").click()
        expect(b.locator(".account-form")).to_be_visible()
        visit(b,"/library?tab=favorites")
        expect(b.locator(".saved-episodes a")).to_have_count(0)
        print(name,"second device sync, logout isolation",flush=True)
        # 在无头测试上下文内交给 Chromium 分发合成的 PushEvent，不联系外部订阅者。
        ctx.grant_permissions(["notifications"],origin=site)
        visit(p,"/account")
        cdp=ctx.new_cdp_session(p)
        regs=[]
        cdp.on("ServiceWorker.workerRegistrationUpdated",lambda e:regs.extend(e["registrations"]))
        cdp.send("ServiceWorker.enable")
        p.evaluate("""async()=>{await navigator.serviceWorker.register('/push-sw.js',{scope:'/push-subscription/'})}""")
        p.wait_for_function("async()=>!!(await navigator.serviceWorker.getRegistration('/push-subscription/'))?.active")
        rid=next(r["registrationId"] for r in regs if "/push-subscription/" in r["scopeURL"])
        cdp.send("ServiceWorker.deliverPushMessage",dict(origin=site,registrationId=rid,
            data=json.dumps({"title":"离线验收","url":episode,"id":1})))
        p.wait_for_function("""async()=>{const reg=await navigator.serviceWorker.getRegistration('/push-subscription/');
          const notes=await reg.getNotifications();return notes.some(n=>n.body==='离线验收')}""")
        p.evaluate("""async()=>{const reg=await navigator.serviceWorker.getRegistration('/push-subscription/');
          (await reg.getNotifications()).forEach(n=>n.close());await reg.unregister()}""")
        cdp.detach()
        assert not errors,errors
        print(name,"simulated push and notification passed",flush=True)
    finally:
        ctx.close();other.close()
        assert not ctx.pages and not other.pages


if __name__=="__main__":
    with TemporaryDirectory() as folder:
        temp=Path(folder)
        media=temp/"media"
        media.mkdir()
        subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-f","lavfi","-i","testsrc2=s=320x180:r=10:d=20",
            "-an","-c:v","libx264","-threads","2","-g","20","-preset","ultrafast",str(media/"clip.mp4")],check=True,timeout=75)
        subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-i",str(media/"clip.mp4"),"-c","copy","-hls_time","2",
            "-hls_playlist_type","vod",str(media/"index.m3u8")],check=True,timeout=40)
        files={f.name for f in media.iterdir()}
        mock=ThreadingHTTPServer(("127.0.0.1",0),Api)
        mock.pending = False
        threading.Thread(target=mock.serve_forever,daemon=True).start()
        port=int(os.environ.get("COMMUNITY_TEST_PORT","34831"))
        site=f"http://127.0.0.1:{port}"
        env=dict(os.environ,HOST="127.0.0.1",PORT=str(port),IANIME_ORIGIN=site,
                 API_ORIGIN=f"http://127.0.0.1:{mock.server_port}",IANIME_USERS=str(temp/"test.sqlite"),
                 IANIME_POPULAR="",NODE_ENV="production",IANIME_CF="0")
        web=Path(os.environ.get("TEST_WEB","apps/web")).resolve()
        # 只在隔离目录放测试清单，避免读写工作区或发行包中的实际分集设置。
        (temp/"build").symlink_to(web/"build",target_is_directory=True)
        entry=hashlib.sha256(lines[0]["manifest"].encode()).hexdigest()
        (temp/"episodeWarnings.json").write_text(json.dumps([
            dict(slug=warning_slug,key="1",entry=entry,note="测试旧线与本话不符。"),
            dict(slug=boundary_slug,key="2",entry=entry,note="测试旧线与本话不符。"),
            dict(slug=repaired_slug,key="189",entry=entry,note="测试旧线与本话不符。")]))
        proc=subprocess.Popen(["bun",str(web/"server.ts")],cwd=temp,env=env)
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError("测试服务退出")
                try:
                    with urlopen(site+"/mark.svg",timeout=2):
                        break
                except OSError:
                    time.sleep(.15)
            with sync_playwright() as pw:
                browser=pw.chromium.launch(chromium_sandbox=bool(os.environ.get("TEST_CHROMIUM_SANDBOX")),
                                           executable_path=os.environ.get("TEST_CHROMIUM_PATH"))
                try:
                    for mobile in (False,True):
                        check_replacement(browser,site,mobile)
                        check_manual_history(browser,site,mobile)
                        check_manual_boundary(browser,site,mobile)
                        check_chapters(browser,site,mobile)
                        check_next(browser,site,mobile,temp,mock)
                        run(browser,site,mobile,temp)
                finally:
                    browser.close()
                    assert not browser.is_connected()
        finally:
            proc.terminate()
            proc.wait(timeout=15)
            mock.shutdown()
            mock.server_close()
