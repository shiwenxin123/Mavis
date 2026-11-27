"""工具处理器共享辅助：把核心层返回的错误文本映射成结构化工具错误。"""

from marvis.contracts import DEPENDENCY_MISSING, INTERNAL, INVALID_ARGUMENT, ToolResult, err

_DEPENDENCY_MARKERS = ("pip install", "需要 ", "缺少依赖", "Tesseract")
_UNSUPPORTED_PREFIXES = ("仅支持", "不支持", "无法")
_INSTALL_COMMAND_MARKERS = ("pip install", "winget install")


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
