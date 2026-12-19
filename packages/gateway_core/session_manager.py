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
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None

    async def _run_session(
        self,
        params: StdioServerParameters | None,
        ready_event: asyncio.Event,
        stop_event: asyncio.Event,
        error_holder: list[BaseException],
    ) -> None:
        # Enter and exit stdio_client + ClientSession in the same dedicated task
        # so anyio TaskGroup cancel scopes never cross task boundaries or LIFO order.
        try:
            assert params is not None
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    self.session = session
                    ready_event.set()
                    await stop_event.wait()
        except BaseException as exc:
            error_holder.append(exc)
        finally:
            self.session = None
            ready_event.set()

    def _parameters(self) -> StdioServerParameters | None:
        #currently working only with one type of connection -- stdio
        if self.config.transport != "stdio":
            raise NotImplementedError("Step 2 supports only stdio transport")

        if not self.config.command:
            raise ValueError("Missing command for stdio MCP server")
        # The SDK supplies its platform-safe defaults. Only forward explicit extras.
        env = {}
        if "FILESYSTEM_BASE_DIR" in os.environ:
            env["FILESYSTEM_BASE_DIR"] = os.environ["FILESYSTEM_BASE_DIR"]
        for var_name in self.config.env:
            value = os.getenv(var_name)
            if value is None:
                raise ValueError(
                    f"MCP server '{self.config.name}' needs env var '{var_name}', "
                    "but it is not set in the environment/.env"
                )
            env[var_name] = value

        return StdioServerParameters(
            command=self.config.command,
            args=self.config.args,
            env=env,
        )

    async def connect(self) -> None:
        async with self._lock:
            if (
                self.session is not None
                and self._task is not None
                and not self._task.done()
            ):
                return
            if self._task is not None:
                await self._close_unlocked()

            params = self._parameters()
            ready_event = asyncio.Event()
            stop_event = asyncio.Event()
            error_holder: list[BaseException] = []
            task = asyncio.create_task(
                self._run_session(params, ready_event, stop_event, error_holder)
            )
            self._task = task
            self._stop_event = stop_event

            try:
                await ready_event.wait()
            except BaseException:
                stop_event.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                self._task = None
                self._stop_event = None
                raise

            if error_holder:
                await asyncio.gather(task, return_exceptions=True)
                self._task = None
                self._stop_event = None
                raise error_holder[0]

    async def _close_unlocked(self) -> None:
        task = self._task
        stop_event = self._stop_event
        self.session = None
        self._task = None
        self._stop_event = None

        if stop_event is not None:
            stop_event.set()
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=5.0)
            except TimeoutError:
                pass
            except BaseException:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise

    async def _reconnect(self, failed_session: ClientSession) -> ClientSession:
        async with self._lock:
            if (
                self.session is None
                or self.session is failed_session
                or self._task is None
                or self._task.done()
            ):
                await self._close_unlocked()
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
            session = await self._reconnect(session)
            return await operation(session)

    async def list_tools(self):
        return await self._run(lambda session: session.list_tools())

    async def call_tool(self, tool: str, args: dict):
        return await self._run(lambda session: session.call_tool(tool, args))

    async def close(self):
        async with self._lock:
            await self._close_unlocked()