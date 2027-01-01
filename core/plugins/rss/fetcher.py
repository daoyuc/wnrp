"""公开订阅源的只读 GET：逐跳校验地址，直连已校验的 IP，不读代理或 Cookie。"""
import http.client
import ipaddress
import re
import socket
import ssl
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from ...i18n import t

MAX_BODY = 4 * 1024 * 1024
MAX_REDIRECTS = 4
TIMEOUT = 8.0
_PORTS = {"http": 80, "https": 443}
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class _FeedError(ValueError):
    """可以直接展示的错误，不含地址、查询参数或服务器返回的文本。"""

    def __init__(self, message, **fields):
        super().__init__(t(message, **fields))


def _public(ip) -> bool:
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if ip.version == 6:
        # 拒绝带内嵌 IPv4 或本地作用域的过渡地址。
        return not (ip.is_site_local or ip.ipv4_mapped or ip.sixtofour or ip.teredo)
    # 旧版 Python 对部分特殊用途地址仍标记为 global。
    return not str(ip).startswith(("192.0.0.", "192.88.99."))


def _host(value: str) -> str:
    host = value.encode("idna").decode("ascii").lower().removesuffix(".")
    if not host or "%" in host:
        raise ValueError
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (len(labels) < 2 or len(host) > 253 or not all(map(_LABEL.fullmatch, labels))
                or re.fullmatch(r"[0-9]+|0x[0-9a-f]+", labels[-1])
                or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))):
            raise ValueError from None
        return host
    if not _public(ip):
        raise _FeedError("仅允许公网订阅地址")
    return f"[{ip}]" if ip.version == 6 else str(ip)


def normalize_url(url: str) -> str:
    """添加/预览也可使用；只校验字面地址，不解析 DNS。"""
    try:
        if not isinstance(url, str) or re.search(r"[\x00-\x1f\x7f\\]", url):
            raise ValueError
        parts = urlsplit(url.strip())
        if (parts.scheme not in _PORTS or not parts.hostname or parts.username is not None
                or parts.port == 0 or parts.netloc.endswith(":")
                or re.search(r"%(?![0-9a-fA-F]{2})", parts.path + "?" + parts.query)):
            raise ValueError
        host = _host(parts.hostname)
        if "[" in parts.netloc and (not host.startswith("[") or not re.fullmatch(
                r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parts.netloc)):
            raise ValueError
        if parts.port and parts.port != _PORTS[parts.scheme]:
            host += f":{parts.port}"
        safe = "/%:@!$&'()*+,;=-._~"
        path = quote(parts.path or "/", safe=safe)
        query = quote(parts.query, safe=safe + "?")
        return urlunsplit((parts.scheme, host, path, query, ""))
    except _FeedError:
        raise
    except ValueError:
        raise _FeedError("请输入有效的 HTTP(S) 公网地址，不允许包含登录信息") from None


def _connect(host: str, port: int) -> socket.socket:
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    addresses = [ipaddress.ip_address(row[4][0]) for row in answers]
    extra_v4 = []
    if addresses and all(ip.version == 6 for ip in addresses):
        # 部分系统在无 IPv6 出口时仍只返回 AAAA；补查 IPv4 并优先尝试。
        try:
            answers4 = socket.getaddrinfo(
                host, port, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            extra_v4 = [ipaddress.ip_address(row[4][0]) for row in answers4]
        except socket.gaierror:
            extra_v4 = []
    all_ips = addresses + extra_v4
    if not all_ips or not all(map(_public, all_ips)):
        raise _FeedError("订阅地址未解析到纯公网地址")
    # 优先 IPv4，IPv6 兜底，避免 IPv6 黑洞连接导致响应读取超时。
    ordered = sorted(all_ips, key=lambda ip: ip.version)
    # 不把域名交回连接器二次解析。双栈主机的首个地址不可达时允许回退。
    for ip in list(dict.fromkeys(ordered))[:6]:
        sock = None
        try:
            family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(TIMEOUT)
            sock.connect((str(ip), port))
            return sock
        except OSError:
            if sock is not None:
                sock.close()
    raise _FeedError("订阅源连接失败或超时")


def _header(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\x00-\x1f\x7f]", value):
        raise _FeedError("订阅源响应头或缓存标记无效")
    return value.strip()


def _body(response) -> bytes:
    if response.getheader("Content-Encoding", "identity").lower() != "identity":
        raise _FeedError("订阅源使用了不支持的压缩编码")
    size = response.length
    if size is not None and size > MAX_BODY:
        raise _FeedError("订阅源响应过大")
    data = response.read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        raise _FeedError("订阅源响应过大")
    if size is not None and len(data) != size:
        raise _FeedError("订阅源响应不完整")
    return data


def _fetch(url: str, etag: str, modified: str) -> dict:
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port or _PORTS[parts.scheme]
        headers = {"Host": parts.netloc, "User-Agent": "phpvm-rss/1.0",
                   "Accept-Encoding": "identity", "Connection": "close"}
        if etag:
            headers["If-None-Match"] = etag
        if modified:
            headers["If-Modified-Since"] = modified
        # 仅借 HTTPConnection 处理 HTTP 协议；Host、TLS SNI 和证书校验沿用原主机名。
        conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
        conn.auto_open = False
        try:
            conn.sock = _connect(host, port)
            if parts.scheme == "https":
                conn.sock = ssl.create_default_context().wrap_socket(conn.sock, server_hostname=host)
            target = parts.path + ("?" + parts.query if parts.query else "")
            conn.request("GET", target, headers=headers)
            with conn.getresponse() as response:
                status = response.status
                if status in (301, 302, 303, 307, 308):
                    location = response.getheader("Location", "").strip()
                    if not location:
                        raise _FeedError("订阅源重定向缺少地址")
                    url = normalize_url(urljoin(url, location))
                    dest = urlsplit(url)
                    if parts.scheme == "https" and dest.scheme != "https":
                        raise _FeedError("订阅源重定向不允许降级至 HTTP")
                    if (parts.scheme, parts.netloc) != (dest.scheme, dest.netloc):
                        etag = modified = ""
                    continue
                if status not in (200, 304):
                    raise _FeedError("订阅源请求失败：HTTP {status}", status=status)
                return {
                    "status": status, "url": url,
                    "etag": _header(response.getheader("ETag", etag if status == 304 else "")),
                    "modified": _header(response.getheader("Last-Modified", modified if status == 304 else "")),
                    "content_type": _header(response.getheader("Content-Type", "")),
                    "body": _body(response) if status == 200 else b"",
                }
        finally:
            conn.close()
    raise _FeedError("订阅源重定向次数过多")


def fetch(url: str, etag: str = "", modified: str = "") -> dict:
    """发起条件 GET，304 不读正文，保留未被响应更新的缓存标记。"""
    try:
        return _fetch(normalize_url(url), _header(etag), _header(modified))
    except _FeedError:
        raise
    except ssl.SSLError:
        raise _FeedError("订阅源 TLS 握手或证书校验失败") from None
    except socket.gaierror:
        raise _FeedError("订阅源域名解析失败") from None
    except TimeoutError:
        raise _FeedError("订阅源请求超时") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise _FeedError("订阅源网络或响应异常") from None
