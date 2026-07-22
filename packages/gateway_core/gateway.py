from .registry import ServerRegistry
from .session_manager import MCPSessionManager


class MCPGateway:
    def __init__(self, registry: ServerRegistry):
        self.registry = registry
        self.sessions: dict[str, MCPSessionManager] = {}
        self.tool_schemas: dict[str, dict] = {}  # "server::tool" -> inputSchema

    def _manager(self, server_name: str) -> MCPSessionManager:
        if server_name not in self.sessions:
            config = self.registry.get(server_name)
            self.sessions[server_name] = MCPSessionManager(config)
        return self.sessions[server_name]

    async def list_tools(self, server_name: str):
        result = await self._manager(server_name).list_tools()
        for tool in result.tools: #check in schema chache for every list_tools call
            self.tool_schemas[f"{server_name}::{tool.name}"] = tool.inputSchema
        return result
    
    async def get_tool_schema(self , server_name:str , tool:str) -> dict | None:
        key = f"{server_name}::{tool}"
        if key not in self.tool_schemas:#not in cache yet hence fetch from list_tools first return none if it genuinely does not exist
            await self.list_tools(server_name)
        return self.tool_schemas.get(key)
    
    async def call_tool(self, server_name: str, tool: str, args: dict):
        return await self._manager(server_name).call_tool(tool, args)