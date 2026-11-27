import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvis.mcp.server import create_server


@pytest.mark.anyio
async def test_server_lists_existing_tools():
    server = create_server()
    async with create_connected_server_and_client_session(server) as client:
        result = await client.list_tools()
    names = {tool.name for tool in result.tools}
    assert "search_files" in names
    assert len(names) >= 30
