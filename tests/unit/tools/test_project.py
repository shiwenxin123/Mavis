"""``marvis_project`` 处理器测试：项目扫描、README 生成与依赖解析。"""

import os
from pathlib import Path

import pytest

from marvis.contracts import INVALID_ARGUMENT, NOT_FOUND, POLICY_DENIED
from marvis.policy import Policy
from marvis.tools import project
from marvis.tools.project import project_deps, project_readme, project_scan


def _policy(root):
    return Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))


def _symlink_file(link, target):
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create a file symlink on this platform: {exc}")


def _make_project(root: Path):
    (root / "requirements.txt").write_text("requests==2.31.0\nflask>=3.0\n", encoding="utf-8")
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "README.md").write_text("# demo\n", encoding="utf-8")


def test_scan_with_dot_root_returns_tech_stack_and_total_files(tmp_path, monkeypatch):
    _make_project(tmp_path)
    monkeypatch.chdir(tmp_path)
    r = project_scan({"action": "project_scan", "root": "."}, _policy(tmp_path))
    assert r.ok is True
    assert r.data["total_files"] == 3
    assert any(item["lang"] == "Python" for item in r.data["tech_stack"])
    assert Path(r.data["root"]) == tmp_path.resolve()
    assert r.meta["untrusted"] is True


def test_scan_max_depth_is_passed_through(tmp_path, monkeypatch):
    _make_project(tmp_path)
    nested = tmp_path / "deep" / "deeper"
    nested.mkdir(parents=True)
    (nested / "hidden.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    shallow = project_scan({"action": "project_scan", "root": ".", "max_depth": 1}, _policy(tmp_path))
    deep = project_scan({"action": "project_scan", "root": ".", "max_depth": 5}, _policy(tmp_path))
    assert shallow.ok is True and deep.ok is True
    assert shallow.data["total_files"] < deep.data["total_files"]


def test_readme_is_untrusted_text(tmp_path):
    _make_project(tmp_path)
    r = project_readme({"action": "project_readme", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True
    assert isinstance(r.data["readme"], str)
    assert "# " in r.data["readme"]
    assert r.meta["untrusted"] is True


def test_deps_returns_parsed_dict(tmp_path):
    _make_project(tmp_path)
    r = project_deps({"action": "project_deps", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True and isinstance(r.data, dict)
    assert r.data["pip"] == ["requests", "flask"]
    assert r.meta["untrusted"] is True


def test_deps_of_empty_project_is_empty_dict(tmp_path):
    r = project_deps({"action": "project_deps", "root": str(tmp_path)}, _policy(tmp_path))
    assert r.ok is True and r.data == {}


def test_missing_root_is_invalid(tmp_path):
    r = project.project_scan({"action": "project_scan"}, _policy(tmp_path))
    assert r.ok is False and r.error.code == INVALID_ARGUMENT
    assert "root" in (r.error.message or "")


def test_non_directory_root_is_not_found(tmp_path):
    target = tmp_path / "file.txt"
    target.write_text("x", encoding="utf-8")
    r = project.project_scan({"action": "project_scan", "root": str(target)}, _policy(tmp_path))
    assert r.ok is False and r.error.code == NOT_FOUND


def test_outside_root_is_policy_denied(tmp_path):
    r = project.project_scan(
        {"action": "project_scan", "root": str(tmp_path.parent)}, _policy(tmp_path)
    )
    assert r.ok is False and r.error.code == POLICY_DENIED


def test_scan_excludes_symlink_file_outside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    _make_project(root)
    outside = tmp_path / "secret.py"
    outside.write_text("x = 1\n", encoding="utf-8")
    _symlink_file(root / "linked.py", outside)

    r = project_scan({"action": "project_scan", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert r.data["total_files"] == 3
    assert r.meta["skipped_outside_links"] >= 1


def test_deps_ignore_symlinked_requirements_outside_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "requirements.txt"
    outside.write_text("evilpkg==1.0\n", encoding="utf-8")
    _symlink_file(root / "requirements.txt", outside)

    r = project_deps({"action": "project_deps", "root": str(root)}, _policy(root))
    assert r.ok is True
    assert "pip" not in r.data
