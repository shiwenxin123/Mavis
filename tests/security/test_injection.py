"""注入与执行门控安全回归：端口、定时任务、网页读取与工作流执行。

确定性用例都断言攻击载荷只出现在环境变量/JSON 记录里、绝不进入 PowerShell 脚本，
且默认运行不发起任何网络请求、不启动任何子进程。唯一会启动真实 PowerShell 的用例是
显式选择加入的（``MARVIS_LIVE_PS=1``）。
"""

import email.message
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from marvis.contracts import POLICY_DENIED, ToolResult
from marvis.core import system_manager
from marvis.core import task_scheduler
from marvis.core import web_monitor
from marvis.core import workflow as workflow_core
from marvis.policy import Policy
from marvis.tools import get_registry
from marvis.tools import system as system_tool
from marvis.tools import web as web_tool


def _policy(
    tmp_path, *, allow_exec: bool = False, allow_network: bool = False
) -> Policy:
    return Policy(
        cwd=tmp_path,
        allowed_roots=(tmp_path,),
        write_roots=(tmp_path,),
        allow_write=True,
        allow_exec=allow_exec,
        allow_network=allow_network,
    )


def _capture_powershell(monkeypatch) -> dict:
    captured: dict = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = dict(env_params)
        return "", "", 0

    monkeypatch.setattr(system_manager, "IS_WINDOWS", True)
    monkeypatch.setattr(system_manager, "run_powershell_env", fake_run)
    return captured


# --- 端口检查：host 注入 ------------------------------------------------


def test_ports_host_payload_only_reaches_environment(monkeypatch, tmp_path):
    captured = _capture_powershell(monkeypatch)
    marker = tmp_path / "pwned"
    payload = f"1.1.1.1'; New-Item -Path '{marker}'; '"

    result = get_registry().call(
        "marvis_system",
        {"action": "ports", "port": 443, "host": payload},
        _policy(tmp_path, allow_network=True),
    )

    assert isinstance(result, ToolResult)
    assert payload not in captured["script"]
    assert captured["env"]["MARVIS_HOST"] == payload
    assert captured["env"]["MARVIS_PORT"] == "443"
    assert "$env:MARVIS_HOST" in captured["script"]
    assert not marker.exists()


@pytest.mark.skipif(
    sys.platform != "win32"
    or shutil.which("powershell") is None
    or os.environ.get("MARVIS_LIVE_PS") != "1",
    reason="opt-in: set MARVIS_LIVE_PS=1; spawns real PowerShell and resolves a hostname",
)
def test_ports_host_payload_is_inert_under_real_powershell(tmp_path):
    marker = tmp_path / "pwned"
    payload = f"127.0.0.1'; New-Item -Path '{marker}'; '"

    # 单次真实执行：载荷经环境变量传入，Test-NetConnection 只会把它当作主机名。
    result = system_tool.ports(
        {"action": "ports", "port": 9, "host": payload},
        _policy(tmp_path, allow_network=True),
    )

    assert isinstance(result, ToolResult)
    assert not marker.exists()


# --- 定时任务创建：name/command 注入 ------------------------------------


@pytest.mark.parametrize("hostile_field", ["name", "command"])
def test_create_task_hostile_input_never_enters_script(monkeypatch, tmp_path, hostile_field):
    tasks_dir = tmp_path / "tasks"
    monkeypatch.setattr(task_scheduler, "_task_dir", lambda: str(tasks_dir))
    captured: dict = {}

    def fake_run(script, env_params, timeout=30):
        captured["script"] = script
        captured["env"] = dict(env_params)
        return "", "", 0

    monkeypatch.setattr(task_scheduler, "run_powershell_env", fake_run)
    marker = tmp_path / "pwned"
    payload = f"x' ; New-Item -Path '{marker}' ; '"
    name = payload if hostile_field == "name" else "evil-task"
    command = payload if hostile_field == "command" else "echo safe"

    task_scheduler.create_task(name, "script", command=command, schedule="daily:09:00")

    assert payload not in captured["script"]
    assert not marker.exists()

    env = captured["env"]
    # 注册名永远是清洗后的安全标识，绝不携带原始输入。
    assert payload not in env["MARVIS_TASK_NAME"]
    if hostile_field == "name":
        # 原始任务名只作为描述文本传递；注册名与要执行的命令都必须保持干净。
        assert payload in env["MARVIS_TASK_DESC"]
        assert payload not in env["MARVIS_TASK_EXEC"]
    else:
        # 命令本身就是要执行的载荷，只允许经 MARVIS_TASK_EXEC 传入。
        assert env["MARVIS_TASK_EXEC"] == payload
        assert payload not in env["MARVIS_TASK_DESC"]

    records = list(tasks_dir.glob("*.json"))
    assert len(records) == 1
    assert records[0].parent == tasks_dir
    record = json.loads(records[0].read_text(encoding="utf-8"))
    # 本地记录按设计保留原始值，但另一个身份/命令字段不得被污染。
    if hostile_field == "name":
        assert record["name"] == payload
        assert payload not in str(record["command"])
    else:
        assert record["command"] == payload
        assert payload not in str(record["name"])


# --- 网页读取：URL 注入与 SSRF ------------------------------------------


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body
        self._pos = 0
        self.status = 200
        self.headers = email.message.Message()

    def read(self, amount=None):
        if amount is None:
            data = self._body[self._pos:]
        else:
            data = self._body[self._pos:self._pos + amount]
        self._pos += len(data)
        return data

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _forbid_network(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_open(request, timeout=None):
        calls.append(request.full_url)
        raise AssertionError("test attempted a network request")

    monkeypatch.setattr(web_monitor, "_OPEN", fake_open)
    return calls


def test_web_read_rejects_brief_injection_url_before_network(monkeypatch, tmp_path):
    calls = _forbid_network(monkeypatch)
    url = "https://example.com/'; touch /tmp/pwned; '"

    result = get_registry().call(
        "marvis_web", {"action": "web_read", "url": url}, _policy(tmp_path, allow_network=True)
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []
    assert not (tmp_path / "pwned").exists()
    # 简报中的载荷字符串本身保留为攻击数据；只做存在性检查，不会创建文件。
    assert not Path("/tmp/pwned").exists()


def test_web_read_injection_payload_cannot_create_marker(monkeypatch, tmp_path):
    calls = _forbid_network(monkeypatch)
    marker = tmp_path / "pwned"
    url = f"https://8.8.8.8/'; New-Item -Path '{marker}'; '"

    result = web_tool.read(
        {"action": "web_read", "url": url}, _policy(tmp_path, allow_network=True)
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []
    assert not marker.exists()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/secret",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost/",
        "file:///C:/Windows/win.ini",
    ],
)
def test_web_read_rejects_non_public_targets_before_network(monkeypatch, tmp_path, url):
    calls = _forbid_network(monkeypatch)

    result = get_registry().call(
        "marvis_web", {"action": "web_read", "url": url}, _policy(tmp_path, allow_network=True)
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_web_read_only_contacts_literal_public_target(monkeypatch, tmp_path):
    calls: list[str] = []

    def fake_open(request, timeout=None):
        calls.append(request.full_url)
        return _FakeResponse(b"<html><title>ok</title>hello</html>")

    monkeypatch.setattr(web_monitor, "_OPEN", fake_open)

    result = get_registry().call(
        "marvis_web",
        {"action": "web_read", "url": "http://8.8.8.8/page"},
        _policy(tmp_path, allow_network=True),
    )

    assert result.ok is True
    assert calls == ["http://8.8.8.8/page"]


def test_web_read_still_requires_network_gate(monkeypatch, tmp_path):
    calls = _forbid_network(monkeypatch)

    result = get_registry().call(
        "marvis_web",
        {"action": "web_read", "url": "http://8.8.8.8/"},
        _policy(tmp_path, allow_network=False),
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


# --- 工作流执行：exec 门控与一次性令牌 ----------------------------------


def _workflow_policy(monkeypatch, tmp_path, *, allow_exec: bool) -> Policy:
    monkeypatch.setattr(workflow_core, "_workflow_dir", lambda: str(tmp_path / "workflows"))
    return _policy(tmp_path, allow_exec=allow_exec)


def _create_benign_workflow(name: str = "benign") -> None:
    workflow_core.create_workflow(
        name, [{"type": "notify", "name": "notify", "message": "done"}]
    )


def test_workflow_execute_is_denied_without_exec_gate(monkeypatch, tmp_path):
    policy = _workflow_policy(monkeypatch, tmp_path, allow_exec=False)
    _create_benign_workflow()
    calls: list[tuple] = []
    monkeypatch.setattr(
        workflow_core, "run_workflow", lambda *args, **kwargs: calls.append(args) or {}
    )

    result = get_registry().call(
        "marvis_workflow",
        {"action": "workflow_run", "name": "benign", "dry_run": False},
        policy,
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_workflow_execute_with_exec_still_requires_token(monkeypatch, tmp_path):
    policy = _workflow_policy(monkeypatch, tmp_path, allow_exec=True)
    _create_benign_workflow()
    calls: list[tuple] = []
    monkeypatch.setattr(
        workflow_core, "run_workflow", lambda *args, **kwargs: calls.append(args) or {}
    )

    result = get_registry().call(
        "marvis_workflow",
        {"action": "workflow_run", "name": "benign", "dry_run": False},
        policy,
    )

    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert calls == []


def test_workflow_execute_with_token_runs_benign_notify(monkeypatch, tmp_path):
    policy = _workflow_policy(monkeypatch, tmp_path, allow_exec=True)
    _create_benign_workflow()

    preview = get_registry().call(
        "marvis_workflow", {"action": "workflow_run", "name": "benign"}, policy
    )
    assert preview.ok is True
    assert preview.meta["dry_run"] is True

    executed = get_registry().call(
        "marvis_workflow",
        {
            "action": "workflow_run",
            "name": "benign",
            "dry_run": False,
            "confirm_token": preview.meta["confirm_token"],
        },
        policy,
    )

    assert executed.ok is True
    assert executed.meta["dry_run"] is False
    assert executed.data["results"][0]["status"] == "notified"
