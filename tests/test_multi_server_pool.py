import pytest
import asyncio

from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.session_pool import (
    MultiServerSessionPool,
    MCPSessionPool,
    SessionState,
)
from packages.gateway_core.result import Ok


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

@pytest.mark.asyncio
async def test_parallel_tool_call():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        results = await pool.parallel_tool_call([
            ("notes::add_note",{"note": "hello"}),
            ("filesystem::write_file",{"path": "test.txt","content": "parallel test"}),
        ])
        print(results)

        assert len(results) == 2
        assert isinstance(results[0], Ok)
        assert isinstance(results[1], Ok)
    finally:
        await pool.close_all()

@pytest.mark.asyncio
async def test_refresh_loop():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        pool.refresh_interval = 1 #after every one sec refresh is executed 
        pool.start_refresh_task()

        await asyncio.sleep(2) #waits for 2 sec in between 2 refresh cycles 

        assert pool._refresh_task is not None #checks if task is actually created

        tools = pool.tool_registry.list_tools()

        assert "filesystem::read_file" in tools #checks if these tools exist in the registry 
        assert "notes::add_note" in tools

    finally :
        await pool.stop_refresh_task()
        await pool.close_all()

@pytest.mark.asyncio
async def test_session_reset():

    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    config = registry.get("filesystem")

    pool = MCPSessionPool(config)
    session = await pool.acquire()

    assert session is not None
    assert pool.state == SessionState.IN_USE

    await pool.release(session)

    await pool.reset() #now reset everything 
    assert pool._session is None #verify that runtime cleaned properly

    assert pool._background_task is None
    assert pool._connect_error is None
    assert pool.state == SessionState.CONNECTING