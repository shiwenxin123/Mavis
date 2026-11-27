"""``run_powershell_env`` 测试：参数通过环境变量传入，不执行注入载荷。"""

import platform
from types import SimpleNamespace

import pytest

from marvis.core import security_audit
from marvis.utils import shell
from marvis.utils.shell import run_powershell, run_powershell_env

_powershell_only = pytest.mark.skipif(
    platform.system() != "Windows", reason="PowerShell only"
)


@_powershell_only
def test_env_roundtrip():
    stdout, _, rc = run_powershell_env(
        "Write-Output $env:MARVIS_TEST",
        {"MARVIS_TEST": "ok"},
    )
    assert rc == 0
    assert stdout == "ok"


@_powershell_only
def test_env_value_is_not_executed():
    payload = "'; calc; '"
    stdout, _, rc = run_powershell_env(
        "Write-Output $env:MARVIS_TEST",
        {"MARVIS_TEST": payload},
    )
    assert rc == 0
    assert stdout == payload


@_powershell_only
def test_chinese_roundtrip_run_powershell():
    stdout, _, rc = run_powershell('Write-Output "中文测试"')
    assert rc == 0
    assert stdout == "中文测试"


@_powershell_only
def test_chinese_roundtrip_run_powershell_env():
    stdout, _, rc = run_powershell_env(
        "Write-Output $env:MARVIS_TEST",
        {"MARVIS_TEST": "中文测试"},
    )
    assert rc == 0
    assert stdout == "中文测试"


@_powershell_only
def test_security_runner_chinese_roundtrip():
    """安全巡检的 PowerShell runner 必须复用 UTF-8 安全的 shell runner。"""
    stdout, _, rc = security_audit._run_ps('Write-Output "中文测试"')
    assert rc == 0
    assert stdout == "中文测试"


def test_run_guards_null_stdout(monkeypatch):
    fake = SimpleNamespace(stdout=None, stderr=None, returncode=0)
    monkeypatch.setattr(shell.subprocess, "run", lambda *args, **kwargs: fake)
    assert shell.run("echo x") == ("", "", 0)


def test_run_powershell_guards_null_stdout(monkeypatch):
    fake = SimpleNamespace(stdout=None, stderr=None, returncode=0)
    monkeypatch.setattr(shell.subprocess, "run", lambda *args, **kwargs: fake)
    assert run_powershell('Write-Output "x"') == ("", "", 0)


def test_run_powershell_env_returns_error_on_undecodable_output(monkeypatch):
    def boom(*args, **kwargs):
        raise UnicodeDecodeError("utf-8", b"\xd6\xd0", 0, 1, "invalid start byte")

    monkeypatch.setattr(shell.subprocess, "run", boom)
    stdout, message, rc = run_powershell_env('Write-Output "x"', {})
    assert (stdout, rc) == ("", -1)
    assert message
