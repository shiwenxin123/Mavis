"""最小连通性检查：服务器能在内存会话中完成握手并列出工具。

精确的 14 工具集合、schema 与注解断言都在 ``test_all_tools.py``。
"""

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.mcp.server import create_server


@pytest.mark.anyio
async def test_server_handshake_lists_tools():
    server = create_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.list_tools()
    assert result.tools
