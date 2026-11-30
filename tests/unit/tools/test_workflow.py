"""``marvis_workflow`` 处理器测试：执行门控、params 注入防护与模板列表。

核心入口（``list_workflows``/``builtin_templates``/``get_workflow``/``run_workflow``）
全部被替换，测试不会执行任何工作流步骤。
"""

import pytest

from marvis.contracts import INTERNAL, INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.core import workflow as workflow_core
from marvis.policy import Policy
from marvis.tools import workflow

WF = {
    "name": "demo",
    "steps": [{"type": "command", "name": "echo", "command": "echo {{project_name}}"}],
}


def _policy(monkeypatch, tmp_path, *, exec_allowed=False):
    if exec_allowed:
        monkeypatch.setenv("MARVIS_ALLOW_EXEC", "1")
    else:
        monkeypatch.delenv("MARVIS_ALLOW_EXEC", raising=False)
    monkeypatch.setenv("MARVIS_ALLOW_WRITE", "1")
    # 工作流目录重定向到 tmp，避免任何测试写入 ~/.marvis。
    monkeypatch.setattr(workflow_core, "_workflow_dir", lambda: str(tmp_path / "workflows"))
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
    )
    policy.platform = "windows"
    return policy


def _forbidden(*args, **kwargs):
    raise AssertionError("门控拒绝时不得调用核心执行入口")


# --- list -----------------------------------------------------------------


def test_list_returns_custom_and_templates(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow_core, "list_workflows", lambda: [WF])
    monkeypatch.setattr(workflow_core, "builtin_templates", lambda: {"tpl": {"steps": []}})
    result = workflow.list_action({"action": "workflow_list"}, _policy(monkeypatch, tmp_path))
    assert result.ok is True
    assert result.data == {"custom": [WF], "templates": {"tpl": {"steps": []}}}
    assert result.meta["untrusted"] is True


@pytest.mark.parametrize("platform_name", ["windows", "linux", "darwin"])
def test_list_supports_all_platforms(monkeypatch, tmp_path, platform_name):
    monkeypatch.setattr(workflow_core, "list_workflows", lambda: [])
    monkeypatch.setattr(workflow_core, "builtin_templates", lambda: {})
    policy = _policy(monkeypatch, tmp_path)
    policy.platform = platform_name
    result = workflow.list_action({"action": "workflow_list"}, policy)
    assert result.ok is True


def test_list_maps_core_exception_to_internal(monkeypatch, tmp_path):
    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(workflow_core, "list_workflows", broken)
    monkeypatch.setattr(workflow_core, "builtin_templates", lambda: {})
    result = workflow.list_action({"action": "workflow_list"}, _policy(monkeypatch, tmp_path))
    assert result.ok is False
    assert result.error.code == INTERNAL


# --- run ------------------------------------------------------------------


def test_run_requires_exec_even_for_dry_run(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(
        workflow_core, "get_workflow", lambda name: called.append(name) or WF
    )
    monkeypatch.setattr(workflow_core, "run_workflow", _forbidden)
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert called == []


def test_run_rejects_missing_name(monkeypatch, tmp_path):
    result = workflow.run_action(
        {"action": "workflow_run"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_run_missing_workflow_is_not_found(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: None)
    monkeypatch.setattr(workflow_core, "run_workflow", lambda name, params=None: called.append(name))
    result = workflow.run_action(
        {"action": "workflow_run", "name": "ghost"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == NOT_FOUND
    assert "confirm_token" not in result.meta
    assert called == []


def test_run_previews_workflow_and_params(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "params": {"project_name": "mavis"}},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is True
    assert result.meta["dry_run"] is True
    assert result.meta["untrusted"] is True
    assert result.meta["confirm_token"]
    assert result.data["workflow"]["name"] == "demo"
    assert result.data["params"] == {"project_name": "mavis"}


def test_run_execute_without_token_is_denied(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))
    monkeypatch.setattr(workflow_core, "run_workflow", _forbidden)
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "dry_run": False},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_run_executes_with_token(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))
    monkeypatch.setattr(
        workflow_core,
        "run_workflow",
        lambda name, params=None: calls.append((name, params))
        or {"workflow": name, "results": []},
    )
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "params": {"project_name": "mavis"}},
        policy,
    )
    executed = workflow.run_action(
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
    assert executed.meta["untrusted"] is True
    assert calls == [("demo", {"project_name": "mavis"})]


def test_run_maps_core_exception_to_internal(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))

    def broken(name, params=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(workflow_core, "run_workflow", broken)
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = workflow.run_action({"action": "workflow_run", "name": "demo"}, policy)
    executed = workflow.run_action(
        {
            "action": "workflow_run",
            "name": "demo",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is False
    assert executed.error.code == INTERNAL


# --- params 注入防护 ------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"project_name": "a b"},
        {"project_name": "a;calc"},
        {"project_name": "a'calc"},
        {'project_name': 'a"calc'},
        {"project_name": "a&calc"},
        {"project_name": "a|calc"},
        {"project_name": "a$calc"},
        {"project_name": "a`calc"},
        {"project_name": "a\ncalc"},
        {"project_name": "a\rcalc"},
        {"project_name": "%PATH%"},
        {"project_name": "mаvis"},  # 西里尔字母 а
        {"project_name": "{x}"},
        {"project_name": "a>b"},
        {"project_name": "a<b"},
        {"project_name": "a(b)"},
        {"project_name": "a" * 201},
        {"bad key": "safe"},
        {"bad;key": "safe"},
        {"": "safe"},
        {"project_name": ["x"]},
        {"project_name": True},
        {"project_name": None},
    ],
)
def test_run_rejects_unsafe_params(monkeypatch, tmp_path, params):
    called = []
    monkeypatch.setattr(
        workflow_core, "get_workflow", lambda name: called.append("get") or dict(WF)
    )
    monkeypatch.setattr(
        workflow_core,
        "run_workflow",
        lambda name, params=None: called.append("run") or {},
    )
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "params": params},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT
    assert called == []


@pytest.mark.parametrize("params", [["x"], "string", 5, True])
def test_run_rejects_non_object_params(monkeypatch, tmp_path, params):
    called = []
    monkeypatch.setattr(
        workflow_core, "get_workflow", lambda name: called.append("get") or dict(WF)
    )
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "params": params},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT
    assert called == []


def test_run_accepts_safe_params(monkeypatch, tmp_path):
    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))
    result = workflow.run_action(
        {"action": "workflow_run", "name": "demo", "params": {"project_name": "demo-1.0:/x@y"}},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is True
    assert result.meta["dry_run"] is True


# --- 清单与注册表 ---------------------------------------------------------


def test_create_action_is_not_registered(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    result = get_registry().call(
        "marvis_workflow",
        {"action": "create", "name": "x"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_registry_exposes_workflow_actions(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    registry = get_registry()
    group = registry.group("marvis_workflow")
    assert group is not None
    assert [action.id for action in group.actions] == ["workflow_list", "workflow_run"]
    assert all(
        action.platforms == ("windows", "linux", "darwin") for action in group.actions
    )


def test_registry_enforces_workflow_exec_gate(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    monkeypatch.setattr(workflow_core, "get_workflow", lambda name: dict(WF))
    result = get_registry().call(
        "marvis_workflow",
        {"action": "workflow_run", "name": "demo"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
