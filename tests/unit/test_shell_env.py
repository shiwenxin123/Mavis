"""``run_powershell_env`` 测试：参数通过环境变量传入，不执行注入载荷。"""

import platform

import pytest

from marvis.utils.shell import run_powershell_env

pytestmark = pytest.mark.skipif(platform.system() != "Windows", reason="PowerShell only")


def test_env_roundtrip():
    stdout, _, rc = run_powershell_env(
        "Write-Output $env:MARVIS_TEST",
        {"MARVIS_TEST": "ok"},
    )
    assert rc == 0
    assert stdout == "ok"


def test_env_value_is_not_executed():
    payload = "'; calc; '"
    stdout, _, rc = run_powershell_env(
        "Write-Output $env:MARVIS_TEST",
        {"MARVIS_TEST": payload},
    )
    assert rc == 0
    assert stdout == payload
