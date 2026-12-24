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
from urllib.parse import urlsplit


def public_url(url):
    try:
        u = urlsplit(url)
        return (len(url) <= 8192 and u.scheme == "https" and u.port is None and u.username is None
                and bool(re.fullmatch(r"[\w.-]+\.[a-z]{2,63}", u.hostname or "", re.ASCII))
                and not any(c.isspace() or c == "\\" or ord(c) < 32 for c in url))
    except ValueError:
        return False


IKUN_SEGMENT = "kkzycdn.com:65"


def ikun_segment(url):
    """只用于 iKun HLS 验播中的 TS 子请求，入口和目录仍只接受默认 HTTPS。"""
    try:
        u = urlsplit(url)
        return (u.netloc == IKUN_SEGMENT and u.path.endswith(".ts") and len(url) <= 8192
                and not any(c.isspace() or c == "\\" or ord(c) < 32 for c in url)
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


def connect(host, proxy_url=None, port=443):
    if port != 443 and f"{host}:{port}" != IKUN_SEGMENT:
        raise OSError("媒体端口未获允许")
    # 用本次解析的地址发起 TCP 连接，不将域名交给下层再次解析。
    for family, kind, proto, _, addr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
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
        segment = self.server.ikun_segments and self.path == IKUN_SEGMENT
        if (not segment and port != "443") or not re.fullmatch(r"[\w.-]+\.[a-zA-Z]{2,63}", host, re.ASCII):
            self.send_error(403)
            return
        try:
            upstream = connect(host, self.server.proxy_url, int(port))
        except OSError:
            self.send_error(502)
            return
        with upstream:
            self.send_response_only(200, "Connection Established")
            self.end_headers()
            peers = [self.connection, upstream]
            try:
                # 保持隧道的空闲上限长于目录页的 20 秒读取超时。
                while ready := select.select(peers, [], [], 25 if self.server.proxy_url else 15)[0]:
                    for src in ready:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (upstream if src is self.connection else self.connection).sendall(chunk)
            except OSError:
                return


@contextmanager
def public_network(proxy_url=None, *, ikun_segments=False):
    with ThreadingHTTPServer(("127.0.0.1", 0), Tunnel) as server:
        server.ikun_segments = ikun_segments
        server.proxy_url = proxy_url
        token = secrets.token_hex(20)
        server.auth = "Basic " + base64.b64encode(f"worker:{token}".encode()).decode()
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, args=(.1,), daemon=True)
        thread.start()
        try:
            yield (f"http://worker:{token}@127.0.0.1:{port}",
                   {"server": f"http://127.0.0.1:{port}", "username": "worker",
                    "password": token, "bypass": "<-loopback>"})
        finally:
            server.shutdown()
            thread.join()
