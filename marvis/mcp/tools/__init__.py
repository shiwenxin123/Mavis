"""MCP 工具兼容门面。

真正的工具定义与分发位于 :mod:`marvis.tools.registry`，由能力清单驱动。
本模块只为仍然导入 ``marvis.mcp.tools`` 的外部调用方保留旧入口：
``ALL_TOOLS`` 从注册表派生，``execute_tool`` 直接转发给注册表。
旧工具名已没有处理器，调用时会自然返回 ``UNKNOWN_TOOL``。
"""

import json

from marvis.tools.registry import ToolRegistry

_registry = ToolRegistry.load()

ALL_TOOLS: list[dict] = [
    {
        "name": definition.name,
        "description": definition.description,
        "inputSchema": definition.input_schema,
    }
    for definition in _registry.mcp_tools()
]


def execute_tool(name: str, arguments: dict) -> str:
    """执行一次工具调用，返回统一结果契约的 JSON 字符串。"""
    result = _registry.call(name, arguments or {})
    return json.dumps(result.to_dict(), ensure_ascii=False, default=str)
