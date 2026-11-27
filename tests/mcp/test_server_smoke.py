"""轻量冒烟：服务器必须从能力清单暴露 ``marvis_*`` 工具。

精确的 14 工具集合与注解断言在 ``test_all_tools.py``，这里只做最小连通性检查。
"""

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.mcp.server import create_server


@pytest.mark.anyio
async def test_server_lists_manifest_tools():
    server = create_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.list_tools()
    names = {tool.name for tool in result.tools}
    assert names
    assert all(name.startswith("marvis_") for name in names)
    assert "marvis_search" in names
