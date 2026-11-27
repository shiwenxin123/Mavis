"""``marvis_files`` 处理器：目录分析、重复/空目录查找与批量写操作的确认流程。

只读动作直接调用核心层并标注 ``untrusted``；写动作统一走
:func:`marvis.tools.common.preview_or_execute`，dry-run 只预览并签发令牌，
执行时要求同一计划与一次性令牌。处理器本身不向外抛出异常。
"""

from pathlib import Path

from marvis.contracts import (
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    ToolResult,
    err,
    items,
    ok,
)
from marvis.core import batch_processor, file_organizer
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error, preview_or_execute

_RENAME_PATTERNS = ("date-prefix", "lowercase", "sequential", "clean")
_DEFAULT_PATTERN = "lowercase"
_DEFAULT_QUALITY = 85
_DEFAULT_ENCODING = "utf-8"


def _resolve_dir(
    args: dict,
    policy: Policy,
    *,
    name: str = "root",
    required: bool = True,
    for_write: bool = False,
) -> tuple[Path | None, ToolResult | None]:
    raw = args.get(name)
    if raw is None and not required:
        raw = str(policy.cwd)
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            f"缺少参数 {name}",
            hint="提供一个允许访问的目录路径",
        )
    try:
        resolved = policy.resolve_path(raw, for_write=for_write)
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)
    if not resolved.is_dir():
        return None, err(
            NOT_FOUND,
            f"目录不存在: {resolved}",
            hint="确认路径指向一个已存在的目录",
        )
    return resolved, None


def _resolve_output(raw: object, policy: Policy) -> tuple[Path | None, ToolResult | None]:
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            "缺少参数 output_path",
            hint="提供一个位于写根内的输出文件路径",
        )
    try:
        return policy.resolve_path(raw, for_write=True), None
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)


def _optional_int(value: object, *, name: str) -> tuple[int | None, ToolResult | None]:
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, int):
        return None, err(
            INVALID_ARGUMENT,
            f"{name} 必须是整数",
            hint=f"传入一个整数，或省略 {name}",
        )
    return value, None


def _optional_ext(value: object) -> tuple[str | None, ToolResult | None]:
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, err(INVALID_ARGUMENT, "ext 必须是字符串", hint='传入如 ".pdf" 的扩展名')
    return value, None


def _map_list_error(result: ToolResult, *, action: str) -> ToolResult:
    """核心层以单元素 ``[{"error": ...}]`` 表示失败时转换为结构化错误。

    列表结果此时已被 :func:`preview_or_execute` 包装成 ``{"items", ...}`` 形状。
    """
    if not result.ok or not isinstance(result.data, dict):
        return result
    values = result.data.get("items")
    if isinstance(values, list) and len(values) == 1:
        entry = values[0]
        if isinstance(entry, dict) and entry.get("error"):
            return map_core_error(entry, action=action)
    return result


def _map_dict_error(result: ToolResult, *, action: str) -> ToolResult:
    if result.ok and isinstance(result.data, dict) and result.data.get("error"):
        return map_core_error(result.data, action=action)
    return result


def analyze(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy)
    if failure is not None:
        return failure
    max_depth, failure = _optional_int(args.get("max_depth"), name="max_depth")
    if failure is not None:
        return failure
    try:
        result = file_organizer.organize_summary(str(resolved), max_depth)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    skipped = result.pop("skipped_outside_links", 0) if isinstance(result, dict) else 0
    return ok(result, untrusted=True, skipped_outside_links=skipped)


def duplicates(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy, required=False)
    if failure is not None:
        return failure
    max_depth, failure = _optional_int(args.get("max_depth"), name="max_depth")
    if failure is not None:
        return failure
    try:
        files = file_organizer.scan_files(str(resolved), max_depth)
        result = file_organizer.find_duplicates(files)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(
        result,
        untrusted=True,
        skipped_outside_links=getattr(files, "skipped_outside_links", 0),
    )


def empty_dirs(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy)
    if failure is not None:
        return failure
    try:
        result = file_organizer.find_empty_dirs(str(resolved))
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return items(
        [str(path) for path in result],
        untrusted=True,
        skipped_outside_links=getattr(result, "skipped_outside_links", 0),
    )


def rename(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy, for_write=True)
    if failure is not None:
        return failure

    pattern = args.get("pattern", _DEFAULT_PATTERN)
    if not isinstance(pattern, str) or pattern not in _RENAME_PATTERNS:
        return err(
            INVALID_ARGUMENT,
            f"不支持的 pattern: {pattern!r}",
            hint=f"可用模式: {', '.join(_RENAME_PATTERNS)}",
        )
    ext, failure = _optional_ext(args.get("ext"))
    if failure is not None:
        return failure

    root = str(resolved)
    call_args = {**args, "root": root, "pattern": pattern, "ext": ext}

    def preview() -> list[dict]:
        return batch_processor.batch_rename(root, pattern=pattern, dry_run=True, ext=ext)

    def execute() -> list[dict]:
        return batch_processor.batch_rename(root, pattern=pattern, dry_run=False, ext=ext)

    return preview_or_execute(
        "rename", call_args, policy, preview, execute, meta={"untrusted": True}
    )


def compress(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy, for_write=True)
    if failure is not None:
        return failure

    quality = args.get("quality", _DEFAULT_QUALITY)
    if isinstance(quality, bool) or not isinstance(quality, int) or not 1 <= quality <= 100:
        return err(
            INVALID_ARGUMENT,
            "quality 必须是 1..100 的整数",
            hint=f"传入 1 到 100 之间的整数，默认 {_DEFAULT_QUALITY}",
        )
    max_size, failure = _optional_int(args.get("max_size"), name="max_size")
    if failure is not None:
        return failure
    if max_size is not None and max_size < 1:
        return err(INVALID_ARGUMENT, "max_size 必须为正整数", hint="省略 max_size 表示不缩放")
    ext, failure = _optional_ext(args.get("ext"))
    if failure is not None:
        return failure

    root = str(resolved)
    call_args = {
        **args,
        "root": root,
        "quality": quality,
        "max_size": max_size,
        "ext": ext,
    }

    def preview() -> list[dict]:
        return batch_processor.compress_images(
            root, quality=quality, max_size=max_size, ext=ext, dry_run=True
        )

    def execute() -> list[dict]:
        return batch_processor.compress_images(
            root, quality=quality, max_size=max_size, ext=ext, dry_run=False
        )

    result = preview_or_execute(
        "compress", call_args, policy, preview, execute, meta={"untrusted": True}
    )
    return _map_list_error(result, action="compress")


def merge_pdf(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy)
    if failure is not None:
        return failure
    resolved_out, failure = _resolve_output(args.get("output_path"), policy)
    if failure is not None:
        return failure

    try:
        scanned = file_organizer.scan_files(str(resolved), None)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    inputs = sorted(item["path"] for item in scanned if item.get("ext") == ".pdf")
    if not inputs:
        return err(
            NOT_FOUND,
            "未找到可合并的 PDF",
            hint="确认 root 目录下存在至少一个 .pdf 文件",
        )

    root = str(resolved)
    output = str(resolved_out)
    call_args = {**args, "root": root, "output_path": output}

    def preview() -> dict:
        return {"inputs": inputs, "output_path": output}

    def execute() -> dict:
        return batch_processor.merge_pdfs(root, output)

    result = preview_or_execute(
        "merge_pdf",
        call_args,
        policy,
        preview,
        execute,
        meta={
            "untrusted": True,
            "skipped_outside_links": getattr(scanned, "skipped_outside_links", 0),
        },
    )
    return _map_dict_error(result, action="merge_pdf")


def encoding(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_dir(args, policy, for_write=True)
    if failure is not None:
        return failure

    target = args.get("target_encoding", _DEFAULT_ENCODING)
    if not isinstance(target, str) or not target.strip():
        return err(
            INVALID_ARGUMENT,
            "target_encoding 必须是非空字符串",
            hint=f"传入目标编码名，默认 {_DEFAULT_ENCODING}",
        )

    root = str(resolved)
    call_args = {**args, "root": root, "target_encoding": target}

    def preview() -> list[dict]:
        return batch_processor.convert_encoding(root, target_encoding=target, dry_run=True)

    def execute() -> list[dict]:
        return batch_processor.convert_encoding(root, target_encoding=target, dry_run=False)

    result = preview_or_execute(
        "encoding", call_args, policy, preview, execute, meta={"untrusted": True}
    )
    return _map_list_error(result, action="encoding")
