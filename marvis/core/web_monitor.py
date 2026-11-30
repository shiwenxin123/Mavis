"""
Marvis 网页信息搜索与监控 — 网页抓取、内容提取、变化监控。

抓取只允许公网 ``http/https`` 目标：域名解析出的每个地址都必须是全局单播地址
（``ipaddress.is_global``），内网、CGNAT、回环、链路本地、保留、组播、未指定
地址与解析失败一律拒绝（fail-closed）。整次抓取共享一个总时限。

可导入使用：
    from marvis.core.web_monitor import fetch_page, search_web, read_page, monitor_page
"""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Optional
from urllib.parse import quote_plus, urljoin, urlparse

_MAX_BYTES = 2_000_000
_UA = "Marvis/2.1"


def _snapshot_dir() -> str:
    from marvis.utils.config import marvis_home
    return str(marvis_home() / "web_snapshots")

# 工具层据此把被拒绝的目标映射为 POLICY_DENIED；核心层其它失败保持普通错误。
BLOCKED_TARGET_MARKER = "不允许访问"

_USER_AGENT = "Mozilla/5.0 (compatible; Marvis/3.0)"
_MAX_REDIRECTS = 3
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_CHUNK_SIZE = 64 * 1024
_monotonic = time.monotonic


def ensure_snapshot_dir():
    os.makedirs(_snapshot_dir(), exist_ok=True)


def http_get(url: str, timeout: int = 15, read_limit: int = _MAX_BYTES) -> tuple[str, str, int]:
    """抓取 URL。返回 (body, error, status)。status 为 0 表示请求未发出。"""
    from marvis.utils.config import network_allowed

    allowed, reason = network_allowed()
    if not allowed:
        return "", reason, 0

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "", "仅允许 http/https URL", 0

    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read(read_limit) if read_limit else b""
            charset = response.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace"), "", status
    except urllib.error.HTTPError as exc:
        return "", f"HTTP {exc.code}", int(exc.code)
    except Exception as exc:
        return "", f"抓取失败: {exc}", 0


class _NO_REDIRECT(urllib.request.HTTPRedirectHandler):
    """禁止 urllib 自动跟随 3xx，由 :func:`fetch_page` 逐跳校验后手动跟随。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPEN = urllib.request.build_opener(_NO_REDIRECT).open


def _validate_url(url: str) -> Optional[str]:
    """校验 URL 结构与协议；返回人类可读的中文原因，``None`` 表示通过。"""
    if not isinstance(url, str) or not url.strip():
        return f"{BLOCKED_TARGET_MARKER}：URL 不能为空"
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return f"{BLOCKED_TARGET_MARKER}：URL 不能包含空白或控制字符"
    try:
        parsed = urlparse(url)
        parsed.port  # 端口非法（非数字或越界）时这里会抛 ValueError
    except ValueError:
        return f"{BLOCKED_TARGET_MARKER}：URL 格式或端口不合法"
    if parsed.scheme.lower() not in ("http", "https"):
        return f"{BLOCKED_TARGET_MARKER}：仅支持 http/https URL"
    if parsed.username is not None or parsed.password is not None:
        return f"{BLOCKED_TARGET_MARKER}：URL 不能包含用户凭据"
    if not parsed.hostname:
        return f"{BLOCKED_TARGET_MARKER}：URL 缺少主机名"
    return None


def _assert_public_host(host: str) -> Optional[str]:
    """解析主机并要求每个地址都是全局单播地址（``ipaddress.is_global``）。

    组播与未指定地址单独给出提示；解析失败、空结果、无法解析成 ``ip_address``
    以及任何非全局地址（含内网、CGNAT、回环、链路本地、保留地址）一律拒绝。
    """
    if not host:
        return f"{BLOCKED_TARGET_MARKER}：URL 缺少主机名"
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return f"解析主机地址失败: {host}"
    if not infos:
        return f"解析主机地址失败: {host}"
    for info in infos:
        try:
            address = ipaddress.ip_address(str(info[4][0]))
        except ValueError:
            return f"解析主机地址失败: {host}"
        if address.is_multicast or address.is_unspecified:
            return f"{BLOCKED_TARGET_MARKER}：目标主机 {host} 指向组播或未指定地址"
        if not address.is_global:
            return f"{BLOCKED_TARGET_MARKER}：目标主机 {host} 指向内网或保留地址"
    return None


def _target_problem(url: str) -> Optional[str]:
    problem = _validate_url(url)
    if problem is not None:
        return problem
    return _assert_public_host(urlparse(url).hostname or "")


def _redirect_target(
    current: str, location: object, redirects: int
) -> tuple[Optional[str], Optional[str]]:
    """计算下一跳地址，任何异常都转成错误信息，绝不向外抛出。"""
    if not isinstance(location, str) or not location:
        return None, "重定向响应缺少 Location"
    if redirects >= _MAX_REDIRECTS:
        return None, f"重定向次数超过上限（{_MAX_REDIRECTS}）"
    try:
        target = urljoin(current, location)
    except (TypeError, ValueError):
        return None, "重定向目标不合法"
    problem = _target_problem(target)
    if problem is not None:
        return None, problem
    try:
        old_scheme = urlparse(current).scheme.lower()
        new_scheme = urlparse(target).scheme.lower()
    except ValueError:
        return None, "重定向目标不合法"
    if old_scheme == "https" and new_scheme != "https":
        return None, f"{BLOCKED_TARGET_MARKER}：不允许从 https 重定向到非 https 目标"
    return target, None


def _read_body(
    response, max_bytes: int, deadline: float
) -> tuple[bytes, Optional[str], bool]:
    """分块读取响应体，最多 ``max_bytes`` 字节；超过总时限返回超时错误。

    第三个返回值表示响应体在 ``max_bytes`` 处被截断（还有未读取的数据）。
    """
    chunks: list[bytes] = []
    remaining = max(0, max_bytes)
    while remaining > 0:
        if _monotonic() >= deadline:
            return b"", "请求超时: 已超过总时限", False
        chunk = response.read(min(_CHUNK_SIZE, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    truncated = False
    if remaining == 0:
        try:
            truncated = bool(response.read(1))
        except (OSError, http.client.HTTPException):
            truncated = False
    return b"".join(chunks), None, truncated


def fetch_page(
    url: str, timeout: int = 15, max_bytes: int = 5_000_000
) -> tuple[str, str, int]:
    """抓取网页 HTML，返回 ``(文本, 错误, 返回码)``，失败时返回 ``("", 错误, -1)``。

    只允许解析到全局单播地址的公网 ``http/https`` 目标；每一跳（含相对
    ``Location`` 解析后的绝对地址）都重新校验，最多手动跟随 3 次重定向，且拒绝
    https→http 降级。``timeout`` 是整次抓取的总时限：各跳共享预算，响应体按
    64 KiB 分块读取并在超时后中止。全程不使用 shell，任何失败都返回三元组。
    """
    text, error, rc, _ = fetch_page_ex(url, timeout=timeout, max_bytes=max_bytes)
    return text, error, rc


def fetch_page_ex(
    url: str, timeout: int = 15, max_bytes: int = 5_000_000
) -> tuple[str, str, int, bool]:
    """:func:`fetch_page` 的完整版本，额外返回响应体是否在 ``max_bytes`` 处被截断。"""
    from marvis.utils.config import network_allowed

    allowed, reason = network_allowed()
    if not allowed:
        return "", reason or "本地模式已启用，已阻止外部网络访问", -1, False
    deadline = _monotonic() + timeout
    current = url
    redirects = 0
    while True:
        problem = _target_problem(current)
        if problem is not None:
            return "", problem, -1, False
        budget = max(1.0, deadline - _monotonic())
        try:
            request = urllib.request.Request(current, headers={"User-Agent": _USER_AGENT})
            with _OPEN(request, timeout=budget) as response:
                status = getattr(response, "status", 200)
                if status in _REDIRECT_CODES:
                    target, problem = _redirect_target(
                        current, response.headers.get("Location"), redirects
                    )
                    if problem is not None:
                        return "", problem, -1, False
                    current, redirects = target, redirects + 1
                    continue
                charset = response.headers.get_content_charset() or "utf-8"
                body, timeout_error, truncated = _read_body(response, max_bytes, deadline)
                if timeout_error is not None:
                    return "", timeout_error, -1, False
                try:
                    text = body.decode(charset, errors="replace")
                except LookupError:  # 服务端声明的字符集无法识别时回退 UTF-8
                    text = body.decode("utf-8", errors="replace")
                return text, "", 0, truncated
        except urllib.error.HTTPError as exc:
            # 自定义 redirect_request 返回 None 时，3xx 会以 HTTPError 抛出。
            if exc.code in _REDIRECT_CODES:
                location = exc.headers.get("Location") if exc.headers is not None else None
                target, problem = _redirect_target(current, location, redirects)
                if problem is not None:
                    return "", problem, -1, False
                current, redirects = target, redirects + 1
                continue
            return "", f"HTTP {exc.code}: {exc.reason}", -1, False
        except urllib.error.URLError as exc:
            return "", f"请求失败: {exc.reason}", -1, False
        except TimeoutError as exc:
            return "", f"请求超时: {exc}", -1, False
        except http.client.HTTPException as exc:
            return "", f"HTTP 响应异常: {type(exc).__name__}: {exc}", -1, False
        except (ValueError, TypeError, OSError) as exc:
            return "", f"请求失败: {exc}", -1, False


def extract_text(html: str) -> str:
    """从 HTML 中提取纯文本"""
    # 移除 script/style
    html = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<style[^>]*>.*?</style>", "", html, flags=re.DOTALL | re.IGNORECASE)
    # 移除 HTML 标签
    text = re.sub(r"<[^>]+>", " ", html)
    # 清理空白
    text = re.sub(r"\s+", " ", text).strip()
    # 解码 HTML 实体
    entities = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'", "&nbsp;": " "}
    for entity, char in entities.items():
        text = text.replace(entity, char)
    return text


def extract_links(html: str, base_url: str = "") -> list[str]:
    """从 HTML 中提取链接"""
    links = re.findall(r"""href=["']([^"']+)["']""", html, re.IGNORECASE)
    result = []
    for link in links:
        if link.startswith(("#", "javascript:", "mailto:")):
            continue
        if link.startswith("/") and base_url:
            parsed = urlparse(base_url)
            link = f"{parsed.scheme}://{parsed.netloc}{link}"
        result.append(link)
    return result[:50]


def extract_meta(html: str) -> dict:
    """提取页面元信息"""
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if m:
        title = m.group(1).strip()

    desc = ""
    m = re.search(r"""<meta[^>]*name=["']description["'][^>]*content=["']([^"']*)["']""", html, re.IGNORECASE)
    if m:
        desc = m.group(1).strip()

    keywords = ""
    m = re.search(r"""<meta[^>]*name=["']keywords["'][^>]*content=["']([^"']*)["']""", html, re.IGNORECASE)
    if m:
        keywords = m.group(1).strip()

    return {"title": title, "description": desc, "keywords": keywords}


def search_web(query: str, count: int = 10) -> dict:
    """使用 Bing 搜索（无需 API Key）"""
    url = f"https://www.bing.com/search?q={quote_plus(query)}&count={count}"
    html, err, rc = fetch_page(url)
    if rc != 0 or not html:
        return {"error": f"搜索失败: {err}"}

    results = []
    pattern = r'<li class="b_algo"[^>]*>.*?<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?<p[^>]*>(.*?)</p>'
    for match in re.finditer(pattern, html, re.DOTALL | re.IGNORECASE):
        link = match.group(1)
        title = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        snippet = re.sub(r"<[^>]+>", "", match.group(3)).strip()
        if title and link.startswith("http"):
            results.append({"title": title, "url": link, "snippet": snippet})

    return {"query": query, "results": results[:count]}


def monitor_page(
    url: str, keyword: Optional[str] = None, max_bytes: int = 5_000_000
) -> dict:
    """监控页面变化，可选关键词检测"""
    ensure_snapshot_dir()

    html, err, rc, truncated = fetch_page_ex(url, max_bytes=max_bytes)
    if rc != 0 or not html:
        return {"error": f"抓取失败: {err}"}

    text = extract_text(html)
    meta = extract_meta(html)
    current_hash = hashlib.md5(text.encode()).hexdigest()

    url_hash = hashlib.md5(url.encode()).hexdigest()
    snapshot_file = os.path.join(_snapshot_dir(), f"{url_hash}.json")

    previous_hash = None
    changed = False

    if os.path.isfile(snapshot_file):
        with open(snapshot_file, "r", encoding="utf-8") as f:
            snapshot = json.load(f)
        previous_hash = snapshot.get("hash")
        changed = current_hash != previous_hash

    snapshot = {
        "url": url,
        "hash": current_hash,
        "title": meta.get("title", ""),
        "checked": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "text_length": len(text),
    }
    with open(snapshot_file, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)

    result: dict = {
        "url": url,
        "title": meta.get("title", ""),
        "changed": changed,
        "previous_hash": previous_hash,
        "current_hash": current_hash,
        "text_preview": text[:500] if text else "",
    }
    if truncated:
        result["truncated"] = True
        result["max_bytes"] = max_bytes

    if keyword:
        kw_lower = keyword.lower()
        found = kw_lower in text.lower()
        result["keyword_found"] = found
        if found:
            contexts = [
                line.strip()[:200] for line in text.split(".")
                if kw_lower in line.lower()
            ]
            result["keyword_context"] = contexts[:5]

    return result


def read_page(url: str, max_length: int = 5000, max_bytes: int = 5_000_000) -> dict:
    """读取网页正文内容"""
    html, err, rc, truncated = fetch_page_ex(url, max_bytes=max_bytes)
    if rc != 0 or not html:
        return {"error": f"抓取失败: {err}"}

    text = extract_text(html)
    meta = extract_meta(html)
    links = extract_links(html, url)

    result = {
        "url": url,
        "title": meta.get("title", ""),
        "description": meta.get("description", ""),
        "content": text[:max_length],
        "content_length": len(text),
        "link_count": len(links),
        "links_sample": links[:10],
    }
    if truncated:
        result["truncated"] = True
        result["max_bytes"] = max_bytes
    return result
