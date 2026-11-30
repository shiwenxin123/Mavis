import pytest

_GATE_ENV = (
    "MARVIS_ALLOW_WRITE",
    "MARVIS_ALLOW_EXEC",
    "MARVIS_ALLOW_NETWORK",
    "MARVIS_ALLOWED_ROOTS",
    "MARVIS_WRITE_ROOTS",
)


@pytest.fixture(autouse=True)
def _isolate_marvis_env(monkeypatch):
    """让每个用例只看到自己声明的门控环境，不受调用者 shell 影响。

    安全套件与各用例会在需要时用 ``monkeypatch.setenv`` 显式设置；这里先把
    环境清空，保证 ``MARVIS_ALLOW_WRITE=0`` 之类的宿主环境不会改变测试结果。
    """
    for name in _GATE_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def isolated_marvis_home(tmp_path_factory, monkeypatch):
    """把运行时数据目录重定向到独立临时目录，避免测试写入真实 ``~/.marvis``。

    使用会话级临时根而不是用例的 ``tmp_path``，避免 ``marvis-home`` 目录污染
    那些扫描 ``tmp_path`` 的用例。
    """
    home = tmp_path_factory.mktemp("marvis-home")
    monkeypatch.setenv("MARVIS_HOME", str(home))
    monkeypatch.delenv("MARVIS_MODE", raising=False)
    return home


@pytest.fixture
def anyio_backend():
    return "asyncio"
