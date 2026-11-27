"""工具处理器共享辅助：核心层错误映射与统一文本读取。"""

from pathlib import Path

from marvis.contracts import DEPENDENCY_MISSING, INTERNAL, INVALID_ARGUMENT, ToolResult, err
from marvis.core import doc_analyzer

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
