"""``marvis_system`` 处理器测试：读取动作、参数校验、clean 只读与 repair 门控。"""

import sys

import pytest

from marvis.capabilities import load_manifest
from marvis.contracts import INVALID_ARGUMENT, POLICY_DENIED, UNSUPPORTED_PLATFORM
from marvis.policy import Policy
from marvis.tools import system
from marvis.tools.common import preview_or_execute


def _policy(tmp_path, *, allow_exec=True, platform_name="windows"):
    policy = Policy(
        cwd=tmp_path,
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
        allow_write=True,
        allow_exec=allow_exec,
        allow_network=True,
    )
    policy.platform = platform_name
    return policy


def test_info_returns_dict(monkeypatch, tmp_path):
    monkeypatch.setattr(system.system_manager, "sys_info", lambda: {"OS": "test"})
    result = system.info({"action": "info"}, _policy(tmp_path))
    assert result.ok is True
    assert isinstance(result.data, dict)
    assert result.data["OS"] == "test"
    assert result.meta["untrusted"] is True


def test_processes_rejects_unknown_sort_by(tmp_path):
    result = system.processes(
        {"action": "processes", "sort_by": "hack"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_processes_schema_rejects_unknown_sort_by(tmp_path):
    from marvis.tools import get_registry

    result = get_registry().call(
        "marvis_system",
        {"action": "processes", "sort_by": "hack"},
        _policy(tmp_path),
    )
    assert result.ok is False
    assert result.error.code == INVALID_ARGUMENT


def test_clean_reports_read_only(monkeypatch, tmp_path):
    monkeypatch.setattr(
        system.system_manager,
        "system_clean",
        lambda: [{"Category": "临时文件", "Size_MB": 1.0}],
    )
    result = system.clean({"action": "clean"}, _policy(tmp_path))
    assert result.ok is True
    assert result.meta["read_only"] is True
    assert result.meta["untrusted"] is True
    assert result.data["count"] == 1


def test_repair_requires_exec_even_for_dry_run(tmp_path):
    result = system.repair(
        {"action": "repair"},
        _policy(tmp_path, allow_exec=False),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_repair_honors_marvis_allow_exec_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MARVIS_ALLOW_EXEC", "0")
    policy = Policy.from_env(
        cwd=str(tmp_path),
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
    )
    policy.platform = "windows"
    result = system.repair({"action": "repair"}, policy)
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_repair_dry_run_returns_plan_and_execute_needs_token(tmp_path):
    policy = _policy(tmp_path, allow_exec=True)
    preview = system.repair({"action": "repair"}, policy)
    assert preview.ok is True
    assert preview.meta["dry_run"] is True
    assert preview.meta["confirm_token"]
    assert preview.meta["untrusted"] is True
    assert isinstance(preview.data, dict)
    assert preview.data["steps"] == system.system_manager.net_repair_plan()
    assert len(preview.data["steps"]) == 6
    assert ["ipconfig", "/release"] in [step["command"] for step in preview.data["steps"]]

    execute = system.repair({"action": "repair", "dry_run": False}, policy)
    assert execute.ok is False
    assert execute.error.code == POLICY_DENIED


def test_repair_execute_marks_untrusted(monkeypatch, tmp_path):
    monkeypatch.setattr(system.system_manager, "net_repair", lambda: [])
    policy = _policy(tmp_path, allow_exec=True)
    preview = system.repair({"action": "repair"}, policy)
    executed = system.repair(
        {
            "action": "repair",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )
    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert executed.meta["untrusted"] is True
    assert executed.data["count"] == 0


def test_preview_or_execute_reserved_meta_cannot_be_overridden(tmp_path):
    policy = _policy(tmp_path, allow_exec=True)
    result = preview_or_execute(
        "x",
        {"action": "x"},
        policy,
        lambda: {"ok": True},
        lambda: {"ok": True},
        meta={"dry_run": "hijack", "confirm_token": "evil", "untrusted": True},
    )
    assert result.meta["dry_run"] is True
    assert result.meta["confirm_token"] != "evil"
    assert result.meta["untrusted"] is True


def test_preview_or_execute_maps_execute_time_error_dict(tmp_path):
    policy = _policy(tmp_path, allow_exec=True)
    preview = preview_or_execute(
        "x",
        {"action": "x"},
        policy,
        lambda: {"ok": True},
        lambda: {"ok": True},
    )
    executed = preview_or_execute(
        "x",
        {"action": "x", "dry_run": False, "confirm_token": preview.meta["confirm_token"]},
        policy,
        lambda: {"ok": True},
        lambda: {"error": "无法执行该操作"},
    )
    assert executed.ok is False
    assert executed.error.code == INVALID_ARGUMENT


def test_ports_requires_network(tmp_path):
    policy = _policy(tmp_path)
    policy.allow_network = False
    result = system.ports({"action": "ports", "port": 1}, policy)
    assert result.ok is False
    assert result.error.code == POLICY_DENIED


def test_processes_marks_truncated(monkeypatch, tmp_path):
    rows = [{"Name": f"p{i}"} for i in range(3)]
    monkeypatch.setattr(system.system_manager, "process_list", lambda sort_by, limit: rows)
    result = system.processes({"action": "processes", "limit": 2}, _policy(tmp_path))
    assert result.ok is True
    assert result.data["count"] == 2
    assert result.data["truncated"] is True


def test_processes_not_truncated(monkeypatch, tmp_path):
    rows = [{"Name": f"p{i}"} for i in range(2)]
    monkeypatch.setattr(system.system_manager, "process_list", lambda sort_by, limit: rows)
    result = system.processes({"action": "processes", "limit": 2}, _policy(tmp_path))
    assert result.ok is True
    assert result.data["count"] == 2
    assert result.data["truncated"] is False


def test_windows_only_action_rejects_other_platforms(tmp_path):
    result = system.services(
        {"action": "services"},
        _policy(tmp_path, platform_name="linux"),
    )
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM


def test_read_actions_advertise_windows_and_linux_only():
    actions = {
        action.id: action
        for group in load_manifest()
        if group.mcp_name == "marvis_system"
        for action in group.actions
    }
    for action_id in ("info", "network", "processes", "disks"):
        assert actions[action_id].platforms == ("windows", "linux")


@pytest.mark.parametrize(
    "handler,arguments",
    [
        (system.services, {"action": "services", "filter_name": "nomatch"}),
        (system.clean, {"action": "clean"}),
        (system.startup, {"action": "startup"}),
    ],
)
@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell only")
def test_empty_powershell_output_is_empty_items(monkeypatch, tmp_path, handler, arguments):
    monkeypatch.setattr(
        system.system_manager, "run_powershell_env", lambda *args, **kwargs: ("", "", 0)
    )
    result = handler(arguments, _policy(tmp_path))
    assert result.ok is True
    assert result.data == {"items": [], "count": 0, "truncated": False}
    assert result.meta["untrusted"] is True
