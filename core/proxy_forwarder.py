import base64
import re
import select
import socket
import threading
import time
import urllib.parse
from typing import Any

import requests


def parse_proxy_line(line: str) -> dict[str, Any] | None:
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    protocol = "http"
    username = ""
    password = ""
    host = ""
    port = 0

    if "://" in s:
        u = urllib.parse.urlparse(s)
        protocol = (u.scheme or "http").lower()
        host = u.hostname or ""
        port = int(u.port or 0)
        username = urllib.parse.unquote(u.username or "")
        password = urllib.parse.unquote(u.password or "")
    elif "@" in s:
        auth, hp = s.rsplit("@", 1)
        if ":" in auth:
            username, password = auth.split(":", 1)
        if ":" in hp:
            host, p_s = hp.rsplit(":", 1)
            port = int(p_s)
    else:
        parts = s.split(":")
        if len(parts) == 4:
            host, p_s, username, password = parts
            port = int(p_s)
        elif len(parts) == 2:
            host, p_s = parts
            port = int(p_s)
        else:
            return None

    if not host or port <= 0 or port > 65535:
        return None
    return {
        "id": f"{host}:{port}",
        "raw": s,
        "protocol": protocol,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
    }


def proxy_url(item: dict[str, Any]) -> str:
    proto = item.get("protocol") or "http"
    user = item.get("username") or ""
    pwd = item.get("password") or ""
    if user:
        return f"{proto}://{urllib.parse.quote(user)}:{urllib.parse.quote(pwd)}@{item['host']}:{item['port']}"
    return f"{proto}://{item['host']}:{item['port']}"


_COUNTRY_NAMES = {
    "US": "United States",
    "CA": "Canada",
    "GB": "United Kingdom",
    "UK": "United Kingdom",
    "DE": "Germany",
    "NL": "Netherlands",
    "FR": "France",
    "SG": "Singapore",
    "JP": "Japan",
    "AU": "Australia",
    "VN": "Vietnam",
    "HK": "Hong Kong",
    "KR": "South Korea",
}


def check_proxy_health(item: dict[str, Any], timeout: int = 8) -> dict[str, Any]:
    """Check proxy health & country code. Supports both IPv4 and IPv6-exit HTTP proxies."""
    purl = proxy_url(item)
    proxies = {"http": purl, "https": purl}
    t0 = time.time()

    # 1) Dual-stack Cloudflare trace (fast, IPv4 + IPv6, no strict rate limit)
    try:
        r = requests.get("https://www.cloudflare.com/cdn-cgi/trace", proxies=proxies, timeout=timeout)
        if r.status_code == 200 and "loc=" in r.text:
            kv = {}
            for ln in r.text.splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    kv[k.strip()] = v.strip()
            cc = (kv.get("loc") or "").upper()
            if cc and cc != "XX":
                return {
                    **item,
                    "status": "live",
                    "country": _COUNTRY_NAMES.get(cc, cc),
                    "country_code": cc,
                    "exit_ip": (kv.get("ip") or "").strip(),
                    "latency_ms": int((time.time() - t0) * 1000),
                    "checked_at": int(time.time()),
                }
    except Exception:
        pass

    # 2) Dual-stack JSON endpoints (IPv6 + IPv4), then IPv4 fallbacks
    endpoints = (
        ("https://ifconfig.co/json", {"Accept": "application/json", "User-Agent": "curl/8.0"}),
        ("http://ip-api.com/json/?fields=status,country,countryCode,query", None),
        ("https://ipinfo.io/json", None),
    )
    for url, hdrs in endpoints:
        try:
            r = requests.get(url, proxies=proxies, headers=hdrs, timeout=timeout)
            if r.status_code == 200:
                data = r.json()
                cc = (data.get("country_iso") or data.get("countryCode") or data.get("country") or "").upper()
                if len(cc) > 2:
                    cc = ""
                country = data.get("country") or _COUNTRY_NAMES.get(cc, cc)
                return {
                    **item,
                    "status": "live",
                    "country": country,
                    "country_code": cc,
                    "latency_ms": int((time.time() - t0) * 1000),
                    "checked_at": int(time.time()),
                }
        except Exception:
            continue

    return {
        **item,
        "status": "dead",
        "latency_ms": 0,
        "checked_at": int(time.time()),
    }


class LocalProxyForwarder:
    """Local 127.0.0.1 HTTP/CONNECT tunnel injecting upstream Proxy-Authorization Basic header for Chrome."""

    def __init__(self, upstream_host: str, upstream_port: int, username: str, password: str, desired_port: int = 0):
        self.upstream_host = upstream_host
        self.upstream_port = int(upstream_port)
        self.username = username
        self.password = password
        self.desired_port = desired_port
        self.local_port = 0
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        tok = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        self._auth_header = f"Proxy-Authorization: Basic {tok}\r\n".encode("ascii")

    def start(self) -> int:
        if self._sock is not None and self.local_port > 0:
            return self.local_port
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", self.desired_port))
        except OSError:
            s.bind(("127.0.0.1", 0))
        s.listen(128)
        s.settimeout(1.0)
        self._sock = s
        self.local_port = s.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self.local_port

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._sock:
            try:
                client, _ = self._sock.accept()
                threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()
            except socket.timeout:
                continue
            except OSError:
                break

    def _handle_client(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(15.0)
            req = b""
            while b"\r\n\r\n" not in req and len(req) < 65536:
                chunk = client.recv(8192)
                if not chunk:
                    return
                req += chunk
            head_end = req.find(b"\r\n\r\n")
            if head_end < 0:
                return
            head = req[:head_end]
            body = req[head_end + 4:]
            first_nl = head.find(b"\r\n")
            if first_nl < 0:
                return
            req_line = head[:first_nl]
            rest_headers = head[first_nl + 2:]
            # Strip existing Proxy-Authorization
            clean_lines = [ln for ln in rest_headers.split(b"\r\n") if not ln.lower().startswith(b"proxy-authorization:")]
            rebuilt = req_line + b"\r\n" + self._auth_header + b"\r\n".join(clean_lines) + b"\r\n\r\n" + body

            upstream = socket.create_connection((self.upstream_host, self.upstream_port), timeout=15.0)
            upstream.sendall(rebuilt)

            client.setblocking(False)
            upstream.setblocking(False)
            sockets = [client, upstream]
            idle_since = time.time()
            while not self._stop.is_set():
                rlist, _, xlist = select.select(sockets, [], sockets, 15.0)
                if xlist:
                    break
                if not rlist:
                    if time.time() - idle_since > 300.0:
                        break
                    continue
                idle_since = time.time()
                for r in rlist:
                    try:
                        data = r.recv(65536)
                    except BlockingIOError:
                        continue
                    if not data:
                        return
                    dst = upstream if r is client else client
                    dst.setblocking(True)
                    dst.sendall(data)
                    dst.setblocking(False)
        except Exception:
            pass
        finally:
            for s in (client, upstream):
                if s:
                    try:
                        s.close()
                    except Exception:
                        pass


class ProxyForwarderManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._forwarders: dict[str, LocalProxyForwarder] = {}

    def ensure_for_proxy(self, proxy_item: dict[str, Any]) -> str:
        """Return Chrome --proxy-server value for a proxy dict."""
        if not proxy_item.get("username"):
            return f"{proxy_item.get('protocol','http')}://{proxy_item['host']}:{proxy_item['port']}"
        pid = proxy_item["id"]
        with self._lock:
            fwd = self._forwarders.get(pid)
            if fwd is None:
                uport = int(proxy_item["port"])
                desired = uport + 10000 if uport < 55000 else 0
                fwd = LocalProxyForwarder(
                    proxy_item["host"],
                    uport,
                    proxy_item.get("username", ""),
                    proxy_item.get("password", ""),
                    desired_port=desired,
                )
                fwd.start()
                self._forwarders[pid] = fwd
            return f"http://127.0.0.1:{fwd.local_port}"

    def ensure_for_raw(self, raw_proxy: str) -> str:
        if not raw_proxy or not raw_proxy.strip():
            return ""
        item = parse_proxy_line(raw_proxy)
        if not item:
            return ""
        return self.ensure_for_proxy(item)


FORWARDER_MGR = ProxyForwarderManager()
