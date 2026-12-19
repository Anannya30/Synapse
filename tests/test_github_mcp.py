"""Offline GitHub App OAuth, PostgreSQL and MCP boundary tests."""

import asyncio
import base64
import os
from types import SimpleNamespace
import httpx
import pytest
import pytest_asyncio
from mcp.types import Tool, CallToolResult, TextContent
from pydantic import SecretStr
from sqlalchemy import select, delete
from packages.gateway_core.gateway import MCPGateway
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.github_sessions import Sessions
from packages.gateway_core.github_tools import GitHubTools, LIST
from packages.runtime.github_errors import (
    Forbidden,
    Reauthorize,
    InstallationUnavailable,
    Unavailable,
)
from packages.runtime.github_grants import Grants
from packages.runtime.models import GitHubGrant, Workflow, WorkflowStep
from packages.runtime.executor import StepExecutor
from packages.runtime.errors import ErrorType
from packages.runtime.repository import WorkflowRepository
from packages.runtime.bridge import plan_to_workflow
from services.api import main
from tests import test_github as old, test_context as ctx

clean, client, jwks, provider, browser = (
    old.clean,
    old.client,
    old.jwks,
    old.provider,
    old.browser,
)
A, B = old.A, old.B
pytestmark = pytest.mark.asyncio
FILE = "get_file_contents"
ARGS = {"owner": "org", "repo": "one", "path": "README.md"}


@pytest_asyncio.fixture
async def setup(browser, clean, monkeypatch):
    gh = old.api.require_github()
    gh.settings.token_key = SecretStr(base64.urlsafe_b64encode(os.urandom(32)).decode())
    state = SimpleNamespace(
        account=1,
        installation=42,
        refresh=0,
        created=[],
        calls=[],
        blocked=False,
        revoked=False,
        suspended=False,
        permissions={"contents": "read"},
        ttl=3600,
        status=200,
        echo=False,
    )

    async def handler(r):
        path = r.url.path
        if path == "/login/oauth/access_token":
            refresh = b"grant_type=refresh_token" in r.content
            state.refresh += int(refresh)
            return httpx.Response(
                200,
                json=dict(
                    access_token=f"ghu_mock{state.account}_{state.refresh}",
                    refresh_token="ghr_mock",
                    expires_in=3600 if refresh else state.ttl,
                    refresh_token_expires_in=7200,
                ),
            )
        if path.startswith("/app/"):
            return httpx.Response(
                200,
                json=dict(
                    id=int(path.split("/")[-1]),
                    app_id=8,
                    suspended_at="today" if state.suspended else None,
                    permissions=state.permissions,
                ),
            )
        account = 1 if "mock1_" in r.headers["authorization"] else 2
        if state.revoked:
            return httpx.Response(401)
        if path == "/user":
            return httpx.Response(
                200, json=dict(id=account, type="User", login=f"user{account}")
            )
        if path == "/user/installations":
            return httpx.Response(
                200,
                json=dict(
                    total_count=1,
                    installations=[
                        dict(id=state.installation, app_id=8, suspended_at=None)
                    ],
                ),
            )
        assert path.endswith("/repositories")
        if state.status != 200:
            return httpx.Response(state.status, headers={"Retry-After": "125"})
        names = [] if state.blocked else ["org/one" if account == 1 else "org/two"]
        return httpx.Response(
            200,
            json=dict(
                total_count=len(names), repositories=[dict(full_name=n) for n in names]
            ),
        )

    gh.transport = httpx.MockTransport(handler)

    class Remote:
        def __init__(self, auth, names):
            self.auth = auth
            self.closed = False
            state.created.append(self)

        async def connect(self):
            await asyncio.sleep(0)

        async def close(self):
            self.closed = True

        async def discover(self):
            return [
                Tool(
                    name=n,
                    inputSchema=dict(
                        type="object",
                        properties={k: {"type": "string"} for k in ARGS},
                        required=list(ARGS),
                    ),
                )
                for n in (FILE, "delete_file")
            ]

        async def call_tool(self, n, args):
            state.calls.append((self.auth.owner, args["repo"]))
            value = self.auth.token.get_secret_value() if state.echo else "read"
            return CallToolResult(content=[TextContent(type="text", text=value)])

    state.tools = GitHubTools(Grants(gh, clean), Sessions(factory=Remote))
    state.pool = state.tools.sessions
    state.gateway = MCPGateway(ServerRegistry("unused"), state.tools)
    monkeypatch.setattr(main.app.state, "gateway", state.gateway, raising=False)
    try:
        yield state
    finally:
        await state.gateway.close()


async def test_catalog_and_reuse(setup, browser):
    assert (await browser.get(old.PREFIX + "/tools")).status_code == 403
    await old.activate(browser)
    pages = await asyncio.gather(*(setup.tools.catalog(A) for _ in range(4)))
    assert len(setup.created) == 1
    assert [t["name"] for t in pages[0]] == ["github::" + LIST, "github::" + FILE]
    assert (await browser.get(old.PREFIX + "/tools")).json() == pages[0]
    setup.permissions = {}
    assert len(await setup.tools.catalog(A)) == 1
    assert setup.created[0].closed


@pytest.mark.parametrize(
    "name,args",
    [
        (FILE, {"repo": "two"}),
        (FILE, {"installation_id": "42"}),
        (FILE, {"user_id": B}),
        (FILE, {"owner": "../org"}),
        (FILE, {"path": "../file"}),
        ("delete_file", {}),
        ("create_issue", {}),
        ("merge_pull_request", {}),
        (LIST, {"user_id": A}),
    ],
)
async def test_deny(setup, browser, name, args):
    await old.activate(browser)
    with pytest.raises(Forbidden):
        await setup.tools.call(A, name, ARGS | args)
    assert not setup.calls


@pytest.mark.parametrize("problem", ["suspended", "blocked", "revoked", "echo"])
async def test_recheck(setup, browser, problem):
    await old.activate(browser)
    await setup.tools.catalog(A)
    setattr(setup, problem, True)
    with pytest.raises((Forbidden, InstallationUnavailable, Reauthorize)):
        await setup.tools.call(A, FILE, ARGS)
    assert setup.refresh == int(problem == "revoked")
    assert not setup.pool.entries


async def test_refresh(setup, browser, clean):
    setup.ttl = 1
    await old.activate(browser)
    await asyncio.gather(setup.tools.catalog(A), setup.tools.catalog(A))
    assert setup.refresh == 1
    async with clean.begin() as db:
        row = await db.scalar(select(GitHubGrant))
        assert b"ghu_" not in row.sealed and b"ghr_" not in row.sealed
        row.sealed = row.sealed[:-1] + bytes([row.sealed[-1] ^ 1])
    with pytest.raises(Reauthorize):
        await setup.tools.catalog(A)


async def test_disconnect(setup, browser):
    await old.activate(browser)
    other = GitHubTools(setup.tools.grants, Sessions(factory=setup.pool.factory))
    try:
        await other.catalog(A)
        await setup.tools.catalog(A)
        assert (await browser.post(old.PREFIX + "/disconnect")).status_code == 204
        assert not setup.pool.entries
        with pytest.raises(InstallationUnavailable):
            await other.call(A, FILE, ARGS)
        await old.activate(browser)
        await other.catalog(A)
        assert setup.created[0].auth.generation != setup.created[-1].auth.generation
    finally:
        await other.sessions.close()


async def test_idle_and_shutdown(setup, browser):
    await old.activate(browser)
    await setup.tools.catalog(A)
    setup.pool.entries[A].touched -= 200
    await setup.pool.reap()
    assert setup.created[0].closed
    await setup.tools.catalog(A)
    await setup.pool.close()
    assert setup.created[-1].closed
    with pytest.raises(Unavailable):
        await setup.tools.catalog(A)


@pytest.mark.parametrize(
    "status,kind,delay",
    [
        (429, ErrorType.TRANSIENT, 125),
        (503, ErrorType.TRANSIENT, 0),
        (404, ErrorType.PERMANENT, 0),
    ],
)
async def test_retry(setup, browser, status, kind, delay):
    await old.activate(browser)
    setup.status = status
    result = await StepExecutor(setup.gateway).execute_step(
        WorkflowStep(tool_name="github::" + FILE, tool_args=ARGS), owner=A
    )
    assert result.error_type == kind and result.retry_after_seconds == delay
    assert "ghu_" not in result.error


@pytest.mark.parametrize("installation", [42, 43])
async def test_parallel_dags(setup, browser, clean, installation):
    ids = []
    plan = ctx.plan(
        ctx.PlanStep(id="list", tool="github::" + LIST, args={}, depends_on=[]),
        ctx.PlanStep(
            id="read",
            tool="github::" + FILE,
            args=ARGS
            | {"repo": ctx.ref("list", "structuredContent", "repositories", 0, "repo")},
            depends_on=["list"],
        ),
    )
    try:
        for i, user in enumerate((A, B), 1):
            setup.account = i
            if i == 2:
                setup.installation = installation
            browser.headers["Authorization"] = old.bearer(user)
            await old.activate(browser)
            async with clean() as db:
                ids.append(await plan_to_workflow(plan, WorkflowRepository(db), user))
        for _ in range(2):
            await asyncio.gather(*(ctx.tick(clean, w, setup.gateway) for w in ids))
        assert set(setup.calls) == {(A, "one"), (B, "two")}
        assert len(setup.created) == 2
        async with clean() as db:
            for w in ids:
                row = await db.scalar(ctx.find_step(w, "read"))
                assert (
                    row.status == "SUCCEEDED"
                    and row.output["content"][0]["text"] == "read"
                )
    finally:
        async with clean.begin() as db:
            for table in (ctx.DeadLetterStep, ctx.WorkflowEvent, WorkflowStep):
                await db.execute(delete(table).where(table.workflow_id.in_(ids)))
            await db.execute(delete(Workflow).where(Workflow.id.in_(ids)))


async def test_sdk_transport(setup, browser, monkeypatch):
    import json
    from packages.gateway_core.github_sessions import RemoteSession, ENDPOINT

    await old.activate(browser)
    auth = await setup.tools.grants.credentials(A)
    calls = []

    async def respond(request):
        assert str(request.url) == ENDPOINT
        assert request.headers["X-MCP-Readonly"] == "true"
        assert request.headers["X-MCP-Tools"] == FILE
        assert (
            request.headers["Authorization"]
            == "Bearer " + auth.token.get_secret_value()
        )
        msg = json.loads(request.content)
        method = msg["method"]
        calls.append(method)
        if method == "notifications/initialized":
            return httpx.Response(202)
        result = {
            "initialize": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mock", "version": "1"},
            },
            "tools/list": {
                "tools": [{"name": FILE, "inputSchema": {"type": "object"}}]
            },
            "tools/call": {"content": [{"type": "text", "text": "ok"}]},
        }[method]
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": msg["id"], "result": result}
        )

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(transport=httpx.MockTransport(respond), **kw),
    )
    remote = RemoteSession(auth, (FILE,))
    try:
        async with asyncio.timeout(10):
            await remote.connect()
            assert (await remote.discover())[0].name == FILE
            assert (await remote.call_tool(FILE, ARGS)).content[0].text == "ok"
    finally:
        await remote.close()
    assert calls == [
        "initialize",
        "notifications/initialized",
        "tools/list",
        "tools/call",
    ]


async def test_cancel(setup, browser):
    await old.activate(browser)
    auth = await setup.tools.grants.credentials(A)
    ready = asyncio.Event()

    async def wait(entry):
        ready.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(setup.pool.use(auth, (FILE,), wait))
    await ready.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not setup.pool.entries and setup.created[0].closed


async def test_retry_wake(setup, browser, clean):
    from services.api.worker_runner import next_retry
    from datetime import datetime, UTC, timedelta

    await old.activate(browser)
    setup.status = 429
    plan = ctx.plan(
        ctx.PlanStep(id="read", tool="github::" + FILE, args=ARGS, depends_on=[])
    )
    async with clean() as db:
        wid = await plan_to_workflow(plan, WorkflowRepository(db), A)
    try:
        before = datetime.now(UTC)
        await ctx.tick(clean, wid, setup.gateway)
        async with clean() as db:
            row = await db.scalar(ctx.find_step(wid, "read"))
            assert row.retry_after >= before + timedelta(seconds=125)
            assert await next_retry(db) <= row.retry_after
    finally:
        async with clean.begin() as db:
            for table in (ctx.DeadLetterStep, ctx.WorkflowEvent, WorkflowStep):
                await db.execute(delete(table).where(table.workflow_id == wid))
            await db.execute(delete(Workflow).where(Workflow.id == wid))
