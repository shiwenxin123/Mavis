"""``marvis_system`` 处理器：系统信息、网络、进程、服务、磁盘、端口、启动项与修复。

只读动作直接调用核心层并标注 ``untrusted``；``clean`` 只扫描不删除，额外标注
``read_only``；``repair`` 是破坏性动作，先过 ``MARVIS_ALLOW_EXEC`` 门控，再走
dry-run/一次性令牌流程。处理器本身不向外抛出异常。
"""

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, ToolResult, err, items, ok
from marvis.core import system_manager
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error, preview_or_execute
from marvis.utils.redact import redact_data

_ALL_PLATFORMS = ("windows", "linux", "darwin")
_WINDOWS = ("windows",)
_PROCESS_SORTS = ("cpu", "memory", "name")
_ENV_SCOPES = ("user", "system")


def _guard(policy: Policy, platforms: tuple[str, ...]) -> ToolResult | None:
    try:
        policy.check_platform(platforms)
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    return None


def _invoke(core_fn, *args, **kwargs) -> tuple[object | None, ToolResult | None]:
    try:
        return core_fn(*args, **kwargs), None
    except Exception as exc:  # 处理器不允许异常逃逸
        return None, err(INTERNAL, f"{type(exc).__name__}: {exc}")


def _wrap_dict(value: object, *, action: str) -> ToolResult:
    if isinstance(value, dict) and value.get("error"):
        return map_core_error(value, action=action)
    return ok(value, untrusted=True)


def _wrap_list(value: object, *, action: str, **meta: object) -> ToolResult:
    if isinstance(value, dict):
        if value.get("error"):
            return map_core_error(value, action=action)
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        values = []
    if len(values) == 1 and isinstance(values[0], dict) and values[0].get("error"):
        return map_core_error(values[0], action=action)
    return items(values, untrusted=True, **meta)


def _wrap_any(value: object, *, action: str) -> ToolResult:
    if isinstance(value, list):
        return _wrap_list(value, action=action)
    return _wrap_dict(value, action=action)


def info(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    value, failure = _invoke(system_manager.sys_info)
    if failure is not None:
        return failure
    return _wrap_dict(value, action="info")


def network(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    value, failure = _invoke(system_manager.net_info)
    if failure is not None:
        return failure
    return _wrap_any(value, action="network")


def processes(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure

    sort_by = args.get("sort_by", "cpu")
    if sort_by not in _PROCESS_SORTS:
        return err(
            INVALID_ARGUMENT,
            f"不支持的 sort_by: {sort_by!r}",
            hint=f"可用值: {', '.join(_PROCESS_SORTS)}",
        )
    limit = args.get("limit", 20)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        return err(
            INVALID_ARGUMENT,
            "limit 必须是 1..500 的整数",
            hint="默认 20",
        )

    value, failure = _invoke(system_manager.process_list, sort_by, limit)
    if failure is not None:
        return failure
    return _wrap_list(value, action="processes")


def services(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure

    filter_name = args.get("filter_name")
    if filter_name is not None and not isinstance(filter_name, str):
        return err(INVALID_ARGUMENT, "filter_name 必须是字符串", hint="省略或传入字符串")
    status = args.get("status")
    if status is not None and not isinstance(status, str):
        return err(INVALID_ARGUMENT, "status 必须是字符串", hint="省略或传入服务状态")

    value, failure = _invoke(system_manager.service_list, filter_name, status)
    if failure is not None:
        return failure
    return _wrap_list(value, action="services")


def disks(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure
    value, failure = _invoke(system_manager.disk_usage)
    if failure is not None:
        return failure
    return _wrap_list(value, action="disks")


def ports(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _ALL_PLATFORMS)
    if failure is not None:
        return failure

    port = args.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return err(
            INVALID_ARGUMENT,
            "port 必须是 1..65535 的整数",
            hint="传入一个有效的 TCP 端口",
        )
    host = args.get("host", "127.0.0.1")
    if not isinstance(host, str) or not host.strip():
        return err(INVALID_ARGUMENT, "host 必须是非空字符串", hint="默认 127.0.0.1")

    value, failure = _invoke(system_manager.port_check, port, host)
    if failure is not None:
        return failure
    return _wrap_dict(value, action="ports")


def startup(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure
    value, failure = _invoke(system_manager.startup_list)
    if failure is not None:
        return failure
    return _wrap_list(value, action="startup")


def env(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure

    scope = args.get("scope", "user")
    if scope not in _ENV_SCOPES:
        return err(
            INVALID_ARGUMENT,
            f"不支持的 scope: {scope!r}",
            hint=f"可用值: {', '.join(_ENV_SCOPES)}",
        )
    value, failure = _invoke(system_manager.env_vars, scope)
    if failure is not None:
        return failure
    if not isinstance(value, dict):
        return err(INTERNAL, "环境变量返回了非 dict 结果")
    return ok(redact_data(value), untrusted=True)


def clean(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure
    value, failure = _invoke(system_manager.system_clean)
    if failure is not None:
        return failure
    return _wrap_list(value, action="clean", read_only=True)


def repair(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy, _WINDOWS)
    if failure is not None:
        return failure
    try:
        policy.require_exec()
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)

    def preview() -> dict:
        return {
            "steps": [
                {
                    "step": "flush_dns",
                    "description": "刷新 DNS 缓存",
                    "commands": ["ipconfig /flushdns"],
                },
                {
                    "step": "reset_winsock",
                    "description": "重置 Winsock",
                    "commands": ["netsh winsock reset"],
                },
                {
                    "step": "reset_ip",
                    "description": "重置 IP 配置",
                    "commands": ["netsh int ip reset"],
                },
            ],
            "note": "部分命令需要管理员权限，执行前请确认当前网络配置",
        }

    def execute():
        return system_manager.net_repair()

    return preview_or_execute("repair", args, policy, preview, execute)
