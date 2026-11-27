# Mavis v3：多 Agent 能力平台设计

- 日期：2026-11-27
- 状态：待评审
- 版本目标：3.0.0（允许破坏性变更）
- 方向：A 能力提供方（Capability Provider）

## 1. 背景与意图

Mavis 已经有一套可用的本地能力（搜索、文档、系统、安全、项目分析等），但"多 Agent 支持"目前只存在于文档里：

- `marvis/mcp/server.py:34-36` 缩进错误，`import marvis.mcp` 直接失败；
- 38 个 MCP 工具中 9 个必然报错（参数名不符、重复 `json.loads`、schema/handler 键不一致、`net_repair` 无 handler）；
- 工具定义在 schema、registry、handler 三处手抄，共 789 行，已漂移；
- 5 个适配器宣传的工具名大多不存在；
- 没有能力清单、测试、CI、权限模型；
- `pip install -e` 当前指向 `C:\Users\Administrator\Documents\Mavis` 的同名副本，改当前仓库不会生效。

2025-2026 年行业已收敛为三层：**AGENTS.md**（项目指令）、**Agent Skills**（`SKILL.md` 目录标准）、**MCP**（工具协议）。各客户端的 MCP 配置格式并不通用，但 DeepSeek harness 等新 Agent 可以直接复用 AGENTS.md + MCP + OpenAI 兼容接口，不需要专门格式。

因此 v3 的意图是：**把 Mavis 变成一个有单一事实源、安全默认、可被任意 Agent 消费的能力平台**，而不是继续手写 N 份适配文件。

## 2. 目标、非目标、反目标

### 目标

1. **单一事实源**：每个能力只在 `marvis/capabilities/tools/*.json` 定义一次（名称、描述、schema、风险、平台、handler、示例），MCP、CLI、文档、适配器全部由它派生。
2. **一个能用的 MCP Server**：合并为 10-14 个 `marvis_*` 工具，契约稳定，带 annotations、结构化输出、统一错误。
3. **多 Agent 产物生成**：`marvis dist generate` 生成 AGENTS.md、CLAUDE.md、GEMINI.md、SKILL.md、Cursor/Windsurf/Copilot/OpenCode 规则文件和各客户端 MCP 配置片段；`marvis dist check` 在 CI 拦截漂移。
4. **安全默认**：路径边界、dry-run 默认、确认令牌、无 `shell=True`、URL/SSRF 防护、只读与破坏性注解、不可信内容包裹。
5. **可安装、可诊断、可回滚**：`marvis install / uninstall / doctor`，安全合并配置、备份、哈希清单。
6. **可验证**：pytest + MCP 进程内冒烟 + 适配器 golden + 安全检查；Windows/Linux CI；ruff；版本单一来源。
7. **真正的跨平台声明**：不支持的能力返回 `UNSUPPORTED_PLATFORM`，而不是静默失败。

### 非目标

- **不做 Agent 编排器**：v3 不封装 `codex exec` / `claude -p` / deepseek harness CLI，不把 Agent 当工作流步骤。manifest 与 step 模型预留扩展位，但不在本期实现。
- 不做 GUI / Web UI。
- 核心能力不依赖外部 LLM API；保持确定性、可本地运行。
- 不追求一次覆盖所有小众 Agent；通用层（AGENTS.md + MCP + Skills）覆盖长尾。
- 不保留 `scripts/*.py` 的公开 API 兼容。

### 反目标（即使"技术上可用"也算失败）

- 生成器产出各平台文件后又需要手工修改才能用。
- Agent 调用一个"查询"工具却产生副作用。
- 安装器静默覆盖用户已有配置。
- 为了兼容旧接口保留三份工具定义。

## 3. 约束

- Python >= 3.11（3.10 已于 2026-10 结束支持；3.11 起自带 `tomllib`，安装器可安全读写 TOML）；核心零第三方依赖；可选 extras：`full`、`mcp`、`ocr`、`dev`。
- MCP 为主传输 stdio；HTTP 仅可选、仅 127.0.0.1，v3 不做远程鉴权。
- MCP Python SDK 锁定 `mcp>=1.30,<2`（1.30 是 1.x 末版，低层 `Server` 装饰器 API 稳定；2.x 改为 `on_list_tools`/`on_call_tool`）；若运行时不匹配，启动时给出明确版本错误。
- Windows 优先，但每个能力必须标注 `platforms`，非 Windows 返回结构化错误。
- 中文文档与提示，英文标识符与文件名。
- 生成物提交进仓库，CI 做字节级漂移检查。
- 不在工具调用路径中执行用户提供的任意命令。

## 4. 方案选择

| 方案 | 内容 | 取舍 | 结论 |
|------|------|------|------|
| A 能力提供方 | 修 MCP + 单一清单 + 适配器生成 + 安全模型 | 中等成本，直接满足"被各种 Agent 使用" | **采用** |
| B Agent 编排器 | Mavis 调用各家 Agent CLI，工作流增加 agent 步骤 | 成本高，认证/非交互/输出解析差异大，方向相反 | 不采用 |
| C 先 A 后 B | A 完成后把 Agent 调用作为 workflow step | 工作量最大，A 的 manifest/step 已可承载 | 本期不做，留扩展位 |

## 5. 架构

### 5.1 分层

```
marvis/
├── capabilities/            # 单一事实源（JSON 数据 + 加载/校验）
│   ├── manifest.py          # load + validate + merge
│   └── tools/*.json         # 每个工具组一个文件
├── contracts.py             # ToolResult / ToolError / 统一返回契约
├── policy.py                # 路径边界、风险等级、确认令牌、dry-run
├── tools/                   # 14 个工具组的 handler（不含 schema 手抄）
│   ├── registry.py          # manifest + handler 绑定，唯一注册表
│   ├── files.py
│   ├── system.py
│   └── ...
├── core/                    # 领域逻辑（保留现有模块名，内部重构）
├── mcp/
│   └── server.py            # 薄层：从 registry 生成 tools/list、call_tool
├── dist/                    # 生成器
│   ├── generate.py
│   ├── install.py
│   ├── doctor.py
│   └── templates/<target>/  # 只放语法差异，不含能力清单
├── cli.py                   # 现有 CLI，按 manifest 校验覆盖
├── version.py               # 单一版本源
└── data/                    # 随 wheel 分发的模板/清单
```

**依赖方向**：`cli / mcp / dist` → `tools` → `core` → `utils`。`core` 不依赖 `tools`。

### 5.2 能力清单（唯一事实源）

**数据模型：分组 = MCP 工具，动作 = 能力单元。**

- 一个 `group` 对应一个 MCP 工具，拥有唯一的 `mcp_name`、title/summary 和工具级 annotations。
- 一个 `action` 是实际能力单元，拥有全局唯一的 `id`、自己的 input_schema、handler、risk、platforms、requires、examples。
- CLI、文档、SKILL 的能力表格按 action 展开；MCP `tools/list` 按 group 输出。
- 每个 group 的 `inputSchema` 由组内所有 action 的属性取并集生成，`action` 为必填枚举；不使用 `oneOf`（多数客户端支持不佳）。分派后由 registry 按 action 的 schema 做二次校验，拒绝该 action 不允许的参数。
- 工具级 annotations 取组内动作的保守值：任一 action 有副作用 → `readOnlyHint=false`；存在 destructive action 但非默认 → `destructiveHint=false`，由 policy 在调用时按 action 强制 dry-run/确认；整组都是 destructive → `destructiveHint=true`。
- action 的 `risk` 决定实际安全行为；工具级 hint 只影响客户端提示，**不能作为安全边界**。

`marvis/capabilities/tools/files.json` 示例（用 JSON 而非 YAML：任务要求核心零第三方依赖，`json` 是标准库，`tomllib` 只读且不适合嵌套 schema，手写 YAML 解析器不值得）：

```json
{
  "version": 3,
  "groups": [
    {
      "group": "files",
      "mcp_name": "marvis_files",
      "title": "文件整理与批量处理",
      "summary": "目录分析、重复文件、空目录、批量重命名/压缩/合并/编码转换。写操作默认 dry-run。",
      "actions": [
        {
          "id": "analyze",
          "title": "目录结构分析",
          "risk": "read",
          "platforms": ["windows", "linux", "darwin"],
          "handler": "marvis.tools.files:analyze",
          "input_schema": {
            "type": "object",
            "properties": {
              "action": {"const": "analyze"},
              "root": {"type": "string", "description": "目录路径"},
              "max_depth": {"type": "integer", "description": "最大深度"}
            },
            "required": ["action", "root"]
          }
        },
        {
          "id": "rename",
          "title": "批量重命名",
          "risk": "write",
          "platforms": ["windows", "linux", "darwin"],
          "handler": "marvis.tools.files:rename",
          "input_schema": {
            "type": "object",
            "properties": {
              "action": {"const": "rename"},
              "root": {"type": "string", "description": "目录路径"},
              "pattern": {"type": "string", "enum": ["date-prefix", "lowercase", "sequential", "clean"], "default": "date-prefix"},
              "ext": {"type": "string", "description": "扩展名过滤"},
              "dry_run": {"type": "boolean", "default": true},
              "confirm_token": {"type": "string", "description": "dry-run 返回的一次性确认令牌"}
            },
            "required": ["action", "root"]
          }
        }
      ]
    }
  ]
}
```

规则：

- `group` 与 `mcp_name` 各自唯一；`action.id` 全局唯一（同时作为 CLI/文档中的稳定标识）。
- `mcp_name` 以 `marvis_` 开头，1-64 字符，仅 `[A-Za-z0-9_.-]`。
- `summary` ≤ 100 字符（Codex/registry 展示限制），`description` 由 title + summary + 示例生成。
- 每个属性必须有 `description`；枚举必须有 `default`；每个 action 的 schema 必须包含 `action` 常量。
- 清单在导入/CI 时校验：必填字段、schema 合法、handler 可导入、id/mcp_name 唯一、平台枚举合法。
- 风险等级只能收紧不能放宽：policy 以 `action.risk` 为准，不允许 handler 自行放宽。

### 5.3 统一契约

所有工具 handler 接收 `dict`，返回 `ToolResult`，**不抛异常到协议层**：

```python
@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: ToolError | None = None
    meta: dict = field(default_factory=dict)
    # meta: count, truncated, dry_run, confirm_token, warnings, duration_ms, untrusted

@dataclass
class ToolError:
    code: str      # INVALID_ARGUMENT | NOT_FOUND | PERMISSION_DENIED | POLICY_DENIED
                   # UNSUPPORTED_PLATFORM | DEPENDENCY_MISSING | TIMEOUT | INTERNAL
    message: str
    hint: str | None = None
    retryable: bool = False
```

**边界划分**：`marvis.core.*` 是领域层，保持自然返回类型（dict/list/str/Optional[str]），不感知 MCP；`marvis.tools.*` 是唯一的适配层，负责参数校验、策略检查、异常映射和 `ToolResult` 包装。库用户不被破坏，工具契约只有一处实现。`marvis.core.*` 的现有函数签名视为公开 API；确需破坏的变更逐条列入迁移表。

- 列表类结果统一 `{items: [...], count: n, truncated: bool}`。
- 截断必须显式（`truncated=True` + `meta.limit`），禁止静默丢弃。
- MCP 层：失败映射为 `isError=true` 的 `CallToolResult`；成功时同时提供文本 JSON 与 `structuredContent`（当有 output schema）。
- `marvis.mcp.tools.ALL_TOOLS` / `execute_tool` 保留为兼容门面，内部委托新注册表，标记 deprecated。

### 5.4 工具合并（14 个）

| MCP 工具 | 动作 / 覆盖能力 | 风险 |
|----------|----------------|------|
| `marvis_search` | 文件按名称/内容/大小/时间/正则 | read |
| `marvis_read` | 读取 PDF/DOCX/XLSX/CSV/TXT/MD | read |
| `marvis_analyze` | contract / data / chart / polish | read |
| `marvis_files` | organize / duplicates / empty_dirs / rename / compress / merge_pdf / encoding | write |
| `marvis_convert` | 格式转换 | write |
| `marvis_ocr` | image / search | read |
| `marvis_system` | info / network / processes / services / disks / ports / startup / env / clean（仅扫描）/ repair | read（repair 为 destructive） |
| `marvis_security` | full / sensitive_files / ports / users / firewall | read |
| `marvis_project` | scan / readme / deps | read |
| `marvis_web` | search / read / monitor | network |
| `marvis_task` | list / run / delete（create 仅 CLI，且受 `--allow-exec` 门控） | exec |
| `marvis_workflow` | list / run（create 仅 CLI，且受 `--allow-exec` 门控） | exec |
| `marvis_knowledge` | gallery / library / search | read |
| `marvis_help` | 返回精简能力清单（名称+摘要+必填参数） | read |

理由：38 个工具会挤压上下文（Cursor 全局约 40 个、Claude Code 约 10% 上下文），且大量工具是同一领域的动作变体。合并后保留 `action`/`mode` 枚举，`marvis_help` 提供按需发现。

命名统一 `marvis_` 前缀，避免与其他 MCP server 冲突；CLI 仍为 `marvis <subcommand>`。

### 5.5 安全模型

**路径边界**（`policy.py`）

- 允许根：`MARVIS_ALLOWED_ROOTS`（路径分隔列表）；默认 `$HOME` + 当前工作目录。
- 所有输入路径 `expanduser().resolve()`，拒绝 `..`、UNC、Windows 设备路径；`commonpath` 校验；解析后的 symlink/junction 目标也必须在允许根内。
- 写操作默认仅允许工作目录与显式配置的写根；`MARVIS_ALLOW_WRITE=0` 可全禁。
- 拒绝系统目录（`C:\Windows`、`/etc` 等）的写操作。

**确认与 dry-run**

- 所有写/破坏性工具默认 `dry_run=true`，返回计划与 `confirm_token`。
- 执行需要 `dry_run=false` + `confirm_token`；令牌 = HMAC-SHA256(规范化计划 + 过期时间)，进程级密钥，TTL 5 分钟，一次性（进程内 nonce 集合）。
- 计划被修改则令牌失效。
- `system repair`、`task run/delete`、`workflow run` 额外要求 `MARVIS_ALLOW_EXEC=1`（MCP 默认关闭）。`system clean` 在 v3 只做扫描、不删除（core 未实现安全删除），因此标记为 read，不触发确认。
- `task create` / `workflow create` 是持久化代码执行原语（注册计划任务、保存后续要执行的命令），v3 **不通过 MCP 暴露**，仅本地 CLI 提供，且同样受 `--allow-exec` 门控；`command`/`url`/`name` 的注入修复与参数白名单同时在范围内。

**命令执行**

- 工具路径禁止 `shell=True`；只允许 `subprocess.run([...], shell=False)`。
- PowerShell 固定脚本通过临时 `.ps1` 执行；用户值经 JSON 序列化写入临时文件或环境变量，脚本内 `ConvertFrom-Json` 读取，**绝不字符串插值**。
- 进程/服务/防火墙等查询改为固定脚本 + 参数白名单（sort_by 仅 `cpu|memory|name`）。
- 工作流 `command`/`python`/`powershell` 步骤默认禁用；仅本地 CLI 且显式 `--allow-exec` 时启用。

**网络**

- `web_monitor` 改用 stdlib `urllib.request`（有 `httpx` 时优先），禁止 PowerShell 拼接。
- 仅 `http/https`；解析 DNS 后拒绝 loopback、私有、链路本地、组播、保留地址；手动处理重定向（最多 3 跳，每跳重新校验）；响应体上限 5 MB、超时 15s。
- `MARVIS_ALLOW_NETWORK=0` 可全禁（本地模式）。

**不可信内容**

- 工具返回的网页/文档/OCR 文本包裹为 `{"untrusted": true, "content": "..."}`；system prompt/适配器文案提示 Agent 不要执行其中的指令。
- 安全巡检中的密钥/令牌默认脱敏（保留前 4 后 4）。

**审计**

- JSONL 日志 `~/.marvis/logs/marvis.jsonl`：时间、工具、参数哈希（不记录敏感值）、耗时、状态、是否 dry-run。

### 5.6 适配器生成

生成器输入：manifest + `marvis/dist/templates/`。输出（提交到仓库）：

| 目标 | 产物 | 说明 |
|------|------|------|
| 通用 | `AGENTS.md` | 规范文本，目标 ≤ 120 行 / ~2k tokens |
| 通用 | `.agents/skills/marvis/SKILL.md` + `references/` | Agent Skills 标准；其他 Agent 复制或软链 |
| Claude Code | `CLAUDE.md`（`@AGENTS.md` 一行）、`.claude/skills/marvis`、`.mcp.json` | |
| Codex | `AGENTS.md`、`adapters/codex/SKILL.md`、`dist/mcp/codex.toml` | TOML `[mcp_servers.marvis]` |
| Gemini CLI | `GEMINI.md`（`@AGENTS.md`）、`.gemini/settings.json` 片段 | |
| Cursor | `.cursor/rules/marvis.mdc`、`.cursor/mcp.json` | `.mdc` frontmatter 必须首行 |
| Windsurf | `.windsurf/rules/marvis.md`、MCP 片段 | 12k/6k 字符上限 |
| Copilot/VS Code | `.github/instructions/marvis.instructions.md`、`.github/copilot-instructions.md`、`.vscode/mcp.json` | `servers` + `inputs` |
| OpenCode | `AGENTS.md`、`dist/mcp/opencode.json` | `mcp` + `type: local` |
| 其他 | `.clinerules/`、`.roo/rules/`、`.continue/rules/`、`.amazonq/rules/` | 可选，由 manifest 开关 |
| Claude 插件 | `plugin/.claude-plugin/plugin.json`、marketplace | 阶段 4 |

规则：

- 模板只承载语法差异（frontmatter、路径、配置字段、MCP 片段），能力表格/工具列表来自 manifest 占位符。
- 每个生成文件头写 `Generated by marvis dist v3.0.0 — do not edit. sha256=<hash>`；`.gitattributes` 标记 `linguist-generated`。
- 生成时强制各平台预算：Windsurf 12k、Codex AGENTS.md 链 32 KiB、Claude 单文件 40k 字符、Cursor alwaysApply 上下文税；超限直接失败，不警告。
- `marvis dist check` 重新渲染到临时目录并逐字节比较，CI 中 diff 即失败。
- 已有适配器目录（cursor/copilot/windsurf 目前为空）由生成器填充，不再手写。

**现有文件归属**

| 现有路径 | v3 处理 |
|----------|---------|
| `scripts/*.py`（3791 行） | 删除；能力由 CLI/MCP 提供 |
| 根 `SKILL.md` | 删除；canonical 技能移到 `.agents/skills/marvis/SKILL.md` |
| `adapters/claude-code/CLAUDE.md` | 由生成器输出，不再手写 |
| `adapters/codex/SKILL.md` | 生成；canonical 为 `.agents/skills/marvis/SKILL.md` |
| `adapters/cursor/.cursorrules` | 删除；改为 `.cursor/rules/marvis.mdc` |
| `adapters/windsurf/.windsurfrules` | 删除；改为 `.windsurf/rules/marvis.md` |
| `adapters/copilot/.github/copilot-instructions.md` | 生成 |
| `adapters/mcp.json` | 删除；改为 `dist/mcp/*` 各客户端片段 |
| `agents/openai.yaml` | 生成（Codex/插件元数据） |
| `references/capability_map.md` | 生成 |
| `install.py` | 删除；由 `marvis install` 取代 |
| `marvis.egg-info/` | 从仓库移除并加入 `.gitignore` |

### 5.7 安装 / 卸载 / 诊断

```bash
marvis install --agent claude-code,codex,cursor,copilot,windsurf,gemini,opencode \
               --scope project|user [--dry-run] [--yes] [--copy]
marvis uninstall [--agent ...] [--scope ...]
marvis doctor [--json]
```

- **安全合并**：只增/改 `marvis` 键；JSONC 保留注释；TOML 用 `tomllib` 读、受控写入；写前备份 `<file>.marvis.bak`。
- **安装清单**：`~/.marvis/install-manifest.json` 记录文件路径、SHA-256、时间、生成器版本；卸载只删除哈希未变的文件，用户改过的保留并报告。
- **不覆盖用户全局配置**：默认写项目级；user scope 需 `--yes`。
- **doctor 检查**：Python 版本、`import marvis` / `import marvis.mcp.server`、`mcp` SDK 版本、工具清单一致性、各目标文件是否存在且 schema 合法、MCP 配置键正确（`servers` vs `mcpServers` vs `mcp_servers`）、是否指向当前解释器、路径可写、生成物是否漂移。
- `marvis doctor --json` 输出机器可读结果，CI 与安装器共用。
- **漂移检查范围**：`marvis dist check` 只在本仓库对提交的受控生成物做字节比较；`marvis doctor` 在任意项目检查结构、schema、配置键与可导入性，不要求 golden。仓库内的 doctor 额外调用 `dist check`。

### 5.8 打包与版本

- `marvis/version.py` 为唯一版本源；`pyproject.toml` 用 `dynamic = ["version"]`。
- `requires-python = ">=3.11"`；`[project.optional-dependencies]`：`mcp = ["mcp>=1.30,<2"]`、`full`、`ocr`、`dev`。
- `[tool.setuptools.package-data]` 纳入 `marvis/capabilities/tools/*.json`、`marvis/dist/templates/**`、`marvis/data/**`；删除无效的 `../adapters/**` 路径。
- `marvis-mcp` 入口指向同步 `run()`，不是 `async main()`。
- 分发推荐：`uvx --from "marvis[mcp]" marvis-mcp`；开发用 `python -m marvis.mcp.server`；Windows 使用 `sys.executable` 绝对路径。
- `structuredContent` / `outputSchema` 做能力探测：SDK 与客户端支持时返回结构化结果，否则回退为文本 JSON；测试同时覆盖两条路径。
- 可选：`server.json` 发布到官方 MCP Registry（阶段 4）。

## 6. v2 → v3 迁移

| v2 | v3 |
|----|----|
| `scripts/*.py`（3791 行，与 core 重复） | 删除；能力由 CLI 与 MCP 提供 |
| `marvis.mcp.tools.ALL_TOOLS` / `execute_tool` | 保留两个符号（导入不报错），但只接受新的 14 个 `marvis_*` 名称；旧 38 个名称返回 `UNKNOWN_TOOL` 并附带迁移提示。不维护旧名到新工具的映射。 |
| `marvis.core.*` 公开函数 | 保留模块名与签名；返回自然类型（dict/list/str），由 `marvis.tools.*` 统一包装成 `ToolResult`。确需破坏的签名逐条列入 README 迁移表。 |
| 旧 38 个 MCP 工具名 | 不再接受；`marvis_help` 给出“旧名 → 新工具 + action”对照。 |
| 旧 `marvis-cli` 子命令 | 保留现有 12 个子命令与参数（用户脚本不破坏）；新增 `dist`、`install`、`doctor`、`uninstall`。 |
| 38 个 MCP 工具 | 14 个 `marvis_*` 工具（`marvis_help` 可查映射） |
| 手写 5 份适配文件 | 生成物；`adapters/` 由 `marvis dist generate` 填充 |
| `pip install -e` 指向 Documents 副本 | 重新指向本仓库（需用户确认后执行） |
| `mcp>=1.0` 无上限 | `mcp>=1.30,<2`，启动时校验 |

README 增加迁移对照表；v3.0.0 明确 breaking。

## 7. 测试与质量门禁

- `tests/unit/`：每个 core 模块的正常/边界/错误路径；可选依赖缺失时返回 `DEPENDENCY_MISSING`。
- `tests/contracts/`：manifest ↔ schema ↔ handler ↔ CLI 一一对应；每个 capability 至少一个 handler；`mcp_name` 唯一；schema 属性都有 description。
- `tests/mcp/`：进程内 SDK client 完成 initialize / tools/list / tools/call；14 个工具各一条成功路径、一条非法参数路径；断言 annotations 与 `isError`。
- `tests/adapters/`：golden 文件逐字节比较；frontmatter 必须在首行；JSON/TOML 可解析；各平台字符上限；`dist check` 无 drift。
- `tests/security/`：URL 注入（`' ; calc`）、host 注入、路径穿越（`..\..\Windows`）、symlink 逃逸、SSRF 私网地址、未授权写、确认令牌重放。
- CI（GitHub Actions）：Ubuntu + Windows，Python 3.11/3.12/3.13；`ruff check`、`pytest -q`、`marvis dist check`、`marvis doctor --json`。
- CI 依赖策略：Ubuntu 与 Windows 都安装 `-e ".[full,dev]"`；OCR 成功路径在检测到 tesseract 时执行，否则断言 `DEPENDENCY_MISSING` 契约并 skip 真实识别；图表测试使用仓库内小 CSV fixture，不依赖网络。CI 不安装 tesseract，避免 Windows 上的高成本与不稳定。
- pre-commit：`dist check` + `ruff`。

## 8. 分阶段实施

| 阶段 | 内容 | 产出 / 验收 |
|------|------|-------------|
| 0 修复基线（0.5-1 天） | 安装并锁定 mcp；修 `server.py`；修入口点；重新指向 editable 安装；最小冒烟 | `import marvis.mcp.server` 成功；进程内 initialize + tools/list 返回既有工具（38/39），工具调用冒烟通过 |
| 1 契约与清单（2 天） | contracts / policy / manifest / registry / 14 个工具 + 单元测试 | 进程内 tools/list 返回 14 个 `marvis_*`；所有工具成功路径通过；非法参数返回结构化错误 |
| 2 生成与安装（2 天） | dist 生成器、模板、产物、install/uninstall/doctor、golden 与尺寸测试 | `dist check` 干净；`doctor` 全绿 |
| 3 重构收尾（2 天） | 删除 scripts、重写 README/SKILL、打包、安全测试、CI | Windows+Linux CI 全绿；wheel 含全部数据文件 |
| 4 可选 | Claude Code 插件、MCP Registry、HTTP 传输 | 不阻塞 v3.0.0 |

## 9. 风险与缓解

| 风险 | 缓解 |
|------|------|
| MCP SDK 版本漂移 | 锁 `<2`，启动时校验；薄适配层隔离低层 API |
| 生成物覆盖用户配置 | 只合并 `marvis` 键、备份、哈希清单、默认项目级 |
| 路径边界过严影响正常使用 | 允许根可配置；错误信息给出如何放行的 hint |
| 删除 scripts 影响老用户 | major 版本 + 迁移文档；CLI 覆盖全部能力 |
| Windows 专有能力误报 | `platforms` 标注；非 Windows 返回 `UNSUPPORTED_PLATFORM` |
| 合并工具降低可发现性 | `marvis_help` + 每个工具的 summary/示例；SKILL.md 给出任务→工具映射 |

## 10. 留给 builder 的决定

- 模板的具体措辞与各平台文件长度分配。
- 确认令牌 TTL 与 nonce 存储实现（进程内内存即可）。
- 是否引入 pydantic（建议否，stdlib dataclass + 手写校验；可选 jsonschema 仅测试用）。
- CLI 是否继续 argparse（建议是，保持零依赖）。
- 长尾 Agent（Cline/Roo/Continue/Amazon Q/Kiro）的首批产物集合，可按 manifest 开关逐个启用。
- `marvis_help` 的返回粒度（全量 vs 按 category）。

## 11. 已确认的用户决策

- 方向：**A 能力提供方**（不做 Agent 编排器）。
- 范围：**v3 全面重构**（允许破坏性变更，统一返回契约，删除重复 scripts，补齐测试/CI/打包）。

## 12. Builder 审查结论与决定

独立 builder 审查提出的 12 个问题，均已在文档中落定，无需用户再决策。记录如下，便于评审时检查：

1. **清单数据模型**：采用“分组 = MCP 工具，动作 = 能力单元”。`group`/`mcp_name` 唯一；`action.id` 全局唯一并携带自己的 schema/handler/risk/platforms。组级 inputSchema 为动作属性并集 + `action` 枚举；不做 `oneOf`；调用时二次校验。解决了 id 与 mcp_name 的唯一性冲突。
2. **混合风险注解**：工具级取保守值，`readOnlyHint=false` 只要有写动作；`destructiveHint` 仅在整组破坏性时为 true；真正拦截由 action 级 policy 执行。hint 不是安全边界。
3. **core 与工具层边界**：core 保持自然返回类型与现有签名；tools 层统一包装 `ToolResult`、映射异常、做参数与策略校验。不在 13 个 core 模块里铺 `ToolResult`。
4. **持久化原语**：`task create` / `workflow create` 不上 MCP，仅本地 CLI，受 `--allow-exec` 门控；`run/delete` 需 `MARVIS_ALLOW_EXEC=1`。
5. **兼容门面**：`ALL_TOOLS`/`execute_tool` 只接受新名称；旧名返回 `UNKNOWN_TOOL` + 迁移提示，不维护 38 个旧入口的映射。
6. **平台矩阵**：跨平台动作 = search、read、analyze（chart 需 matplotlib）、files 的 analyze/duplicates/empty_dirs/rename/compress/encoding、convert、project、knowledge、web、ocr（需 tesseract）。仅 Windows = system 的 services/clean/repair/firewall/startup/env（info/network/processes/disks 在 Linux 有简单回退；clean 仅扫描）、security 的 users/firewall/update（sensitive_files/ports 跨平台）、task 全部（v3 不做 Linux cron）。其余返回 `UNSUPPORTED_PLATFORM`。
7. **CLI 形态**：保留现有 12 个子命令与参数；新增 `dist/install/doctor/uninstall`。写操作子命令新增 `--dry-run/--no-dry-run` 与 `--confirm-token`。契约测试要求每个 action 有 CLI 路由或显式 `cli: null`，不从 manifest 生成 CLI。
8. **CI 依赖**：统一 `pip install -e ".[full,dev]"`；OCR 在无 tesseract 时断言 `DEPENDENCY_MISSING` 并跳过真实识别；图表用本地 fixture。
9. **阶段 0 验收**：改为“导入成功 + 列出既有工具 + 调用冒烟”；14 个新工具归阶段 1。
10. **现有文件归属**：见 §5.6 归属表；`dist check` 只查仓库内受控生成物，`doctor` 查任意项目的结构与配置。
11. **MCP 版本**：`mcp>=1.30,<2`；对 `structuredContent`/`outputSchema` 做特性探测，不支持则回退文本 JSON。
12. **user scope 范围**：project scope 覆盖 7 个客户端；user scope 仅 Claude Code、Codex、Cursor，其余只输出配置片段，需 `--yes` 才写全局文件。
