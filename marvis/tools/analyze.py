"""``marvis_analyze`` 处理器：合同审查、数据分析、图表生成与文案润色。

路径参数一律先经策略层校验；核心层返回 ``{"error": ...}`` 时走
:func:`marvis.tools.common.map_core_error`，处理器本身不抛出异常。
"""

from pathlib import Path

from marvis.contracts import (
    DEPENDENCY_MISSING,
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    ToolResult,
    err,
    ok,
)
from marvis.core import doc_analyzer
from marvis.policy import Policy, PolicyError
from marvis.tools.common import map_core_error

_CHART_TYPES = frozenset({"line", "bar", "hist", "pie", "scatter", "auto"})
_DEFAULT_CHART_TYPE = "auto"


def _resolve_path(
    args: dict, policy: Policy, *, name: str = "path", for_write: bool = False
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


def _read_text(resolved: Path) -> tuple[str | None, ToolResult | None]:
    """读取文本；``(内容, 错误结果)`` 恰好一个为 ``None``。"""
    try:
        if not resolved.is_file():
            return None, err(
                NOT_FOUND,
                f"文件不存在: {resolved}",
                hint="确认路径指向一个已存在的文件",
            )
        before = set(doc_analyzer._MISSING)
        content = doc_analyzer.read_file(str(resolved))
    except Exception as exc:  # 处理器不允许异常逃逸
        return None, err(INTERNAL, f"{type(exc).__name__}: {exc}")

    if content is None:
        if set(doc_analyzer._MISSING) != before:
            hint = "；".join(sorted(set(doc_analyzer._MISSING.values())))
            return None, err(
                DEPENDENCY_MISSING,
                "读取该文件需要未安装的可选依赖",
                hint=hint,
            )
        return None, err(
            INTERNAL,
            f"无法读取文件内容: {resolved}",
            hint="确认文件非空、未超过读取上限且格式受支持",
        )
    return content, None


def analyze_contract(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_path(args, policy)
    if failure is not None:
        return failure
    content, failure = _read_text(resolved)
    if failure is not None:
        return failure

    try:
        result = doc_analyzer.contract_review(content)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if isinstance(result, dict) and result.get("error"):
        return map_core_error(result, action="analyze_contract")
    return ok(result, untrusted=True)


def analyze_polish(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_path(args, policy)
    if failure is not None:
        return failure
    content, failure = _read_text(resolved)
    if failure is not None:
        return failure

    try:
        result = doc_analyzer.polish_text(content)
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if isinstance(result, dict) and result.get("error"):
        return map_core_error(result, action="analyze_polish")
    return ok(result, untrusted=True)


def analyze_data(args: dict, policy: Policy) -> ToolResult:
    resolved, failure = _resolve_path(args, policy)
    if failure is not None:
        return failure

    try:
        if not resolved.is_file():
            return err(
                NOT_FOUND,
                f"文件不存在: {resolved}",
                hint="确认路径指向一个已存在的文件",
            )
        result = doc_analyzer.data_analysis(str(resolved))
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    if isinstance(result, dict) and result.get("error"):
        return map_core_error(result, action="analyze_data")
    return ok(result)


def analyze_chart(args: dict, policy: Policy) -> ToolResult:
    resolved_in, failure = _resolve_path(args, policy)
    if failure is not None:
        return failure

    try:
        policy.require_write()
    except PolicyError as exc:
        return err(exc.code, exc.message, hint=exc.hint)

    resolved_out, failure = _resolve_path(args, policy, name="output_path", for_write=True)
    if failure is not None:
        return failure

    chart_type = args.get("chart_type", _DEFAULT_CHART_TYPE)
    if not isinstance(chart_type, str) or chart_type not in _CHART_TYPES:
        return err(
            INVALID_ARGUMENT,
            f"不支持的 chart_type: {chart_type!r}",
            hint=f"可用类型: {', '.join(sorted(_CHART_TYPES))}",
        )

    columns = args.get("columns", [])
    if not isinstance(columns, list) or not all(isinstance(item, str) for item in columns):
        return err(
            INVALID_ARGUMENT,
            "columns 必须是字符串数组",
            hint="传入数值列名列表，空数组表示自动选择",
        )

    try:
        if not resolved_in.is_file():
            return err(
                NOT_FOUND,
                f"文件不存在: {resolved_in}",
                hint="确认路径指向一个已存在的文件",
            )
        result = doc_analyzer.generate_chart(
            str(resolved_in), chart_type, str(resolved_out), columns
        )
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    if isinstance(result, dict) and result.get("error"):
        return map_core_error(result, action="analyze_chart")
    if not isinstance(result, dict):
        return err(INTERNAL, "图表生成返回了非预期的结果")
    return ok({"chart_path": result.get("chart_path"), "chart_type": result.get("chart_type")})
