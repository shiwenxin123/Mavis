"""工具注册表：把能力清单编译成带注解的 MCP 工具，并作为工具调用的唯一分发点。

调用顺序固定为：未知工具 → 未知动作 → 平台校验 → 参数校验 → 处理器。
任何异常都不会逃出 :meth:`ToolRegistry.call`，一律转换成结构化的 :class:`ToolResult`。
"""

import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from marvis.capabilities import ActionSpec, GroupSpec, ManifestError, load_manifest
from marvis.contracts import INTERNAL, INVALID_ARGUMENT, UNKNOWN_TOOL, ToolResult, err
from marvis.policy import Policy, PolicyError

Handler = Callable[[dict, Policy], ToolResult]

_TYPE_CHECKS: dict[str, Callable[[object], bool]] = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    # Python 的 bool 是 int 的子类，整数校验必须把它排除掉。
    "integer": lambda value: isinstance(value, int) and not isinstance(value, bool),
    "number": lambda value: isinstance(value, (int, float)) and not isinstance(value, bool),
}


@dataclass(frozen=True)
class ToolDefinition:
    """一个 MCP 工具：名称、描述、联合输入 schema 与风险注解。"""

    name: str
    description: str
    input_schema: dict
    annotations: dict


def build_group_schema(group: GroupSpec) -> dict:
    """把一组动作合并成单个 MCP 工具的输入 schema，``action`` 用枚举区分动作。"""
    properties: dict[str, dict] = {}
    for action in group.actions:
        for name, prop in action.input_schema.get("properties", {}).items():
            if name == "action":
                continue
            properties[name] = prop
    properties["action"] = {
        "type": "string",
        "enum": [action.id for action in group.actions],
        "description": "动作名",
    }
    return {"type": "object", "required": ["action"], "properties": properties}


def annotations_for(group: GroupSpec) -> dict:
    """按组内动作的风险级别推导 MCP 工具注解。"""
    read_only = all(action.risk == "read" for action in group.actions)
    return {
        "title": group.title,
        "readOnlyHint": read_only,
        "destructiveHint": all(action.risk == "destructive" for action in group.actions),
        "idempotentHint": read_only,
        "openWorldHint": any(action.risk == "network" for action in group.actions),
    }


def _join(path: str, name: str) -> str:
    return f"{path}.{name}" if path else name


def _type_label(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    if value is None:
        return "null"
    return type(value).__name__


def _validate_value(value: object, schema: dict, path: str) -> list[str]:
    errors: list[str] = []
    label = path or "arguments"

    expected = schema.get("type")
    if isinstance(expected, str):
        check = _TYPE_CHECKS.get(expected)
        if check is not None and not check(value):
            return [f"{label}: expected {expected}, got {_type_label(value)}"]

    if "const" in schema and value != schema["const"]:
        errors.append(f"{label}: must equal {schema['const']!r}")

    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        errors.append(f"{label}: must be one of {enum!r}")

    if isinstance(value, dict):
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        additional = schema.get("additionalProperties")
        required = schema.get("required")
        if isinstance(required, list):
            for name in required:
                if name not in value:
                    errors.append(f"{_join(path, name)}: required parameter is missing")
        for name, item in value.items():
            child = _join(path, name)
            if name not in properties:
                # 遵循 JSON Schema 语义：只有显式 additionalProperties: false 才拒绝
                # 未声明键；缺省或为 true 时接受任意键（如 workflow params 的自由对象）。
                if additional is False:
                    errors.append(f"{child}: unknown parameter")
                elif isinstance(additional, dict):
                    errors.extend(_validate_value(item, additional, child))
                continue
            sub_schema = properties[name]
            if isinstance(sub_schema, dict):
                errors.extend(_validate_value(item, sub_schema, child))

    if isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, element in enumerate(value):
                element_path = f"{path}[{index}]" if path else f"[{index}]"
                errors.extend(_validate_value(element, item_schema, element_path))

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        if isinstance(minimum, (int, float)) and not isinstance(minimum, bool) and value < minimum:
            errors.append(f"{label}: must be >= {minimum}")
        maximum = schema.get("maximum")
        if isinstance(maximum, (int, float)) and not isinstance(maximum, bool) and value > maximum:
            errors.append(f"{label}: must be <= {maximum}")

    return errors


def validate_args(schema: dict, args: dict) -> list[str]:
    """手写 JSON-Schema 子集校验；返回人类可读的问题列表，空列表表示通过。"""
    return _validate_value(args, schema, "")


def _resolve_handler(dotted: str) -> Handler:
    module_name, separator, function_name = dotted.rpartition(":")
    if not separator or not module_name or not function_name:
        raise ValueError(f"invalid handler reference: {dotted!r}")
    module = importlib.import_module(module_name)
    handler = getattr(module, function_name)
    if not callable(handler):
        raise TypeError(f"handler {dotted!r} is not callable")
    return handler


def _check_property_conflicts(group: GroupSpec) -> None:
    types: dict[str, object] = {}
    for action in group.actions:
        properties = action.input_schema.get("properties", {})
        if not isinstance(properties, dict):
            continue
        for name, prop in properties.items():
            if name == "action":
                continue
            prop_type = prop.get("type") if isinstance(prop, dict) else None
            if name not in types:
                types[name] = prop_type
                continue
            if types[name] != prop_type:
                raise ManifestError(
                    f"group {group.mcp_name!r} property {name!r} has conflicting types: "
                    f"{types[name]!r} vs {prop_type!r}"
                )


class ToolRegistry:
    """能力清单的运行时视图；``call`` 是所有工具调用的唯一入口。"""

    def __init__(self, groups: tuple[GroupSpec, ...] | list[GroupSpec]) -> None:
        self.groups: tuple[GroupSpec, ...] = tuple(groups)
        self._groups: dict[str, GroupSpec] = {g.mcp_name: g for g in self.groups}
        self._actions: dict[tuple[str, str], ActionSpec] = {
            (g.mcp_name, action.id): action for g in self.groups for action in g.actions
        }
        # 键是 handler 的 ``module:function`` 引用；不同组共享 action id 时不会互相覆盖。
        self._handlers: dict[str, Handler] = {}

    @classmethod
    def load(cls, path: Path | str | None = None) -> "ToolRegistry":
        groups = load_manifest(path)
        for group in groups:
            _check_property_conflicts(group)
        return cls(groups)

    def group(self, mcp_name: str) -> GroupSpec | None:
        return self._groups.get(mcp_name)

    def action(self, mcp_name: str, action_id: str) -> ActionSpec | None:
        return self._actions.get((mcp_name, action_id))

    def mcp_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name=group.mcp_name,
                description=(
                    f"{group.summary} 动作: "
                    + "、".join(f"{action.id}（{action.title}）" for action in group.actions)
                ),
                input_schema=build_group_schema(group),
                annotations=annotations_for(group),
            )
            for group in self.groups
        ]

    def call(
        self,
        mcp_name: str,
        arguments: dict,
        policy: Policy | None = None,
    ) -> ToolResult:
        try:
            return self._dispatch(mcp_name, arguments, policy)
        except PolicyError as exc:
            return err(exc.code, exc.message, hint=exc.hint)
        except Exception as exc:  # 注册表调用不允许任何异常逃逸
            return err(INTERNAL, f"{type(exc).__name__}: {exc}")

    def _dispatch(self, mcp_name: str, arguments: dict, policy: Policy | None) -> ToolResult:
        group = self._groups.get(mcp_name) if isinstance(mcp_name, str) else None
        if group is None:
            return err(
                UNKNOWN_TOOL,
                f"unknown tool: {mcp_name!r}",
                hint="list tools to see the available mcp_name values",
            )
        if not isinstance(arguments, dict):
            return err(
                INVALID_ARGUMENT,
                "arguments must be an object",
                hint="pass a JSON object of parameters",
            )

        action_id = arguments.get("action")
        action = self._actions.get((mcp_name, action_id)) if isinstance(action_id, str) else None
        if action is None:
            available = ", ".join(a.id for a in group.actions)
            return err(
                INVALID_ARGUMENT,
                f"unknown action {action_id!r} for tool {mcp_name!r}",
                hint=f"available actions: {available}",
            )

        if policy is None:
            policy = Policy.from_env()
        policy.check_platform(action.platforms)

        problems = validate_args(action.input_schema, arguments)
        if problems:
            return err(
                INVALID_ARGUMENT,
                f"invalid arguments: {problems[0]}",
                hint=problems[0],
            )

        handler = self._handlers.get(action.handler)
        if handler is None:
            handler = _resolve_handler(action.handler)
            self._handlers[action.handler] = handler

        result = handler(arguments, policy)
        if not isinstance(result, ToolResult):
            return err(
                INTERNAL,
                f"handler {action.handler!r} returned {type(result).__name__}, "
                "expected ToolResult",
            )
        return result
