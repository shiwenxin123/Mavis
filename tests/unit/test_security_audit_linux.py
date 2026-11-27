"""跨平台监听端口解析测试：``/proc/net`` 与 lsof，均可在 Windows 上运行。"""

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
        ],
        [
            "0: 00000000000000000000000001000000:01BB 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12349",
            "1: 00000000000000000000000000000000:0050 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 12350",
        ],
    )
    monkeypatch.setattr(security_audit, "PROC_NET_DIR", str(tmp_path))

    entries = security_audit.check_open_ports()
    keyed = {(entry["address"], entry["port"]) for entry in entries}
    assert ("127.0.0.1", 8080) in keyed
    assert ("0.0.0.0", 22) in keyed
    assert ("::1", 443) in keyed
    assert ("::", 80) in keyed
    assert ("127.0.0.1", 80) not in keyed  # st=01 不是监听状态
    assert len(entries) == len(keyed)  # 重复行已去重
    assert all(entry["pid"] == 0 and entry["process"] == "" for entry in entries)
    assert all(entry["risk"] for entry in entries)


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
