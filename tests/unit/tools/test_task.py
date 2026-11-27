"""``marvis_task`` 处理器测试：执行门控、确认令牌、NOT_FOUND 与注册脚本去插值。

核心入口（``list_tasks``/``get_task``/``run_task``/``delete_task``）与
``run_powershell_env`` 全部被替换，测试不会创建计划任务、删除任务或执行任何命令。
"""

import pytest

from marvis.contracts import (
    INTERNAL,
    INVALID_ARGUMENT,
    NOT_FOUND,
    POLICY_DENIED,
    UNSUPPORTED_PLATFORM,
)
from marvis.core import task_scheduler
from marvis.policy import Policy
from marvis.tools import task

TASK = {"name": "demo", "type": "script", "command": "echo hi", "schedule": "daily:09:00"}


def _policy(monkeypatch, tmp_path, *, exec_allowed=False):
    if exec_allowed:
        monkeypatch.setenv("MARVIS_ALLOW_EXEC", "1")
    else:
        monkeypatch.delenv("MARVIS_ALLOW_EXEC", raising=False)
    monkeypatch.setenv("MARVIS_ALLOW_WRITE", "1")
    return Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
    )


# --- list -----------------------------------------------------------------


def test_list_returns_untrusted_items(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "list_tasks", lambda: [TASK])
    result = task.list_tasks_action({"action": "task_list"}, _policy(monkeypatch, tmp_path))
    assert result.ok is True
    assert result.data["items"] == [TASK]
    assert result.data["count"] == 1
    assert result.meta["untrusted"] is True


def test_list_is_windows_only(monkeypatch, tmp_path):
    policy = _policy(monkeypatch, tmp_path)
    policy.platform = "linux"
    result = task.list_tasks_action({"action": "task_list"}, policy)
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM


def test_list_maps_core_exception_to_internal(monkeypatch, tmp_path):
    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(task_scheduler, "list_tasks", broken)
    result = task.list_tasks_action({"action": "task_list"}, _policy(monkeypatch, tmp_path))
    assert result.ok is False
    assert result.error.code == INTERNAL


# --- run ------------------------------------------------------------------


def test_run_requires_exec_even_for_dry_run(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: called.append(name) or TASK)
    result = task.run_task_action(
        {"action": "task_run", "name": "demo"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert called == []


def test_run_rejects_missing_name(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: called.append(name) or TASK)
    result = task.run_task_action(
        {"action": "task_run"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT
    assert called == []


def test_run_missing_task_is_not_found_without_token(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: None)
    result = task.run_task_action(
        {"action": "task_run", "name": "ghost"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == NOT_FOUND
    assert "confirm_token" not in result.meta


def test_run_previews_stored_task(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    result = task.run_task_action(
        {"action": "task_run", "name": "demo"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is True
    assert result.meta["dry_run"] is True
    assert result.meta["untrusted"] is True
    assert result.meta["confirm_token"]
    assert result.data["name"] == "demo"
    assert result.data["note"]


def test_run_execute_without_token_is_denied(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    result = task.run_task_action(
        {"action": "task_run", "name": "demo", "dry_run": False},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_run_executes_with_token(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    monkeypatch.setattr(
        task_scheduler,
        "run_task",
        lambda name: calls.append(name) or {"task": name, "status": "success"},
    )
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = task.run_task_action({"action": "task_run", "name": "demo"}, policy)
    executed = task.run_task_action(
        {
            "action": "task_run",
            "name": "demo",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert executed.meta["untrusted"] is True
    assert executed.data["task"] == "demo"
    assert calls == ["demo"]


def test_run_token_is_bound_to_name(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK, name=name))
    monkeypatch.setattr(task_scheduler, "run_task", lambda name: called.append(name) or {})
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = task.run_task_action({"action": "task_run", "name": "demo"}, policy)
    executed = task.run_task_action(
        {
            "action": "task_run",
            "name": "other",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is False
    assert executed.error.code == POLICY_DENIED
    assert called == []


# --- delete ---------------------------------------------------------------


def test_delete_requires_exec_even_for_dry_run(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: called.append(name) or TASK)
    result = task.delete_task_action(
        {"action": "task_delete", "name": "demo"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert called == []


def test_delete_missing_task_is_not_found(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: None)
    monkeypatch.setattr(task_scheduler, "delete_task", lambda name: called.append(name) or True)
    result = task.delete_task_action(
        {"action": "task_delete", "name": "ghost"},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == NOT_FOUND
    assert called == []


def test_delete_previews_and_executes(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    monkeypatch.setattr(
        task_scheduler, "delete_task", lambda name: calls.append(name) or True
    )
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = task.delete_task_action({"action": "task_delete", "name": "demo"}, policy)
    assert preview.ok is True
    assert preview.meta["dry_run"] is True
    assert preview.meta["untrusted"] is True
    assert preview.data["name"] == "demo"

    executed = task.delete_task_action(
        {
            "action": "task_delete",
            "name": "demo",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert executed.data is True
    assert calls == ["demo"]


def test_delete_false_after_existence_check_is_not_found(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    monkeypatch.setattr(task_scheduler, "delete_task", lambda name: False)
    policy = _policy(monkeypatch, tmp_path, exec_allowed=True)
    preview = task.delete_task_action({"action": "task_delete", "name": "demo"}, policy)
    executed = task.delete_task_action(
        {
            "action": "task_delete",
            "name": "demo",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is False
    assert executed.error.code == NOT_FOUND


# --- 注册脚本去插值 -------------------------------------------------------


def test_create_task_registration_passes_inputs_via_env(monkeypatch, tmp_path):
    captured = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = env_params
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "TASK_DIR", str(tmp_path / "tasks"))
    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)

    hostile_name = "x' ; calc ; '"
    hostile_url = "http://8.8.8.8/' ; calc ; '"
    task_scheduler.create_task(
        hostile_name,
        "url-ping",
        url=hostile_url,
        schedule="daily:09:00",
    )

    script = captured["script"]
    env_params = captured["env"]
    assert "$env:MARVIS_TASK_EXEC" in script
    assert "$env:MARVIS_TASK_NAME" in script
    assert "$env:MARVIS_TASK_DESC" in script
    assert "$trigger = New-ScheduledTaskTrigger -Daily" in script
    for text in (hostile_name, hostile_url):
        assert any(text in value for value in env_params.values())
        assert text not in script


def test_create_task_script_command_passes_via_env(monkeypatch, tmp_path):
    captured = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = env_params
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "TASK_DIR", str(tmp_path / "tasks"))
    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)

    hostile_command = "echo owned & calc.exe"
    task_scheduler.create_task("safe-name", "script", command=hostile_command, schedule="daily:09:00")

    script = captured["script"]
    assert any(hostile_command in value for value in captured["env"].values())
    assert hostile_command not in script


# --- 清单与注册表 ---------------------------------------------------------


def test_create_action_is_not_registered(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    result = get_registry().call(
        "marvis_task",
        {"action": "create", "name": "x"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_registry_exposes_task_actions(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    registry = get_registry()
    group = registry.group("marvis_task")
    assert group is not None
    assert [action.id for action in group.actions] == [
        "task_list",
        "task_run",
        "task_delete",
    ]
    assert all(action.platforms == ("windows",) for action in group.actions)


def test_registry_enforces_task_exec_gate(monkeypatch, tmp_path):
    from marvis.tools import get_registry

    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    result = get_registry().call(
        "marvis_task",
        {"action": "task_run", "name": "demo"},
        _policy(monkeypatch, tmp_path),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


@pytest.mark.parametrize("action", ["task_run", "task_delete"])
def test_registry_requires_name(monkeypatch, tmp_path, action):
    from marvis.tools import get_registry

    result = get_registry().call(
        "marvis_task",
        {"action": action},
        _policy(monkeypatch, tmp_path, exec_allowed=True),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT
