"""``marvis_security`` 处理器测试：敏感文件扫描、递归脱敏与平台门控。"""

import platform

import pytest

from marvis.contracts import INTERNAL, UNSUPPORTED_PLATFORM
from marvis.policy import Policy
from marvis.tools import security


def _policy(root, *, platform_name=None):
    policy = Policy(
        cwd=root,
        allowed_roots=(root,),
        write_roots=(root,),
        allow_write=True,
        allow_exec=False,
        allow_network=True,
    )
    if platform_name is not None:
        policy.platform = platform_name
    return policy


def test_sensitive_files_finds_entries(tmp_path):
    (tmp_path / "id_rsa").write_text("", encoding="utf-8")
    secret = "abcdefghijklmnop"
    (tmp_path / "config.env").write_text(f"API_KEY={secret}\n", encoding="utf-8")

    result = security.sensitive_files(
        {"action": "sensitive_files", "root": str(tmp_path)},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert result.meta["untrusted"] is True
    assert result.data["count"] >= 1
    assert secret not in repr(result.data)


def test_sensitive_files_output_is_redacted(monkeypatch, tmp_path):
    secret = "abcdefghijklmnop"
    monkeypatch.setattr(
        security.security_audit,
        "check_sensitive_files",
        lambda root: [{"detail": f"token={secret}"}],
    )
    result = security.sensitive_files(
        {"action": "sensitive_files", "root": str(tmp_path)},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert secret not in repr(result.data)
    assert secret[4:12] not in repr(result.data)


@pytest.mark.skipif(platform.system() == "Windows", reason="仅在非 Windows 验证跨平台子集")
def test_full_off_windows_does_not_crash(tmp_path):
    (tmp_path / "id_rsa").write_text("", encoding="utf-8")
    result = security.full(
        {"action": "full", "root": str(tmp_path)},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert set(result.data) == {"sensitive_files", "open_ports"}


@pytest.mark.skipif(platform.system() != "Windows", reason="full_audit 仅 Windows")
def test_full_on_windows_redacts(monkeypatch, tmp_path):
    secret = "abcdefghijklmnop"
    monkeypatch.setattr(
        security.security_audit,
        "full_audit",
        lambda root: {"firewall": {"note": f"token={secret}"}},
    )
    result = security.full(
        {"action": "full", "root": str(tmp_path)},
        _policy(tmp_path),
    )
    assert result.ok is True
    assert secret not in repr(result.data)


def test_open_ports_maps_dict_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        security.security_audit, "check_open_ports", lambda: {"error": "boom"}
    )
    result = security.open_ports(
        {"action": "open_ports"}, _policy(tmp_path, platform_name="windows")
    )
    assert result.ok is False
    assert result.error.code == INTERNAL
    assert "boom" in result.error.message


def test_open_ports_maps_single_list_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        security.security_audit, "check_open_ports", lambda: [{"error": "boom"}]
    )
    result = security.open_ports(
        {"action": "open_ports"}, _policy(tmp_path, platform_name="windows")
    )
    assert result.ok is False
    assert result.error.code == INTERNAL


def test_open_ports_reports_unavailable_probe(monkeypatch, tmp_path):
    message = security.security_audit.PROBE_UNAVAILABLE_MESSAGE
    monkeypatch.setattr(
        security.security_audit, "check_open_ports", lambda: [{"error": message}]
    )
    result = security.open_ports(
        {"action": "open_ports"}, _policy(tmp_path, platform_name="darwin")
    )
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM
    assert result.error.hint


def test_open_ports_prefixed_probe_failure_maps_to_unsupported(monkeypatch, tmp_path):
    message = f"{security.security_audit.PROBE_UNAVAILABLE_MESSAGE}: lsof 退出码 1"
    monkeypatch.setattr(
        security.security_audit, "check_open_ports", lambda: [{"error": message}]
    )
    result = security.open_ports(
        {"action": "open_ports"}, _policy(tmp_path, platform_name="darwin")
    )
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM


def test_sensitive_files_skips_content_of_symlink_outside_root(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("password=abcdefghijklmnop\n", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "config.txt").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    findings = security.security_audit.check_sensitive_files(str(root))
    assert not any(item["file"] == "config.txt" for item in findings)


def test_sensitive_files_reports_symlink_name_but_not_content(tmp_path):
    outside = tmp_path / "outside.id_rsa"
    outside.write_text("password=abcdefghijklmnop\n", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    try:
        (root / "id_rsa").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    findings = security.security_audit.check_sensitive_files(str(root))
    assert any(
        item["file"] == "id_rsa" and item["type"] == "敏感文件名" for item in findings
    )
    assert not any(
        item["file"] == "id_rsa" and item["type"] == "敏感内容" for item in findings
    )


def test_full_passes_through_open_ports_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        security.security_audit, "check_sensitive_files", lambda root: []
    )
    monkeypatch.setattr(
        security.security_audit, "check_open_ports", lambda: [{"error": "boom"}]
    )
    result = security.full(
        {"action": "full", "root": str(tmp_path)},
        _policy(tmp_path, platform_name="linux"),
    )
    assert result.ok is True
    assert result.data["open_ports"] == {"error": "boom"}


@pytest.mark.parametrize("handler", [security.users, security.firewall])
def test_windows_only_action_rejects_other_platforms(tmp_path, handler):
    result = handler({"action": "users"}, _policy(tmp_path, platform_name="linux"))
    assert result.ok is False
    assert result.error.code == UNSUPPORTED_PLATFORM
