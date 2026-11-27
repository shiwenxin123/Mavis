"""工具处理器共享辅助：核心层错误映射、统一文本读取与写操作确认流程。"""

from pathlib import Path
from typing import Any, Callable

from marvis.contracts import (
    DEPENDENCY_MISSING,
    INTERNAL,
    INVALID_ARGUMENT,
    ToolResult,
    err,
    items,
    ok,
)
from marvis.core import doc_analyzer
from marvis.policy import Policy, PolicyError

_DEPENDENCY_MARKERS = ("pip install", "需要 ", "缺少依赖", "Tesseract")
_UNSUPPORTED_PREFIXES = ("仅支持", "不支持", "无法")
_INSTALL_COMMAND_MARKERS = ("pip install", "winget install")

_DEPENDENCY_SUFFIXES = {
    ".pdf": "pdfplumber",
    ".docx": "python-docx",
    ".doc": "python-docx",
    ".xlsx": "openpyxl",
    ".xls": "openpyxl",
}


def map_core_error(payload: dict, *, action: str) -> ToolResult:
    """把 ``{"error": "..."}`` 形状的核心错误映射成 :class:`ToolResult`。

    缺少依赖与不受支持/无法处理的输入分别映射为 ``DEPENDENCY_MISSING`` 与
    ``INVALID_ARGUMENT``，其余归为 ``INTERNAL``。
    """
    message = ""
    if isinstance(payload, dict):
        message = str(payload.get("error") or "").strip()
    if not message:
        message = f"{action} 执行失败"

    if any(marker in message for marker in _DEPENDENCY_MARKERS):
        hint = message if any(marker in message for marker in _INSTALL_COMMAND_MARKERS) else None
        return err(DEPENDENCY_MISSING, message, hint=hint)
    if message.startswith(_UNSUPPORTED_PREFIXES):
        return err(INVALID_ARGUMENT, message)
    return err(INTERNAL, message)


def read_text_or_error(path: Path) -> tuple[str | None, ToolResult | None]:
    """读取文件文本；``(内容, 错误结果)`` 恰好一个为 ``None``。

    依赖判断只看文件后缀与 ``doc_analyzer._MISSING`` 的当前内容，不使用
    before/after 快照，因此对同一文件的重复调用返回相同结果。
    """
    try:
        content = doc_analyzer.read_file(str(path))
    except Exception as exc:  # 处理器不允许异常逃逸
        return None, err(INTERNAL, f"{type(exc).__name__}: {exc}")

    if content is not None:
        return content, None

    dependency = _DEPENDENCY_SUFFIXES.get(path.suffix.lower())
    if dependency is not None and dependency in doc_analyzer._MISSING:
        return None, err(
            DEPENDENCY_MISSING,
            "读取该文件需要未安装的可选依赖",
            hint=doc_analyzer._MISSING[dependency],
        )
    return None, err(
        INTERNAL,
        f"无法读取文件内容: {path}",
        hint="确认文件非空且未超过读取上限",
    )


def preview_or_execute(
    action_id: str,
    args: dict,
    policy: Policy,
    preview_fn: Callable[[], Any],
    execute_fn: Callable[[], Any],
    *,
    meta: dict | None = None,
) -> ToolResult:
    """写操作的统一两阶段流程：dry-run 预览发一次性令牌，执行时校验同一计划。

    ``plan`` 由 ``args`` 去掉 ``dry_run``/``confirm_token`` 得到，调用方必须把
    影响结果的路径替换为已解析的绝对路径，令牌才会绑定到具体目标。预览默认开启，
    只有显式 ``dry_run=False`` 才进入执行分支。核心层返回列表时统一包装成
    ``{"items", "count", "truncated"}`` 形状，字典等其它结果原样保留。
    ``meta`` 会合并进两种结果的元数据，但 ``dry_run``/``confirm_token`` 始终由本函数
    写入，调用方无法覆盖。
    """
    extra = dict(meta or {})
    plan = {key: value for key, value in args.items() if key not in ("dry_run", "confirm_token")}
    if args.get("dry_run", True):
        try:
            result = preview_fn()
            token = policy.make_confirm_token(action_id, plan)
        except PolicyError as exc:
            return err(exc.code, exc.message, hint=exc.hint)
        except Exception as exc:  # 处理器不允许异常逃逸
            return err(INTERNAL, f"{type(exc).__name__}: {exc}")
        result_meta = {**extra, **_scan_meta(result), "dry_run": True, "confirm_token": token}
        if isinstance(result, list):
            return items(result, **result_meta)
        return ok(result, **result_meta)

    try:
        policy.require_write()
        policy.consume_confirm_token(action_id, plan, str(args.get("confirm_token", "")))
        result = execute_fn()
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    # 纯错误 dict 走统一映射；带 status 的 dict 是「命令已执行但失败」的结果，
    # 必须保留 task/time/status/output 等数据返回给调用方。
    if isinstance(result, dict) and result.get("error") and "status" not in result:
        return map_core_error(result, action=action_id)
    result_meta = {**extra, **_scan_meta(result), "dry_run": False}
    if isinstance(result, list):
        return items(result, **result_meta)
    return ok(result, **result_meta)


def _scan_meta(result: object) -> dict:
    """把递归扫描跳过的越界链接数量带进 ``meta``。"""
    skipped = getattr(result, "skipped_outside_links", None)
    return {"skipped_outside_links": skipped} if isinstance(skipped, int) else {}


def raise_policy_error(result: ToolResult) -> None:
    """把结构化失败转换成 :class:`PolicyError`，供 ``preview_or_execute`` 执行分支保留错误码。"""
    if result.ok:
        return
    error = result.error
    raise PolicyError(
        error.code if error else INTERNAL,
        error.message if error else "operation failed",
        hint=error.hint if error else None,
    )
