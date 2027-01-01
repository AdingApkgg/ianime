"""多条直链共享 Chromium 进程。每次验播独占上下文，控制连接只走 Playwright 本地管道。"""
import asyncio
from concurrent.futures import TimeoutError
from contextlib import contextmanager
from threading import BoundedSemaphore, Thread

from playwright.async_api import async_playwright


class ProbePool:
    """同步任务只在自己的线程等结果。所有 Playwright 对象都由同一个事件循环操作。"""

    def __init__(self, launch):
        self.launch = launch
        self.webviews = BoundedSemaphore(2)
        self.loop = asyncio.new_event_loop()
        self.thread = Thread(target=self.loop.run_forever, name="direct-probe", daemon=True)
        self.browser = self.driver = None

    def _wait(self, action, timeout=45):
        future = asyncio.run_coroutine_threadsafe(action, self.loop)
        try:
            return future.result(timeout)
        except TimeoutError:
            future.cancel()
            raise

    async def _start(self):
        self.launch_lock = asyncio.Lock()
        await self._browser()

    async def _browser(self):
        async with self.launch_lock:
            if self.browser is None or not self.browser.is_connected():
                # 驱动意外退出时一起重建。只重建 Chromium 会反复使用断开的管道。
                if self.driver is not None:
                    driver, self.driver, self.browser = self.driver, None, None
                    await driver.stop()
                self.driver = await async_playwright().start()
                self.browser = await self.driver.chromium.launch(**self.launch)
            return self.browser

    async def _stop(self):
        try:
            if self.browser is not None:
                await self.browser.close()
        finally:
            if self.driver is not None:
                await self.driver.stop()

    @contextmanager
    def running(self):
        self.thread.start()
        try:
            self._wait(self._start())
            yield self
        finally:
            try:
                self._wait(self._stop())
            finally:
                self.loop.call_soon_threadsafe(self.loop.stop)
                self.thread.join(10)
                if not self.thread.is_alive():
                    self.loop.close()

    async def _open(self, guard, options):
        browser = await self._browser()
        context = await browser.new_context(accept_downloads=False, service_workers="block", **options)
        try:
            async def route(request):
                await guard(request)

            async def close_popup(popup):
                await popup.close()

            await context.route("**/*", route)
            await context.route_web_socket("**/*", lambda _: None)
            page = await context.new_page()
            page.set_default_timeout(10000)
            page.on("popup", close_popup)
            return context, page
        except BaseException:
            await context.close()
            raise

    @contextmanager
    def probe(self, guard, options):
        context, page = self._wait(self._open(guard, options))
        try:
            yield _ProbePage(self._wait, page)
        finally:
            self._wait(context.close())


class _ProbePage:
    """仅提供解码页使用的操作。导航前注册监听器，防止漏掉第一份清单。"""

    def __init__(self, wait, page):
        self.wait = wait
        self.page = page
        self.listeners = []

    def on(self, event, listener):
        self.listeners.append((event, listener))

    async def _goto(self, url):
        for event, listener in self.listeners:
            self.page.on(event, listener)
        await self.page.goto(url)

    def goto(self, url):
        self.wait(self._goto(url))

    def add_script_tag(self, *, content):
        self.wait(self.page.add_script_tag(content=content))

    def evaluate(self, expression, arg=None):
        return self.wait(self.page.evaluate(expression, arg))

    def wait_for_function(self, expression, *, arg, timeout):
        self.wait(self.page.wait_for_function(expression, arg=arg, timeout=timeout))

    def response_body(self, response):
        return self.wait(response.body())
