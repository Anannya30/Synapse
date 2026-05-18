import pytest

from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.session_pool import (
    MultiServerSessionPool,
    MCPSessionPool,
)


@pytest.mark.asyncio
async def test_connect_all():

    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    pool = MultiServerSessionPool(registry)

    await pool.connect_all()

    assert "filesystem" in pool.pools
    assert "filesystem2" in pool.pools

    assert isinstance(
        pool.get_pool("filesystem"),
        MCPSessionPool,
    )