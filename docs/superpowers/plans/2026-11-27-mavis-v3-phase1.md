# Mavis v3 多 Agent 能力平台 — 第一阶段实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 MCP 运行时，用单一 JSON 能力清单驱动 14 个 `marvis_*` 工具，并建立可测试的契约、策略与安全边界。

**Architecture:** 领域层 `marvis/core/*` 保持不变并返回自然类型；新增 `contracts.py`（统一结果）、`policy.py`（路径/平台/确认/执行门控）、`capabilities/`（JSON 清单 + 校验）、`tools/`（handler + 注册表）。`marvis/mcp/server.py` 变成薄适配层，从注册表生成 `tools/list` 并分派 `tools/call`。

**Tech Stack:** Python 3.11+、stdlib（`json`、`dataclasses`、`hmac`、`urllib`、`importlib`）、`mcp>=1.30,<2`、pytest + anyio、ruff。

**Spec:** `docs/superpowers/specs/2026-11-27-multi-agent-capability-platform-design.md`

## Global Constraints

- Python `>=3.11`（3.10 已于 2026-10 EOL；`tomllib` 自 3.11 起可用）。
- MCP SDK：`mcp>=1.30,<2`；2.x 的低层 API 不同，不要升级。
- 核心运行时零第三方依赖；`mcp` 只在 `[mcp]` extra，测试工具在 `[dev]`。
- 所有工具 handler 签名固定：`(args: dict, policy: Policy) -> ToolResult`；禁止把异常抛到协议层。
- 所有列表结果形状固定：`{"items": list, "count": int, "truncated": bool}`。
- 工具路径禁止 `shell=True`；PowerShell 用户值只能通过环境变量或临时 JSON 文件传入，禁止字符串插值。
- 路径默认允许根：当前工作目录 + `$HOME`；写根：当前工作目录；可用 `MARVIS_ALLOWED_ROOTS` / `MARVIS_WRITE_ROOTS` 覆盖。
- 写/破坏性操作默认 `dry_run=true`；执行需一次性 `confirm_token`；`system clean/repair`、`task run/delete`、`workflow run` 另需 `MARVIS_ALLOW_EXEC=1`。
- Windows 与 Linux 都必须能导入、列出工具、执行只读工具；平台不支持时返回 `UNSUPPORTED_PLATFORM`。
- 中文文档与提示，英文标识符与文件名。
- 每个任务结束前运行 `python -m pytest -q` 与 `python -m ruff check marvis tests`，全绿才提交。

## Review Focus

以下五类输入/失败模式最可能伤害真实用户，每个都在对应任务中有断言：

1. **恶意路径**：`..\..\Windows\System32\config`、UNC `\\server\share`、Windows 设备路径、指向外部的 symlink/junction——必须拒绝，不能被 `resolve()` 归一化后放行。
2. **恶意 URL**：含 `'`、CRLF、`file://`、`http://127.0.0.1`、重定向到私网——必须拒绝，且绝不进入任何 shell。
3. **未确认的写操作**：`dry_run=false` 但无 token、token 被篡改、token 重放——磁盘必须零改动。
4. **混合风险组**：`marvis_system` 的 `info` 不能被要求破坏性确认，`repair` 不能绕过确认与 exec 门控；`clean` 只扫描不删除，不得被标成破坏性。
5. **缺失可选依赖**：无 tesseract、无 pdfplumber、无 matplotlib——返回 `DEPENDENCY_MISSING`，服务器不崩溃、其他工具仍可用。

---

## 文件结构

**新增**

```
marvis/
├── version.py                     # 唯一版本源
├── contracts.py                   # ToolResult / ToolError / ok / err / items
├── policy.py                      # Policy / PolicyError / 路径与确认
├── capabilities/
│   ├── __init__.py                # load_manifest / ManifestError
│   ├── manifest.py                # 数据类 + 校验 + 加载
│   └── tools/
│       ├── base.json              # search / read / analyze / files / convert / ocr / knowledge
│       ├── system.json            # system / security / project
│       └── automation.json        # web / task / workflow / help
├── tools/
│   ├── __init__.py                # registry 单例 + 导出
│   ├── registry.py                # ToolRegistry / 组 schema / 注解 / 分派
│   ├── common.py                  # preview_or_execute 共享辅助
│   ├── search.py  read.py  analyze.py  files.py  convert.py  ocr.py
│   ├── system.py  security.py  project.py  web.py  task.py  workflow.py
│   ├── knowledge.py  help.py
└── utils/
    └── redact.py                  # 密钥脱敏
tests/
├── conftest.py                    # anyio_backend
├── fixtures/                      # sample.txt / sample.csv / sample.png / clean_project/
├── unit/
│   ├── test_version.py  test_contracts.py  test_policy.py  test_manifest.py
│   ├── test_registry.py  test_redact.py
│   └── tools/                     # 每个工具组一个测试文件
├── mcp/
│   ├── test_server_smoke.py
│   └── test_all_tools.py
├── cli/
│   └── test_cli.py
└── security/
    ├── test_paths.py  test_injection.py  test_confirm.py
```

**修改**

- `marvis/mcp/server.py`：薄服务器，从 registry 生成工具。
- `marvis/mcp/tools/__init__.py`：789 行改为 ~40 行兼容门面。
- `marvis/cli.py`：删除重复 `_output`，补 `workflow create/delete`。
- `marvis/core/system_manager.py`、`task_scheduler.py`、`web_monitor.py`：消除注入、URL 改为 urllib。
- `marvis/utils/shell.py`：新增 `run_powershell_env`。
- `pyproject.toml`：版本动态化、Python 下限、extras、ruff/pytest 配置。
- `marvis/__init__.py`：从 `version.py` 导出 `__version__`。

---

### Task 1: 项目基线与开发环境

**Files:**
- Create: `marvis/version.py`
- Modify: `marvis/__init__.py`, `pyproject.toml`
- Create: `tests/conftest.py`, `tests/unit/test_version.py`

**Interfaces:**
- Produces: `marvis.__version__ == "3.0.0"`；`python -m pytest` 可运行；`ruff` 可运行。

- [ ] **Step 1: 写失败测试 `tests/unit/test_version.py`**

```python
import marvis

def test_version_is_v3():
    assert marvis.__version__ == "3.0.0"

def test_core_still_importable():
    import marvis.core
    assert marvis.core.search  # 现有 API 未被破坏
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/unit/test_version.py -v`
Expected: FAIL，`marvis.__version__` 为 `2.0.0`

- [ ] **Step 3: 创建 `marvis/version.py` 并接入**

```python
__version__ = "3.0.0"
```

`marvis/__init__.py` 改为 `from marvis.version import __version__`，删除硬编码字符串。

`pyproject.toml`：
- `requires-python = ">=3.11"`，classifiers 改为 3.11/3.12/3.13。
- `[project]` 增加 `dynamic = ["version"]`，删除 `version = "2.0.0"`。
- 增加 `[tool.setuptools.dynamic] version = {attr = "marvis.version.__version__"}`。
- `[project.optional-dependencies]` 增加：
  ```toml
  dev = ["pytest>=8", "anyio>=4", "ruff>=0.6"]
  ```
  并把 `mcp = ["mcp>=1.30,<2"]`。
- 增加 `[tool.pytest.ini_options] testpaths = ["tests"]`。
- 增加 `[tool.ruff] line-length = 100`、`target-version = "py311"`、`[tool.ruff.lint] select = ["E9", "F"]`（第一阶段只拦语法错误与未定义名；完整规则在第三阶段收紧，避免改到未触碰的旧代码）。

`tests/conftest.py`：

```python
import pytest

@pytest.fixture
def anyio_backend():
    return "asyncio"
```

- [ ] **Step 4: 重新安装 editable 并验证**

Run:
```powershell
python -m pip install -e "E:\Desktop\vibe coding\Mavis[mcp,dev]"
python -c "import marvis; print(marvis.__file__, marvis.__version__)"
```
Expected: `marvis.__file__` 指向 `E:\Desktop\vibe coding\Mavis`，版本 `3.0.0`。（`marvis.mcp` 此时仍会因 Task 2 的缺陷失败，先不要导入。）

- [ ] **Step 5: 运行测试与 lint**

Run: `python -m pytest tests/unit/test_version.py -v; python -m ruff check marvis`
Expected: 2 passed；ruff 无错误

- [ ] **Step 6: 提交**

```bash
git add marvis/version.py marvis/__init__.py pyproject.toml tests/
git commit -m "chore: add v3 version source and dev tooling

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: 修复 MCP 运行时（阶段 0 验收）

**Files:**
- Modify: `marvis/mcp/server.py`, `pyproject.toml`
- Create: `tests/mcp/test_server_smoke.py`

**Interfaces:**
- Produces: `create_server() -> mcp.server.Server`；`run() -> None`；console entry `marvis-mcp` 可用。
- Consumes: 现有 `marvis.mcp.tools.ALL_TOOLS` / `execute_tool`（Task 13 再换成 registry）。

- [ ] **Step 1: 写失败测试 `tests/mcp/test_server_smoke.py`**

```python
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.mcp.server import create_server

@pytest.mark.anyio
async def test_server_lists_existing_tools():
    server = create_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.list_tools()
    names = {tool.name for tool in result.tools}
    assert "search_files" in names
    assert len(names) >= 30
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/mcp/test_server_smoke.py -v`
Expected: FAIL，`IndentationError` 或 `create_server` 不存在

- [ ] **Step 3: 重写 `marvis/mcp/server.py`**

要求：
- `create_server() -> Server`：创建 `Server("marvis", version=__version__)`。
- `@server.list_tools()` 返回 `list[types.Tool]`，由 `ALL_TOOLS` 转换。
- `@server.call_tool()` 调用 `execute_tool(name, arguments or {})`，返回 `[types.TextContent(type="text", text=result_str)]`。
- `async def main()` 使用 `stdio_server()`；`def run()` 调用 `asyncio.run(main())`。
- 不要保留缩进错误；不要在模块顶层创建未使用的 server。

`pyproject.toml` 入口改为：

```toml
marvis-mcp = "marvis.mcp.server:run"
```

- [ ] **Step 4: 运行测试与真实进程冒烟**

Run:
```powershell
python -m pytest tests/mcp/test_server_smoke.py -v
python -c "import marvis.mcp.server; print('import ok')"
```
Expected: PASS；`import ok`

- [ ] **Step 5: 用 SDK 客户端启动真实子进程验证 stdio**

创建一个临时脚本（不要提交），用 `mcp.client.stdio.stdio_client` 启动 `[sys.executable, "-m", "marvis.mcp.server"]`，完成 `initialize` 与 `list_tools`，打印工具数量。Expected: 退出码 0，工具数 ≥ 30。

- [ ] **Step 6: 提交**

```bash
git add marvis/mcp/server.py pyproject.toml tests/mcp/test_server_smoke.py
git commit -m "fix: repair MCP server entry point and stdio runtime

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 统一结果契约

**Files:**
- Create: `marvis/contracts.py`, `tests/unit/test_contracts.py`

**Interfaces:**
- Produces:
  - `ToolError(code: str, message: str, hint: str | None = None, retryable: bool = False)`，方法 `to_dict() -> dict`
  - `ToolResult(ok: bool, data=None, error: ToolError | None = None, meta: dict = {})`，方法 `to_dict() -> dict`
  - `ok(data=None, **meta) -> ToolResult`
  - `err(code, message, hint=None, retryable=False, **meta) -> ToolResult`
  - `items(values, truncated=False, **meta) -> ToolResult`，data 固定为 `{"items", "count", "truncated"}`

- [ ] **Step 1: 写失败测试 `tests/unit/test_contracts.py`**

```python
from marvis.contracts import ToolError, err, items, ok

def test_ok_shape():
    r = ok({"x": 1}, count=1)
    assert r.ok is True and r.error is None
    assert r.to_dict() == {"ok": True, "data": {"x": 1}, "error": None, "meta": {"count": 1}}

def test_err_shape():
    r = err("INVALID_ARGUMENT", "bad root", hint="check root")
    d = r.to_dict()
    assert d["ok"] is False
    assert d["error"] == {
        "code": "INVALID_ARGUMENT", "message": "bad root",
        "hint": "check root", "retryable": False,
    }

def test_items_contract():
    r = items([1, 2], truncated=True, limit=2)
    assert r.data == {"items": [1, 2], "count": 2, "truncated": True}
    assert r.meta == {"limit": 2}
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/test_contracts.py -v`
Expected: FAIL，`ModuleNotFoundError: marvis.contracts`

- [ ] **Step 3: 实现 `marvis/contracts.py`**

用 `dataclasses`；`to_dict()` 必须返回可 JSON 序列化的纯 dict；`meta` 使用 `field(default_factory=dict)`。错误码常量：

```python
INVALID_ARGUMENT = "INVALID_ARGUMENT"
NOT_FOUND = "NOT_FOUND"
PERMISSION_DENIED = "PERMISSION_DENIED"
POLICY_DENIED = "POLICY_DENIED"
UNSUPPORTED_PLATFORM = "UNSUPPORTED_PLATFORM"
DEPENDENCY_MISSING = "DEPENDENCY_MISSING"
TIMEOUT = "TIMEOUT"
INTERNAL = "INTERNAL"
UNKNOWN_TOOL = "UNKNOWN_TOOL"
```

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/test_contracts.py -v`
Expected: 3 passed

- [ ] **Step 5: 提交**

```bash
git add marvis/contracts.py tests/unit/test_contracts.py
git commit -m "feat: add unified tool result contract

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: 策略层（路径、平台、确认令牌、门控）

**Files:**
- Create: `marvis/policy.py`, `tests/unit/test_policy.py`

**Interfaces:**
- Produces:
  - `PolicyError(Exception)`，属性 `code`、`message`、`hint`
  - `Policy.from_env(cwd: str | None = None, allowed_roots: tuple[Path, ...] | None = None, write_roots: tuple[Path, ...] | None = None) -> Policy`
  - `policy.resolve_path(path: str, *, for_write: bool = False) -> pathlib.Path`
  - `policy.check_platform(platforms: tuple[str, ...]) -> None`
  - `policy.require_write() / require_exec() / require_network() -> None`
  - `policy.make_confirm_token(action_id: str, plan: dict) -> str`
  - `policy.consume_confirm_token(action_id: str, plan: dict, token: str) -> None`（成功返回 None，失败抛 `PolicyError(POLICY_DENIED)`）

- [ ] **Step 1: 写失败测试 `tests/unit/test_policy.py`**

必须覆盖：

```python
from pathlib import Path
import pytest
from marvis.policy import Policy, PolicyError

def test_rejects_traversal_outside_roots(tmp_path):
    root = tmp_path / "workspace"; root.mkdir()
    p = Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(root / ".." / ".." / "Windows" / "System32"))
    assert e.value.code == "POLICY_DENIED"

def test_allows_path_inside_root(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    assert p.resolve_path(str(tmp_path / "a.txt")) == (tmp_path / "a.txt").resolve()

def test_write_root_enforced(tmp_path):
    read_root = tmp_path / "read"; write_root = tmp_path / "write"
    read_root.mkdir(); write_root.mkdir()
    p = Policy.from_env(cwd=str(write_root), allowed_roots=(read_root, write_root), write_roots=(write_root,))
    p.resolve_path(str(read_root / "x"))          # 读允许
    with pytest.raises(PolicyError):
        p.resolve_path(str(read_root / "x"), for_write=True)

def test_platform_denied(monkeypatch):
    p = Policy.from_env()
    with pytest.raises(PolicyError) as e:
        p.check_platform(("plan9",))
    assert e.value.code == "UNSUPPORTED_PLATFORM"

def test_confirm_token_roundtrip_and_one_time(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename", "root": str(tmp_path)}
    token = p.make_confirm_token("rename", plan)
    p.consume_confirm_token("rename", plan, token)
    with pytest.raises(PolicyError):
        p.consume_confirm_token("rename", plan, token)   # 重放

def test_confirm_token_rejects_tampered_plan(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename", "pattern": "lowercase"}
    token = p.make_confirm_token("rename", plan)
    with pytest.raises(PolicyError):
        p.consume_confirm_token("rename", {"action": "rename", "pattern": "clean"}, token)
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/test_policy.py -v`
Expected: FAIL，模块不存在

- [ ] **Step 3: 实现 `marvis/policy.py`**

要求：
- `from_env` 读取 `MARVIS_ALLOWED_ROOTS`、`MARVIS_WRITE_ROOTS`（`os.pathsep` 分隔）、`MARVIS_ALLOW_WRITE`、`MARVIS_ALLOW_EXEC`、`MARVIS_ALLOW_NETWORK`、`MARVIS_MODE`；显式传入的 `allowed_roots`/`write_roots` 优先于环境变量；默认读根 = `[cwd, Path.home()]`，写根 = `[cwd]`；`allow_exec`/`allow_network` 默认 `False`/`True`。
- `resolve_path`：`Path(path).expanduser().resolve()`；用 `os.path.normcase` + `os.path.commonpath` 判断是否在任一允许根内；`for_write=True` 时还要在写根内。
- Windows 上拒绝 UNC（`\\server\...`）与设备路径（`\\?\`、`\\.\`）；拒绝空路径。
- 平台名用 `sys.platform` 映射：`win32 -> windows`、`linux -> linux`、`darwin -> darwin`。
- 令牌：模块级 `secrets.token_bytes(32)` 密钥、`threading.Lock`、`_USED_TOKENS: set[str]`；格式 `v1.<expiry_epoch>.<nonce>.<hmac_hex>`；HMAC 输入为 `action_id + "\n" + expiry + "\n" + nonce + "\n" + json.dumps(plan, sort_keys=True, ensure_ascii=False)`；`consume` 校验签名、过期、未使用，然后加入已用集合。
- 失败一律抛 `PolicyError`，不要在 policy 里构造 `ToolResult`。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/test_policy.py -v`
Expected: 6 passed

- [ ] **Step 5: 提交**

```bash
git add marvis/policy.py tests/unit/test_policy.py
git commit -m "feat: add path, platform and confirm-token policy

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: 能力清单加载与校验

**Files:**
- Create: `marvis/capabilities/__init__.py`, `marvis/capabilities/manifest.py`
- Create: `marvis/capabilities/tools/base.json`（先只放 `search` 组，Task 7-12 逐步补齐）
- Create: `tests/unit/test_manifest.py`

**Interfaces:**
- Produces:
  - `ManifestError(ValueError)`
  - `ActionSpec(id, title, summary, risk, platforms, handler, requires, examples, input_schema)`
  - `GroupSpec(group, mcp_name, title, summary, actions)`
  - `load_manifest(path: Path | None = None) -> tuple[GroupSpec, ...]`
  - `validate_manifest(groups) -> list[str]`

- [ ] **Step 1: 写失败测试 `tests/unit/test_manifest.py`**

```python
import json
import pytest
from marvis.capabilities import ManifestError, load_manifest

def test_loads_search_group():
    groups = load_manifest()
    by_name = {g.group: g for g in groups}
    assert "search" in by_name
    g = by_name["search"]
    assert g.mcp_name == "marvis_search"
    assert g.actions[0].risk == "read"
    assert g.actions[0].input_schema["required"] == ["action", "root"]

def test_rejects_duplicate_mcp_name(tmp_path):
    data = {"version": 3, "groups": [
        {"group": "a", "mcp_name": "marvis_x", "title": "A", "summary": "a", "actions": []},
        {"group": "b", "mcp_name": "marvis_x", "title": "B", "summary": "b", "actions": []},
    ]}
    p = tmp_path / "m.json"; p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ManifestError, match="mcp_name"):
        load_manifest(p)

def test_rejects_bad_risk(tmp_path):
    data = {"version": 3, "groups": [{
        "group": "a", "mcp_name": "marvis_a", "title": "A", "summary": "a",
        "actions": [{"id": "x", "title": "X", "risk": "superuser",
                     "platforms": ["linux"], "handler": "marvis.tools.help:help",
                     "input_schema": {"type": "object", "properties": {"action": {"const": "x"}}, "required": ["action"]}}],
    }]}
    p = tmp_path / "m.json"; p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ManifestError, match="risk"):
        load_manifest(p)
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/test_manifest.py -v`
Expected: FAIL，模块/清单不存在

- [ ] **Step 3: 实现加载器与首个清单**

`manifest.py` 用 `dataclasses(frozen=True)`；`load_manifest` 读取 `capabilities/tools/*.json`（`path` 为单个文件时只读该文件），合并后调用 `validate_manifest`，有错误则抛 `ManifestError("\n".join(errors))`。

`validate_manifest` 至少检查：
- `version == 3`；`group`、`mcp_name` 唯一；`action.id` 全局唯一。
- `mcp_name` 匹配 `^marvis_[A-Za-z0-9_.-]{1,57}$`。
- `risk ∈ {read, write, exec, network, destructive}`。
- `platforms` 非空且 ⊆ `{windows, linux, darwin}`。
- `handler` 形如 `module:function`。
- `input_schema.type == "object"`；`properties.action.const == action.id`；`required` 含 `action`。
- 每个 property 有非空 `description`；每个 `enum` 有 `default`。

`capabilities/tools/base.json` 先写 `search` 组（`marvis_search`，action `search`，参数 `root/keyword/ext/limit/mode/pattern/min_size_mb/max_size_mb/days`），handler 为 `marvis.tools.search:search`。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/test_manifest.py -v`
Expected: 3 passed

- [ ] **Step 5: 提交**

```bash
git add marvis/capabilities tests/unit/test_manifest.py
git commit -m "feat: add validated capability manifest

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: 工具注册表

**Files:**
- Create: `marvis/tools/__init__.py`, `marvis/tools/registry.py`
- Create: `tests/unit/test_registry.py`

**Interfaces:**
- Produces:
  - `ToolDefinition(name, description, input_schema, annotations)`
  - `ToolRegistry.load() -> ToolRegistry`
  - `registry.mcp_tools() -> list[ToolDefinition]`
  - `registry.call(mcp_name: str, arguments: dict, policy: Policy | None = None) -> ToolResult`
  - `registry.group(mcp_name) / registry.action(mcp_name, action_id)`
  - `build_group_schema(group: GroupSpec) -> dict`
  - `annotations_for(group: GroupSpec) -> dict`（键：`title/readOnlyHint/destructiveHint/idempotentHint/openWorldHint`）
  - `validate_args(schema: dict, args: dict) -> list[str]`

- [ ] **Step 1: 写失败测试 `tests/unit/test_registry.py`**

```python
import json
from pathlib import Path
from marvis.tools.registry import ToolRegistry, build_group_schema, annotations_for
from marvis.capabilities import load_manifest

def test_union_schema_and_annotations():
    groups = load_manifest()
    g = next(x for x in groups if x.group == "search")
    schema = build_group_schema(g)
    assert schema["properties"]["action"]["enum"] == [a.id for a in g.actions]
    assert "root" in schema["properties"]
    assert annotations_for(g)["readOnlyHint"] is True

def test_unknown_tool_and_action():
    reg = ToolRegistry.load()
    r = reg.call("nope", {})
    assert r.ok is False and r.error.code == "UNKNOWN_TOOL"
    r = reg.call("marvis_search", {"action": "nope", "root": "."})
    assert r.ok is False and r.error.code == "INVALID_ARGUMENT"

def test_invalid_args_rejected_before_handler():
    reg = ToolRegistry.load()
    r = reg.call("marvis_search", {"action": "search"})  # 缺 root
    assert r.ok is False and r.error.code == "INVALID_ARGUMENT"

def test_handler_exception_maps_to_internal(monkeypatch):
    reg = ToolRegistry.load()
    def boom(args, policy): raise RuntimeError("boom")
    reg._handlers["search"] = boom
    r = reg.call("marvis_search", {"action": "search", "root": "."})
    assert r.ok is False and r.error.code == "INTERNAL"
    assert "boom" in r.error.message
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/test_registry.py -v`
Expected: FAIL，模块不存在

- [ ] **Step 3: 实现注册表**

要点：
- `ToolRegistry.load()` 调用 `load_manifest()`，构建 `groups`、`actions`、`_handlers` 缓存。
- `build_group_schema`：合并各 action properties（去掉 `action`），同名属性类型不一致视为清单错误；`action` 的 `enum` 为 action id 列表；`required = ["action"]`。
- `annotations_for`：`readOnlyHint = all(a.risk == "read")`；`destructiveHint = all(a.risk == "destructive")`；`openWorldHint = any(a.risk == "network")`；`idempotentHint = readOnlyHint`。
- `call` 流程：找组 → 找 action → `policy.check_platform` → `validate_args(action.input_schema)` → `policy` 由参数传入或 `Policy.from_env()` → 懒加载 handler（`importlib` + `getattr`）→ 调用 → 捕获 `PolicyError` 映射为 `err(e.code, ...)`、其他异常映射 `INTERNAL` → 非 `ToolResult` 返回 `INTERNAL`。
- `validate_args` 手写，支持 `type`（object/string/integer/number/boolean/array）、`required`、`enum`、`const`、`properties`、`items`、`minimum`、`maximum`；未知键一律报错（防止 action 参数混用）。
- `mcp_tools()` 返回 `ToolDefinition`，description 为 `summary + " 动作: id（title）..."`。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/test_registry.py -v`
Expected: 4 passed

- [ ] **Step 5: 提交**

```bash
git add marvis/tools tests/unit/test_registry.py
git commit -m "feat: add capability registry with union schemas and risk annotations

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: search / read / help 工具

**Files:**
- Create: `marvis/tools/search.py`, `marvis/tools/read.py`, `marvis/tools/help.py`
- Modify: `marvis/capabilities/tools/base.json`（补 `search` 已有、新增 `read`、`help`）
- Create: `tests/unit/tools/test_search.py`, `test_read.py`, `test_help.py`
- Create: `tests/fixtures/sample.txt`, `tests/fixtures/nested/note.txt`

**Interfaces:**
- Produces handler functions `search(args, policy)`, `read(args, policy)`, `help(args, policy)`，均返回 `ToolResult`。

- [ ] **Step 1: 写失败测试**

`tests/unit/tools/test_search.py`：

```python
from marvis.policy import Policy
from marvis.tools.search import search

def test_search_by_name_returns_items(tmp_path):
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    r = search({"action": "search", "mode": "name", "keyword": "a.txt", "root": str(tmp_path)}, policy)
    assert r.ok is True
    assert r.data["count"] == 1 and r.data["items"][0]["name"] == "a.txt"

def test_search_rejects_outside_root(tmp_path):
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    r = search({"action": "search", "mode": "name", "keyword": "x", "root": str(tmp_path / "..")}, policy)
    assert r.ok is False and r.error.code == "POLICY_DENIED"

def test_regex_mode_requires_pattern(tmp_path):
    policy = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    r = search({"action": "search", "mode": "regex", "root": str(tmp_path)}, policy)
    assert r.ok is False and r.error.code == "INVALID_ARGUMENT"
```

`test_read.py`：读取 `sample.txt` 返回 `content`、`truncated=False`、`meta["untrusted"] is True`；不存在的文件返回 `NOT_FOUND`；超出允许根返回 `POLICY_DENIED`。

`test_help.py`：`help({}, policy)` 返回 `data["groups"]`，包含 `marvis_search`，每项含 `actions` 与 `required` 参数，不包含 handler 路径。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_search.py tests/unit/tools/test_read.py tests/unit/tools/test_help.py -v`
Expected: FAIL，模块不存在

- [ ] **Step 3: 实现三个 handler 与清单**

- `search`：`policy.resolve_path(root)`；`mode=="regex"` 且无 `pattern` → `INVALID_ARGUMENT`；调用 `marvis.core.search.search(...)`（注意它返回 `{"results","count","mode"}`）；错误映射；结果转 `items(results, truncated=count > len(results))`；`meta["mode"]`。
- `read`：`policy.resolve_path(path)`；文件不存在 → `NOT_FOUND`；调用 `core.doc_analyzer.read_file`；`None` → `DEPENDENCY_MISSING` 或 `PERMISSION_DENIED`（按异常无法区分时给 `INTERNAL` + hint）；返回 `{"path","content","truncated"}`，`meta["untrusted"]=True`，最大 10000 字符。
- `help`：`load_manifest()`；返回 `{"groups":[{group, mcp_name, title, summary, actions:[{id,title,risk,requires,required_params}]}]}`；`required_params` 从 input_schema.required 去掉 `action`。
- 在 `base.json` 增加 `read`（`marvis_read`）与 `help`（`marvis_help`）组。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/tools -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add marvis/tools/search.py marvis/tools/read.py marvis/tools/help.py marvis/capabilities/tools/base.json tests/
git commit -m "feat: add search, read and help tools

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: analyze / convert / project / knowledge / ocr 工具

**Files:**
- Create: `marvis/tools/analyze.py`, `convert.py`, `project.py`, `knowledge.py`, `ocr.py`
- Modify: `marvis/capabilities/tools/base.json`
- Create: `tests/unit/tools/test_analyze.py`, `test_convert.py`, `test_project.py`, `test_knowledge.py`, `test_ocr.py`
- Create: `tests/fixtures/sample.csv`, `tests/fixtures/sample.png`（1×1 PNG，用 bytes 写入）

**Interfaces:**
- Produces：`analyze_contract/analyze_data/analyze_chart/analyze_polish(args, policy)`（四个 action 各一个 handler）、`convert(args, policy)`（返回数据，不落盘）、`convert_to_file(args, policy)`（写文件）、`project_scan/project_readme/project_deps`、`knowledge_gallery/knowledge_library/knowledge_search`、`ocr_image_action/ocr_search_action`。

- [ ] **Step 1: 写失败测试**

- `test_analyze.py`：`polish` 对 `sample.txt` 返回 `ok`；`contract` 返回 `risk_level`/`clauses` 键；`chart` 在缺少 matplotlib 时返回 `DEPENDENCY_MISSING`（`pytest.importorskip` 反向断言）。
- `test_convert.py`：`sample.csv` → `json` 返回可解析数据且不落盘；`convert_to_file` 的输出路径在写根外 → `POLICY_DENIED`；在写根内 → 文件存在且内容可解析。
- `test_project.py`：`action=scan root=.` 返回 `tech_stack`/`total_files`；`action=deps` 返回 dict。
- `test_knowledge.py`：`action=gallery root=tests/fixtures` 返回 `items`；`action=library` 返回 `items`；空目录返回 `count == 0` 而不是错误。
- `test_ocr.py`：无 tesseract 时 `action=image` 返回 `DEPENDENCY_MISSING`；`check_tesseract()` 为真时对 `sample.png` 返回 `text`（用 monkeypatch 替换 `pytesseract.image_to_string` 避免依赖系统二进制）。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_analyze.py tests/unit/tools/test_convert.py tests/unit/tools/test_project.py tests/unit/tools/test_knowledge.py tests/unit/tools/test_ocr.py -v`
Expected: FAIL

- [ ] **Step 3: 实现 handler 与清单**

- 所有路径参数先 `policy.resolve_path`；输出路径 `for_write=True`。
- `analyze_chart` 的 `output_path` 必填且 `risk=write`（图表必然落盘），走写根；缺依赖时把 core 返回的错误字符串映射成 `DEPENDENCY_MISSING`（检查文本包含 `pip install` 或 `matplotlib`）。`contract/data/polish` 为 read。
- `convert` 调用 `core.format_converter.convert(path, format, None)`，只返回数据，不写文件；`convert_to_file` 用 `policy.resolve_path(output_path, for_write=True)` 后调用同一个 core 函数并传输出路径。
- `project_readme` 返回 `{"readme": str}`；`project_scan` 直接返回 core dict；`project_deps` 返回 `parse_dependencies` 结果。
- `knowledge` 的 `search` 需要 `keyword`；`gallery/library` 用 `max_images/max_files`；返回 `items(...)` 形状。
- `ocr` 组两个 action：`image`（`path`，`lang`）与 `search`（`root`，`keyword`，`max_files`）；`check_tesseract()` 为假时返回 `DEPENDENCY_MISSING` 并附安装提示；`ocr_image` 返回 `(text, error)` 元组，需映射成 `ToolResult`。
- 清单新增 `analyze`（4 actions）、`convert`（一个组、两个 action：`convert` 为 read、`convert_to_file` 为 write）、`project`（3 actions）、`knowledge`（3 actions）、`ocr`（2 actions）。`convert_to_file` 的 risk 为 `write`，不需要 dry-run token（目标路径已受写根约束），但必须在计划测试中覆盖越界拒绝。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/tools -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add marvis/tools marvis/capabilities tests/
git commit -m "feat: add analyze, convert, project and knowledge tools

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: files 工具（dry-run / 确认令牌）

**Files:**
- Create: `marvis/tools/common.py`, `marvis/tools/files.py`
- Modify: `marvis/capabilities/tools/base.json`
- Create: `tests/unit/tools/test_files.py`

**Interfaces:**
- Produces：`analyze/duplicates/empty_dirs/rename/compress/merge_pdf/encoding (args, policy) -> ToolResult`。
- Produces：`common.preview_or_execute(action_id: str, args: dict, policy: Policy, preview_fn: Callable[[], Any], execute_fn: Callable[[], Any]) -> ToolResult`，供 files/system/task/workflow 共用。
- 写 action 的 dry-run 返回 `meta={"dry_run": True, "confirm_token": "..."}`；执行时要求 `dry_run=False` + `confirm_token`。

- [ ] **Step 1: 写失败测试 `tests/unit/tools/test_files.py`**

```python
import json
from marvis.policy import Policy
from marvis.tools.files import rename

def _policy(tmp_path):
    return Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))

def test_dry_run_does_not_rename(tmp_path):
    f = tmp_path / "A.TXT"; f.write_text("x", encoding="utf-8")
    r = rename({"action": "rename", "root": str(tmp_path), "pattern": "lowercase"}, _policy(tmp_path))
    assert r.ok and r.meta["dry_run"] is True
    assert (tmp_path / "A.TXT").exists()

def test_execute_requires_token(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    r = rename({"action": "rename", "root": str(tmp_path), "pattern": "lowercase", "dry_run": False}, _policy(tmp_path))
    assert r.ok is False and r.error.code == "POLICY_DENIED"

def test_execute_with_token_renames(tmp_path):
    (tmp_path / "A.TXT").write_text("x", encoding="utf-8")
    p = _policy(tmp_path)
    preview = rename({"action": "rename", "root": str(tmp_path), "pattern": "lowercase"}, p)
    r = rename({"action": "rename", "root": str(tmp_path), "pattern": "lowercase",
                "dry_run": False, "confirm_token": preview.meta["confirm_token"]}, p)
    assert r.ok is True
    assert (tmp_path / "a.txt").exists()
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_files.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

- 读 action：直接调用 core：`organize_summary`、`find_duplicates`、`find_empty_dirs`。
- 写 action 统一调用 `common.preview_or_execute`：
  1. 计算 `canonical_plan`（只包含影响结果的参数，去掉 `dry_run`、`confirm_token`）。
  2. 若 `args.get("dry_run", True)` → `preview_fn()` 的结果 + `ok(..., dry_run=True, confirm_token=policy.make_confirm_token(action_id, canonical_plan))`。
  3. 否则 `policy.consume_confirm_token(action_id, canonical_plan, args.get("confirm_token",""))`，再 `execute_fn()`。
  4. 把上述逻辑写在 `common.py`，files/system/task/workflow 复用，不要各写一份。
- `compress`/`merge_pdf`/`encoding` 同样处理；`merge_pdf` 的 `output_path` 走写根，preview 用 `find_files(root, ext=".pdf")` 列出输入与目标路径，execute 调用 `merge_pdfs(root, output_path)`。
- 清单新增 `files` 组 7 个 action，risk 分别 read/write。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/tools/test_files.py -v`
Expected: 3 passed

- [ ] **Step 5: 提交**

```bash
git add marvis/tools/files.py marvis/capabilities/tools/base.json tests/unit/tools/test_files.py
git commit -m "feat: add files tool with dry-run confirm tokens

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: system / security 工具与 PowerShell 注入修复

**Files:**
- Modify: `marvis/utils/shell.py`（新增 `run_powershell_env`）
- Modify: `marvis/core/system_manager.py`（`process_list`、`service_list`、`firewall_rules`、`port_check` 去插值）
- Create: `marvis/tools/system.py`, `marvis/tools/security.py`, `marvis/utils/redact.py`
- Modify: `marvis/capabilities/tools/system.json`
- Create: `tests/unit/tools/test_system.py`, `test_security.py`, `tests/unit/test_redact.py`, `tests/unit/test_shell_env.py`

**Interfaces:**
- `run_powershell_env(script: str, env_params: dict[str,str], timeout: int = 30) -> tuple[str,str,int]`：把参数写入子进程环境变量后执行脚本；脚本用 `$env:NAME` 读取。
- `system(args, policy)` 按 `action` 分派：`info/network/processes/disks/ports/startup/env`（read），`clean`（read，仅扫描，v3 不执行删除），`repair`（destructive，需 dry-run/confirm + exec）。
- `security(args, policy)`：`full/sensitive_files/ports/users/firewall`；输出中密钥脱敏。
- `redact(text: str) -> str`：匹配常见 key/token/密码模式，保留前 4 后 4。

- [ ] **Step 1: 写失败测试**

`test_shell_env.py`（`@pytest.mark.skipif(platform.system() != "Windows", reason="PowerShell only")`）：`run_powershell_env('Write-Output $env:MARVIS_TEST', {"MARVIS_TEST": "ok"})` 返回 `ok`；参数含 `'; calc; '` 时输出原样字符串，不执行。

`test_system.py`：`action=info` 返回 dict（Windows/Linux 均可）；`action=processes sort_by=hack` → `INVALID_ARGUMENT`；`action=clean` 返回扫描结果且 `meta["read_only"] is True`；`action=repair` 默认 dry-run，`dry_run=False` 无 token → `POLICY_DENIED`；`MARVIS_ALLOW_EXEC=0` 时 → `POLICY_DENIED`。

`test_security.py`：在 `tmp_path` 放 `id_rsa` 与 `config.env`（内含一段 16 位假密钥），`sensitive_files` 返回条目且输出不含完整密钥；`action=full` 在 Linux 不崩溃。

`test_redact.py`：对一段 16 位假密钥调用 `redact`，断言输出不包含其中间 8 位。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_system.py tests/unit/tools/test_security.py tests/unit/test_redact.py tests/unit/test_shell_env.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

- `run_powershell_env`：`subprocess.run([...], env={**os.environ, **env_params}, shell=False)`；Windows 走临时 `.ps1`，非 Windows 走 `pwsh -Command`；临时文件 finally 删除。
- `system_manager`：
  - `process_list(sort_by)`：白名单 `cpu|memory|name` 映射到三个固定脚本，不拼接。
  - `service_list(filter_name/status)`：非空过滤值通过 `$env:MARVIS_SERVICE_FILTER` 读取；`status` 同理。
  - `firewall_rules(direction)`：白名单 `inbound|outbound` 映射固定脚本。
  - `port_check(port, host)`：端口校验 `int` 范围，host 通过 `$env:MARVIS_HOST` 传入。
- `redact.py`：正则覆盖 `(?i)(api[_-]?key|token|secret|password|passwd)\s*[=:]\s*['"]?([A-Za-z0-9_\-]{8,})`、私钥块、`sk-...`；保留前 4 后 4，其余 `*`。
- `tools/system.py`：平台检查用 `policy.check_platform`；`clean` 直接返回 `system_clean()` 的扫描结果并设 `meta["read_only"]=True`（不删除）；`repair` 用 `common.preview_or_execute` + `policy.require_exec()`，preview 是明确的计划 dict（刷新 DNS / 重置 Winsock / 重置 IP 三项）。
- `tools/security.py`：调用 core `full_audit/check_sensitive_files/check_open_ports/check_user_accounts/check_firewall`；对返回的 dict 递归脱敏；`full` 在非 Windows 只跑跨平台子项。
- 清单 `system.json` 增加 `system`（10 actions；`clean` 为 read、`repair` 为 destructive）与 `security`（5 actions）；平台按设计矩阵标注。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit -v`
Expected: 全部通过（Windows 上 `security users/firewall` 的测试按平台 skip）

- [ ] **Step 5: 提交**

```bash
git add marvis/utils/shell.py marvis/utils/redact.py marvis/core/system_manager.py marvis/tools/system.py marvis/tools/security.py marvis/capabilities/tools/system.json tests/
git commit -m "feat: add system and security tools, remove PowerShell interpolation

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 11: web 工具与 SSRF/注入修复

**Files:**
- Modify: `marvis/core/web_monitor.py`（`fetch_page` 改为 urllib，URL 校验，重定向/大小/超时限制）
- Create: `marvis/tools/web.py`, `tests/unit/tools/test_web.py`

**Interfaces:**
- `core.web_monitor.fetch_page(url: str, timeout: int = 15, max_bytes: int = 5_000_000) -> tuple[str, str, int]`（保持签名，内部换实现）。
- `tools.web.web(args, policy)`：`search/read/monitor`；先 `policy.require_network()`。

- [ ] **Step 1: 写失败测试 `tests/unit/tools/test_web.py`**

必须覆盖：
- `http://127.0.0.1/`、`http://localhost/`、`http://10.0.0.1/` → `POLICY_DENIED`。
- `file:///C:/Windows/win.ini` → `POLICY_DENIED`。
- URL 含 `' ; touch /tmp/pwned ; '` → 返回错误或 200 的模拟响应，但 `/tmp/pwned` 不存在（用 monkeypatch 让 `urlopen` 返回固定响应；断言未调用 `subprocess`）。
- 重定向到 `http://127.0.0.1` → 拒绝。
- `policy.allow_network = False` 时 → `POLICY_DENIED`。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_web.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

- `core/web_monitor.py`：
  - `_validate_url(url)`：只允许 `http/https`；拒绝含空白/控制字符；`urlparse` 后必须有 host。
  - `_assert_public_host(host)`：`socket.getaddrinfo` 解析所有地址；`ipaddress.ip_address(...).is_private/is_loopback/is_link_local/is_reserved/is_multicast` 任一为真 → 拒绝；解析失败 → 拒绝。
  - `fetch_page`：用 `urllib.request.urlopen(Request(url, headers=UA), timeout=timeout)`；自定义 `HTTPRedirectHandler` 的 `redirect_request` 返回 `None` 以禁止自动跳转，捕获 3xx 后手动循环（最多 3 次，每跳重新 `_validate_url` + `_assert_public_host`）；读取最多 `max_bytes`；返回 `(text, "", 0)` 或 `("", error, -1)`。
  - 删除 PowerShell 实现及相关 import。
- `tools/web.py`：`search` 调 `search_web`、`read` 调 `read_page`、`monitor` 调 `monitor_page`；返回 `meta["untrusted"]=True`；`web_monitor` 的 snapshot 写入 `~/.marvis` 不涉及用户路径。
- 清单 `automation.json` 新增 `web` 组（3 actions，risk `network`）。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit/tools/test_web.py -v`
Expected: 全部通过（不发真实网络请求）

- [ ] **Step 5: 提交**

```bash
git add marvis/core/web_monitor.py marvis/tools/web.py marvis/capabilities/tools/automation.json tests/unit/tools/test_web.py
git commit -m "fix: replace PowerShell fetch with urllib and block SSRF

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 12: task / workflow 工具与执行门控

**Files:**
- Modify: `marvis/core/task_scheduler.py`（注册脚本去插值）
- Create: `marvis/tools/task.py`, `marvis/tools/workflow.py`
- Modify: `marvis/capabilities/tools/automation.json`
- Create: `tests/unit/tools/test_task.py`, `tests/unit/tools/test_workflow.py`

**Interfaces:**
- `task(args, policy)`：`list/run/delete`；`run/delete` 需 `policy.require_exec()` + confirm token。
- `workflow(args, policy)`：`list/run`；`run` 需 `policy.require_exec()` + confirm token。
- 清单中不出现 `create` action。

- [ ] **Step 1: 写失败测试**

- `test_task.py`：`action=list` 返回 `items`；`action=run` 在 `allow_exec=False` 时 `POLICY_DENIED`；`action=create` → `INVALID_ARGUMENT`（action 不存在）；`create_task` 的注册脚本不包含用户传入的 `name/command/url` 原文（通过环境变量断言）。
- `test_workflow.py`：`action=list` 返回内置模板；`action=run` 无 exec → `POLICY_DENIED`；`action=create` 不存在；带 exec 且无 token → `POLICY_DENIED`。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/unit/tools/test_task.py tests/unit/tools/test_workflow.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

- `core/task_scheduler._register_scheduled_task`：把 `exec_cmd`、`safe_name`、`description` 写入子进程环境变量（`MARVIS_TASK_*`），PS 脚本用 `$env:...` 读取；`-Argument` 中的 `cmd.exe /c` 只拼接固定模板，不拼接用户输入。
- `tools/task.py`：list 直接返回；run/delete 先 `require_exec()`，再用 `common.preview_or_execute` 生成/校验 token（plan 为 `{"action","name"}`）。
- `tools/workflow.py`：list 返回 `{"custom":..., "templates":...}`；run 先 `require_exec()` + token；不暴露 create。
- 清单补 `task`（3 actions）与 `workflow`（2 actions），risk `exec`/`destructive`。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/unit -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add marvis/core/task_scheduler.py marvis/tools/task.py marvis/tools/workflow.py marvis/capabilities/tools/automation.json tests/
git commit -m "feat: add task and workflow tools behind exec gates

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 13: 接入 MCP Server 与全工具冒烟

**Files:**
- Modify: `marvis/mcp/server.py`
- Create: `tests/mcp/test_all_tools.py`
- Modify: `tests/mcp/test_server_smoke.py`（改为断言 14 个 `marvis_*`）

**Interfaces:**
- `create_server(registry: ToolRegistry | None = None) -> Server`，默认 `ToolRegistry.load()`。
- `registry.mcp_tools()` 的 `ToolDefinition` 转换为 `types.Tool`，带 `annotations=ToolAnnotations(**d)`。

- [ ] **Step 1: 写失败测试 `tests/mcp/test_all_tools.py`**

```python
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from marvis.mcp.server import create_server

EXPECTED = {
    "marvis_search", "marvis_read", "marvis_analyze", "marvis_files",
    "marvis_convert", "marvis_ocr", "marvis_system", "marvis_security",
    "marvis_project", "marvis_web", "marvis_task", "marvis_workflow",
    "marvis_knowledge", "marvis_help",
}

@pytest.mark.anyio
async def test_lists_exactly_14_tools():
    async with create_connected_server_and_client_session(create_server()) as client:
        result = await client.list_tools()
    assert {t.name for t in result.tools} == EXPECTED
    by_name = {t.name: t for t in result.tools}
    assert by_name["marvis_search"].annotations.readOnlyHint is True
    assert by_name["marvis_files"].annotations.readOnlyHint is False
    assert by_name["marvis_web"].annotations.openWorldHint is True
```

再加一个参数化测试，逐个调用安全 action（search/read/analyze.polish/files.analyze/convert/project.scan/security.sensitive_files/task.list/workflow.list/knowledge.gallery/help/system.info/ocr.image 的依赖缺失路径），断言响应非空且失败时 `isError` 为 `True`。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/mcp/test_all_tools.py -v`
Expected: FAIL（仍是旧工具）

- [ ] **Step 3: 改 `server.py`**

- 删除对 `ALL_TOOLS` 的直接依赖，改为 `ToolRegistry.load()`。
- `list_tools` 返回 `[types.Tool(name=d.name, description=d.description, inputSchema=d.input_schema, annotations=types.ToolAnnotations(**d.annotations)) for d in registry.mcp_tools()]`。
- `call_tool`：`result = registry.call(name, arguments or {})`；成功返回 `([types.TextContent(type="text", text=json.dumps(result.to_dict(), ensure_ascii=False))], {"ok": True, "data": result.data, "meta": result.meta})`；失败返回 `types.CallToolResult(content=[TextContent(...)], isError=True)`。
- `run()` 与 `main()` 保持不变。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/mcp -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add marvis/mcp/server.py tests/mcp
git commit -m "feat: serve 14 manifest-driven tools over MCP

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 14: CLI 修复与兼容门面

**Files:**
- Modify: `marvis/cli.py`（删除重复 `_output`，实现 `workflow create/delete`）
- Modify: `marvis/mcp/tools/__init__.py`（789 行 → 兼容门面）
- Create: `tests/cli/test_cli.py`, `tests/unit/test_legacy_facade.py`

**Interfaces:**
- `marvis.mcp.tools.ALL_TOOLS`：由 registry 派生（list[dict]）。
- `marvis.mcp.tools.execute_tool(name, arguments) -> str`：只接受新 `marvis_*` 名称；旧名返回 `UNKNOWN_TOOL` JSON。
- CLI 现有 12 个子命令行为不变；`--json` 输出合法 JSON。

- [ ] **Step 1: 写失败测试**

`test_cli.py`：用 `monkeypatch.setattr(sys, "argv", [...])` 调 `marvis.cli.main()`，捕获 stdout，断言：
- `marvis project . --action scan --json` 输出可 `json.loads`。
- `marvis workflow templates --json` 输出含 `项目初始化`。
- `marvis workflow create --name t --steps '[]' --json` 成功；`marvis workflow delete --name t --json` 成功。

`test_legacy_facade.py`：`execute_tool("search_files", {})` 返回 JSON，`error.code == "UNKNOWN_TOOL"`；`execute_tool("marvis_help", {"action":"help"})` 返回 `ok: true`。

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest tests/cli tests/unit/test_legacy_facade.py -v`
Expected: FAIL

- [ ] **Step 3: 实现**

- `cli.py`：删除第二个 `_output`，保留一个同时处理 dict/list/str 的实现；给 `workflow` 子命令增加 `--steps` 参数；`workflow create` 解析 `--steps` 为 JSON 并调用 `core.workflow.create_workflow`；`delete` 调用 `delete_workflow`；不引入 manifest 生成。
- `mcp/tools/__init__.py`：
  ```python
  from marvis.tools.registry import ToolRegistry
  _registry = ToolRegistry.load()
  ALL_TOOLS = [{"name": d.name, "description": d.description, "inputSchema": d.input_schema} for d in _registry.mcp_tools()]
  def execute_tool(name, arguments):
      result = _registry.call(name, arguments or {})
      return json.dumps(result.to_dict(), ensure_ascii=False, default=str)
  ```
  旧名称自然落入 `UNKNOWN_TOOL`。
- 删除该文件中原有的 handler 与 schema 定义。

- [ ] **Step 4: 运行测试通过**

Run: `python -m pytest tests/cli tests/unit/test_legacy_facade.py -v`
Expected: 全部通过

- [ ] **Step 5: 提交**

```bash
git add marvis/cli.py marvis/mcp/tools/__init__.py tests/
git commit -m "fix: unify CLI output and shrink legacy MCP facade

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 15: 安全回归测试

**Files:**
- Create: `tests/security/test_paths.py`, `tests/security/test_injection.py`, `tests/security/test_confirm.py`
- Create: `tests/fixtures/evil/`（仅测试用）

**Interfaces:**
- 不新增产品接口；验证已有策略与工具。

- [ ] **Step 1: 写测试**

`test_paths.py`：
- `resolve_path` 对 `..` 逃逸、UNC、`\\?\C:\`、外部 symlink（Windows 用 junction 或 skip）返回 `POLICY_DENIED`。
- `marvis_search`/`marvis_read` 对上述路径返回 `POLICY_DENIED`，且不读取文件。

`test_injection.py`：
- `port_check` 的 `host` 传入 `1.1.1.1'; New-Item C:\pwned; '`，断言没有创建文件（Windows）。
- `task create` 的 `name`/`command` 传入类似载荷，断言注册脚本中不含原文。
- `web read` 对 `https://example.com/'; touch /tmp/pwned; '` 不产生 `/tmp/pwned`。
- `workflow run` 在无 exec 时拒绝；有 exec 时需 token。

`test_confirm.py`：
- 重放、篡改 plan、过期 token（monkeypatch `time.time`）、跨 action 复用全部拒绝。

- [ ] **Step 2: 运行确认失败（若某项已通过，记录并保留）**

Run: `python -m pytest tests/security -v`
Expected: 至少路径与确认用例通过；发现缺口则先写测试再修。

- [ ] **Step 3: 修复所有暴露的缺口**

不得通过放宽策略让测试变绿；修复实现。若某平台无法测试（如 Linux 上的 junction），用 `pytest.mark.skipif` 并写明原因。

- [ ] **Step 4: 运行全部测试与 lint**

Run: `python -m pytest -q; python -m ruff check marvis tests`
Expected: 全绿

- [ ] **Step 5: 提交**

```bash
git add tests/security
git commit -m "test: add path, injection and confirmation regression suite

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 16: 阶段验收与交接

**Files:**
- Modify: `README.md`（增加 v3 开发状态与 14 工具表；完整重写留到第三阶段）
- Create: `docs/superpowers/notes/2026-11-27-phase1-verification.md`

**Interfaces:**
- 无新接口；产出可复现的验收记录。

- [ ] **Step 1: 运行完整验收**

```powershell
python -m pytest -q
python -m ruff check marvis tests
python -c "import marvis; print(marvis.__version__)"
python -m marvis.cli --help
python -c "from marvis.mcp.tools import ALL_TOOLS; print(len(ALL_TOOLS))"
```

Expected：测试全绿、ruff 无错误、版本 `3.0.0`、CLI help 正常、`len(ALL_TOOLS) == 14`。

- [ ] **Step 2: 真实 stdio 冒烟**

用 `mcp.client.stdio.stdio_client` 启动 `[sys.executable, "-m", "marvis.mcp.server"]`，依次 `initialize` → `list_tools` → 调用 `marvis_help`，断言工具数 14 且 help 返回 14 个组。把输出写入 `docs/superpowers/notes/2026-11-27-phase1-verification.md`。

- [ ] **Step 3: 记录未完成项**

在验证文档中列出：dist 生成器、install/doctor、scripts 删除、打包/CI、适配器产物（属于第二/三阶段）。

- [ ] **Step 4: 提交**

```bash
git add README.md docs/superpowers/notes/2026-11-27-phase1-verification.md
git commit -m "docs: record phase 1 verification

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review

**Spec coverage（第一阶段相关）**

| 设计章节 | 覆盖任务 |
|----------|----------|
| §5.2 清单数据模型（group/action） | 5, 6 |
| §5.3 统一契约 | 3, 6, 13 |
| §5.4 14 个工具 | 7-13 |
| §5.5 安全模型（路径/确认/命令/网络/脱敏） | 4, 9, 10, 11, 15 |
| §5.6 适配器生成 | 第二阶段（本计划不含） |
| §5.7 安装/doctor | 第二阶段 |
| §5.8 打包与版本 | 1（版本/依赖）；打包数据文件第三阶段 |
| §6 迁移 | 14（兼容门面/CLI）；scripts 删除第三阶段 |
| §7 测试与 CI | 全部任务；CI 配置第三阶段 |
| §8 阶段 0/1 | 2（阶段 0）、3-15（阶段 1）、16（验收） |

**未覆盖且明确属于后续计划**：dist 生成器、模板、install/uninstall/doctor、删除 scripts、wheel 数据文件、GitHub Actions、README 全面重写、Claude 插件/MCP Registry。

**类型一致性检查**：handler 统一 `(args, policy) -> ToolResult`；`PolicyError.code` 与 `ToolError.code` 同名；`ToolDefinition` 只在 registry ↔ server 之间使用；`items()` 的 `data` 形状与 §5.3 一致。

**Review Focus 对应**：路径 → Task 4/9/15；URL → Task 11/15；未确认写 → Task 9/12/15；混合风险组 → Task 10/13；缺失依赖 → Task 8/13。

## Execution Handoff

计划包含 16 个任务，接口相互依赖较强（Task 3-6 被后续全部任务消费），建议 **Subagent-driven**：每个任务由独立 subagent 实现并复审，能把契约漂移挡在早期。若更看重速度，也可 Native 顺序执行，最后统一复审。
