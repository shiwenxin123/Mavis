"""CLI 冒烟测试：``--json`` 输出合法、非 JSON 输出按 dict/list 分流、workflow 子命令可用。

工作流目录统一重定向到 ``tmp_path``，并断言真实用户目录 ``~/.marvis/workflows``
没有新增文件，确保测试不触碰用户数据。
"""

import json
import sys
from pathlib import Path

import pytest

from marvis.cli import main
from marvis.core import system_manager, workflow as workflow_core


def _invoke(monkeypatch, capsys, *argv):
    """以给定 argv 调用 ``main``，返回本次 stdout。"""
    monkeypatch.setattr(sys, "argv", ["marvis", *argv])
    main()
    return capsys.readouterr().out


@pytest.fixture
def isolated_workflows(monkeypatch, tmp_path):
    """重定向 WORKFLOW_DIR，并验证真实用户目录不被写入。"""
    target = tmp_path / "workflows"
    monkeypatch.setattr(workflow_core, "WORKFLOW_DIR", str(target))
    real = Path.home() / ".marvis" / "workflows"
    before = {entry.name for entry in real.iterdir()} if real.is_dir() else set()
    yield target
    after = {entry.name for entry in real.iterdir()} if real.is_dir() else set()
    assert after == before


# --- 输出模式 -------------------------------------------------------------


def test_project_scan_json_output_is_valid(monkeypatch, capsys):
    out = _invoke(monkeypatch, capsys, "project", ".", "--action", "scan", "--json")
    payload = json.loads(out)
    assert payload["root"]
    assert isinstance(payload["total_files"], int)


def test_project_scan_without_json_prints_pretty_json(monkeypatch, capsys):
    """非 JSON 模式下 dict 必须打印为可解析的美化 JSON，而非 Python repr。"""
    out = _invoke(monkeypatch, capsys, "project", ".", "--action", "scan")
    payload = json.loads(out)
    assert payload["root"]
    assert isinstance(payload["total_files"], int)


def test_system_list_without_json_prints_one_json_per_line(monkeypatch, capsys):
    """非 JSON 模式下 list 必须逐元素打印为可解析的单行 JSON。"""
    monkeypatch.setattr(
        system_manager, "disk_usage", lambda: [{"drive": "C:"}, {"drive": "D:"}]
    )
    out = _invoke(monkeypatch, capsys, "system", "disk")
    lines = [line for line in out.splitlines() if line.strip()]
    assert [json.loads(line) for line in lines] == [{"drive": "C:"}, {"drive": "D:"}]


# --- workflow -------------------------------------------------------------


def test_workflow_templates_json_contains_builtin(monkeypatch, capsys, isolated_workflows):
    out = _invoke(monkeypatch, capsys, "workflow", "templates", "--json")
    templates = json.loads(out)
    assert "项目初始化" in templates


def test_workflow_create_succeeds_and_round_trips_steps(
    monkeypatch, capsys, isolated_workflows
):
    steps = [{"type": "notify", "message": "hi"}]
    created = json.loads(
        _invoke(
            monkeypatch, capsys,
            "workflow", "create", "--name", "t", "--steps", json.dumps(steps), "--json",
        )
    )
    assert created["name"] == "t"
    assert created["steps"] == steps

    stored = json.loads((isolated_workflows / "t.json").read_text(encoding="utf-8"))
    assert stored["steps"] == steps

    listed = json.loads(_invoke(monkeypatch, capsys, "workflow", "list", "--json"))
    assert [workflow["name"] for workflow in listed["workflows"]] == ["t"]


def test_workflow_delete_removes_workflow(monkeypatch, capsys, isolated_workflows):
    _invoke(
        monkeypatch, capsys,
        "workflow", "create", "--name", "t", "--steps", "[]", "--json",
    )
    deleted = json.loads(
        _invoke(monkeypatch, capsys, "workflow", "delete", "--name", "t", "--json")
    )
    assert deleted["deleted"] is True
    assert not (isolated_workflows / "t.json").exists()

    listed = json.loads(_invoke(monkeypatch, capsys, "workflow", "list", "--json"))
    assert listed["workflows"] == []


def test_workflow_create_rejects_invalid_json(monkeypatch, capsys, isolated_workflows):
    out = _invoke(
        monkeypatch, capsys,
        "workflow", "create", "--name", "t", "--steps", "not json", "--json",
    )
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()

    listed = json.loads(_invoke(monkeypatch, capsys, "workflow", "list", "--json"))
    assert listed["workflows"] == []


@pytest.mark.parametrize(
    "steps",
    [
        '["echo hi"]',
        "[1]",
        '[{"name": "x"}]',
        '[{"type": "command"}]',
        '[{"type": "python"}]',
        '[{"type": "powershell"}]',
        '[{"type": "shell", "command": "echo hi"}]',
    ],
)
def test_workflow_create_rejects_invalid_step_elements(
    monkeypatch, capsys, isolated_workflows, steps
):
    """只校验容器不够：字符串/缺 type/缺 command|code 的步骤必须被拒绝。"""
    out = _invoke(
        monkeypatch, capsys,
        "workflow", "create", "--name", "t", "--steps", steps, "--json",
    )
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()


def test_workflow_create_requires_steps(monkeypatch, capsys, isolated_workflows):
    out = _invoke(monkeypatch, capsys, "workflow", "create", "--name", "t", "--json")
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()


def test_workflow_create_requires_name(monkeypatch, capsys, isolated_workflows):
    out = _invoke(monkeypatch, capsys, "workflow", "create", "--steps", "[]", "--json")
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()


def test_workflow_create_maps_os_error(monkeypatch, capsys, isolated_workflows):
    def broken(name, steps):
        raise OSError("disk full")

    monkeypatch.setattr(workflow_core, "create_workflow", broken)
    payload = json.loads(
        _invoke(
            monkeypatch, capsys,
            "workflow", "create", "--name", "t", "--steps", "[]", "--json",
        )
    )
    assert "disk full" in payload["error"]


def test_workflow_delete_maps_os_error(monkeypatch, capsys, isolated_workflows):
    def broken(name):
        raise PermissionError("locked")

    monkeypatch.setattr(workflow_core, "delete_workflow", broken)
    payload = json.loads(
        _invoke(monkeypatch, capsys, "workflow", "delete", "--name", "t", "--json")
    )
    assert "locked" in payload["error"]


def test_workflow_delete_requires_name(monkeypatch, capsys, isolated_workflows):
    payload = json.loads(_invoke(monkeypatch, capsys, "workflow", "delete", "--json"))
    assert "error" in payload


def test_workflow_run_requires_name(monkeypatch, capsys, isolated_workflows):
    def forbidden(*args, **kwargs):
        raise AssertionError("缺少 --name 时不得调用 run_workflow")

    monkeypatch.setattr(workflow_core, "run_workflow", forbidden)
    payload = json.loads(_invoke(monkeypatch, capsys, "workflow", "run", "--json"))
    assert "error" in payload
