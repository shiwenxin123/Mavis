"""``marvis_convert`` 处理器：只读格式转换与落到写根内的文件转换。

核心层 ``convert`` 在 csv→json 路径上忽略 ``output_path``，因此
``convert_to_file`` 只取转换结果，再由本模块负责把结果写盘。
"""

import json
from pathlib import Path

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, ToolResult, err, items, ok
from marvis.core import format_converter
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error, preview_or_execute, raise_policy_error

_FORMATS = frozenset({"json", "markdown", "text", "csv"})
_FORMAT_HINT = "可用格式: json、markdown、text、csv"


def _resolve(
    args: dict,
    policy: Policy,
    name: str,
    *,
    for_write: bool = False,
) -> tuple[Path | None, ToolResult | None]:
    raw = args.get(name)
    if not isinstance(raw, str) or not raw.strip():
        return None, err(
            INVALID_ARGUMENT,
            f"缺少参数 {name}",
            hint="提供一个允许访问的文件路径",
        )
    try:
        return policy.resolve_path(raw, for_write=for_write), None
    except PolicyError as exc:
        return None, err(exc.code, exc.message, hint=exc.hint)


def _parse_format(value: object) -> tuple[str | None, ToolResult | None]:
    if not isinstance(value, str) or not value.strip():
        return None, err(INVALID_ARGUMENT, "缺少参数 format", hint=_FORMAT_HINT)
    if value not in _FORMATS:
        return None, err(INVALID_ARGUMENT, f"不支持的 format: {value!r}", hint=_FORMAT_HINT)
    return value, None


def _existing_file(path: Path) -> ToolResult | None:
    if path.is_file():
        return None
    return err(
        NOT_FOUND,
        f"文件不存在: {path}",
        hint="确认路径指向一个已存在的文件",
    )


def _csv_compatible(payload: object) -> bool:
    """CSV 写入只接受二维记录：行列表或单 sheet 的行列表字典。"""
    if isinstance(payload, list):
        return bool(payload) and all(isinstance(row, dict) for row in payload)
    if isinstance(payload, dict):
        if len(payload) != 1:
            return False
        rows = next(iter(payload.values()))
        return (
            isinstance(rows, list)
            and bool(rows)
            and all(isinstance(row, dict) for row in rows)
        )
    return False


def _write_payload(payload: object, output_format: str, output: Path) -> ToolResult | None:
    if output_format == "json":
        try:
            text = json.dumps(payload, ensure_ascii=False, indent=2)
        except (TypeError, ValueError) as exc:
            return err(
                INVALID_ARGUMENT,
                f"该转换结果无法序列化为 JSON: {exc}",
                hint="确认源文件内容可转换为 JSON 数据",
            )
        try:
            output.write_text(text, encoding="utf-8")
        except OSError as exc:
            return err(INTERNAL, f"{type(exc).__name__}: {exc}")
        return None

    if output_format == "csv":
        if not _csv_compatible(payload):
            return err(
                INVALID_ARGUMENT,
                "该转换结果无法写入单个 CSV 文件",
                hint="CSV 输出需要非空的二维记录数据",
            )
        try:
            format_converter.json_to_csv(payload, str(output))
        except OSError as exc:
            return err(INTERNAL, f"{type(exc).__name__}: {exc}")
        except (TypeError, ValueError, AttributeError) as exc:
            return err(
                INVALID_ARGUMENT,
                f"该转换结果无法写入 CSV: {exc}",
                hint="CSV 输出需要结构一致的二维记录数据",
            )
        if not output.is_file():
            return err(
                INVALID_ARGUMENT,
                "该转换结果无法写入指定的 CSV 路径",
                hint="CSV 输出需要单一的表格数据",
            )
        return None

    value = payload.get(output_format) if isinstance(payload, dict) else None
    if not isinstance(value, str):
        return err(
            INVALID_ARGUMENT,
            f"该转换结果不包含可写入的 {output_format} 文本",
            hint=f"源文件需要能转换为 {output_format}",
        )
    try:
        output.write_text(value, encoding="utf-8")
    except OSError as exc:
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return None


def convert(args: dict, policy: Policy) -> ToolResult:
    source, failure = _resolve(args, policy, "path")
    if failure is not None:
        return failure
    output_format, failure = _parse_format(args.get("format", "json"))
    if failure is not None:
        return failure

    try:
        failure = _existing_file(source)
        if failure is not None:
            return failure
        payload = format_converter.convert(str(source), output_format, None)
    except ImportError as exc:
        return map_core_error({"error": str(exc)}, action="convert")
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if isinstance(payload, list):
        return items(payload, untrusted=True)
    return ok(payload, untrusted=True)


def convert_to_file(args: dict, policy: Policy) -> ToolResult:
    source, failure = _resolve(args, policy, "path")
    if failure is not None:
        return failure
    output_format, failure = _parse_format(args.get("format"))
    if failure is not None:
        return failure
    output, failure = _resolve(args, policy, "output_path", for_write=True)
    if failure is not None:
        return failure
    failure = _existing_file(source)
    if failure is not None:
        return failure

    call_args = {
        **args,
        "path": str(source),
        "format": output_format,
        "output_path": str(output),
    }

    def preview() -> dict:
        return {
            "path": str(source),
            "output_path": str(output),
            "format": output_format,
            "overwrite": output.exists(),
        }

    def execute() -> dict:
        try:
            payload = format_converter.convert(str(source), output_format, None)
        except ImportError as exc:
            raise_policy_error(map_core_error({"error": str(exc)}, action="convert_to_file"))
            raise
        failure = _write_payload(payload, output_format, output)
        if failure is not None:
            raise_policy_error(failure)
        try:
            size = output.stat().st_size
        except OSError as exc:
            raise_policy_error(err(INTERNAL, f"{type(exc).__name__}: {exc}"))
            raise
        return {"output_path": str(output), "format": output_format, "bytes": size}

    return preview_or_execute(
        "convert_to_file", call_args, policy, preview, execute, meta={"untrusted": True}
    )
