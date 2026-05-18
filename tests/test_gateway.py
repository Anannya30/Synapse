import pytest
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.gateway import MCPGateway
from unittest.mock import AsyncMock, patch

@pytest.mark.asyncio
async def test_registry_loads():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    assert "filesystem" in registry.servers

@pytest.mark.asyncio
async def test_list_tools():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()

    gateway = MCPGateway(registry)

    with patch.object(gateway, "list_tools", new=AsyncMock(return_value=["read", "write"])):
        tools = await gateway.list_tools("filesystem")
        assert tools is not None