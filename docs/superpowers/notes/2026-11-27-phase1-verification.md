# Mavis v3 第一阶段验收记录

- **日期**：2026-11-27
- **分支**：`worktree-v3-capability-platform`
- **验收基线 HEAD**：`f8f8b1850eae7bd1e7b04865156b9b1e5eed2681`（提交本记录前的基线）
- **验证记录提交**：`b7ad90f811f8bf4df5ca4010113eb3ed5311679d`（`docs: record phase 1 verification`）；后续文档修订提交见 `git log -- docs/superpowers/notes/2026-11-27-phase1-verification.md`
- **版本**：`marvis.__version__ == "3.0.0"`
- **环境**：Windows 11 / Python 3.12 / `mcp` 1.30.0

## 1. 验收命令

以下为**验收基线（`b7ad90f` 时点）**的真实输出；最终修复轮之后的当前状态见第 5 节。

```powershell
python -m pytest -q
python -m ruff check marvis tests
python -c "import marvis; print(marvis.__version__)"
python -m marvis.cli --help
python -c "from marvis.mcp.tools import ALL_TOOLS; print(len(ALL_TOOLS))"
```

| 命令 | 实际结果 | 结论 |
|------|----------|------|
| `python -m pytest -q` | `480 passed, 3 skipped`（exit 0） | 通过 |
| `python -m ruff check marvis tests` | `All checks passed!`（exit 0） | 通过 |
| `python -c "import marvis; print(marvis.__version__)"` | `3.0.0` | 通过 |
| `python -m marvis.cli --help` | help 正常输出，含 13 个子命令（`search … mcp-server`），exit 0 | 通过 |
| `python -c "from marvis.mcp.tools import ALL_TOOLS; print(len(ALL_TOOLS))"` | `14` | 通过 |

CLI help 关键片段（UTF-8 输出）：

```
usage: marvis [-h]
              {search,analyze,organize,system,project,security,workflow,convert,batch,ocr,web,knowledge,mcp-server}
              ...
Marvis 智能助手 — 文件搜索、文档分析、系统管理、安全巡检
...
    mcp-server          启动 MCP 服务器
```

## 2. 真实 stdio 冒烟

临时脚本（运行后已删除，未提交）通过 `mcp.client.stdio.stdio_client` 启动
`[sys.executable, "-m", "marvis.mcp.server"]`，整体由 `asyncio.wait_for(..., 30)` 限时，
依次执行 `initialize` → `list_tools` → `call_tool("marvis_help", {"action": "help"})`，
并断言工具数为 14、help 返回 14 个组。

实际输出：

```
initialize: serverInfo= marvis 3.0.0 protocolVersion= 2025-11-25
list_tools: count= 14
tool names= marvis_web, marvis_task, marvis_workflow, marvis_search, marvis_read, marvis_help, marvis_analyze, marvis_convert, marvis_project, marvis_knowledge, marvis_ocr, marvis_files, marvis_system, marvis_security
call marvis_help: isError= False
payload.ok= True keys= ['data', 'error', 'meta', 'ok']
help groups: count= 14
group mcp_names= marvis_web, marvis_task, marvis_workflow, marvis_search, marvis_read, marvis_help, marvis_analyze, marvis_convert, marvis_project, marvis_knowledge, marvis_ocr, marvis_files, marvis_system, marvis_security
SMOKE OK
```

冒烟进程实际加载的是本 worktree 的 `marvis`（editable 安装解析到
`.../worktrees/v3-capability-platform/marvis/__init__.py`），协议层链路完整。

## 3. 安全测试套件

以下为**验收基线（`b7ad90f` 时点）**的结果：

| 命令 | 实际结果 | 说明 |
|------|----------|------|
| `python -m pytest tests/security -q` | `35 passed, 1 skipped` | 默认安全回归全绿 |

唯一的 opt-in 测试为 `MARVIS_LIVE_PS=1`：默认跳过，仅在显式开启时调用真实 PowerShell
解码路径。本机默认运行结果为 35 passed / 1 skipped；此外 `tests/security/test_paths.py`
在无法创建目录链接的平台上会额外跳过，因此其他环境可能看到更多 skipped。

## 4. 未完成项（属于第二/三阶段）

以下均为计划内延后项，本阶段**未实现**，不影响第一阶段验收：

**第二阶段（适配器与安装）**
- dist 生成器与模板（`marvis/dist/templates/**`）
- `install` / `uninstall` / `doctor` 命令
- Codex / DeepSeek / Claude 插件适配器产物
- MCP Registry / 插件发布流程

**第三阶段（打包、CI 与迁移收尾）**
- 删除遗留 `scripts/` 目录
- 打包数据文件：在 `[tool.setuptools.package-data]` 中纳入
  `marvis/capabilities/tools/*.json` 与 `marvis/dist/templates/**`
- 修正 `[dev]` extra 缺少 `mcp` 依赖
- GitHub Actions CI（测试 + lint）
- README 全面重写
- 迁移遗留 CLI 行为、清理兼容门面

**已知实现债务（本阶段不修，需在后续计划中登记）**
- `system_clean` / `startup_list` / `power_plan` 仍使用 `shell=True`
- `ActionSpec.summary` 目前未在工具描述中渲染
- `check_user_accounts` 在无结果时静默返回空，缺少显式状态说明

完整清单（含全部已延期的 Minor 项与规格未实现项）见
[`2026-11-27-phase1-debt.md`](2026-11-27-phase1-debt.md)。

**规格中尚未实现的项（第一阶段未做，登记于债务清单）**
- 审计 JSONL 日志（spec §5.5）：尚未记录工具调用审计日志。
- `structuredContent` / `outputSchema` 能力探测（spec §5.8）：尚未探测客户端能力并据此返回结构化输出。
- 旧名称 → 新工具/动作映射与 README 迁移表（spec §6）：CLI 迁移属第三阶段，映射表尚未成文。
- 正则搜索超时：`marvis_search` 的 `regex` 模式暂无扫描预算，延期到扫描预算设计完成后实现。

## 5. 结论

第一阶段验收通过：测试全绿、lint 干净、版本与工具数符合预期、CLI 可用、
真实 stdio MCP 握手与 `marvis_help` 调用成功、14 个工具与 14 个能力组一致。
未完成项均属第二/三阶段范围。

**当前状态（最终修复轮完成后的 HEAD，即“验收基线”之后的修复提交）**：
`python -m pytest -q` → `515 passed, 5 skipped`；
`python -m pytest tests/security -q` → `36 passed, 1 skipped`；
`python -m ruff check marvis tests` → `All checks passed`。
跳过项为 opt-in 的真 PowerShell 测试、POSIX-only 测试、非 Windows 子集，以及本机缺少
`pikepdf`/`chardet` 时按命名原因跳过的两个写操作执行测试。
