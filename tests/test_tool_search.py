import pytest

from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.session_pool import MultiServerSessionPool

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