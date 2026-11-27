"""``marvis_task`` 处理器：列出、执行与删除 Windows 定时任务。

``run``/``delete`` 属于执行类动作：即使 dry-run 也先过 ``policy.require_exec()``，
再走统一的 dry-run/一次性令牌流程；任务不存在时在发令牌前返回 ``NOT_FOUND``。
来自文件系统的任务记录一律标注 ``untrusted``。处理器本身不向外抛出异常。
"""

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, items
from marvis.core import task_scheduler
from marvis.policy import Policy, PolicyError
from marvis.tools.common import preview_or_execute

_WINDOWS = ("windows",)


def _guard(policy: Policy) -> ToolResult | None:
    try:
        policy.check_platform(_WINDOWS)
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


def list_tasks_action(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy)
    if failure is not None:
        return failure
    try:
        tasks = task_scheduler.list_tasks()
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(tasks, untrusted=True)


def run_task_action(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy)
    if failure is not None:
        return failure
    failure = _require_exec(policy)
    if failure is not None:
        return failure
    name, failure = _name(args)
    if failure is not None:
        return failure

    try:
        task = task_scheduler.get_task(name)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if not task:
        return err(
            NOT_FOUND,
            f"任务不存在: {name}",
            hint="先用 task_list 查看现有任务",
        )

    def preview() -> dict:
        return dict(
            task,
            note="执行时会运行任务中保存的命令，dry-run 不会执行任何命令",
        )

    def execute() -> dict:
        return task_scheduler.run_task(name)

    return preview_or_execute(
        "task_run", args, policy, preview, execute, meta={"untrusted": True}
    )


def delete_task_action(args: dict, policy: Policy) -> ToolResult:
    failure = _guard(policy)
    if failure is not None:
        return failure
    failure = _require_exec(policy)
    if failure is not None:
        return failure
    name, failure = _name(args)
    if failure is not None:
        return failure

    try:
        task = task_scheduler.get_task(name)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if not task:
        return err(
            NOT_FOUND,
            f"任务不存在: {name}",
            hint="先用 task_list 查看现有任务",
        )

    result = preview_or_execute(
        "task_delete",
        args,
        policy,
        lambda: task,
        lambda: task_scheduler.delete_task(name),
        meta={"untrusted": True},
    )
    # 预览前已确认任务存在；执行时返回 False 说明文件在两步之间消失（并发删除），
    # 目标已不存在，因此按 NOT_FOUND 而不是 INTERNAL 报告。
    if result.ok and result.meta.get("dry_run") is False and result.data is False:
        return err(
            NOT_FOUND,
            f"任务不存在或已被删除: {name}",
            hint="刷新任务列表后重试",
        )
    return result
