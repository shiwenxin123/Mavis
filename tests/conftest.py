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


@pytest.fixture
def anyio_backend():
    return "asyncio"
