"""旧 MCP 门面测试：``ALL_TOOLS`` 严格等于注册表投影，旧工具名落入 UNKNOWN_TOOL。"""

import json

from marvis.mcp.tools import ALL_TOOLS, execute_tool
from marvis.tools.registry import ToolRegistry


def test_unknown_legacy_name_returns_unknown_tool():
    payload = json.loads(execute_tool("search_files", {}))
    assert payload["ok"] is False
    assert payload["error"]["code"] == "UNKNOWN_TOOL"


def test_help_tool_still_works_through_facade():
    payload = json.loads(execute_tool("marvis_help", {"action": "help"}))
    assert payload["ok"] is True
    assert payload["data"]["groups"]


def test_all_tools_are_derived_from_registry():
    definitions = ToolRegistry.load().mcp_tools()
    expected = [
        {
            "name": definition.name,
            "description": definition.description,
            "inputSchema": definition.input_schema,
        }
        for definition in definitions
    ]
    assert ALL_TOOLS == expected
    assert len(ALL_TOOLS) == 14

    help_tool = next(tool for tool in ALL_TOOLS if tool["name"] == "marvis_help")
    assert help_tool["inputSchema"]["required"] == ["action"]
    assert set(help_tool["inputSchema"]["properties"]) == {"action"}
