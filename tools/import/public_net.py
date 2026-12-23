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


def upstream(proxy, ip):
    """只把已审核的数字地址交给本机 HTTP 代理，TLS 仍由请求方校验原始域名。"""
    url = urlsplit(proxy)
    if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1") or not url.port
            or url.username or url.path not in ("", "/") or url.query or url.fragment):
        raise OSError("请指定本机 HTTP 代理")
    sock = socket.create_connection((url.hostname, url.port), timeout=7)
    endpoint = f"[{ip}]:443" if ip.version == 6 else f"{ip}:443"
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


def connect(host, proxy_url=None):
    # 用本次解析的地址发起 TCP 连接，不将域名交给下层再次解析。
    for family, kind, proto, _, addr in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
            continue
        if proxy := (proxy_url or os.getenv("IANIME_SITE_PROXY")):
            return upstream(proxy, ip)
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
        if port != "443" or not re.fullmatch(r"[\w.-]+\.[a-zA-Z]{2,63}", host, re.ASCII):
            self.send_error(403)
            return
        try:
            upstream = connect(host, self.server.proxy_url)
        except OSError:
            self.send_error(502)
            return
        with upstream:
            self.send_response_only(200, "Connection Established")
            self.end_headers()
            peers = [self.connection, upstream]
            try:
                while ready := select.select(peers, [], [], 15)[0]:
                    for src in ready:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (upstream if src is self.connection else self.connection).sendall(chunk)
            except OSError:
                return


@contextmanager
def public_network(proxy_url=None):
    with ThreadingHTTPServer(("127.0.0.1", 0), Tunnel) as server:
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
