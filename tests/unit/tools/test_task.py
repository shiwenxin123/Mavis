"""``marvis_task`` 处理器测试：执行门控、确认令牌、NOT_FOUND 与注册脚本去插值。

核心入口（``list_tasks``/``get_task``/``run_task``/``delete_task``）与
``run_powershell_env`` 全部被替换，测试不会创建计划任务、删除任务或执行任何命令。
"""

import json
import sys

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
    # 平台显式固定为 windows，避免依赖测试宿主；TASK_DIR 重定向到 tmp，防止写入 ~/.marvis。
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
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
    monkeypatch.setattr(task_scheduler, "run_task", _forbidden)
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
    monkeypatch.setattr(task_scheduler, "run_task", _forbidden)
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


def test_run_failed_command_result_stays_data(monkeypatch, tmp_path):
    """命令已执行但失败（带 status 与 error）必须保留结果数据，而不是映射成错误。"""
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: dict(TASK))
    failed = {
        "task": "demo",
        "time": "2026-11-27 10:00:00",
        "status": "failed",
        "output": "partial output",
        "error": "boom",
    }
    monkeypatch.setattr(task_scheduler, "run_task", lambda name: dict(failed))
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
    assert executed.data["status"] == "failed"
    assert executed.data["output"] == "partial output"
    assert executed.data["error"] == "boom"


# --- delete ---------------------------------------------------------------


def test_delete_requires_exec_even_for_dry_run(monkeypatch, tmp_path):
    called = []
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: called.append(name) or TASK)
    monkeypatch.setattr(task_scheduler, "delete_task", _forbidden)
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
    # 预览时任务存在，执行返回 False 且复查已不存在 → 并发删除 → NOT_FOUND。
    responses = [dict(TASK), None]
    monkeypatch.setattr(task_scheduler, "get_task", lambda name: responses.pop(0))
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


def test_delete_false_with_record_remaining_is_internal(monkeypatch, tmp_path):
    # 注销失败时核心层保留记录，必须报 INTERNAL 而不是 NOT_FOUND。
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
    assert executed.error.code == INTERNAL


# --- 注册脚本去插值 -------------------------------------------------------


def test_create_task_registration_passes_inputs_via_env(monkeypatch, tmp_path):
    captured = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = env_params
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)

    hostile_name = "x' ; calc ; '"
    url = "http://8.8.8.8/task-token-abc"
    task_scheduler.create_task(
        hostile_name,
        "url-ping",
        url=url,
        schedule="daily:09:00",
    )

    script = captured["script"]
    env_params = captured["env"]
    assert "$env:MARVIS_TASK_EXEC" in script
    assert "$env:MARVIS_TASK_NAME" in script
    assert "$env:MARVIS_TASK_DESC" in script
    assert "$trigger = New-ScheduledTaskTrigger -Daily" in script
    for text in (hostile_name, url):
        assert any(text in value for value in env_params.values())
        assert text not in script


def test_create_task_script_command_passes_via_env(monkeypatch, tmp_path):
    captured = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = env_params
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)

    hostile_command = "echo owned & calc.exe"
    task_scheduler.create_task(
        "safe-name", "script", command=hostile_command, schedule="daily:09:00"
    )

    script = captured["script"]
    assert any(hostile_command in value for value in captured["env"].values())
    assert hostile_command not in script


# --- schedule 白名单 ------------------------------------------------------


@pytest.mark.parametrize(
    "schedule,expected",
    [
        ("daily:09:00", "New-ScheduledTaskTrigger -Daily -At '09:00'"),
        ("daily:23:59", "New-ScheduledTaskTrigger -Daily -At '23:59'"),
        ("weekly:monday:09:30", "New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At '09:30'"),
        ("hourly", "New-ScheduledTaskTrigger -Once -RepetitionInterval (New-TimeSpan -Hours 1)"),
        ("every:15min", "New-ScheduledTaskTrigger -Once -RepetitionInterval (New-TimeSpan -Minutes 15)"),
        ("every:2h", "New-ScheduledTaskTrigger -Once -RepetitionInterval (New-TimeSpan -Hours 2)"),
    ],
)
def test_parse_schedule_accepts_valid_rules(schedule, expected):
    assert task_scheduler._parse_schedule(schedule) == expected


@pytest.mark.parametrize(
    "schedule",
    [
        "daily:09'; calc; ':00",
        "daily:25:00",
        "daily:09:60",
        "daily:09",
        "weekly:Funday:09:00",
        "weekly:Monday:99:99",
        "weekly:Monday:09'; calc; '",
        "every:abc",
        "every:0min",
        "every:5x",
    ],
)
def test_parse_schedule_rejects_invalid_rules(schedule):
    with pytest.raises(ValueError):
        task_scheduler._parse_schedule(schedule)


def test_create_task_rejects_unsafe_schedule_before_writing(monkeypatch, tmp_path):
    captured = []
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    monkeypatch.setattr(
        task_scheduler,
        "run_powershell_env",
        lambda *args, **kwargs: captured.append(args) or ("", "", 0),
    )
    with pytest.raises(ValueError):
        task_scheduler.create_task(
            "demo", "script", command="echo hi", schedule="daily:09'; calc; ':00"
        )
    assert captured == []
    assert list((tmp_path / "tasks").glob("*.json")) == []


# --- exec 命令分支的注入防护 ----------------------------------------------


def _capture_register(monkeypatch, tmp_path):
    captured = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = env_params
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)
    return captured


def test_create_task_rejects_unsafe_url(monkeypatch, tmp_path):
    captured = _capture_register(monkeypatch, tmp_path)
    for url in [
        "http://8.8.8.8/' ; calc ; '",
        "http://8.8.8.8/a b",
        "file:///C:/Windows/win.ini",
        "javascript:alert(1)",
    ]:
        with pytest.raises(ValueError):
            task_scheduler.create_task("demo", "url-ping", url=url, schedule="daily:09:00")
    assert captured == {}
    assert list((tmp_path / "tasks").glob("*.json")) == []


def test_remind_message_escapes_single_quotes(monkeypatch, tmp_path):
    captured = _capture_register(monkeypatch, tmp_path)
    task_scheduler.create_task(
        "demo", "remind", command="it's me", schedule="daily:09:00"
    )
    exec_cmd = captured["env"]["MARVIS_TASK_EXEC"]
    assert "it''s me" in exec_cmd
    assert "it's me" not in exec_cmd


def test_default_command_uses_sanitized_name(monkeypatch, tmp_path):
    captured = _capture_register(monkeypatch, tmp_path)
    hostile_name = "x'; calc; '"
    task_scheduler.create_task(
        hostile_name, "file-watch", watch_path=str(tmp_path), schedule="daily:09:00"
    )
    exec_cmd = captured["env"]["MARVIS_TASK_EXEC"]
    sanitized = "".join(c if c.isalnum() or c in "-_" else "_" for c in hostile_name)
    assert f"run_task('{sanitized}')" in exec_cmd
    assert f"run_task('{hostile_name}')" not in exec_cmd


# --- delete_task 注销结果 --------------------------------------------------


def _write_task_record(tmp_path, name="demo"):
    directory = tmp_path / "tasks"
    directory.mkdir(exist_ok=True)
    path = directory / f"{name}.json"
    path.write_text(json.dumps({"name": name}), encoding="utf-8")
    return path


def test_delete_task_keeps_record_when_unregister_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    path = _write_task_record(tmp_path)
    monkeypatch.setattr(
        task_scheduler,
        "run_powershell_env",
        lambda *args, **kwargs: ("", "Access is denied", 1),
    )
    assert task_scheduler.delete_task("demo") is False
    assert path.exists()


def test_delete_task_treats_missing_registration_as_success(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    path = _write_task_record(tmp_path)
    monkeypatch.setattr(
        task_scheduler,
        "run_powershell_env",
        lambda *args, **kwargs: (
            "",
            "No MSFT_ScheduledTask objects found with property 'TaskName'",
            1,
        ),
    )
    assert task_scheduler.delete_task("demo") is True
    assert not path.exists()


def test_delete_task_returns_true_and_removes_record_on_success(monkeypatch, tmp_path):
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tmp_path / "tasks"))
    path = _write_task_record(tmp_path)
    monkeypatch.setattr(
        task_scheduler, "run_powershell_env", lambda *args, **kwargs: ("", "", 0)
    )
    assert task_scheduler.delete_task("demo") is True
    assert not path.exists()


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


# --- core run output decoding --------------------------------------------


def test_run_task_decodes_undecodable_output_without_raising(monkeypatch, tmp_path):
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    helper = tmp_path / "emit_invalid_utf8.py"
    helper.write_bytes(b"import sys; sys.stdout.buffer.write(bytes([0xd6, 0xd0]))")
    record = {
        "name": "bad-bytes",
        "type": "script",
        "command": f'"{sys.executable}" "{helper}"',
        "run_count": 0,
    }
    (tasks_dir / "bad-bytes.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tasks_dir))

    result = task_scheduler.run_task("bad-bytes")

    assert result["status"] == "success"
    assert isinstance(result["output"], str)
    assert "�" in result["output"]
