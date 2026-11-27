"""能力清单测试：加载 base.json 与各类校验失败场景。"""

import json

import pytest

from marvis.capabilities import ManifestError, load_manifest


def _action(**overrides):
    action = {
        "id": "x",
        "title": "X",
        "summary": "x",
        "risk": "read",
        "platforms": ["linux"],
        "handler": "marvis.tools.help:help",
        "input_schema": {
            "type": "object",
            "properties": {"action": {"const": "x", "description": "动作名"}},
            "required": ["action"],
        },
    }
    action.update(overrides)
    return action


def _group(**overrides):
    group = {
        "group": "a",
        "mcp_name": "marvis_a",
        "title": "A",
        "summary": "a",
        "actions": [],
    }
    group.update(overrides)
    return group


def _manifest(*groups, version=3):
    return {"version": version, "groups": list(groups)}


def _write(tmp_path, data):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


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


def test_rejects_wrong_version(tmp_path):
    p = _write(tmp_path, _manifest(version=2))
    with pytest.raises(ManifestError, match="version"):
        load_manifest(p)


def test_rejects_duplicate_action_id(tmp_path):
    data = _manifest(
        _group(group="a", mcp_name="marvis_a", actions=[_action()]),
        _group(group="b", mcp_name="marvis_b", actions=[_action()]),
    )
    p = _write(tmp_path, data)
    with pytest.raises(ManifestError, match="action id"):
        load_manifest(p)


def test_rejects_invalid_mcp_name(tmp_path):
    p = _write(tmp_path, _manifest(_group(mcp_name="search")))
    with pytest.raises(ManifestError, match="mcp_name"):
        load_manifest(p)


def test_rejects_duplicate_group_name(tmp_path):
    data = _manifest(
        _group(group="a", mcp_name="marvis_a"),
        _group(group="a", mcp_name="marvis_b"),
    )
    p = _write(tmp_path, data)
    with pytest.raises(ManifestError, match="group name"):
        load_manifest(p)


def test_rejects_empty_platforms(tmp_path):
    p = _write(tmp_path, _manifest(_group(actions=[_action(platforms=[])])))
    with pytest.raises(ManifestError, match="platforms"):
        load_manifest(p)


def test_rejects_unknown_platform(tmp_path):
    p = _write(tmp_path, _manifest(_group(actions=[_action(platforms=["plan9"])])))
    with pytest.raises(ManifestError, match="platform"):
        load_manifest(p)


def test_rejects_bad_handler(tmp_path):
    p = _write(tmp_path, _manifest(_group(actions=[_action(handler="not-a-handler")])))
    with pytest.raises(ManifestError, match="handler"):
        load_manifest(p)


def test_rejects_unimportable_handler_module(tmp_path):
    p = _write(
        tmp_path,
        _manifest(_group(actions=[_action(handler="marvis.tools.missing_module:run")])),
    )
    with pytest.raises(ManifestError, match="not importable"):
        load_manifest(p)


def test_rejects_missing_handler_function(tmp_path):
    p = _write(
        tmp_path,
        _manifest(_group(actions=[_action(handler="marvis.tools.help:missing_function")])),
    )
    with pytest.raises(ManifestError, match="not callable"):
        load_manifest(p)


def test_rejects_missing_action_const(tmp_path):
    action = _action()
    del action["input_schema"]["properties"]["action"]
    p = _write(tmp_path, _manifest(_group(actions=[action])))
    with pytest.raises(ManifestError, match="action"):
        load_manifest(p)


def test_rejects_action_const_mismatch(tmp_path):
    action = _action()
    action["input_schema"]["properties"]["action"]["const"] = "other"
    p = _write(tmp_path, _manifest(_group(actions=[action])))
    with pytest.raises(ManifestError, match="action"):
        load_manifest(p)


def test_rejects_required_without_action(tmp_path):
    action = _action()
    action["input_schema"]["required"] = ["root"]
    p = _write(tmp_path, _manifest(_group(actions=[action])))
    with pytest.raises(ManifestError, match="required"):
        load_manifest(p)


def test_rejects_property_without_description(tmp_path):
    action = _action()
    action["input_schema"]["properties"]["root"] = {"type": "string"}
    p = _write(tmp_path, _manifest(_group(actions=[action])))
    with pytest.raises(ManifestError, match="description"):
        load_manifest(p)


def test_rejects_enum_without_default(tmp_path):
    action = _action()
    action["input_schema"]["properties"]["mode"] = {
        "type": "string",
        "description": "搜索模式",
        "enum": ["name"],
    }
    p = _write(tmp_path, _manifest(_group(actions=[action])))
    with pytest.raises(ManifestError, match="enum"):
        load_manifest(p)
