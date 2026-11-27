"""系统模块注入与 argv 测试：用户输入只进入环境变量，shell 管线改为 argv。"""

from marvis.core import system_manager


class _Capture:
    def __init__(self):
        self.calls = []

    def __call__(self, script, env_params, timeout=30):
        self.calls.append((script, dict(env_params)))
        return "", "", 0


def _capture_ps(monkeypatch):
    capture = _Capture()
    monkeypatch.setattr(system_manager, "IS_WINDOWS", True)
    monkeypatch.setattr(system_manager, "run_powershell_env", capture)
    return capture


def test_service_filter_payload_only_in_env(monkeypatch):
    capture = _capture_ps(monkeypatch)
    payload = "'; calc; '"
    system_manager.service_list(filter_name=payload)
    script, env = capture.calls[-1]
    assert payload not in script
    assert payload in env.values()
    assert env["MARVIS_SERVICE_FILTER"] == payload


def test_service_status_payload_only_in_env(monkeypatch):
    capture = _capture_ps(monkeypatch)
    payload = "running'; calc; '"
    system_manager.service_list(status=payload)
    script, env = capture.calls[-1]
    assert payload not in script
    assert env["MARVIS_SERVICE_STATUS"] == payload


def test_port_host_payload_only_in_env(monkeypatch):
    capture = _capture_ps(monkeypatch)
    payload = "'; calc; '"
    system_manager.port_check(1, host=payload)
    script, env = capture.calls[-1]
    assert payload not in script
    assert env["MARVIS_HOST"] == payload
    assert env["MARVIS_PORT"] == "1"


def test_firewall_direction_payload_is_rejected(monkeypatch):
    capture = _capture_ps(monkeypatch)
    payload = "inbound; calc"
    result = system_manager.firewall_rules(payload)
    assert result and result[0].get("error")
    assert capture.calls == []


def test_process_sort_payload_not_in_script_and_requests_limit_plus_one(monkeypatch):
    capture = _capture_ps(monkeypatch)
    payload = "cpu; calc"
    system_manager.process_list(payload, 5)
    script, env = capture.calls[-1]
    assert payload not in script
    assert "Sort-Object -Property CPU" in script
    assert "-First 6" in script
    assert env == {}


def test_linux_service_status_is_lowercased(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return "", "", 0

    monkeypatch.setattr(system_manager, "IS_WINDOWS", False)
    monkeypatch.setattr(system_manager, "run", fake_run)
    system_manager.service_list(status="ACTIVE")
    assert captured["command"] == [
        "systemctl",
        "list-units",
        "--type=service",
        "--no-pager",
        "--state=active",
    ]
    assert captured["kwargs"]["shell"] is False


def test_linux_sys_info_uses_argv(monkeypatch):
    calls = []

    def fake_run(command, shell=True, **kwargs):
        calls.append((command, shell))
        if command == ["nproc"]:
            return "8\n", "", 0
        if command == ["free", "-h"]:
            return (
                "               total        used        free\n"
                "Mem:            16Gi       4Gi        12Gi\n",
                "",
                0,
            )
        if command == ["df", "-h", "/"]:
            return (
                "Filesystem      Size  Used Avail Use% Mounted on\n"
                "/dev/sda1       100G   40G   60G  40% /\n",
                "",
                0,
            )
        return "", "", 0

    monkeypatch.setattr(system_manager, "run", fake_run)
    info = system_manager._linux_sys_info()
    assert info["CPUCores"] == 8
    assert info["RAM"] == "16Gi"
    assert info["Disk_Root"] == "100G total, 60G free"
    assert all(shell is False for _, shell in calls)
    assert all(isinstance(command, list) for command, _ in calls)


def test_linux_net_info_uses_argv(monkeypatch):
    def fake_run(command, **kwargs):
        assert command == ["ip", "-4", "addr", "show"]
        assert kwargs.get("shell") is False
        return (
            "1: lo: <LOOPBACK,UP> mtu 65536\n"
            "    inet 127.0.0.1/8 scope host lo\n"
            "2: eth0: <BROADCAST,UP> mtu 1500\n"
            "    inet 192.168.1.2/24 brd 192.168.1.255 scope global eth0\n",
            "",
            0,
        )

    monkeypatch.setattr(system_manager, "run", fake_run)
    assert system_manager._linux_net_info() == [
        {"interface": "lo", "ip": "127.0.0.1/8"},
        {"interface": "eth0", "ip": "192.168.1.2/24"},
    ]


def test_disk_usage_filters_dev_lines(monkeypatch):
    def fake_run(command, **kwargs):
        assert command == ["df", "-h"]
        assert kwargs.get("shell") is False
        return (
            "Filesystem      Size  Used Avail Use% Mounted on\n"
            "tmpfs           1.0G   0  1.0G   0% /run\n"
            "/dev/sda1       100G  40G   60G  40% /\n",
            "",
            0,
        )

    monkeypatch.setattr(system_manager, "IS_WINDOWS", False)
    monkeypatch.setattr(system_manager, "run", fake_run)
    result = system_manager.disk_usage()
    assert result == [{"raw": "/dev/sda1       100G  40G   60G  40% /"}]
