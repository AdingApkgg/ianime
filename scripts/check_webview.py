"""用合成 HLS 在离线 Chromium 中验证 iframe、异步请求和实际解码。"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/import"))
import webview


def fixture(route):
    path = urlsplit(route.request.url).path
    if path.startswith("/en/anime/"):
        return route.fulfill(content_type="text/html", body="""
        <meta charset="utf-8">
        <div id="player">
          <button class="kp-bigplay" aria-label="Play: Mini, Episode 2 of 12"
            onclick="document.querySelector('video').src='https://cdn.invalid/stream'">Play</button>
          <button aria-label="Audio and subtitles" onclick="document.querySelector('.kp-option').hidden=false">
            Audio
          </button>
          <button hidden class="kp-option" aria-checked="false"
            onclick="fetch('https://cdn.invalid/ep002/master.m3u8')">Оригінал</button>
          <video muted></video>
        </div>""")
    if path == "/ep002/master.m3u8":
        return route.fulfill(content_type="application/vnd.apple.mpegurl", body="#EXTM3U\n#EXT-X-ENDLIST",
                             headers={"Access-Control-Allow-Origin": "*"})
    if path == "/stream":
        return route.fulfill(content_type="application/vnd.apple.mpegurl", body="#EXTM3U\n#EXT-X-ENDLIST")
    if path == "/watch":
        return route.fulfill(content_type="text/html", body='<iframe src="https://player.invalid/embed"></iframe>')
    if path == "/embed":
        return route.fulfill(content_type="text/html", body="""
        <script>
        const socket = new WebSocket("wss://offline.invalid/events");
        socket.onopen = () => {
            socket.send("offline");
            setTimeout(() => fetch("https://cdn.invalid/index.m3u8"), 80);
        };
        </script>""")
    if re.fullmatch(r"/index(?:\.m3u8|\d+\.ts)", path):
        return route.fulfill(path=ROOT / "media/sea-train/1/a" / path[1:],
                             headers={"Access-Control-Allow-Origin": "*"})
    return route.abort()


isolated = webview.isolated


@contextmanager
def offline(*args, **kwargs):
    with isolated(*args, **kwargs) as page:
        page.route(re.compile(r"^https://(show|player|cdn)\.invalid/"), fixture)
        yield page


with sync_playwright() as pw, patch.object(webview, "isolated", offline):
    browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM_PATH"))
    try:
        found = webview.sniff(browser, "https://show.invalid/watch")
        assert found == {"https://cdn.invalid/index.m3u8": "HLS"}, found
        url, kind = next(iter(found.items()))
        result = webview.decode(browser, url, kind, 24)
        assert result["height"] == 720 and result["time"] > 12 and result["frames"] > 1, result
        link = "https://show.invalid/en/anime/mini/episode-2#player"
        assert webview.sniff(browser, link, ["cdn.invalid"], kadr_title="Mini") == {
            "https://cdn.invalid/stream": "HLS"}
        assert webview.sniff(browser, link, ["cdn.invalid"], kadr_title="Mini", original=True) == {
            "https://cdn.invalid/ep002/master.m3u8": "HLS"}
        try:
            webview.sniff(browser, link.replace("-2#", "-1#"), ["cdn.invalid"], kadr_title="Mini")
        except ValueError as error:
            assert "集号" in str(error)
        else:
            raise AssertionError("不应点击其他集的播放按钮")
        assert not browser.contexts
        print("PASS iframe → fetch → HLS", result)
    finally:
        browser.close()
