from .registry import ServerRegistry
from .session_manager import MCPSessionManager


class MCPGateway:
    def __init__(self, registry: ServerRegistry):
        self.registry = registry
        self.sessions: dict[str, MCPSessionManager] = {}

    def _manager(self, server_name: str) -> MCPSessionManager:
        if server_name not in self.sessions:
            config = self.registry.get(server_name)
            self.sessions[server_name] = MCPSessionManager(config)
        return self.sessions[server_name]

    async def list_tools(self, server_name: str):
        return await self._manager(server_name).list_tools()

    async def call_tool(self, server_name: str, tool: str, args: dict):
        return await self._manager(server_name).call_tool(tool, args)