"""工具层：注册表与按需构建的进程级实例。

导入本包不会读取能力清单，也不会导入任何处理器模块；调用 :func:`get_registry`
时才加载并校验清单。
"""

from marvis.tools.registry import (
    ToolDefinition,
    ToolRegistry,
    annotations_for,
    build_group_schema,
    validate_args,
)

__all__ = [
    "ToolDefinition",
    "ToolRegistry",
    "annotations_for",
    "build_group_schema",
    "get_registry",
    "validate_args",
]

_REGISTRY: ToolRegistry | None = None


def get_registry() -> ToolRegistry:
    """返回进程级缓存的注册表，首次调用时加载清单。"""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = ToolRegistry.load()
    return _REGISTRY
