import pytest

from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.session_pool import (
    MultiServerSessionPool,
    MCPSessionPool,
    SessionState,
)


@pytest.mark.asyncio
async def test_connect_all():

    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()

    try:
        assert "filesystem" in pool.pools
        assert "notes" in pool.pools

        assert isinstance(
            pool.get_pool("filesystem"),
            MCPSessionPool,
        )
    finally:
        await pool.close_all()
@pytest.mark.asyncio
async def test_initialize_all_sessions():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    pool = MultiServerSessionPool(registry)
    await pool.connect_all()
    await pool.initialize_all_sessions()

    filesystem_pool = pool.get_pool("filesystem")
    notes_pool = pool.get_pool("notes")

    assert filesystem_pool.state == SessionState.READY
    assert notes_pool.state == SessionState.READY

    await pool.close_all()

@pytest.mark.asyncio
async def test_tool_registry():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()
    try:
        tools = pool.tool_registry.list_tools()
        print(tools)
        assert "filesystem::read_file" in tools
        assert "notes::add_note" in tools
    finally:
        await pool.close_all()
