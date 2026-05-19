# session wrapper - single centralized gateway for all interactions with mcp server --> get , use , and return a session
# session pool -- container that holds multiple sessions does this using acquire and release

import asyncio
import logging
from enum import Enum
from contextlib import asynccontextmanager
from mcp.client.stdio import StdioServerParameters
from mcp.client.session import ClientSession
from mcp.client.stdio import stdio_client
from .registry import ServerRegistry
from .tool_registry import ToolRegistry

from .models import MCPServerConfig

logger = logging.getLogger(__name__)


class SessionState(str, Enum):
    CONNECTING = "CONNECTING"
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    IN_USE = "IN_USE"
    FAILED = "FAILED"


class MCPSessionPool:
    def __init__(self, config: MCPServerConfig):
        self.config = config
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self.state: SessionState = SessionState.CONNECTING
        self.tool_registry = ToolRegistry()

    async def acquire(self) -> ClientSession:
        async with self._lock:
            logger.info("[%s] acquire() called, state=%s", self.config.name, self.state)

            if self.state == SessionState.FAILED:
                raise RuntimeError(f"[{self.config.name}] Session is FAILED")

            if self._session is None:
                self.state = SessionState.CONNECTING
                logger.info("[%s] CONNECTING", self.config.name)

                if self.config.transport != "stdio":
                    self.state = SessionState.FAILED
                    raise NotImplementedError("Only stdio supported in Step 2")

                if not self.config.command:
                    self.state = SessionState.FAILED
                    raise ValueError("Missing command for stdio MCP server")
                
                params = StdioServerParameters(
                command=self.config.command,
                args=self.config.args
                )

                self._stdio_ctx = stdio_client(params)
                reader, writer = await self._stdio_ctx.__aenter__()

                self.state = SessionState.INITIALIZING
                logger.info("[%s] INITIALIZING", self.config.name)

                session = ClientSession(reader, writer)
                await session.initialize()

                self._session = session
                self.state = SessionState.READY
                logger.info("[%s] READY", self.config.name)

            self.state = SessionState.IN_USE
            logger.info("[%s] IN_USE", self.config.name)

            return self._session

    async def release(self, session: ClientSession) -> None:
        async with self._lock:
            if self._session is session:
                self.state = SessionState.READY
                logger.info("[%s] RELEASED -> READY", self.config.name)

    async def close(self):
        async with self._lock:
            if self._session is not None:
                await self._session.close()
                self._session = None
            if getattr(self, "_stdio_ctx", None) is not None:
                await self._stdio_ctx.__aexit__(None, None, None)
                self._stdio_ctx = None
            self.state = SessionState.CLOSED

    @asynccontextmanager
    async def session(self):
        """
        Context manager that automatically acquires and releases session.
        Prevents session leak if tool call fails with exception.
        """
        s = await self.acquire()
        try:
            yield s
        except Exception:
            # If something fails during usage means that session may be broken
            async with self._lock:
                self.state = SessionState.FAILED
                logger.exception("[%s] Session FAILED during use", self.config.name)
            raise
        finally:
            # If session is not failed then release normally
            if self.state != SessionState.FAILED:
                await self.release(s)

class MultiServerSessionPool:
    def __init__(self, registry: ServerRegistry):
        self.registry = registry   #stores all the known server configs from yaml
        self.pools: dict[str, MCPSessionPool] = {} #stores server_name → pool object .. in a dictionary format 

    async def connect_server(self, server_name: str):
        config = self.registry.get(server_name)
        pool = MCPSessionPool(config)
        self.pools[server_name] = pool
        return pool
    
    def get_pool(self, server_name: str) -> MCPSessionPool: #only dict lookup hence fast no need of async .. function helps to reuse pool
        if server_name not in self.pools:
            raise KeyError(f"No active pool for server '{server_name}'")
        
        return self.pools[server_name]
    
    async def connect_all(self):  # connects all the servers available in YAML -- for now creates objects does not fully connect 
        for server_name in self.registry.list_servers(): #keeping it sequential for now not parallel
            await self.connect_server(server_name)

    async def initialize_all_sessions(self):
        for server_name , pool in self.pools.items():
            session = await pool.acquire() #MCP handshake , initialize a session
            tools = await session.list_tools()#basically the gatway now knows abt the available tools as well 
            self.pool_registry.register_tools(server_name, tools)
            await pool.release(session) #marks that session is ready to use
    
    async def close_all(self):
        for pool in self.pools.values():
            await pool.close()

