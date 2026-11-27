"""CLI 冒烟测试：``--json`` 输出合法、workflow 子命令可用。

工作流目录统一重定向到 ``tmp_path``，并断言真实用户目录 ``~/.marvis/workflows``
没有新增文件，确保测试不触碰用户数据。
"""

import json
import sys
from pathlib import Path

import pytest

from marvis.cli import main
from marvis.core import workflow as workflow_core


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


def test_project_scan_json_output_is_valid(monkeypatch, capsys):
    out = _invoke(monkeypatch, capsys, "project", ".", "--action", "scan", "--json")
    payload = json.loads(out)
    assert payload["root"]
    assert isinstance(payload["total_files"], int)


def test_workflow_templates_json_contains_builtin(monkeypatch, capsys, isolated_workflows):
    out = _invoke(monkeypatch, capsys, "workflow", "templates", "--json")
    templates = json.loads(out)
    assert "项目初始化" in templates


def test_workflow_create_succeeds_and_is_listed(monkeypatch, capsys, isolated_workflows):
    created = json.loads(
        _invoke(
            monkeypatch, capsys,
            "workflow", "create", "--name", "t", "--steps", "[]", "--json",
        )
    )
    assert created["name"] == "t"
    assert (isolated_workflows / "t.json").is_file()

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


def test_workflow_create_rejects_invalid_steps(monkeypatch, capsys, isolated_workflows):
    out = _invoke(
        monkeypatch, capsys,
        "workflow", "create", "--name", "t", "--steps", "not json", "--json",
    )
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()

    listed = json.loads(_invoke(monkeypatch, capsys, "workflow", "list", "--json"))
    assert listed["workflows"] == []


def test_workflow_create_requires_steps(monkeypatch, capsys, isolated_workflows):
    out = _invoke(monkeypatch, capsys, "workflow", "create", "--name", "t", "--json")
    payload = json.loads(out)
    assert "error" in payload
    assert not (isolated_workflows / "t.json").exists()
