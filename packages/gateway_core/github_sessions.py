"""Bounded remote MCP sessions. Only the fixed GitHub host receives the bearer."""

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from packages.gateway_core.models import MCPServerConfig
from packages.gateway_core.session_manager import MCPSessionManager
from packages.runtime.github_grants import Access
from packages.runtime.github_errors import (
    GitHubError,
    Unavailable,
    response_error,
    Reauthorize,
)

ENDPOINT = "https://api.githubcopilot.com/mcp/readonly"


class RemoteSession(MCPSessionManager):
    endpoint = ENDPOINT
    readonly = True

    def __init__(self, access: Access, names: tuple[str, ...]):
        super().__init__(
            MCPServerConfig(name="github", transport="http", url=self.endpoint)
        )
        self.access = access
        self.names = names
        self.failure: GitHubError | None = None

    def _parameters(self) -> None:
        return None

    async def on_response(self, response: httpx.Response) -> None:
        if response.request.method == "POST":
            problem = response_error(response)
            if problem:
                self.failure = problem
                raise problem

    async def _run_session(self, params, ready_event, stop_event, error_holder):
        try:
            headers = {
                "Authorization": "Bearer " + self.access.token.get_secret_value(),
                **({"X-MCP-Readonly": "true"} if self.readonly else {}),
                "X-MCP-Tools": ",".join(self.names),
            }
            async with httpx.AsyncClient(
                headers=headers,
                timeout=httpx.Timeout(25, connect=6),
                trust_env=False,
                follow_redirects=False,
                event_hooks={"response": [self.on_response]},
            ) as client:
                async with streamable_http_client(
                    self.endpoint, http_client=client
                ) as (
                    read,
                    write,
                    _,
                ):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        self.session = session
                        ready_event.set()
                        await stop_event.wait()
        except BaseException:
            error_holder.append(self.failure or Unavailable())
        finally:
            self.session = None
            ready_event.set()

    async def _run(self, operation):
        # No automatic reconnect with a possibly stale credential.
        try:
            if self.failure:
                raise self.failure
            if self.session is None:
                raise Unavailable()
            result = await operation(self.session)
            if self.failure:
                raise self.failure
            return result
        except Exception:
            raise self.failure or Unavailable() from None

    async def discover(self) -> list:
        tools = []
        cursor = None
        for _ in range(10):
            page = await self._run(lambda s: s.list_tools(cursor=cursor))
            tools.extend(page.tools)
            cursor = page.nextCursor
            if not cursor:
                return tools
        raise Unavailable()


@dataclass
class Entry:
    access: Access
    session: RemoteSession
    tools: list = field(default_factory=list)
    touched: float = field(default_factory=time.monotonic)
    server: str = ENDPOINT


class Sessions:
    """One slot per owner. Stripes protect calls and invalidation with bounded memory."""

    def __init__(
        self,
        limit: int = 16,
        idle: float = 120,
        factory: Callable[..., RemoteSession] = RemoteSession,
    ):
        self.limit = limit
        self.idle = idle
        self.factory = factory
        self.entries: OrderedDict[str, Entry] = OrderedDict()
        self.locks = [asyncio.Lock() for _ in range(64)]
        self.cleaner: asyncio.Task | None = None
        self.closed = False

    def lock(self, owner: str) -> asyncio.Lock:
        return self.locks[hash(owner) % len(self.locks)]

    async def drop(self, owner: str) -> None:
        old = self.entries.pop(owner, None)
        if old:
            await old.session.close()

    async def invalidate(self, owner: str) -> None:
        async with self.lock(owner):
            await self.drop(owner)

    async def reap(self) -> None:
        for owner, item in list(self.entries.items()):
            if self.lock(owner).locked():
                continue
            if (
                time.monotonic() - item.touched >= self.idle
                or item.access.expires <= datetime.now(UTC)
            ):
                await self.invalidate(owner)

    async def sweep(self) -> None:
        while True:
            await asyncio.sleep(min(self.idle, 30))
            await self.reap()

    async def use(
        self,
        auth: Access,
        names: tuple[str, ...],
        operation: Callable[[Entry], Awaitable[Any]],
    ) -> Any:
        async with self.lock(auth.owner):
            if self.closed:
                raise Unavailable()
            item = self.entries.get(auth.owner)
            # Equality includes integration, installation, generation and effective permissions.
            if item and (
                item.access != auth
                or item.server != ENDPOINT
                or time.monotonic() - item.touched >= self.idle
            ):
                await self.drop(auth.owner)
                item = None
            if auth.expires <= datetime.now(UTC):
                raise Reauthorize()
            try:
                async with asyncio.timeout(45):
                    if not item:
                        while len(self.entries) >= self.limit:
                            victim = next(
                                (u for u in self.entries if not self.lock(u).locked()),
                                None,
                            )
                            if not victim:
                                raise Unavailable()
                            await self.invalidate(victim)
                        if self.closed:
                            raise Unavailable()
                        item = Entry(auth, self.factory(auth, names))
                        self.entries[auth.owner] = item
                        if self.cleaner is None or self.cleaner.done():
                            self.cleaner = asyncio.create_task(self.sweep())
                        await item.session.connect()
                        item.tools = await item.session.discover()
                    self.entries.move_to_end(auth.owner)
                    result = await operation(item)
                    item.touched = time.monotonic()
                    return result
            except BaseException:
                await self.drop(auth.owner)
                raise

    async def close(self) -> None:
        self.closed = True
        if self.cleaner:
            self.cleaner.cancel()
            await asyncio.gather(self.cleaner, return_exceptions=True)
        await asyncio.gather(*(self.invalidate(k) for k in list(self.entries)))
