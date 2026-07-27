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
from .result import Ok , Err
from .capability import CapabilitySnapshot
from packages.gateway_core.validator import validate_tool_args

from .models import MCPServerConfig

logger = logging.getLogger(__name__)


class SessionState(str, Enum):
    CONNECTING = "CONNECTING"
    INITIALIZING = "INITIALIZING"
    READY = "READY"
    IN_USE = "IN_USE"
    FAILED = "FAILED"
    CLOSED = "CLOSED"


class MCPSessionPool:
    def __init__(self, config: MCPServerConfig):
        self.config = config
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self.state: SessionState = SessionState.CONNECTING
        self.tool_registry = ToolRegistry()
        self._ready_event = asyncio.Event()
        self._close_event = asyncio.Event()
        self._background_task: asyncio.Task | None = None
        self._connect_error: Exception | None = None

    async def _run_session(self):
        try:
            if self.config.transport != "stdio":
                raise NotImplementedError("Only stdio supported")
            if not self.config.command:
                raise ValueError("Missing command for stdio MCP server")
            params  = StdioServerParameters(
                command = self.config.command,
                args = self.config.args
            )

            async with stdio_client(params) as (reader , writer):
                session = ClientSession(reader, writer)
                async with session:
                    await session.initialize() #MCP handshake
                    self._session = session
                    self.state = SessionState.READY
                    logger.info("[%s] READY" , self.config.name)
                    self._ready_event.set()

                    await self._close_event.wait()

                    self.state = SessionState.CLOSED
                    logger.info("[%s] CLOSED" , self.config.name)

        except Exception as e:
            self._connect_error = e
            self.state = SessionState.FAILED
            logger.exception("[%s] FAILED" , self.config.name)
            self._ready_event.set()


    async def acquire(self) -> ClientSession:
        async with self._lock:
            
            if self.state == SessionState.CLOSED:
                raise RuntimeError(f"[{self.config.name}] Cannot acquire a CLOSED session")
            if self.state == SessionState.FAILED:
                raise RuntimeError(f"[{self.config.name}] Session is FAILED")

            if self._session is None:
                self.state = SessionState.CONNECTING
                self._background_task = asyncio.create_task(self._run_session())
        
        await self._ready_event.wait() # wait outside the lock so _run_session() can update state

        if self.state == SessionState.FAILED:
            raise RuntimeError(
                f"[{self.config.name}] Failed to connect: {self._connect_error}"
            ) 

        async with self._lock:
            self.state = SessionState.IN_USE
            logger.info("[%s] IN_USE", self.config.name)
            if self._session is None:
                raise RuntimeError(
                    f"[{self.config.name}] Session became unavailable while acquiring "
                    "(closed or reset concurrently)"
                )
            return self._session
      

    async def release(self, session: ClientSession) -> None:
        async with self._lock:
            if self._session is session:
                self.state = SessionState.READY
                logger.info("[%s] RELEASED -> READY", self.config.name)

    async def close(self):
        self._close_event.set()
        if self._background_task is not None :
            try:
                await asyncio.wait_for(self._background_task , timeout = 5.0)
            except Exception:
                pass
            self.state = SessionState.CLOSED
            logger.info("[%s] CLOSED" , self.config.name)

    async def reset(self):
        await self.close() #shutdown currebt runtime cleanly , releases background task , subprocess ending MCP session
        self._session = None

        self._ready_event = asyncio.Event()
        self._close_event = asyncio.Event()
        self._background_task = None
        self._connect_error = None

        self.state = SessionState.CONNECTING

    @asynccontextmanager
    async def session(self):
        s = await self.acquire()
        try:
            yield s
        except Exception :
            async with self._lock:
                self.state = SessionState.FAILED
                logger.exception("[%s] Session FAILED during use" , self.config.name)
            raise
        finally:
            if self.state != SessionState.FAILED:
                await self.release(s)

class MultiServerSessionPool:
    def __init__(self, registry: ServerRegistry):
        self.registry = registry   #stores all the known server configs from yaml
        self.pools: dict[str, MCPSessionPool] = {} #stores server_name → pool object .. in a dictionary format
        self.tool_registry = ToolRegistry() 
        self.refresh_interval = 10 #for background refresh after n secs
        self._refresh_task = None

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
            tools_result = await session.list_tools() #basically the gatway now knows abt the available tools as well 
            self.tool_registry.register_tools(server_name, tools_result.tools)
            await pool.release(session) #marks that session is ready to use
    
    async def close_all(self):
        for pool in self.pools.values():
            await pool.close()

    async def call_tool(self , full_tool_name : str , args : dict):
        tool = self.tool_registry.tools[full_tool_name]
        validate_tool_args(schema = tool.inputSchema , args =args)
        server_name , tool_name = full_tool_name.split("::" , maxsplit = 1) #split into server_name and tool_name
        pool = self.get_pool(server_name) # get the MCP session pool using the sever_name in self.pools
        async with pool.session() as session:
            result = await session.call_tool(tool_name , args) #acquire the session , call the tool , and release the session automatically using context manager 
            return result
        
    async def parallel_tool_call(self , tool_calls):
        tasks = []
        for full_tool_name , args in tool_calls:
            task = self.call_tool(full_tool_name , args)
            tasks.append(task)
        
        results = await asyncio.gather(*tasks , return_exceptions = True) #enables partial filure handling basically some execute perfectly some fail out of all the tool_calls
        #asyncio.gather automatically schedules coroutines internally
        final_results = []

        for result in results :
            if isinstance(result , Exception):
                final_results.append(Err(result))
            else:
                final_results.append(Ok(result))

        return final_results

    def capability_snapshot(self):
        servers = {}
        for server_name , pool in self.pools.items():
            servers[server_name] = pool.state.value
        tools = self.tool_registry.list_tools()
        return CapabilitySnapshot(servers=servers, tools=tools)
    
    async def refresh_loop(self):
        while True:
            await asyncio.sleep(self.refresh_interval)

            for server_name , pool in self.pools.items():
                try :
                    session = await pool.acquire()
                    pool.state = SessionState.READY
                    tools_result = await session.list_tools()
                    self.tool_registry.register_tools(
                        server_name,
                        tools_result.tools,
                    )
                    await pool.release(session)

                except Exception:
                    logger.exception("[%s] Refresh failed " , server_name)
                    await pool.reset()
                    
    def start_refresh_task(self):                         
        self._refresh_task = asyncio.create_task(
            self.refresh_loop()
        )          
                    
    async def stop_refresh_task(self):
        if self._refresh_task:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass 
    
    