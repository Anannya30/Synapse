from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.session_pool import MultiServerSessionPool
import pytest
from jsonschema import ValidationError

@pytest.mark.asyncio
async def test_tool_search():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        results = (pool.tool_registry.indexer.search("read a file"))

        print("\nSearch Results:\n")

        for score, doc in results:
            print(f"{score:.3f}" , doc["name"])
            
    finally :
        await pool.close_all()

@pytest.mark.asyncio
async def test_invalid_tool_arguments():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        with pytest.raises(ValidationError):
            await pool.call_tool("filesystem::read_file" , {"path":123})
    finally:
        await pool.close_all()

@pytest.mark.asyncio
async def test_export_catalog():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        catalog = pool.tool_registry.export_catalog()

        assert len(catalog)>0

        first_tool = catalog[0]

        assert "name" in first_tool
        assert "description" in first_tool
        assert "input_schema" in first_tool

        print(catalog[:2])

    finally :
        await pool.close_all()

@pytest.mark.asyncio
async def test_export_selected_tools():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()
    await pool.initialize_all_sessions()

    try:
        catalog = pool.tool_registry.export_catalog(
            [
                "filesystem::read_file",
                "notes::add_note",
            ]
        )

        assert len(catalog) == 2
        names = [tool["name"] for tool in catalog]
        assert "filesystem::read_file" in names
        assert "notes::add_note" in names
    
    finally :
        await pool.close_all()
