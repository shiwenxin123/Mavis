"""全工具冒烟：MCP 视图必须正好暴露清单里的 14 个工具，且每个安全动作都能被调用。

``marvis_web`` 需要真实网络，参数化用例刻意跳过；``create_server`` 内部用
``Policy.from_env()`` 构建策略，因此测试通过环境变量把允许根指向 ``tmp_path``。
"""

import json
import sys
from pathlib import Path

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.mcp.server import create_server

EXPECTED = {
    "marvis_search",
    "marvis_read",
    "marvis_analyze",
    "marvis_files",
    "marvis_convert",
    "marvis_ocr",
    "marvis_system",
    "marvis_security",
    "marvis_project",
    "marvis_web",
    "marvis_task",
    "marvis_workflow",
    "marvis_knowledge",
    "marvis_help",
}

SAFE_CALLS = [
    ("marvis_search", "search"),
    ("marvis_read", "file"),
    ("marvis_analyze", "analyze_polish"),
    ("marvis_files", "analyze"),
    ("marvis_convert", "convert"),
    ("marvis_project", "project_scan"),
    ("marvis_security", "sensitive_files"),
    ("marvis_task", "task_list"),
    ("marvis_workflow", "workflow_list"),
    ("marvis_knowledge", "knowledge_gallery"),
    ("marvis_help", "help"),
    ("marvis_system", "info"),
    ("marvis_ocr", "ocr_image"),
]

_ROOT_TOOLS = frozenset(
    {"marvis_search", "marvis_files", "marvis_project", "marvis_security", "marvis_knowledge"}
)
_PATH_TOOLS = frozenset({"marvis_read", "marvis_analyze", "marvis_convert", "marvis_ocr"})


def _arguments(name: str, action: str, root: Path, sample: Path) -> dict:
    if name in _ROOT_TOOLS:
        return {"action": action, "root": str(root)}
    if name in _PATH_TOOLS:
        return {"action": action, "path": str(sample)}
    return {"action": action}


def _expected_ok(name: str) -> bool | None:
    """``None`` 表示结果取决于宿主环境，只要求 ``isError`` 与 ``payload["ok"]`` 一致。"""
    # OCR 依赖 Tesseract，示例文本也不是图片，必然失败；任务列表仅 Windows 支持。
    if name == "marvis_ocr":
        return False
    if name == "marvis_system":
        # Windows 中文代码页下 PowerShell 输出可能无法按 UTF-8 解码。
        return None
    if name == "marvis_task":
        return sys.platform == "win32"
    return True


@pytest.mark.anyio
async def test_lists_exactly_14_tools():
    async with create_connected_server_and_client_session(create_server()) as client:
        result = await client.list_tools()
    assert {tool.name for tool in result.tools} == EXPECTED
    by_name = {tool.name: tool for tool in result.tools}
    assert by_name["marvis_search"].annotations.readOnlyHint is True
    assert by_name["marvis_files"].annotations.readOnlyHint is False
    assert by_name["marvis_web"].annotations.openWorldHint is True


@pytest.mark.anyio
@pytest.mark.parametrize("name,action", SAFE_CALLS, ids=[name for name, _ in SAFE_CALLS])
async def test_safe_action_returns_payload(name, action, tmp_path, monkeypatch):
    monkeypatch.setenv("MARVIS_ALLOWED_ROOTS", str(tmp_path))
    monkeypatch.setenv("MARVIS_WRITE_ROOTS", str(tmp_path))
    monkeypatch.delenv("MARVIS_ALLOW_EXEC", raising=False)

    sample = tmp_path / "sample.txt"
    sample.write_text("这是一段用于冒烟测试的示例文本。", encoding="utf-8")

    async with create_connected_server_and_client_session(create_server()) as client:
        result = await client.call_tool(name, _arguments(name, action, tmp_path, sample))

    assert result.content, f"{name}.{action} 没有返回任何内容"
    text = result.content[0].text
    assert text.strip(), f"{name}.{action} 返回了空文本"
    payload = json.loads(text)
    assert isinstance(payload, dict) and payload

    # 服务端契约：isError 必须与 payload["ok"] 相反；成功时结构化内容与文本一致。
    assert result.isError is (not payload["ok"]), payload
    if payload["ok"]:
        assert result.structuredContent == payload
    else:
        assert result.structuredContent is None
    expected_ok = _expected_ok(name)
    if expected_ok is not None:
        assert payload["ok"] is expected_ok, payload
