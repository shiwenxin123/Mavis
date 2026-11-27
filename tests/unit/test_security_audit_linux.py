"""跨平台监听端口解析测试：``/proc/net`` 与 lsof，均可在 Windows 上运行。"""

import json
import types

import pytest

from marvis.core import security_audit

_PROC_HEADER = (
    "  sl  local_address rem_address   st tx_queue rx_queue "
    "tr tm->when retrnsmt   uid  timeout inode\n"
)


def _write_proc(tmp_path, tcp_rows, tcp6_rows):
    (tmp_path / "tcp").write_text(
        _PROC_HEADER + "\n".join(tcp_rows) + "\n", encoding="utf-8"
    )
    (tmp_path / "tcp6").write_text(
        _PROC_HEADER + "\n".join(tcp6_rows) + "\n", encoding="utf-8"
    )


def test_check_open_ports_parses_proc_fixture(monkeypatch, tmp_path):
    _write_proc(
        tmp_path,
        [
            "0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000 1000 0 12345",
            "1: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12346",
            "2: 0100007F:0050 00000000:0000 01 00000000:00000000 00:00000000 00000000 0 0 12347",
            "3: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000 1000 0 12348",
            "4: 00000000:270E 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12351",
        ],
        [
            "0: 00000000000000000000000001000000:01BB 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12349",
            "1: 00000000000000000000000000000000:0050 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12350",
            "2: 00000000000000000000000000000000:270F 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12352",
        ],
    )
    monkeypatch.setattr(security_audit, "PROC_NET_DIR", str(tmp_path))

    entries = security_audit.check_open_ports()
    keyed = {(entry["address"], entry["port"]): entry for entry in entries}
    assert ("127.0.0.1", 8080) in keyed
    assert ("0.0.0.0", 22) in keyed
    assert ("::1", 443) in keyed
    assert ("::", 80) in keyed
    assert ("127.0.0.1", 80) not in keyed  # st=01 不是监听状态
    assert len(entries) == len(keyed)  # 重复行已去重
    assert all(entry["pid"] == 0 and entry["process"] == "" for entry in entries)
    assert all(entry["risk"] for entry in entries)
    assert keyed[("0.0.0.0", 9998)]["risk"] == {
        "level": "中",
        "reason": "监听所有网络接口",
    }
    assert keyed[("::", 9999)]["risk"] == {
        "level": "中",
        "reason": "监听所有网络接口",
    }


def test_linux_open_ports_missing_proc_returns_error(tmp_path):
    entries = security_audit._linux_open_ports(str(tmp_path / "missing"))
    assert entries != []
    assert isinstance(entries[0], dict)
    assert entries[0].get("error")


def test_lsof_output_parser():
    output = "p123\ncnginx\nn127.0.0.1:8080\nn*:443\np456\ncnode\nn[::1]:3000\n"
    entries = security_audit._parse_lsof_output(output)
    by_key = {(entry["address"], entry["port"]): entry for entry in entries}
    assert set(by_key) == {("127.0.0.1", 8080), ("*", 443), ("::1", 3000)}
    assert by_key[("127.0.0.1", 8080)]["pid"] == 123
    assert by_key[("127.0.0.1", 8080)]["process"] == "nginx"
    assert by_key[("::1", 3000)]["pid"] == 456


def test_lsof_missing_returns_error(monkeypatch):
    def _raise(*args, **kwargs):
        raise FileNotFoundError("lsof")

    monkeypatch.setattr(security_audit.subprocess, "run", _raise)
    entries = security_audit._lsof_open_ports()
    assert entries == [{"error": security_audit.PROBE_UNAVAILABLE_MESSAGE}]


def test_lsof_nonzero_exit_returns_error(monkeypatch):
    def _run(*args, **kwargs):
        return types.SimpleNamespace(returncode=1, stdout="", stderr="permission denied")

    monkeypatch.setattr(security_audit.subprocess, "run", _run)
    entries = security_audit._lsof_open_ports()
    assert len(entries) == 1
    assert entries[0]["error"].startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE)


def test_lsof_empty_output_returns_error(monkeypatch):
    def _run(*args, **kwargs):
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(security_audit.subprocess, "run", _run)
    entries = security_audit._lsof_open_ports()
    assert len(entries) == 1
    assert entries[0]["error"].startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE)


def test_linux_open_ports_empty_files_return_error(tmp_path):
    (tmp_path / "tcp").write_text("", encoding="utf-8")
    (tmp_path / "tcp6").write_text("", encoding="utf-8")
    entries = security_audit._linux_open_ports(str(tmp_path))
    assert len(entries) == 1
    assert entries[0]["error"].startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE)


def test_linux_open_ports_malformed_row_returns_error(tmp_path):
    (tmp_path / "tcp").write_text(_PROC_HEADER + "0: only-two-fields\n", encoding="utf-8")
    (tmp_path / "tcp6").write_text(_PROC_HEADER, encoding="utf-8")
    entries = security_audit._linux_open_ports(str(tmp_path))
    assert len(entries) == 1
    assert entries[0]["error"].startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE)


def test_linux_open_ports_header_only_returns_error(tmp_path):
    (tmp_path / "tcp").write_text(_PROC_HEADER, encoding="utf-8")
    (tmp_path / "tcp6").write_text(_PROC_HEADER, encoding="utf-8")
    entries = security_audit._linux_open_ports(str(tmp_path))
    assert len(entries) == 1
    assert entries[0]["error"].startswith(security_audit.PROBE_UNAVAILABLE_MESSAGE)


@pytest.mark.parametrize(
    "address",
    ["", "0.0.0.0", "::", "[::]", "0:0:0:0:0:0:0:0", "*"],
)
def test_wildcard_bind_is_medium_risk(address):
    assert security_audit._assess_port_risk(9999, address) == {
        "level": "中",
        "reason": "监听所有网络接口",
    }


def test_windows_open_ports_empty_stdout_returns_error(monkeypatch):
    monkeypatch.setattr(
        security_audit, "_run_ps", lambda script, timeout=30: ("", "", 0)
    )
    entries = security_audit._windows_open_ports()
    assert len(entries) == 1
    assert entries[0].get("error")


def test_windows_open_ports_nonzero_rc_returns_error(monkeypatch):
    monkeypatch.setattr(
        security_audit, "_run_ps", lambda script, timeout=30: ("", "boom", 1)
    )
    entries = security_audit._windows_open_ports()
    assert len(entries) == 1
    assert entries[0].get("error")


def test_windows_open_ports_rejects_non_numeric_pid(monkeypatch):
    payload = json.dumps(
        [
            {
                "LocalAddress": "0.0.0.0",
                "LocalPort": 1234,
                "OwningProcess": "1; calc",
            }
        ]
    )
    monkeypatch.setattr(
        security_audit, "_run_ps", lambda script, timeout=30: (payload, "", 0)
    )
    called = []

    def _run(*args, **kwargs):
        called.append(args)
        return types.SimpleNamespace(stdout="")

    monkeypatch.setattr(security_audit.subprocess, "run", _run)
    entries = security_audit._windows_open_ports()
    assert entries[0]["pid"] == 0
    assert called == []


def test_windows_open_ports_converts_numeric_pid(monkeypatch):
    payload = json.dumps(
        [
            {
                "LocalAddress": "127.0.0.1",
                "LocalPort": 8080,
                "OwningProcess": "42",
            }
        ]
    )
    monkeypatch.setattr(
        security_audit, "_run_ps", lambda script, timeout=30: (payload, "", 0)
    )
    called = []

    def _run(args, **kwargs):
        called.append(args)
        return types.SimpleNamespace(stdout="chrome\n")

    monkeypatch.setattr(security_audit.subprocess, "run", _run)
    entries = security_audit._windows_open_ports()
    assert entries[0]["pid"] == 42
    assert entries[0]["process"] == "chrome"
    assert "-Id 42" in " ".join(called[0])
