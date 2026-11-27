"""能力清单：从 JSON 加载并校验工具组/动作定义，作为注册表、MCP 与文档的唯一事实来源。"""

import importlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

MANIFEST_VERSION = 3
RISK_LEVELS: frozenset[str] = frozenset({"read", "write", "exec", "network", "destructive"})
SUPPORTED_PLATFORMS: frozenset[str] = frozenset({"windows", "linux", "darwin"})

_MCP_NAME_RE = re.compile(r"^marvis_[A-Za-z0-9_.-]{1,57}$")
_HANDLER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$")

DEFAULT_TOOLS_DIR = Path(__file__).parent / "tools"


class ManifestError(ValueError):
    """清单不合法。``str(error)`` 为逐条错误的换行拼接。"""


@dataclass(frozen=True, kw_only=True)
class ActionSpec:
    id: str
    title: str = ""
    summary: str = ""
    risk: str
    platforms: tuple[str, ...]
    handler: str
    requires: tuple[str, ...] = ()
    examples: tuple[dict, ...] = ()
    input_schema: dict


@dataclass(frozen=True)
class GroupSpec:
    group: str
    mcp_name: str
    title: str
    summary: str
    actions: tuple[ActionSpec, ...]


def _parse_action(raw: object) -> ActionSpec:
    if not isinstance(raw, dict):
        raise TypeError("action must be an object")
    platforms = raw["platforms"]
    if not isinstance(platforms, list):
        raise TypeError("platforms must be a list")
    requires = raw.get("requires", ())
    examples = raw.get("examples", ())
    if not isinstance(requires, (list, tuple)):
        raise TypeError("requires must be a list")
    if not isinstance(examples, (list, tuple)):
        raise TypeError("examples must be a list")
    schema = raw["input_schema"]
    # 动作根 schema 默认严格（拒绝未声明参数），需要自由对象的动作可显式
    # 声明 additionalProperties: true；嵌套对象仍保持 JSON Schema 默认语义。
    if isinstance(schema, dict) and "additionalProperties" not in schema:
        schema = {**schema, "additionalProperties": False}
    return ActionSpec(
        id=raw["id"],
        title=raw.get("title", ""),
        summary=raw.get("summary", ""),
        risk=raw["risk"],
        platforms=tuple(platforms),
        handler=raw["handler"],
        requires=tuple(requires),
        examples=tuple(examples),
        input_schema=schema,
    )


def _parse_group(raw: object) -> GroupSpec:
    if not isinstance(raw, dict):
        raise TypeError("group must be an object")
    raw_actions = raw.get("actions", [])
    if not isinstance(raw_actions, list):
        raise TypeError("actions must be a list")
    return GroupSpec(
        group=raw["group"],
        mcp_name=raw["mcp_name"],
        title=raw["title"],
        summary=raw["summary"],
        actions=tuple(_parse_action(action) for action in raw_actions),
    )


def _validate_input_schema(label: str, action: ActionSpec) -> list[str]:
    errors: list[str] = []
    schema = action.input_schema
    if not isinstance(schema, dict):
        return [f"{label}: input_schema must be an object"]
    if schema.get("type") != "object":
        errors.append(f"{label}: input_schema.type must be 'object'")
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        errors.append(f"{label}: input_schema.properties must be an object")
        return errors
    action_property = properties.get("action")
    if not isinstance(action_property, dict) or action_property.get("const") != action.id:
        errors.append(f"{label}: input_schema.properties.action.const must equal {action.id!r}")
    required = schema.get("required")
    if not isinstance(required, list) or "action" not in required:
        errors.append(f"{label}: input_schema.required must contain 'action'")
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            errors.append(f"{label}: input_schema.properties.{name} must be an object")
            continue
        description = prop.get("description")
        if not isinstance(description, str) or not description.strip():
            errors.append(f"{label}: input_schema.properties.{name} needs a description")
        if "enum" in prop and "default" not in prop:
            errors.append(f"{label}: input_schema.properties.{name} enum needs a default")
    return errors


def _handler_errors(label: str, reference: str) -> list[str]:
    """在加载清单时解析并校验 ``module:function`` 处理器引用。"""
    module_name, _, function_name = reference.rpartition(":")
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # 任何导入失败都必须变成清单错误，而不是调用期异常
        return [
            f"{label}: handler module {module_name!r} is not importable: "
            f"{type(exc).__name__}: {exc}"
        ]
    if not callable(getattr(module, function_name, None)):
        return [f"{label}: handler {function_name!r} is not callable in {module_name!r}"]
    return []


def _validate_action(label: str, action: ActionSpec, seen_action_ids: set[str]) -> list[str]:
    errors: list[str] = []
    action_label = f"{label} action {action.id!r}"
    if not isinstance(action.id, str) or not action.id:
        errors.append(f"{action_label}: id must be a non-empty string")
    elif action.id in seen_action_ids:
        errors.append(f"{action_label}: duplicate action id {action.id!r}")
    else:
        seen_action_ids.add(action.id)

    for field_name in ("title", "summary"):
        value = getattr(action, field_name)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{action_label}: {field_name} must be a non-empty string")

    if not isinstance(action.risk, str) or action.risk not in RISK_LEVELS:
        errors.append(
            f"{action_label}: risk must be one of {sorted(RISK_LEVELS)}, got {action.risk!r}"
        )

    platforms = action.platforms
    if not isinstance(platforms, (list, tuple)) or not platforms:
        errors.append(f"{action_label}: platforms must be a non-empty list")
    else:
        for platform in platforms:
            if not isinstance(platform, str) or platform not in SUPPORTED_PLATFORMS:
                errors.append(f"{action_label}: unknown platform {platform!r}")

    if not isinstance(action.handler, str) or not _HANDLER_RE.match(action.handler):
        errors.append(
            f"{action_label}: handler must look like 'module:function', got {action.handler!r}"
        )
    else:
        errors.extend(_handler_errors(action_label, action.handler))

    errors.extend(_validate_input_schema(action_label, action))
    return errors


def validate_manifest(groups: Iterable[GroupSpec]) -> list[str]:
    """返回逐条人类可读的错误；空列表表示清单合法。"""
    groups = list(groups)
    errors: list[str] = []
    seen_groups: set[str] = set()
    seen_mcp_names: set[str] = set()
    seen_action_ids: set[str] = set()

    for group in groups:
        label = f"group {group.mcp_name!r}"

        if not isinstance(group.group, str) or not group.group:
            errors.append(f"{label}: group name must be a non-empty string")
        elif group.group in seen_groups:
            errors.append(f"{label}: duplicate group name {group.group!r}")
        else:
            seen_groups.add(group.group)

        if not isinstance(group.mcp_name, str) or not _MCP_NAME_RE.match(group.mcp_name):
            errors.append(f"{label}: mcp_name must match {_MCP_NAME_RE.pattern}")
        elif group.mcp_name in seen_mcp_names:
            errors.append(f"{label}: duplicate mcp_name {group.mcp_name!r}")
        else:
            seen_mcp_names.add(group.mcp_name)

        for field_name in ("title", "summary"):
            value = getattr(group, field_name)
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{label}: {field_name} must be a non-empty string")

        for action in group.actions:
            errors.extend(_validate_action(label, action, seen_action_ids))

    return errors


def _manifest_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        return sorted(target.glob("*.json"), key=lambda path: path.name)
    raise ManifestError(f"manifest path does not exist: {target}")


def load_manifest(path: Path | str | None = None) -> tuple[GroupSpec, ...]:
    """加载清单（默认 ``capabilities/tools/*.json``）并校验，失败抛 :class:`ManifestError`。"""
    target = Path(path) if path is not None else DEFAULT_TOOLS_DIR
    errors: list[str] = []
    groups: list[GroupSpec] = []

    for file in _manifest_files(target):
        try:
            payload = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{file.name}: unable to read manifest: {exc}")
            continue
        if not isinstance(payload, dict):
            errors.append(f"{file.name}: manifest root must be an object")
            continue

        version = payload.get("version")
        if version != MANIFEST_VERSION:
            errors.append(
                f"{file.name}: version must be {MANIFEST_VERSION}, got {version!r}"
            )

        raw_groups = payload.get("groups", [])
        if not isinstance(raw_groups, list):
            errors.append(f"{file.name}: groups must be a list")
            continue
        for index, raw_group in enumerate(raw_groups):
            try:
                groups.append(_parse_group(raw_group))
            except (KeyError, TypeError) as exc:
                errors.append(f"{file.name}: groups[{index}] is invalid: {exc}")

    errors.extend(validate_manifest(groups))
    if errors:
        raise ManifestError("\n".join(errors))
    return tuple(groups)
