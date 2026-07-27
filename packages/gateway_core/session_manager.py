import asyncio
import os
import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client
from mcp.client.stdio import StdioServerParameters
from .models import MCPServerConfig

DEAD_SESSION_ERRORS = (
    anyio.BrokenResourceError,
    anyio.ClosedResourceError,
    anyio.EndOfStream,
)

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
            env = dict(os.environ)
            for var_name in self.config.env:
                value = os.getenv(var_name)
                if value is None:
                    raise ValueError(
                        f"MCP server '{self.config.name}' needs env var '{var_name}', "
                        "but it is not set in the environment/.env"
                    )
                env[var_name] = value

            params = StdioServerParameters(
                command=self.config.command,
                args=self.config.args,
                env=env,
            )
            self._stdio_ctx = stdio_client(params)
            reader, writer = await self._stdio_ctx.__aenter__()

            # ClientSession must be entered as an async context manager: its
            # __aenter__ starts the background _receive_loop that reads server
            # responses. Without it, initialize()/call_tool() hang forever.
            self._session_ctx = ClientSession(reader, writer)
            session = await self._session_ctx.__aenter__()
            await session.initialize()

            self.session = session #storing the session

    async def _reconnect(self) -> ClientSession:
        async with self._lock:
            self.session = None
            self._session_ctx = None
            self._stdio_ctx = None
        await self.connect()
        session = self.session
        if session is None:
            raise RuntimeError(
                f"MCP server '{self.config.name}' is unavailable after reconnect"
            )
        return session

    async def _run(self, operation):
        session = self.session
        if session is None:
            await self.connect()
            session = self.session
        if session is None:
            raise RuntimeError(
                f"MCP server '{self.config.name}' is unavailable"
            )
        try:
            return await operation(session)
        except DEAD_SESSION_ERRORS:
            session = await self._reconnect()
            return await operation(session)

    async def list_tools(self):
        return await self._run(lambda session: session.list_tools())

    async def call_tool(self, tool: str, args: dict):
        return await self._run(lambda session: session.call_tool(tool, args))

    async def close(self):
        async with self._lock:
            if getattr(self, "_session_ctx", None) is not None:
                await self._session_ctx.__aexit__(None, None, None)
                self._session_ctx = None
            self.session = None

            if getattr(self, "_stdio_ctx", None) is not None:
                await self._stdio_ctx.__aexit__(None, None, None)
                self._stdio_ctx = None