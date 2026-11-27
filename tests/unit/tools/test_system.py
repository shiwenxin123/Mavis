"""``marvis_system`` 处理器测试：读取动作、参数校验、clean 只读与 repair 门控。"""

from marvis.contracts import INVALID_ARGUMENT, POLICY_DENIED, UNSUPPORTED_PLATFORM
from marvis.policy import Policy
from marvis.tools import system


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
    assert isinstance(preview.data, dict)
    assert len(preview.data["steps"]) == 3

    execute = system.repair({"action": "repair", "dry_run": False}, policy)
    assert execute.ok is False
    assert execute.error.code == POLICY_DENIED


def test_windows_only_action_rejects_other_platforms(tmp_path):
    result = system.services(
        {"action": "services"},
        _policy(tmp_path, platform_name="linux"),
    )
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM
