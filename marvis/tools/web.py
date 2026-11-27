"""``marvis_web`` 处理器：网页搜索、正文读取与页面变化监控。

三个动作都先过 ``policy.require_network()`` 网络门控，再调用核心层；核心层以
``{"error": ...}`` 表示失败，经 :func:`marvis.tools.common.map_core_error` 映射，
其中被拒绝的目标地址（SSRF 防护）映射为 ``POLICY_DENIED``。成功结果一律标注
``untrusted``。处理器本身不向外抛出异常。
"""

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, POLICY_DENIED, ToolResult, err, ok
from marvis.core import web_monitor
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error

_BLOCKED_HINT = "只能访问公网 http/https 地址，且不允许自动跳转到内网"
_COUNT_MIN = 1
_COUNT_MAX = 50
_COUNT_DEFAULT = 10


def _require_network(policy: Policy) -> ToolResult | None:
    try:
        policy.require_network()
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    return None


def _required(args: dict, name: str) -> tuple[str | None, ToolResult | None]:
    value = args.get(name)
    if not isinstance(value, str):
        return None, err(
            INVALID_ARGUMENT,
            f"缺少参数 {name}",
            hint=f"传入字符串 {name}",
        )
    return value, None


def _count(value: object) -> tuple[int | None, ToolResult | None]:
    """把 count 归一化为整数并限制在 1..50，非整数或越界一律拒绝。"""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None, err(
            INVALID_ARGUMENT,
            "count 必须是 1..50 的整数",
            hint=f"省略时默认 {_COUNT_DEFAULT}",
        )
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None, err(
            INVALID_ARGUMENT,
            "count 必须是 1..50 的整数",
            hint=f"省略时默认 {_COUNT_DEFAULT}",
        )
    if not _COUNT_MIN <= number <= _COUNT_MAX:
        return None, err(
            INVALID_ARGUMENT,
            f"count 必须是 {_COUNT_MIN}..{_COUNT_MAX} 的整数",
            hint=f"省略时默认 {_COUNT_DEFAULT}",
        )
    return number, None


def _invoke(core_fn, *args, **kwargs) -> tuple[object | None, ToolResult | None]:
    try:
        return core_fn(*args, **kwargs), None
    except Exception as exc:  # 处理器不允许异常逃逸
        return None, err(INTERNAL, f"{type(exc).__name__}: {exc}")


def _wrap(payload: object, *, action: str) -> ToolResult:
    if not isinstance(payload, dict):
        return err(INTERNAL, f"{action} 返回了非对象结果")
    message = str(payload.get("error") or "")
    if web_monitor.BLOCKED_TARGET_MARKER in message:
        return err(POLICY_DENIED, message, hint=_BLOCKED_HINT)
    if message:
        return map_core_error(payload, action=action)
    extra = {"untrusted": True}
    if payload.get("truncated"):
        extra["truncated"] = True
        extra["max_bytes"] = payload.get("max_bytes")
    return ok(payload, **extra)


def search(args: dict, policy: Policy) -> ToolResult:
    failure = _require_network(policy)
    if failure is not None:
        return failure
    query, failure = _required(args, "query")
    if failure is not None:
        return failure
    count, failure = _count(args.get("count", _COUNT_DEFAULT))
    if failure is not None:
        return failure
    payload, failure = _invoke(web_monitor.search_web, query, count)
    if failure is not None:
        return failure
    return _wrap(payload, action="search")


def read(args: dict, policy: Policy) -> ToolResult:
    failure = _require_network(policy)
    if failure is not None:
        return failure
    url, failure = _required(args, "url")
    if failure is not None:
        return failure
    payload, failure = _invoke(web_monitor.read_page, url, args.get("max_length", 5000))
    if failure is not None:
        return failure
    return _wrap(payload, action="read")


def monitor(args: dict, policy: Policy) -> ToolResult:
    failure = _require_network(policy)
    if failure is not None:
        return failure
    url, failure = _required(args, "url")
    if failure is not None:
        return failure
    payload, failure = _invoke(web_monitor.monitor_page, url, args.get("keyword"))
    if failure is not None:
        return failure
    return _wrap(payload, action="monitor")
