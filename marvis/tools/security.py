"""``marvis_security`` 处理器：敏感文件、监听端口、用户账户、防火墙与完整巡检。

所有输出在返回前递归脱敏；来自文件系统与操作系统结果一律标注 ``untrusted``。
``full`` 在非 Windows 只汇总跨平台子项，避免调用包含 Windows 专属检查的
``full_audit``。
"""

from marvis.contracts import (
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    UNSUPPORTED_PLATFORM,
    ToolResult,
    err,
    items,
    ok,
)
from marvis.core import security_audit
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error
from marvis.utils.redact import redact_data

_ALL_PLATFORMS = ("windows", "linux", "darwin")
_WINDOWS = ("windows",)


def _guard(policy: Policy, platforms: tuple[str, ...]) -> ToolResult | None:
    try:
        policy.check_platform(platforms)
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    return None


def _resolve_root(args: dict, policy: Policy) -> tuple[str | None, ToolResult | None]:
    raw = args.get("root")
    if raw is None:
        raw = str(policy.cwd)
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            "root 必须是非空字符串",
            hint="省略 root 时使用当前工作目录",
        )
    try:
        resolved = policy.resolve_path(raw)
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)
    if not resolved.is_dir():
        return None, err(
            NOT_FOUND,
            f"目录不存在: {resolved}",
            hint="确认 root 指向一个已存在的目录",
        )
    return str(resolved), None


def _invoke(core_fn, *args, **kwargs) -> tuple[object | None, ToolResult | None]:
    try:
        return core_fn(*args, **kwargs), None
    except Exception as exc:  # 处理器不允许异常逃逸
        return None, err(INTERNAL, f"{type(exc).__name__}: {exc}")


def _as_list(value: object) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _error_entry(value: object) -> dict | None:
    """识别核心层以 dict 或单元素列表表示的错误。"""
    if isinstance(value, dict) and value.get("error"):
        return value
    if isinstance(value, list) and len(value) == 1:
        entry = value[0]
        if isinstance(entry, dict) and entry.get("error"):
            return entry
    return None


def sensitive_files(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    value, failure = _invoke(security_audit.check_sensitive_files, root)
    if failure is not None:
        return failure
    if isinstance(value, dict) and value.get("error"):
        return map_core_error(value, action="sensitive_files")
    return items(redact_data(_as_list(value)), untrusted=True)


def open_ports(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    try:
        value = security_audit.check_open_ports()
    except Exception as exc:  # 核心实现依赖 PowerShell 或 lsof
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    error = _error_entry(value)
    if error is not None:
        message = str(error.get("error") or "")
        if message.startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE):
            return err(
                UNSUPPORTED_PLATFORM,
                message,
                hint="安装 lsof，或在带有 /proc 的 Linux 上运行",
            )
        return map_core_error(error, action="open_ports")
    return items(redact_data(_as_list(value)), untrusted=True)


def users(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure
    value, failure = _invoke(security_audit.check_user_accounts)
    if failure is not None:
        return failure
    if isinstance(value, dict) and value.get("error"):
        return map_core_error(value, action="users")
    return items(redact_data(_as_list(value)), untrusted=True)


def firewall(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure
    value, failure = _invoke(security_audit.check_firewall)
    if failure is not None:
        return failure
    if isinstance(value, dict) and value.get("error"):
        return map_core_error(value, action="firewall")
    return ok(redact_data(value), untrusted=True)


def full(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    root, failure = _resolve_root(args, policy)
    if failure is not None:
        return failure

    if policy.platform == "windows":
        value, failure = _invoke(security_audit.full_audit, root)
        if failure is not None:
            return failure
        if isinstance(value, dict) and value.get("error"):
            return map_core_error(value, action="full")
        return ok(redact_data(value), untrusted=True)

    findings, failure = _invoke(security_audit.check_sensitive_files, root)
    if failure is not None:
        return failure
    try:
        ports = security_audit.check_open_ports()
    except Exception as exc:  # 保留失败信息，不伪造成“没有监听端口”
        ports = {"error": f"{type(exc).__name__}: {exc}"}
    error = _error_entry(ports)
    if error is not None:
        ports = error
    value = {"sensitive_files": findings, "open_ports": ports}
    return ok(redact_data(value), untrusted=True)
