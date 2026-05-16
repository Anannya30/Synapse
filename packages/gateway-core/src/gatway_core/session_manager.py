import asyncio
from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client

from .models import MCPServerConfig

#maintains one stable MP connection (session) so there is no need of reconnecting every time 
#session manager makes sure that connection created once is reused for many calls as repeated initialization takes a lot of time 
class MCPSessionManager:
    def __init__(self, config: MCPServerConfig):
        self.config = config
        self.session: ClientSession | None = None
        self._lock = asyncio.Lock() #lock -- ensures one session runs everytime(for now)

    async def connect(self) -> None:
        async with self._lock:
            if self.session is not None:
                return
            #currently working only with one type of connection -- stdio
            if self.config.transport != "stdio":
                raise NotImplementedError("Step 2 supports only stdio transport")

            if not self.config.command:
                raise ValueError("Missing command for stdio MCP server")

            reader, writer = await stdio_client(self.config.command, self.config.args) #actual connection between mcp server and client -- the stdin/stdout pipes (read and write wrt to server) 

            session = ClientSession(reader, writer)
            await session.initialize()

            self.session = session #storing the session

    async def list_tools(self):
        if self.session is None:
            await self.connect()
        assert self.session is not None
        return await self.session.list_tools()

    async def call_tool(self, tool: str, args: dict):
        if self.session is None:
            await self.connect()
        assert self.session is not None
        return await self.session.call_tool(tool, args)

    async def close(self):
        async with self._lock:
            if self.session:
                await self.session.close()
                self.session = None