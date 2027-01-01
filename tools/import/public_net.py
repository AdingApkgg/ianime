"""采集任务专用的短时 CONNECT 通道。只连接已核对的公网地址，TLS 仍由浏览器或 requests 验证。"""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import os
import re
import secrets
import select
import socket
import threading
import time
from urllib.parse import urlsplit


def public_url(url):
    try:
        u = urlsplit(url)
        return (len(url) <= 8192 and u.scheme == "https" and u.port is None and u.username is None
                and bool(re.fullmatch(r"[\w.-]+\.[a-z]{2,63}", u.hostname or "", re.ASCII))
                and not any(c.isspace() or c == "\\" or ord(c) < 32 for c in url))
    except ValueError:
        return False


AGE_EMBED = "m3u8.wuzhoupai.com:8443"


SEGMENT_TARGETS = {
    "bfikuncdn.com": "kkzycdn.com:65",
    "v.gsuus.com": "gs.gszyi.com:999",
    "play.hhuus.com": "p.hhwenjian.com:65",
    "hn.bfvvs.com": "hnts.ymuuy.com:65",
    "1080p.huyall.com": "c.baisiweiting.com:18443",
    "hd.kuktxu.com": "c.baisiweiting.com:18443",
    "play.subokk.com": "g.xlzyd.com:9999",
    "play.xluuss.com": "g.xlzyd.com:9999",
}


def media_segment(entry, url):
    """仅为已确认的 HLS 入口放行其专属 TS 子请求。"""
    try:
        u = urlsplit(url)
        return (u.netloc == SEGMENT_TARGETS.get(entry) and u.path.endswith(".ts") and len(url) <= 8192
                and not u.fragment and not any(c.isspace() or c == "\\" or ord(c) < 32 or ord(c) == 127 for c in url)
                and u.scheme == "https")
    except ValueError:
        return False


def upstream(proxy, ip, port):
    """只把已审核的数字地址交给本机 HTTP 代理，TLS 仍由请求方校验原始域名。"""
    url = urlsplit(proxy)
    if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1") or not url.port
            or url.username or url.path not in ("", "/") or url.query or url.fragment):
        raise OSError("请指定本机 HTTP 代理")
    sock = socket.create_connection((url.hostname, url.port), timeout=7)
    endpoint = f"[{ip}]:{port}" if ip.version == 6 else f"{ip}:{port}"
    try:
        sock.sendall(f"CONNECT {endpoint} HTTP/1.1\r\nHost: {endpoint}\r\n\r\n".encode("ascii"))
        response = bytearray()
        while not response.endswith(b"\r\n\r\n"):
            block = sock.recv(1024)
            if not block or len(response) > 8192:
                raise OSError("代理握手失败")
            response.extend(block)
        if response.split(None, 2)[1:2] != [b"200"]:
            raise OSError("代理连接失败")
        return sock
    except OSError:
        sock.close()
        raise


_dns_lock = threading.Lock()
_unresolved = {}


def unresolved_hosts():
    """给验播排队提供短时负缓存。只记录明确无地址的域名，临时解析失败不计入。"""
    with _dns_lock:
        now = time.monotonic()
        for host in [h for h, until in _unresolved.items() if until <= now]:
            del _unresolved[host]
        return set(_unresolved)


def connect(host, proxy_url=None, port=443, *, segment_entry=None, age_player=False):
    if (port != 443 and f"{host}:{port}" != SEGMENT_TARGETS.get(segment_entry)
            and not (age_player and f"{host}:{port}" == AGE_EMBED)):
        raise OSError("媒体端口未获允许")
    # 用本次解析的地址发起 TCP 连接，不将域名交给下层再次解析。
    name = host.lower().rstrip(".")
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as error:
        if error.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
            with _dns_lock:
                if len(_unresolved) < 512:
                    _unresolved[name] = time.monotonic() + 300
        raise
    with _dns_lock:
        _unresolved.pop(name, None)
    for family, kind, proto, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            continue
        if proxy := (proxy_url or os.getenv("IANIME_SITE_PROXY")):
            return upstream(proxy, ip, port)
        sock = socket.socket(family, kind, proto)
        sock.settimeout(6)
        try:
            sock.connect(addr)
            return sock
        except OSError:
            sock.close()
    raise OSError("无可达的公网地址")


class CatalogBudget:
    """一个串行目录会话独享。每页首次请求开始计时，重试和慢正文共用期限。"""
    connect_timeout = 20
    page_timeout = 70

    def __init__(self):
        self.started = None
        self.last_ms = None
        self.attempts = 0
        self.headers_ms = None

    @contextmanager
    def page(self):
        self.started = time.monotonic()
        self.attempts = 0
        self.headers_ms = None
        try:
            yield
        finally:
            self.last_ms = self.elapsed_ms()
            self.started = None

    def elapsed_ms(self):
        return round((time.monotonic() - self.started) * 1000)

    def remaining(self):
        start = self.started
        if start is None:
            return self.page_timeout
        return max(0, self.page_timeout - (time.monotonic() - start))


class Tunnel(BaseHTTPRequestHandler):
    timeout = 12
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except OSError:
            pass  # 页面跳转或关闭时已经取消的连接

    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        if not secrets.compare_digest(self.headers.get("Proxy-Authorization", ""), self.server.auth):
            self.send_response(407)
            self.send_header("Proxy-Authenticate", 'Basic realm="ianime"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.close_connection = True
        host, _, port = self.path.rpartition(":")
        segment = self.path == SEGMENT_TARGETS.get(self.server.segment_entry)
        embed = self.server.age_player is True and self.path == AGE_EMBED
        if (not (segment or embed) and port != "443") or not re.fullmatch(r"[\w.-]+\.[a-zA-Z]{2,63}", host, re.ASCII):
            self.send_error(403)
            return
        try:
            if embed:
                upstream = connect(host, self.server.proxy_url, int(port), age_player=True)
            else:
                upstream = connect(host, self.server.proxy_url, int(port), segment_entry=self.server.segment_entry)
        except OSError:
            self.send_error(502)
            return
        with upstream:
            self.send_response_only(200, "Connection Established")
            self.end_headers()
            peers = [self.connection, upstream]
            try:
                while True:
                    wait = self.server.idle_timeout
                    if self.server.catalog is not None:
                        # 滴流不能靠持续发送少量数据无限刷新读取超时。
                        wait = min(wait, self.server.catalog.remaining())
                    if not wait or not (ready := select.select(peers, [], [], wait)[0]):
                        return
                    for src in ready:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (upstream if src is self.connection else self.connection).sendall(chunk)
            except OSError:
                return


@contextmanager
def public_network(proxy_url=None, *, segment_entry=None, age_player=False, playback=False, catalog=None):
    if age_player and segment_entry is not None:
        raise ValueError("播放器和分片须使用独立通道")
    if segment_entry is not None and segment_entry not in SEGMENT_TARGETS:
        raise ValueError("未登记的分片入口")
    with ThreadingHTTPServer(("127.0.0.1", 0), Tunnel) as server:
        server.segment_entry = segment_entry
        server.age_player = age_player
        server.proxy_url = proxy_url
        server.catalog = catalog
        # 慢速验播会等清单 24 秒、分片 30 秒，浏览器负责在 34 秒内结束单次检查。
        # 慢目录在单页期限到达时截断，避免通道的空闲上限抢先关闭。
        server.idle_timeout = 35 if playback else (25 if proxy_url else 15)
        if catalog is not None:
            server.idle_timeout = catalog.page_timeout + 5
        token = secrets.token_hex(20)
        server.auth = "Basic " + base64.b64encode(f"worker:{token}".encode()).decode()
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(.025 if segment_entry else .1,), daemon=True)
        thread.start()
        try:
            yield (f"http://worker:{token}@127.0.0.1:{port}",
                   {"server": f"http://127.0.0.1:{port}", "username": "worker",
                    "password": token, "bypass": "<-loopback>"})
        finally:
            server.shutdown()
            thread.join()
