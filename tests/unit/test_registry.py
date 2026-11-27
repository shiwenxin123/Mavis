"""工具注册表测试：联合 schema、注解、调用顺序与参数校验。"""

import importlib
import json

import pytest

from marvis.capabilities import ActionSpec, GroupSpec, ManifestError, load_manifest
from marvis.contracts import (
    INTERNAL,
    INVALID_ARGUMENT,
    POLICY_DENIED,
    UNKNOWN_TOOL,
    UNSUPPORTED_PLATFORM,
    ok,
)
from marvis.policy import Policy, PolicyError
from marvis.tools import get_registry
from marvis.tools.registry import (
    ToolDefinition,
    ToolRegistry,
    annotations_for,
    build_group_schema,
    validate_args,
)


def _spec(action_id="x", *, risk="read", schema=None):
    return ActionSpec(
        id=action_id,
        title="X",
        summary="x",
        risk=risk,
        platforms=("windows", "linux", "darwin"),
        handler="marvis.tools.help:help",
        input_schema=schema
        or {
            "type": "object",
            "required": ["action"],
            "properties": {"action": {"const": action_id, "description": "动作名"}},
        },
    )


def _group(actions, *, group="a", mcp_name="marvis_a", title="A", summary="a"):
    return GroupSpec(
        group=group,
        mcp_name=mcp_name,
        title=title,
        summary=summary,
        actions=tuple(actions),
    )


def _object_schema(*, required=("action",), **properties):
    props = {"action": {"const": "search", "description": "动作名"}}
    props.update({name: spec for name, spec in properties.items()})
    return {"type": "object", "required": list(required), "properties": props}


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
    assert r.ok is False and r.error.code == UNKNOWN_TOOL
    r = reg.call("marvis_search", {"action": "nope", "root": "."})
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_invalid_args_rejected_before_handler():
    reg = ToolRegistry.load()
    r = reg.call("marvis_search", {"action": "search"})  # 缺 root
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "root" in (r.error.hint or "")


def test_handler_exception_maps_to_internal(monkeypatch):
    reg = ToolRegistry.load()

    def boom(args, policy):
        raise RuntimeError("boom")

    reg._handlers["marvis.tools.search:search"] = boom
    r = reg.call("marvis_search", {"action": "search", "root": "."})
    assert r.ok is False and r.error.code == INTERNAL
    assert "boom" in r.error.message


def test_injected_handler_overrides_lazy_import():
    reg = ToolRegistry.load()
    seen = {}

    def fake(args, policy):
        seen["args"] = args
        seen["policy"] = policy
        return ok({"hit": True})

    reg._handlers["marvis.tools.search:search"] = fake
    policy = Policy.from_env()
    r = reg.call("marvis_search", {"action": "search", "root": "."}, policy)
    assert r.ok is True and r.data == {"hit": True}
    assert seen["args"]["root"] == "."
    assert seen["policy"] is policy


def test_shared_action_id_resolves_each_groups_handler(monkeypatch):
    calls = []

    def fake_resolve(dotted):
        def handler(args, policy):
            calls.append(dotted)
            return ok({"handler": dotted})

        return handler

    monkeypatch.setattr("marvis.tools.registry._resolve_handler", fake_resolve)
    first = _group([_spec("dup")], group="first", mcp_name="marvis_first")
    second_action = ActionSpec(
        id="dup",
        title="Dup",
        summary="dup",
        risk="read",
        platforms=("windows", "linux", "darwin"),
        handler="marvis.tools.search:search",
        input_schema=_spec("dup").input_schema,
    )
    second = _group([second_action], group="second", mcp_name="marvis_second")

    registry = ToolRegistry([first, second])
    policy = Policy.from_env()
    r1 = registry.call("marvis_first", {"action": "dup"}, policy)
    r2 = registry.call("marvis_second", {"action": "dup"}, policy)

    assert r1.ok is True and r1.data == {"handler": "marvis.tools.help:help"}
    assert r2.ok is True and r2.data == {"handler": "marvis.tools.search:search"}
    assert calls == ["marvis.tools.help:help", "marvis.tools.search:search"]


def test_handler_policy_error_maps_to_structured_error():
    reg = ToolRegistry.load()

    def deny(args, policy):
        raise PolicyError(POLICY_DENIED, "not allowed", hint="use a safe path")

    reg._handlers["marvis.tools.search:search"] = deny
    r = reg.call("marvis_search", {"action": "search", "root": "."})
    assert r.ok is False
    assert r.error.code == POLICY_DENIED
    assert r.error.message == "not allowed"
    assert r.error.hint == "use a safe path"


def test_handler_non_tool_result_is_internal():
    reg = ToolRegistry.load()
    reg._handlers["marvis.tools.search:search"] = lambda args, policy: {"ok": True}
    r = reg.call("marvis_search", {"action": "search", "root": "."})
    assert r.ok is False and r.error.code == INTERNAL


def test_platform_refusal_precedes_handler():
    reg = ToolRegistry.load()
    called = []
    reg._handlers["marvis.tools.search:search"] = lambda args, policy: called.append(True)
    policy = Policy.from_env()
    policy.platform = "plan9"
    r = reg.call("marvis_search", {"action": "search", "root": "."}, policy)
    assert r.ok is False and r.error.code == UNSUPPORTED_PLATFORM
    assert "windows" in (r.error.hint or "")
    assert called == []


def test_non_object_arguments_and_unhashable_action_are_invalid():
    reg = ToolRegistry.load()
    r = reg.call("marvis_search", None)
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    r = reg.call("marvis_search", {"action": ["search"], "root": "."})
    assert r.ok is False and r.error.code == INVALID_ARGUMENT


def test_mcp_tools_describe_actions_and_annotations():
    tools = ToolRegistry.load().mcp_tools()
    by_name = {candidate.name: candidate for candidate in tools}
    assert {"marvis_search", "marvis_read", "marvis_help"} <= set(by_name)
    tool = by_name["marvis_search"]
    assert isinstance(tool, ToolDefinition)
    assert tool.name == "marvis_search"
    assert tool.description == "按名称、内容、大小、时间或正则搜索文件 动作: search（搜索文件）"
    assert tool.input_schema["required"] == ["action"]
    assert set(tool.annotations) == {
        "title",
        "readOnlyHint",
        "destructiveHint",
        "idempotentHint",
        "openWorldHint",
    }
    assert tool.annotations["title"] == "文件搜索"
    assert tool.annotations["readOnlyHint"] is True
    assert tool.annotations["idempotentHint"] is True
    assert tool.annotations["destructiveHint"] is False
    assert tool.annotations["openWorldHint"] is False


def test_annotations_derive_from_risks():
    mixed = _group([_spec("x", risk="read"), _spec("y", risk="network")])
    assert annotations_for(mixed) == {
        "title": "A",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    }
    destructive = _group([_spec("z", risk="destructive")])
    assert annotations_for(destructive)["destructiveHint"] is True
    assert annotations_for(destructive)["readOnlyHint"] is False
    assert annotations_for(destructive)["openWorldHint"] is False


def test_build_group_schema_unions_properties():
    first = _spec(
        "x",
        schema=_object_schema(
            root={"type": "string", "description": "根目录"},
            limit={"type": "integer", "description": "上限"},
        ),
    )
    second = _spec(
        "y",
        schema=_object_schema(
            root={"type": "string", "description": "根目录"},
            days={"type": "integer", "description": "天数"},
        ),
    )
    schema = build_group_schema(_group([first, second]))
    assert schema["type"] == "object"
    assert schema["required"] == ["action"]
    assert schema["properties"]["action"] == {
        "type": "string",
        "enum": ["x", "y"],
        "description": "动作名",
    }
    assert set(schema["properties"]) == {"action", "root", "limit", "days"}


def test_conflicting_property_types_raise_manifest_error(tmp_path):
    def action(action_id, root_type):
        return {
            "id": action_id,
            "title": action_id.upper(),
            "summary": action_id,
            "risk": "read",
            "platforms": ["linux"],
            "handler": "marvis.tools.help:help",
            "input_schema": {
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {"const": action_id, "description": "动作名"},
                    "root": {"type": root_type, "description": "根目录"},
                },
            },
        }

    payload = {
        "version": 3,
        "groups": [
            {
                "group": "a",
                "mcp_name": "marvis_a",
                "title": "A",
                "summary": "a",
                "actions": [action("x", "string"), action("y", "integer")],
            }
        ],
    }
    path = tmp_path / "m.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ManifestError) as excinfo:
        ToolRegistry.load(path)
    message = str(excinfo.value)
    assert "marvis_a" in message
    assert "root" in message


def test_validate_args_accepts_valid_payload():
    schema = _object_schema(
        root={"type": "string"},
        limit={"type": "integer", "minimum": 1, "maximum": 500},
        mode={"type": "string", "enum": ["name", "regex"]},
        tags={"type": "array", "items": {"type": "string"}},
    )
    valid = {
        "action": "search",
        "root": ".",
        "limit": 10,
        "mode": "name",
        "tags": ["a", "b"],
    }
    assert validate_args(schema, valid) == []


def test_validate_args_rejects_unknown_key():
    schema = {**_object_schema(root={"type": "string"}), "additionalProperties": False}
    problems = validate_args(schema, {"action": "search", "root": ".", "bogus": 1})
    assert any("bogus" in problem and "unknown" in problem for problem in problems)


def test_validate_args_allows_unknown_keys_when_additional_properties_absent():
    schema = _object_schema(root={"type": "string"})
    assert validate_args(schema, {"action": "search", "root": ".", "bogus": 1}) == []


def test_validate_args_allows_unknown_keys_when_additional_properties_true():
    schema = {**_object_schema(root={"type": "string"}), "additionalProperties": True}
    assert validate_args(schema, {"action": "search", "root": ".", "extra": True}) == []


def test_validate_args_accepts_free_form_object():
    schema = _object_schema(params={"type": "object", "description": "自由参数对象"})
    payload = {"action": "search", "params": {"project_name": "mavis", "count": 3}}
    assert validate_args(schema, payload) == []


def test_registry_workflow_run_params_roundtrip(monkeypatch, tmp_path):
    """注册表路径必须接受自由 params 对象并完成 dry-run → execute。"""
    from marvis.core import workflow as workflow_core

    calls = []
    monkeypatch.setattr(
        workflow_core,
        "get_workflow",
        lambda name: {"name": name, "steps": []},
    )
    monkeypatch.setattr(
        workflow_core,
        "run_workflow",
        lambda name, params=None: calls.append((name, params))
        or {"workflow": name, "results": []},
    )
    monkeypatch.setenv("MARVIS_ALLOW_EXEC", "1")
    monkeypatch.setenv("MARVIS_ALLOW_WRITE", "1")
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
    )
    policy.platform = "windows"
    registry = get_registry()

    preview = registry.call(
        "marvis_workflow",
        {"action": "workflow_run", "name": "demo", "params": {"project_name": "mavis"}},
        policy,
    )
    assert preview.ok is True
    assert preview.meta["dry_run"] is True
    assert calls == []

    executed = registry.call(
        "marvis_workflow",
        {
            "action": "workflow_run",
            "name": "demo",
            "params": {"project_name": "mavis"},
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert calls == [("demo", {"project_name": "mavis"})]


def test_load_manifest_applies_strict_root_schema():
    groups = load_manifest()
    assert groups
    for group in groups:
        for action in group.actions:
            assert action.input_schema.get("additionalProperties") is False, (
                f"{group.mcp_name}:{action.id}"
            )


def test_load_manifest_respects_explicit_root_opt_out(tmp_path):
    payload = {
        "version": 3,
        "groups": [
            {
                "group": "a",
                "mcp_name": "marvis_a",
                "title": "A",
                "summary": "a",
                "actions": [
                    {
                        "id": "x",
                        "title": "X",
                        "summary": "x",
                        "risk": "read",
                        "platforms": ["windows"],
                        "handler": "marvis.tools.help:help",
                        "input_schema": {
                            "type": "object",
                            "required": ["action"],
                            "additionalProperties": True,
                            "properties": {
                                "action": {"const": "x", "description": "动作名"}
                            },
                        },
                    }
                ],
            }
        ],
    }
    path = tmp_path / "m.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    groups = load_manifest(path)
    assert groups[0].actions[0].input_schema["additionalProperties"] is True


def test_registry_rejects_unknown_top_level_key(monkeypatch, tmp_path):
    monkeypatch.delenv("MARVIS_ALLOW_EXEC", raising=False)
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
    )
    policy.platform = "windows"
    result = get_registry().call(
        "marvis_task", {"action": "task_list", "bogus": 1}, policy
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_workflow_params_object_stays_free_form_after_root_strictness():
    action = get_registry().action("marvis_workflow", "workflow_run")
    assert action is not None
    payload = {"action": "workflow_run", "name": "x", "params": {"anything": "y"}}
    assert validate_args(action.input_schema, payload) == []


def test_validate_args_rejects_bool_for_integer():
    schema = _object_schema(root={"type": "string"}, limit={"type": "integer"})
    problems = validate_args(schema, {"action": "search", "root": ".", "limit": True})
    assert problems and "limit" in problems[0]
    assert validate_args(schema, {"action": "search", "root": ".", "limit": 3}) == []
    assert validate_args(schema, {"action": "search", "root": ".", "limit": 3.0}) != []


def test_validate_args_number_accepts_int_but_not_bool():
    schema = _object_schema(root={"type": "string"}, size={"type": "number"})
    base = {"action": "search", "root": "."}
    assert validate_args(schema, {**base, "size": 2}) == []
    assert validate_args(schema, {**base, "size": 2.5}) == []
    assert validate_args(schema, {**base, "size": True}) != []


def test_validate_args_enum_and_const():
    schema = _object_schema(
        root={"type": "string"},
        mode={"type": "string", "enum": ["name", "regex"]},
    )
    assert validate_args(schema, {"action": "search", "root": ".", "mode": "regex"}) == []
    problems = validate_args(schema, {"action": "other", "root": ".", "mode": "fuzzy"})
    assert any("action" in problem for problem in problems)
    assert any("mode" in problem for problem in problems)


def test_validate_args_minimum_and_maximum():
    schema = _object_schema(
        root={"type": "string"},
        limit={"type": "integer", "minimum": 1, "maximum": 500},
    )
    base = {"action": "search", "root": "."}
    assert validate_args(schema, {**base, "limit": 0}) != []
    assert validate_args(schema, {**base, "limit": 501}) != []
    assert validate_args(schema, {**base, "limit": 1}) == []
    assert validate_args(schema, {**base, "limit": 500}) == []


def test_validate_args_items_and_nested_object():
    schema = _object_schema(
        filters={
            "type": "array",
            "items": {
                "type": "object",
                "required": ["field"],
                "properties": {"field": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    )
    base = {"action": "search"}
    assert validate_args(schema, {**base, "filters": [{"field": "size"}]}) == []
    problems = validate_args(schema, {**base, "filters": [{"field": 1}, {"oops": True}]})
    assert any("filters[0].field" in problem for problem in problems)
    assert any("filters[1].field" in problem for problem in problems)
    assert any("filters[1].oops" in problem for problem in problems)


def test_validate_args_required_message_names_parameter():
    schema = {"type": "object", "required": ["root"], "properties": {"root": {"type": "string"}}}
    assert validate_args(schema, {}) == ["root: required parameter is missing"]


def test_import_does_not_build_registry_and_get_registry_is_cached():
    import marvis.tools as tools

    importlib.reload(tools)
    assert tools._REGISTRY is None
    registry = tools.get_registry()
    assert registry is tools.get_registry()
    assert tools._REGISTRY is registry
    assert get_registry() is not None
