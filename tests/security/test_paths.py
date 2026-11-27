"""路径边界安全回归：所有用例都走真实工具路径，并断言越界文件从未被读取。

``tests/unit/test_policy.py`` 已覆盖 ``resolve_path`` 的单元行为；这里补的是端到端
证据：``marvis_read``/``marvis_search`` 对逃逸、UNC、设备路径与外部链接返回
``POLICY_DENIED``，且核心读取/扫描入口一次都没有被调用。
"""

import subprocess
import sys
from pathlib import Path

import pytest

from marvis.contracts import POLICY_DENIED
from marvis.core import doc_analyzer
from marvis.policy import Policy
from marvis.tools import get_registry
from marvis.tools import read as read_tool
from marvis.tools import search as search_tool

EVIL_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "evil"
EVIL_SECRET = EVIL_FIXTURES / "secret.txt"
EVIL_MARKER = "MARVIS_EVIL_FIXTURE_SECRET"


def _policy(root: Path) -> Policy:
    return Policy(
        cwd=root,
        allowed_roots=(root,),
        write_roots=(root,),
        allow_write=True,
        allow_exec=False,
        allow_network=False,
    )


def _make_directory_link(link: Path, target: Path) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                check=True,
                capture_output=True,
            )
        else:
            link.symlink_to(target, target_is_directory=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"cannot create a directory link on this platform: {exc}")


def _forbid_reads(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_read(path):
        calls.append(str(path))
        # 若越界读取真的发生，哨兵会进入结果内容，后续断言才能失败。
        return f"LEAKED:{EVIL_MARKER}"

    monkeypatch.setattr(doc_analyzer, "read_file", fake_read)
    return calls


def _forbid_scans(monkeypatch) -> list[str]:
    calls: list[str] = []

    def fake_search(root, **kwargs):
        calls.append(str(root))
        return {"results": [], "count": 0, "mode": "name"}

    monkeypatch.setattr(search_tool, "core_search", fake_search)
    return calls


def test_read_rejects_traversal_escape_without_reading(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("LEAKED", encoding="utf-8")
    reads = _forbid_reads(monkeypatch)
    target = str(workspace / ".." / "outside" / "secret.txt")

    result = get_registry().call(
        "marvis_read", {"action": "file", "path": target}, _policy(workspace)
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert reads == []

    handler_result = read_tool.read({"action": "file", "path": target}, _policy(workspace))
    assert handler_result.ok is False
    assert handler_result.error.code == POLICY_DENIED
    assert reads == []


@pytest.mark.parametrize(
    "target",
    [
        r"\\server\share\secret.txt",
        r"\\?\C:\Windows\win.ini",
        r"\\.\PhysicalDrive0",
        "//server/share/secret.txt",
        "//?/C:/Windows/win.ini",
    ],
)
def test_read_rejects_unc_and_device_paths(monkeypatch, tmp_path, target):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    reads = _forbid_reads(monkeypatch)

    result = get_registry().call(
        "marvis_read", {"action": "file", "path": target}, _policy(workspace)
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert result.error.message == "UNC and device paths are not allowed"
    assert result.error.hint == "use a path inside the configured allowed roots"
    assert reads == []


def test_read_rejects_link_escaping_allowed_root(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("LEAKED", encoding="utf-8")
    link = workspace / "escape"
    _make_directory_link(link, outside)
    reads = _forbid_reads(monkeypatch)

    result = get_registry().call(
        "marvis_read",
        {"action": "file", "path": str(link / "secret.txt")},
        _policy(workspace),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert reads == []


def test_read_rejects_fixture_outside_root_without_leaking(monkeypatch, tmp_path):
    assert EVIL_SECRET.is_file()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    reads = _forbid_reads(monkeypatch)

    result = get_registry().call(
        "marvis_read", {"action": "file", "path": str(EVIL_SECRET)}, _policy(workspace)
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert result.data is None
    assert reads == []
    assert EVIL_MARKER not in str(result.to_dict())


def test_search_rejects_traversal_root_without_scanning(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    scans = _forbid_scans(monkeypatch)

    result = get_registry().call(
        "marvis_search",
        {"action": "search", "root": str(workspace / ".." / "outside")},
        _policy(workspace),
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert scans == []


@pytest.mark.parametrize("root", [r"\\server\share", "//server/share", r"\\?\C:\Windows"])
def test_search_rejects_unc_and_device_roots(monkeypatch, tmp_path, root):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    scans = _forbid_scans(monkeypatch)

    result = get_registry().call(
        "marvis_search", {"action": "search", "root": root}, _policy(workspace)
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert result.error.message == "UNC and device paths are not allowed"
    assert scans == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows drive-root semantics")
def test_widened_root_still_rejects_device_paths(monkeypatch, tmp_path):
    """把盘符根设为允许根后，设备路径仍必须由 UNC/设备守卫本身拒绝。"""
    drive_root = Path(tmp_path.anchor)
    inside = tmp_path / "inside.txt"
    inside.write_text("ok", encoding="utf-8")
    reads = _forbid_reads(monkeypatch)
    policy = Policy(
        cwd=tmp_path,
        allowed_roots=(drive_root,),
        write_roots=(drive_root,),
        allow_write=True,
        allow_exec=False,
        allow_network=False,
    )

    result = get_registry().call(
        "marvis_read",
        {"action": "file", "path": "\\\\?\\" + str(inside)},
        policy,
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert result.error.message == "UNC and device paths are not allowed"
    assert reads == []


def test_search_rejects_link_escaping_allowed_root(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    link = workspace / "escape"
    _make_directory_link(link, outside)
    scans = _forbid_scans(monkeypatch)

    result = get_registry().call(
        "marvis_search", {"action": "search", "root": str(link)}, _policy(workspace)
    )
    assert result.ok is False
    assert result.error.code == POLICY_DENIED
    assert scans == []


def test_read_inside_allowed_root_still_works(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "ok.txt").write_text("hello", encoding="utf-8")

    result = get_registry().call(
        "marvis_read",
        {"action": "file", "path": str(workspace / "ok.txt")},
        _policy(workspace),
    )
    assert result.ok is True
    assert result.data["content"] == "hello"


def test_search_inside_allowed_root_reaches_core(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    seen: list[str] = []

    def fake_search(root, **kwargs):
        seen.append(str(root))
        return {"results": [], "count": 0, "mode": "name"}

    monkeypatch.setattr(search_tool, "core_search", fake_search)
    result = get_registry().call(
        "marvis_search", {"action": "search", "root": str(workspace)}, _policy(workspace)
    )
    assert result.ok is True
    assert seen == [str(workspace.resolve())]
