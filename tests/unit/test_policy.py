"""策略层测试：路径边界、平台、执行门控与确认令牌。"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import marvis.policy as policy_module
from marvis.policy import TOKEN_TTL_SECONDS, Policy, PolicyError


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


def test_rejects_traversal_outside_roots(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    p = Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(root / ".." / ".." / "Windows" / "System32"))
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_allows_path_inside_root(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    assert p.resolve_path(str(tmp_path / "a.txt")) == (tmp_path / "a.txt").resolve()


def test_write_root_enforced(tmp_path):
    read_root = tmp_path / "read"
    write_root = tmp_path / "write"
    read_root.mkdir()
    write_root.mkdir()
    p = Policy.from_env(
        cwd=str(write_root), allowed_roots=(read_root, write_root), write_roots=(write_root,)
    )
    p.resolve_path(str(read_root / "x"))  # 读允许
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(read_root / "x"), for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_platform_denied(monkeypatch):
    p = Policy.from_env()
    with pytest.raises(PolicyError) as e:
        p.check_platform(("plan9",))
    assert e.value.code == "UNSUPPORTED_PLATFORM"
    assert e.value.hint


def test_confirm_token_roundtrip_and_one_time(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename", "root": str(tmp_path)}
    token = p.make_confirm_token("rename", plan)
    p.consume_confirm_token("rename", plan, token)
    with pytest.raises(PolicyError) as e:
        p.consume_confirm_token("rename", plan, token)  # 重放
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_confirm_token_rejects_tampered_plan(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename", "pattern": "lowercase"}
    token = p.make_confirm_token("rename", plan)
    with pytest.raises(PolicyError) as e:
        p.consume_confirm_token("rename", {"action": "rename", "pattern": "clean"}, token)
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_confirm_token_bound_to_action(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename"}
    token = p.make_confirm_token("rename", plan)
    with pytest.raises(PolicyError) as e:
        p.consume_confirm_token("delete", plan, token)
    assert e.value.code == "POLICY_DENIED"


def test_empty_and_whitespace_path_rejected(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    for bad in ("", "   ", "\t\n"):
        with pytest.raises(PolicyError) as e:
            p.resolve_path(bad)
        assert e.value.code == "INVALID_ARGUMENT"
        assert e.value.hint


def test_unc_and_device_paths_rejected(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    for bad in (
        r"\\server\share\file.txt",
        r"\\?\C:\Temp\file.txt",
        r"\\.\PhysicalDrive0",
        "//server/share/file.txt",
        "//?/C:/Temp/file.txt",
        r" \\?\C:\Temp\file.txt",
        r" \\.\PhysicalDrive0",
        "  //?/C:/Temp/file.txt",
    ):
        with pytest.raises(PolicyError) as e:
            p.resolve_path(bad)
        assert e.value.code == "POLICY_DENIED"
        # 必须是 UNC/设备路径守卫本身拒绝，而不是后续的根目录检查。
        assert e.value.message == "UNC and device paths are not allowed"
        assert e.value.hint == "use a path inside the configured allowed roots"


def test_root_itself_is_inside_root(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    assert p.resolve_path(str(tmp_path)) == tmp_path.resolve()
    assert p.resolve_path(str(tmp_path), for_write=True) == tmp_path.resolve()


def test_sibling_prefix_is_not_inside_root(tmp_path):
    root = tmp_path / "Work"
    sibling = tmp_path / "Workshop"
    root.mkdir()
    sibling.mkdir()
    p = Policy.from_env(cwd=str(root), allowed_roots=(root,), write_roots=(root,))
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(sibling))
    assert e.value.code == "POLICY_DENIED"


def test_token_ttl_is_five_minutes():
    assert TOKEN_TTL_SECONDS == 300


def test_token_expires_after_ttl(tmp_path, monkeypatch):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    plan = {"action": "rename"}
    token = p.make_confirm_token("rename", plan)
    real_time = time.time
    monkeypatch.setattr(policy_module.time, "time", lambda: real_time() + TOKEN_TTL_SECONDS + 1)
    with pytest.raises(PolicyError) as e:
        p.consume_confirm_token("rename", plan, token)
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_malformed_token_rejected(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    for bad in ("", "garbage", "v1.1.2", "v2.1.2.3"):
        with pytest.raises(PolicyError) as e:
            p.consume_confirm_token("rename", {"action": "rename"}, bad)
        assert e.value.code == "POLICY_DENIED"


def test_non_ascii_token_is_malformed_not_internal(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    for bad in ("令牌", "v1.1.令牌.令牌", "v1.1.abcdef0123.令牌"):
        with pytest.raises(PolicyError) as e:
            p.consume_confirm_token("rename", {"action": "rename"}, bad)
        assert e.value.code == "POLICY_DENIED"
        assert e.value.message == "confirm token is malformed"


def test_darwin_policy_denies_writes_under_system(tmp_path):
    root = Path("/")
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(root,), write_roots=(root,))
    p.platform = "darwin"
    target = "/System/Library/CoreServices/thing"
    assert p.resolve_path(target) == Path(target).resolve()
    with pytest.raises(PolicyError) as e:
        p.resolve_path(target, for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert "system" in e.value.hint.lower()


def test_expired_used_tokens_are_pruned(tmp_path, monkeypatch):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    old_plan = {"action": "rename", "n": 1}
    old_token = p.make_confirm_token("rename", old_plan)
    p.consume_confirm_token("rename", old_plan, old_token)
    assert old_token in policy_module._USED_TOKENS
    real_time = time.time
    monkeypatch.setattr(policy_module.time, "time", lambda: real_time() + TOKEN_TTL_SECONDS + 10)
    try:
        new_plan = {"action": "rename", "n": 2}
        new_token = p.make_confirm_token("rename", new_plan)
        p.consume_confirm_token("rename", new_plan, new_token)
        assert old_token not in policy_module._USED_TOKENS
    finally:
        policy_module._USED_TOKENS.clear()


def test_gates_default(monkeypatch, tmp_path):
    for name in ("MARVIS_ALLOW_WRITE", "MARVIS_ALLOW_EXEC", "MARVIS_ALLOW_NETWORK"):
        monkeypatch.delenv(name, raising=False)
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    p.require_write()  # 默认允许写
    p.require_network()  # 默认允许网络
    with pytest.raises(PolicyError) as e:
        p.require_exec()  # 默认禁止执行
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint


def test_gate_env_parsing(monkeypatch, tmp_path):
    monkeypatch.setenv("MARVIS_ALLOW_WRITE", "0")
    monkeypatch.setenv("MARVIS_ALLOW_EXEC", "1")
    monkeypatch.setenv("MARVIS_ALLOW_NETWORK", "0")
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    with pytest.raises(PolicyError) as e:
        p.require_write()
    assert e.value.code == "POLICY_DENIED"
    with pytest.raises(PolicyError) as e:
        p.require_network()
    assert e.value.code == "POLICY_DENIED"
    p.require_exec()


def test_roots_from_env(monkeypatch, tmp_path):
    read_root = tmp_path / "read"
    write_root = tmp_path / "write"
    read_root.mkdir()
    write_root.mkdir()
    monkeypatch.setenv(
        "MARVIS_ALLOWED_ROOTS", os.pathsep.join([str(read_root), str(write_root)])
    )
    monkeypatch.setenv("MARVIS_WRITE_ROOTS", str(write_root))
    p = Policy.from_env(cwd=str(tmp_path))
    p.resolve_path(str(read_root / "x"))
    with pytest.raises(PolicyError):
        p.resolve_path(str(read_root / "x"), for_write=True)


def test_explicit_roots_beat_env(monkeypatch, tmp_path):
    explicit = tmp_path / "explicit"
    other = tmp_path / "other"
    explicit.mkdir()
    other.mkdir()
    monkeypatch.setenv("MARVIS_ALLOWED_ROOTS", str(other))
    monkeypatch.setenv("MARVIS_WRITE_ROOTS", str(other))
    p = Policy.from_env(cwd=str(explicit), allowed_roots=(explicit,), write_roots=(explicit,))
    assert p.resolve_path(str(explicit / "x")) == (explicit / "x").resolve()
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(other / "x"))
    assert e.value.code == "POLICY_DENIED"


def test_platform_name_mapping():
    expected = {"win32": "windows", "linux": "linux", "darwin": "darwin"}.get(
        sys.platform, sys.platform
    )
    assert Policy.from_env().platform == expected


def test_system_write_deny_roots_are_configured():
    assert policy_module.SYSTEM_WRITE_DENY_ROOTS


def test_system_write_deny_roots_block_writes_not_reads(monkeypatch, tmp_path):
    system_dir = tmp_path / "system"
    system_dir.mkdir()
    monkeypatch.setattr(policy_module, "SYSTEM_WRITE_DENY_ROOTS", (system_dir.resolve(),))
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    assert p.resolve_path(str(system_dir / "x")) == (system_dir / "x").resolve()
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(system_dir / "x"), for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint
    # 非系统目录的写仍然通过
    assert p.resolve_path(str(tmp_path / "ok.txt"), for_write=True) == (
        tmp_path / "ok.txt"
    ).resolve()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_windows_system_directory_write_denied(tmp_path):
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    drive_root = Path(system_root.anchor)
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(drive_root,), write_roots=(drive_root,))
    target = str(system_root / "System32" / "x")
    assert p.resolve_path(target) == Path(target).resolve()  # 读允许
    with pytest.raises(PolicyError) as e:
        p.resolve_path(target, for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert "system" in e.value.hint.lower()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX-only")
def test_posix_system_directory_write_denied(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(Path("/"),), write_roots=(Path("/"),))
    assert p.resolve_path("/etc/passwd") == Path("/etc/passwd").resolve()  # 读允许
    with pytest.raises(PolicyError) as e:
        p.resolve_path("/etc/passwd", for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert "system" in e.value.hint.lower()


def test_nul_byte_path_rejected(tmp_path):
    p = Policy.from_env(cwd=str(tmp_path), allowed_roots=(tmp_path,), write_roots=(tmp_path,))
    with pytest.raises(PolicyError) as e:
        p.resolve_path("a\x00b")
    assert e.value.code == "INVALID_ARGUMENT"
    assert e.value.hint


def test_link_escaping_allowed_root_is_rejected(tmp_path):
    allowed_root = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed_root.mkdir()
    outside.mkdir()
    link = allowed_root / "escape"
    _make_directory_link(link, outside)
    p = Policy.from_env(
        cwd=str(allowed_root), allowed_roots=(allowed_root,), write_roots=(allowed_root,)
    )
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(link))
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint
    with pytest.raises(PolicyError) as e:
        p.resolve_path(str(link), for_write=True)
    assert e.value.code == "POLICY_DENIED"
    assert e.value.hint
