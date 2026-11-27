"""
Marvis MCP Server — 标准 MCP (Model Context Protocol) 服务器。

启动: python -m marvis.mcp.server  或  marvis-mcp
支持任意 MCP 客户端：Claude Desktop, Cursor, Windsurf, GitHub Copilot, Codex 等。

工具视图完全由能力清单驱动：``ToolRegistry.mcp_tools()`` 决定暴露哪些工具，
``ToolRegistry.call()`` 是唯一的调用入口。
"""

import asyncio
import json

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations

from marvis.tools import ToolRegistry, get_registry
from marvis.version import __version__

SERVER_NAME = "marvis"


def _json_native(payload: object) -> object:
    """把处理器可能返回的 Path、集合或数据类等转换成纯 JSON 值。"""
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))


def create_server(registry: ToolRegistry | None = None) -> Server:
    """创建并配置 MCP Server 实例；默认使用进程级缓存的注册表。"""
    registry = registry if registry is not None else get_registry()
    server = Server(SERVER_NAME, version=__version__)

    @server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        """列出能力清单中的全部工具"""
        return [
            Tool(
                name=definition.name,
                description=definition.description,
                inputSchema=definition.input_schema,
                annotations=ToolAnnotations(**definition.annotations),
            )
            for definition in registry.mcp_tools()
        ]

    # 参数校验统一交给 registry.call，确保拒绝也走 {"ok": false, ...} 信封。
    @server.call_tool(validate_input=False)
    async def handle_call_tool(name: str, arguments: dict | None):
        """执行工具调用；结构化内容经 JSON 往返，保证只含 JSON 原生类型。"""
        result = registry.call(name, arguments or {})
        payload = _json_native(result.to_dict())
        text = json.dumps(payload, ensure_ascii=False)
        if result.ok:
            return [TextContent(type="text", text=text)], payload
        return CallToolResult(content=[TextContent(type="text", text=text)], isError=True)

    return server


async def main() -> None:
    """启动 MCP 服务器（stdio 模式）"""
    server = create_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def run() -> None:
    """同步入口"""
    asyncio.run(main())


if __name__ == "__main__":
    run()
