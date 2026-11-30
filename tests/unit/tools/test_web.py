"""``marvis_web`` 与 ``fetch_page`` 测试：SSRF 拦截、重定向、解码与网络门控。

核心层测试只使用字面公网 IP 并替换 ``marvis.core.web_monitor._OPEN``，不发起任何
真实网络请求；处理器测试替换核心层函数，验证错误映射与 ``untrusted`` 标注。
"""

import email.message
import http.client
import inspect
import os
import urllib.error

import pytest

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, POLICY_DENIED
from marvis.core import web_monitor
from marvis.policy import Policy
from marvis.tools import web


def _policy(tmp_path, *, allow_network=True):
    return Policy(
        cwd=tmp_path,
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
        allow_write=True,
        allow_exec=False,
        allow_network=allow_network,
    )


def _headers(content_type=None, location=None):
    headers = email.message.Message()
    if content_type is not None:
        headers["Content-Type"] = content_type
    if location is not None:
        headers["Location"] = location
    return headers


class _FakeResponse:
    """最小 ``HTTPResponse`` 替身：只提供 ``fetch_page`` 用到的成员。"""

    def __init__(self, body=b"", *, status=200, headers=None):
        self._body = body
        self._pos = 0
        self.status = status
        self.headers = headers if headers is not None else _headers()

    def read(self, amount=None):
        if amount is None:
            data = self._body[self._pos:]
        else:
            data = self._body[self._pos:self._pos + amount]
        self._pos += len(data)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _DripResponse(_FakeResponse):
    """每次 ``read`` 都返回同一小块且永不结束，用于验证总时限中止。"""

    def __init__(self, chunk, *, status=200):
        super().__init__(b"", status=status)
        self._chunk = chunk
        self.reads = 0

    def read(self, amount=None):
        self.reads += 1
        return self._chunk


def _forbidden_open(*args, **kwargs):
    raise AssertionError("测试不允许发起网络请求")


def _install(monkeypatch, *responses):
    """替换 ``_OPEN``，按顺序返回预设响应（``Exception`` 直接抛出），返回调用记录。"""
    calls = []
    queue = list(responses)

    def fake_open(request, timeout=None):
        calls.append(request.full_url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(web_monitor, "_OPEN", fake_open)
    return calls


def _redirect(location, code=302):
    return urllib.error.HTTPError(
        "http://8.8.8.8/", code, "Found", _headers(location=location), None
    )


# --- URL 校验 -------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/Windows/win.ini",
        "ftp://8.8.8.8/a",
        "javascript:alert(1)",
        "gopher://8.8.8.8/",
    ],
)
def test_validate_url_rejects_non_http_schemes(url):
    assert web_monitor._validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8/a b",
        "http://8.8.8.8/\x00",
        "http://8.8.8.8/\x1f",
        "http://8.8.8.8/\x7f",
        "http://8.8.8.8/\ttab",
    ],
)
def test_validate_url_rejects_whitespace_and_control_characters(url):
    assert web_monitor._validate_url(url)


def test_validate_url_rejects_missing_host_and_userinfo():
    assert web_monitor._validate_url("http:///path")
    assert web_monitor._validate_url("http://user:pass@8.8.8.8/")


def test_validate_url_rejects_malformed_ipv6():
    assert web_monitor._validate_url("http://[::1")
    assert web_monitor._validate_url("http://[zz]/")


def test_validate_url_rejects_invalid_ports():
    assert web_monitor._validate_url("http://8.8.8.8:abc/")
    assert web_monitor._validate_url("http://8.8.8.8:70000/")


def test_validate_url_allows_public_http_targets():
    assert web_monitor._validate_url("http://8.8.8.8/") is None
    assert web_monitor._validate_url("https://8.8.8.8/path?q=1") is None


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "10.0.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "100.100.100.200",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fe80::1",
    ],
)
def test_assert_public_host_rejects_non_public_literals(host):
    assert web_monitor.BLOCKED_TARGET_MARKER in web_monitor._assert_public_host(host)


def test_assert_public_host_accepts_public_literal():
    assert web_monitor._assert_public_host("8.8.8.8") is None


def test_assert_public_host_rejects_resolution_failure(monkeypatch):
    def broken(host, port):
        raise OSError("dns unavailable")

    monkeypatch.setattr(web_monitor.socket, "getaddrinfo", broken)
    problem = web_monitor._assert_public_host("example.invalid")
    assert "解析主机地址失败" in problem


def test_assert_public_host_rejects_any_private_address(monkeypatch):
    def mixed(host, port):
        return [
            (2, 1, 6, "", ("93.184.216.34", 0)),
            (2, 1, 6, "", ("10.0.0.5", 0)),
        ]

    monkeypatch.setattr(web_monitor.socket, "getaddrinfo", mixed)
    assert web_monitor.BLOCKED_TARGET_MARKER in web_monitor._assert_public_host("mixed.test")


# --- fetch_page -----------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
    ],
)
def test_fetch_page_rejects_local_targets_without_io(monkeypatch, url):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page(url)
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error


def test_fetch_page_rejects_localhost(monkeypatch):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page("http://localhost/")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error


def test_fetch_page_rejects_non_http_scheme_without_io(monkeypatch):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page("file:///C:/Windows/win.ini")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error


def test_fetch_page_reports_resolution_failure(monkeypatch):
    def broken(host, port):
        raise OSError("dns unavailable")

    monkeypatch.setattr(web_monitor.socket, "getaddrinfo", broken)
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page("http://example.invalid/")
    assert (text, rc) == ("", -1)
    assert "解析主机地址失败" in error


def test_fetch_page_rejects_private_resolution_without_io(monkeypatch):
    monkeypatch.setattr(
        web_monitor.socket,
        "getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("127.0.0.1", 0))],
    )
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page("http://rebind.test/")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error


def test_fetch_page_rejects_malformed_url_without_io(monkeypatch):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    text, error, rc = web_monitor.fetch_page("http://[::1")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error


def test_fetch_page_reports_value_error(monkeypatch):
    _install(monkeypatch, ValueError("invalid port"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "请求失败" in error


@pytest.mark.parametrize("url", ["http://8.8.8.8:abc/", "http://8.8.8.8:70000/"])
def test_fetch_page_rejects_invalid_port_without_io(monkeypatch, url):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    result = web_monitor.fetch_page(url)
    assert result[0] == ""
    assert result[2] == -1
    assert web_monitor.BLOCKED_TARGET_MARKER in result[1]


def test_fetch_page_reports_bad_status_line(monkeypatch):
    _install(monkeypatch, http.client.BadStatusLine("garbage status line"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "HTTP 响应异常" in error
    assert "BadStatusLine" in error


def test_fetch_page_reports_incomplete_read(monkeypatch):
    _install(monkeypatch, http.client.IncompleteRead(b"partial", 10))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "HTTP 响应异常" in error


def test_fetch_page_rejects_malformed_redirect_location(monkeypatch):
    calls = _install(monkeypatch, _redirect("http://[::1"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "重定向目标不合法" in error
    assert calls == ["http://8.8.8.8/"]


def test_fetch_page_aborts_when_total_deadline_passes(monkeypatch):
    now = [0.0]

    def clock():
        now[0] += 4.0
        return now[0]

    monkeypatch.setattr(web_monitor, "_monotonic", clock)
    response = _DripResponse(b"x" * 1024)
    _install(monkeypatch, response)
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/", timeout=15)
    assert (text, rc) == ("", -1)
    assert "超时" in error
    assert response.reads >= 1


def test_fetch_page_reads_large_body_in_chunks(monkeypatch):
    body = b"a" * (web_monitor._CHUNK_SIZE + 10)
    response = _FakeResponse(body)
    _install(monkeypatch, response)
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (error, rc) == ("", 0)
    assert len(text) == len(body)


def test_fetch_page_rejects_https_downgrade(monkeypatch):
    calls = _install(monkeypatch, _redirect("http://8.8.8.8/next"))
    text, error, rc = web_monitor.fetch_page("https://8.8.8.8/start")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error
    assert calls == ["https://8.8.8.8/start"]


def test_command_injection_payload_is_inert(monkeypatch):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    url = "http://8.8.8.8/' ; touch /tmp/pwned ; '"
    text, error, rc = web_monitor.fetch_page(url)
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error
    assert not os.path.exists("/tmp/pwned")
    source = inspect.getsource(web_monitor)
    assert "run_powershell" not in source
    assert "subprocess" not in source


def test_fetch_page_returns_decoded_text(monkeypatch):
    body = "<html><title>hi</title></html>".encode("utf-8")
    calls = _install(
        monkeypatch,
        _FakeResponse(body, headers=_headers("text/html; charset=utf-8")),
    )
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/page")
    assert (text, error, rc) == (body.decode("utf-8"), "", 0)
    assert calls == ["http://8.8.8.8/page"]


def test_fetch_page_uses_response_charset(monkeypatch):
    body = "中文内容".encode("gbk")
    _install(monkeypatch, _FakeResponse(body, headers=_headers("text/html; charset=gbk")))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, error, rc) == ("中文内容", "", 0)


def test_fetch_page_falls_back_to_utf8_and_replaces_errors(monkeypatch):
    body = "中文".encode("utf-8") + b"\xff"
    _install(monkeypatch, _FakeResponse(body))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (error, rc) == ("", 0)
    assert text.startswith("中文")
    assert "\ufffd" in text


def test_fetch_page_reads_at_most_max_bytes(monkeypatch):
    _install(monkeypatch, _FakeResponse(b"0123456789"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/", max_bytes=4)
    assert (text, error, rc) == ("0123", "", 0)


def test_fetch_page_ex_reports_truncation(monkeypatch):
    _install(monkeypatch, _FakeResponse(b"0123456789"))
    result = web_monitor.fetch_page_ex("http://8.8.8.8/", max_bytes=4)
    assert result == ("0123", "", 0, True)


def test_fetch_page_ex_exact_limit_is_not_truncated(monkeypatch):
    _install(monkeypatch, _FakeResponse(b"0123"))
    result = web_monitor.fetch_page_ex("http://8.8.8.8/", max_bytes=4)
    assert result == ("0123", "", 0, False)


def test_read_page_surfaces_truncation_and_limit(monkeypatch):
    _install(monkeypatch, _FakeResponse(b"a" * 10))
    result = web_monitor.read_page("http://8.8.8.8/", max_bytes=4)
    assert result["truncated"] is True
    assert result["max_bytes"] == 4
    assert result["content"] == "aaaa"
    assert result["content_length"] == 4


def test_read_handler_marks_truncated_meta(monkeypatch, tmp_path):
    monkeypatch.setattr(
        web_monitor,
        "read_page",
        lambda url, max_length=5000: {"truncated": True, "max_bytes": 4, "content": "x"},
    )
    result = web.read({"action": "web_read", "url": "http://8.8.8.8/"}, _policy(tmp_path))
    assert result.ok is True
    assert result.meta["untrusted"] is True
    assert result.meta["truncated"] is True
    assert result.meta["max_bytes"] == 4


def test_fetch_page_follows_redirect(monkeypatch):
    calls = _install(
        monkeypatch,
        _redirect("http://8.8.8.8/final"),
        _FakeResponse(b"landed"),
    )
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/start")
    assert (text, error, rc) == ("landed", "", 0)
    assert calls == ["http://8.8.8.8/start", "http://8.8.8.8/final"]


def test_fetch_page_resolves_relative_redirect(monkeypatch):
    calls = _install(monkeypatch, _redirect("/final"), _FakeResponse(b"ok"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/start")
    assert (text, error, rc) == ("ok", "", 0)
    assert calls[-1] == "http://8.8.8.8/final"


def test_fetch_page_rejects_redirect_to_private_host(monkeypatch):
    calls = _install(monkeypatch, _redirect("http://127.0.0.1/"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/start")
    assert (text, rc) == ("", -1)
    assert web_monitor.BLOCKED_TARGET_MARKER in error
    assert calls == ["http://8.8.8.8/start"]


def test_fetch_page_stops_after_redirect_cap(monkeypatch):
    calls = _install(monkeypatch, *[_redirect("http://8.8.8.8/next")] * 5)
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/start")
    assert (text, rc) == ("", -1)
    assert "重定向次数超过上限" in error
    assert len(calls) == web_monitor._MAX_REDIRECTS + 1


def test_fetch_page_rejects_redirect_without_location(monkeypatch):
    _install(
        monkeypatch,
        urllib.error.HTTPError("http://8.8.8.8/", 302, "Found", _headers(), None),
    )
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "Location" in error


def test_fetch_page_reports_http_error(monkeypatch):
    _install(
        monkeypatch,
        urllib.error.HTTPError("http://8.8.8.8/", 404, "Not Found", _headers(), None),
    )
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/")
    assert (text, rc) == ("", -1)
    assert "404" in error


def test_fetch_page_reports_timeout(monkeypatch):
    _install(monkeypatch, TimeoutError("timed out"))
    text, error, rc = web_monitor.fetch_page("http://8.8.8.8/", timeout=1)
    assert (text, rc) == ("", -1)
    assert "超时" in error


def test_no_redirect_handler_refuses_redirects():
    handler = web_monitor._NO_REDIRECT()
    result = handler.redirect_request(
        None, None, 302, "Found", _headers(location="http://127.0.0.1/"), "http://127.0.0.1/"
    )
    assert result is None


# --- marvis_web 处理器 ----------------------------------------------------


@pytest.mark.parametrize(
    "handler,arguments",
    [
        (web.search, {"action": "web_search", "query": "mavis"}),
        (web.read, {"action": "web_read", "url": "http://8.8.8.8/"}),
        (web.monitor, {"action": "web_monitor", "url": "http://8.8.8.8/"}),
    ],
)
def test_handlers_require_network(monkeypatch, tmp_path, handler, arguments):
    called = []
    for name in ("search_web", "read_page", "monitor_page"):
        monkeypatch.setattr(web_monitor, name, lambda *a, **k: called.append(True))
    result = handler(arguments, _policy(tmp_path, allow_network=False))
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert called == []


def test_search_returns_untrusted_payload(monkeypatch, tmp_path):
    payload = {"query": "mavis", "results": [{"title": "t", "url": "http://8.8.8.8/"}]}
    monkeypatch.setattr(web_monitor, "search_web", lambda query, count=10: payload)
    result = web.search(
        {"action": "web_search", "query": "mavis", "count": 5},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert result.data == payload
    assert result.meta["untrusted"] is True


def test_search_coerces_count(monkeypatch, tmp_path):
    seen = []

    def fake_search(query, count=10):
        seen.append(count)
        return {"query": query, "results": []}

    monkeypatch.setattr(web_monitor, "search_web", fake_search)
    result = web.search(
        {"action": "web_search", "query": "mavis", "count": "5"},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert seen == [5]


def test_search_rejects_invalid_count(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(web_monitor, "search_web", lambda *a, **k: called.append(True))
    policy = _policy(tmp_path)
    for bad in ("abc", True, 0, 51, [], 1.5):
        result = web.search(
            {"action": "web_search", "query": "mavis", "count": bad},
            policy,
        )
        assert result.ok is False
        assert result.error.code == INVALID_ARGUMENT
    assert called == []


def test_read_returns_untrusted_payload(monkeypatch, tmp_path):
    payload = {"url": "http://8.8.8.8/", "title": "t", "content": "c"}
    monkeypatch.setattr(web_monitor, "read_page", lambda url, max_length=5000: payload)
    result = web.read(
        {"action": "web_read", "url": "http://8.8.8.8/", "max_length": 100},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert result.data == payload
    assert result.meta["untrusted"] is True


def test_monitor_returns_untrusted_payload(monkeypatch, tmp_path):
    payload = {"url": "http://8.8.8.8/", "changed": False}
    monkeypatch.setattr(web_monitor, "monitor_page", lambda url, keyword=None: payload)
    result = web.monitor(
        {"action": "web_monitor", "url": "http://8.8.8.8/", "keyword": "x"},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert result.data == payload
    assert result.meta["untrusted"] is True


def test_handlers_reject_missing_required_arguments(tmp_path):
    policy = _policy(tmp_path)
    for handler, action in (
        (web.search, "web_search"),
        (web.read, "web_read"),
        (web.monitor, "web_monitor"),
    ):
        result = handler({"action": action}, policy)
        assert result.ok is False
        assert result.error.code == INVALID_ARGUMENT


def test_handler_rejects_non_object_core_result(monkeypatch, tmp_path):
    monkeypatch.setattr(web_monitor, "read_page", lambda *a, **k: ["unexpected"])
    result = web.read({"action": "web_read", "url": "http://8.8.8.8/"}, _policy(tmp_path))
    assert result.ok is False
    assert result.error.code == INTERNAL


@pytest.mark.parametrize(
    "handler,arguments",
    [
        (web.search, {"action": "web_search", "query": "x"}),
        (web.read, {"action": "web_read", "url": "http://8.8.8.8/"}),
        (web.monitor, {"action": "web_monitor", "url": "http://8.8.8.8/"}),
    ],
)
def test_handlers_map_core_errors(monkeypatch, tmp_path, handler, arguments):
    error = {"error": "搜索失败: 解析主机地址失败: bing.com"}
    for name in ("search_web", "read_page", "monitor_page"):
        monkeypatch.setattr(web_monitor, name, lambda *a, **k: error)
    result = handler(arguments, _policy(tmp_path))
    assert result.ok is False
    assert result.error.code == INTERNAL


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://localhost/",
        "file:///C:/Windows/win.ini",
    ],
)
def test_read_rejects_non_public_targets(monkeypatch, tmp_path, url):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    result = web.read({"action": "web_read", "url": url}, _policy(tmp_path))
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_read_rejects_redirect_to_private_host(monkeypatch, tmp_path):
    _install(monkeypatch, _redirect("http://127.0.0.1/"))
    result = web.read({"action": "web_read", "url": "http://8.8.8.8/start"}, _policy(tmp_path))
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_read_rejects_https_downgrade(monkeypatch, tmp_path):
    _install(monkeypatch, _redirect("http://8.8.8.8/next"))
    result = web.read(
        {"action": "web_read", "url": "https://8.8.8.8/start"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_monitor_rejects_redirect_to_private_host(monkeypatch, tmp_path):
    snapshots = tmp_path / "snapshots"
    monkeypatch.setattr(web_monitor, "_snapshot_dir", lambda: str(snapshots))
    _install(monkeypatch, _redirect("http://127.0.0.1/"))
    result = web.monitor(
        {"action": "web_monitor", "url": "http://8.8.8.8/start"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert list(snapshots.iterdir()) == []


def test_injection_payload_is_inert_through_handler(monkeypatch, tmp_path):
    monkeypatch.setattr(web_monitor, "_OPEN", _forbidden_open)
    result = web.read(
        {"action": "web_read", "url": "http://8.8.8.8/' ; touch /tmp/pwned ; '"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert not os.path.exists("/tmp/pwned")


# --- 清单与注册表集成 ------------------------------------------------------


def test_registry_exposes_web_group(tmp_path):
    from marvis.tools import get_registry

    registry = get_registry()
    group = registry.group("marvis_web")
    assert group is not None
    assert [action.id for action in group.actions] == [
        "web_search",
        "web_read",
        "web_monitor",
    ]
    tool = {candidate.name: candidate for candidate in registry.mcp_tools()}["marvis_web"]
    assert tool.annotations["title"] == "网页工具"
    assert tool.annotations["openWorldHint"] is True
    assert tool.annotations["readOnlyHint"] is False

    result = registry.call(
        "marvis_web",
        {"action": "web_read", "url": "http://127.0.0.1/"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_registry_validates_web_arguments(tmp_path):
    from marvis.tools import get_registry

    registry = get_registry()
    missing = registry.call("marvis_web", {"action": "web_search"}, _policy(tmp_path))
    assert missing.ok is False
    assert missing.error.code == INVALID_ARGUMENT
    too_many = registry.call(
        "marvis_web",
        {"action": "web_search", "query": "x", "count": 51},
        _policy(tmp_path),
    )
    assert too_many.ok is False
    assert too_many.error.code == INVALID_ARGUMENT
    too_short = registry.call(
        "marvis_web",
        {"action": "web_read", "url": "http://8.8.8.8/", "max_length": 99},
        _policy(tmp_path),
    )
    assert too_short.ok is False
    assert too_short.error.code == INVALID_ARGUMENT
