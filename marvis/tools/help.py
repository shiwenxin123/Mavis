"""``marvis_help`` 处理器：把能力清单摘要成可供模型阅读的工具说明。"""

from marvis.capabilities import load_manifest
from marvis.contracts import INTERNAL, ToolResult, err, ok
from marvis.policy import Policy


def _describe(groups) -> list[dict]:
    described: list[dict] = []
    for group in groups:
        actions = []
        for action in group.actions:
            required = action.input_schema.get("required", [])
            actions.append(
                {
                    "id": action.id,
                    "title": action.title,
                    "risk": action.risk,
                    "requires": list(action.requires),
                    "required_params": [name for name in required if name != "action"],
                }
            )
        described.append(
            {
                "group": group.group,
                "mcp_name": group.mcp_name,
                "title": group.title,
                "summary": group.summary,
                "actions": actions,
            }
        )
    return described


def help(args: dict, policy: Policy) -> ToolResult:
    try:
        groups = load_manifest()
    except Exception as exc:  # 处理器不允许异常逃逸
        return err(INTERNAL, f"{type(exc).__name__}: {exc}")
    return ok({"groups": _describe(groups)})
