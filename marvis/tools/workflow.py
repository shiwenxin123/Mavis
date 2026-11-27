"""``marvis_workflow`` 处理器：列出内置与自定义工作流，并受控执行。

``run`` 属于执行类动作：即使 dry-run 也先过 ``policy.require_exec()``，再走统一的
dry-run/一次性令牌流程。``run_workflow`` 会把参数用 ``.replace()`` 直接代入存储的
``command``/``powershell`` 步骤并以 ``shell=True`` 执行，因此这里是注入防护的唯一
关口：参数键与值必须匹配保守白名单（字母、数字与 ``_ - . : / @``，长度不超过 200）。
处理器本身不向外抛出异常。
"""

import re

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, ok
from marvis.core import workflow as workflow_core
from marvis.policy import Policy, PolicyError
from marvis.tools.common import preview_or_execute

_ALL_PLATFORMS = ("windows", "linux", "darwin")
_PARAM_RE = re.compile(r"^[A-Za-z0-9_.:/@-]+$")
_PARAM_MAX_LENGTH = 200
_PARAM_HINT = (
    "键和值仅允许字母、数字与 _ - . : / @，长度不超过 200；"
    "空格、引号、; & | $ ` 与换行都会被拒绝"
)


def _guard(policy: Policy) -> ToolResult | None:
    try:
        policy.check_platform(_ALL_PLATFORMS)
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    return None


def _require_exec(policy: Policy) -> ToolResult | None:
    try:
        policy.require_exec()
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    return None


def _name(args: dict) -> tuple[str | None, ToolResult | None]:
    name = args.get("name")
    if not isinstance(name, str) or not name.strip():
        return None, err(
            INVALID_ARGUMENT,
            "缺少参数 name",
            hint="传入非空字符串 name",
        )
    return name, None


def _safe_param(value: object) -> bool:
    """参数转成字符串后必须是保守白名单内的短文本。"""
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        text = value
    elif isinstance(value, (int, float)):
        text = str(value)
    else:
        return False
    return 0 < len(text) <= _PARAM_MAX_LENGTH and _PARAM_RE.fullmatch(text) is not None


def _validate_params(value: object) -> tuple[dict | None, ToolResult | None]:
    """校验 ``params`` 是对象，且每个键与值都符合白名单。"""
    if value is None:
        return None, None
    if not isinstance(value, dict):
        return None, err(INVALID_ARGUMENT, "params 必须是对象", hint=_PARAM_HINT)
    for key, item in value.items():
        if not isinstance(key, str) or not _safe_param(key):
            return None, err(
                INVALID_ARGUMENT,
                f"params 键不合法: {key!r}",
                hint=_PARAM_HINT,
            )
        if not _safe_param(item):
            return None, err(
                INVALID_ARGUMENT,
                f"params[{key!r}] 的值不合法",
                hint=_PARAM_HINT,
            )
    return value, None


def list_action(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy)
    if failure is not None:
        return failure
    try:
        custom = workflow_core.list_workflows()
        templates = workflow_core.builtin_templates()
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return ok({"custom": custom, "templates": templates}, untrusted=True)


def run_action(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy)
    if failure is not None:
        return failure
    failure = _require_exec(policy)
    if failure is not None:
        return failure
    name, failure = _name(args)
    if failure is not None:
        return failure
    params, failure = _validate_params(args.get("params"))
    if failure is not None:
        return failure

    try:
        stored = workflow_core.get_workflow(name)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if not stored:
        return err(
            NOT_FOUND,
            f"工作流不存在: {name}",
            hint="内置模板需先创建为自定义工作流后才能执行；可用 workflow_list 查看现有工作流与模板",
        )

    def preview() -> dict:
        return {"workflow": stored, "params": params or {}}

    def execute() -> dict:
        return workflow_core.run_workflow(name, params)

    return preview_or_execute(
        "workflow_run", args, policy, preview, execute, meta={"untrusted": True}
    )
