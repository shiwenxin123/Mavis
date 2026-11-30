"""全工具冒烟：MCP 视图必须正好暴露清单里的 14 个工具，且每个安全动作都能被调用。

``marvis_web`` 需要真实网络，参数化用例刻意跳过；``registry.call`` 内部用
``Policy.from_env()`` 构建策略，因此测试通过环境变量把允许根指向 ``tmp_path``。
任务与工作流的存储目录也重定向到 ``tmp_path``，测试不触碰真实用户目录。
"""

import json
import sys
from pathlib import Path

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.contracts import ToolResult
from marvis.mcp.server import create_server
from marvis.tools import ToolDefinition, ToolRegistry, build_group_schema, get_registry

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


class _StubRegistry:
    """最小注册表替身：验证服务器把 ``ok=True`` 的数据原样透传。"""

    def __init__(self, result: ToolResult) -> None:
        self._result = result

    def mcp_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="marvis_stub",
                description="测试用工具",
                input_schema={
                    "type": "object",
                    "required": ["action"],
                    "properties": {"action": {"type": "string"}},
                },
                annotations={
                    "title": "测试",
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            )
        ]

    def call(self, name: str, arguments: dict, policy=None) -> ToolResult:
        return self._result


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
        # Windows 已由 shell 层的 UTF-8 前导修复；其它平台的结果仍取决于宿主环境。
        return True if sys.platform == "win32" else None
    if name == "marvis_task":
        return sys.platform == "win32"
    return True


def _snapshot(path: Path) -> tuple[str, ...] | None:
    """递归记录目录内的相对路径（文件与目录），目录不存在时返回 ``None``。"""
    if not path.is_dir():
        return None
    return tuple(sorted(str(entry.relative_to(path)) for entry in path.rglob("*")))


@pytest.fixture
def isolated_stores(tmp_path, monkeypatch):
    """把任务/工作流存储重定向到 ``tmp_path``，避免测试写真实用户目录。"""
    from marvis.core import task_scheduler, workflow

    tasks_dir = tmp_path / "tasks"
    workflows_dir = tmp_path / "workflows"
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tasks_dir))
    monkeypatch.setattr(workflow, "_workflow_dir", lambda: str(workflows_dir))
    return tasks_dir, workflows_dir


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
async def test_advertised_schemas_match_registry():
    registry = get_registry()
    async with create_connected_server_and_client_session(create_server(registry)) as client:
        result = await client.list_tools()
    by_name = {tool.name: tool for tool in result.tools}

    for definition in registry.mcp_tools():
        tool = by_name[definition.name]
        group = registry.group(definition.name)
        assert group is not None
        assert tool.inputSchema == build_group_schema(group)
        assert tool.inputSchema["required"] == ["action"]
        assert tool.inputSchema["properties"]["action"]["enum"] == [
            action.id for action in group.actions
        ]
        merged = {
            name
            for action in group.actions
            for name in action.input_schema.get("properties", {})
            if name != "action"
        }
        assert set(tool.inputSchema["properties"]) - {"action"} == merged
        for field, value in definition.annotations.items():
            assert getattr(tool.annotations, field) == value

    # 只读组：title 与幂等注解。
    search = by_name["marvis_search"].annotations
    assert search.title == "文件搜索"
    assert search.idempotentHint is True
    assert search.readOnlyHint is True
    # 清单里没有“全部动作均为 destructive”的组；含 destructive 动作的组在
    # "全部 destructive 才为 True" 规则下应为 False。
    task = by_name["marvis_task"].annotations
    assert task.destructiveHint is False


@pytest.mark.anyio
async def test_schema_invalid_arguments_use_error_envelope():
    async with create_connected_server_and_client_session(create_server()) as client:
        response = await client.call_tool("marvis_help", {"action": "nope"})

    assert response.isError is True
    payload = json.loads(response.content[0].text)
    assert payload["ok"] is False
    assert payload["error"]["code"] == "INVALID_ARGUMENT"


@pytest.mark.anyio
async def test_explicit_registry_is_honored():
    empty = ToolRegistry([])
    async with create_connected_server_and_client_session(create_server(empty)) as client:
        listed = await client.list_tools()
    assert listed.tools == []

    async with create_connected_server_and_client_session(create_server()) as client:
        default = await client.list_tools()
    assert {tool.name for tool in default.tools} == EXPECTED


@pytest.mark.anyio
async def test_failed_command_stays_non_error():
    result = ToolResult(ok=True, data={"status": "failed", "error": "exit code 1"})
    server = create_server(_StubRegistry(result))
    async with create_connected_server_and_client_session(server) as client:
        response = await client.call_tool("marvis_stub", {"action": "run"})

    assert response.isError is False
    payload = json.loads(response.content[0].text)
    assert payload["ok"] is True
    assert payload["data"] == {"status": "failed", "error": "exit code 1"}
    assert response.structuredContent == payload


@pytest.mark.anyio
@pytest.mark.parametrize("name,action", SAFE_CALLS, ids=[name for name, _ in SAFE_CALLS])
async def test_safe_action_returns_payload(name, action, tmp_path, monkeypatch, isolated_stores):
    monkeypatch.setenv("MARVIS_ALLOWED_ROOTS", str(tmp_path))
    monkeypatch.setenv("MARVIS_WRITE_ROOTS", str(tmp_path))
    monkeypatch.delenv("MARVIS_ALLOW_EXEC", raising=False)

    sample = tmp_path / "sample.txt"
    sample.write_text("这是一段用于冒烟测试的示例文本。", encoding="utf-8")

    real_store = Path.home() / ".marvis"
    before = _snapshot(real_store)
    async with create_connected_server_and_client_session(create_server()) as client:
        result = await client.call_tool(name, _arguments(name, action, tmp_path, sample))
    assert _snapshot(real_store) == before, "测试不应写入真实用户目录"

    tasks_dir, workflows_dir = isolated_stores
    # task_list 仅 Windows 会进入处理器，其它平台在策略层就被拒绝，目录不会创建。
    if name == "marvis_task" and sys.platform == "win32":
        assert tasks_dir.is_dir()
    if name == "marvis_workflow":
        assert workflows_dir.is_dir()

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
