"""Phase 5. Signed local identities, mocked MCP and real disposable PostgreSQL."""

import asyncio
from datetime import timedelta
from uuid import uuid4
import pytest
import pytest_asyncio
from mcp.types import CallToolResult, Tool
from sqlalchemy import delete, select
from packages.gateway_core import issue_policy as policy
from packages.runtime import approvals
from packages.runtime.models import Approval, Workflow, WorkflowStep, WorkflowEvent
from packages.runtime.github_errors import Forbidden
from packages.runtime.repository import WorkflowRepository
from packages.runtime.bridge import plan_to_workflow
from services.api import approvals as api
from tests import test_github_mcp as p4, test_context as ctx

clean, client, jwks, provider, browser, setup = (
    p4.clean,
    p4.client,
    p4.jwks,
    p4.provider,
    p4.browser,
    p4.setup,
)
pytestmark = pytest.mark.asyncio
ARGS = dict(
    owner="org",
    repo="one",
    title="Example",
    body="<img onerror=alert(1)>",
    method="create",
)


def write(name="write", changes=None, deps=()):
    return ctx.PlanStep(
        id=name, tool=policy.TOOL, args=ARGS | (changes or {}), depends_on=list(deps)
    )


def read(name="read", deps=()):
    return ctx.PlanStep(
        id=name, tool="github::" + p4.FILE, args=p4.ARGS, depends_on=list(deps)
    )


@pytest_asyncio.fixture
async def harness(setup, browser, clean, monkeypatch):
    setup.permissions["issues"] = "write"
    await p4.old.activate(browser)
    monkeypatch.setattr(api, "ensure_running", lambda _: None)
    setup.sent = []
    setup.mode = ""
    setup.open = 0
    ids = []

    class Remote:
        def __init__(self, auth, names):
            assert auth.owner == p4.A and names == ("issue_write",)

        async def connect(self):
            setup.open += 1

        async def close(self):
            setup.open -= 1

        async def discover(self):
            return [Tool(name="issue_write", inputSchema=policy.SCHEMA)]

        async def _send_reserved(self, args):
            setup.sent.append(args)
            if setup.mode == "timeout":
                raise TimeoutError("hidden")
            if setup.mode == "reject":
                raise Forbidden()
            if setup.mode == "crash":
                raise asyncio.CancelledError()
            if setup.mode == "empty":
                return CallToolResult(content=[])
            return CallToolResult(
                content=[],
                structuredContent={"url": "https://github.com/org/one/issues/12"},
            )

    monkeypatch.setattr(policy, "IssueSession", Remote)

    async def create(*steps):
        async with clean() as db:
            wid = await plan_to_workflow(
                ctx.plan(*(steps or [write()])), WorkflowRepository(db), p4.A
            )
        ids.append(wid)
        return wid

    async def tick(wid):
        return await ctx.tick(clean, wid, setup.gateway)

    async def pending():
        wid = await create()
        await tick(wid)
        rows = (await browser.get("/approvals")).json()
        assert rows[0]["arguments"] == ARGS and rows[0]["status"] == "PENDING"
        assert setup.open == 0 and not setup.sent
        return wid, "/approvals/" + rows[0]["id"]

    setup.create = create
    setup.tick = tick
    setup.pending = pending
    try:
        yield setup
    finally:
        async with clean.begin() as db:
            for table in (ctx.DeadLetterStep, WorkflowEvent, WorkflowStep):
                await db.execute(delete(table).where(table.workflow_id.in_(ids)))
            await db.execute(delete(Workflow).where(Workflow.id.in_(ids)))


async def test_decision_race_restart(harness, browser, clean):
    h = harness
    wid, url = await h.pending()
    assert (await browser.get(url)).status_code == 200
    responses = await asyncio.gather(
        *(browser.post(url + "/approve") for _ in range(2))
    )
    assert sorted(r.status_code for r in responses) == [200, 409]
    await asyncio.gather(h.tick(wid), h.tick(wid))
    assert h.sent == [ARGS]
    assert (await browser.get(url)).json()["execution"] == "SUCCEEDED"
    assert (await browser.post(url + "/reject")).status_code == 409
    async with clean() as db:
        events = set(
            await db.scalars(
                select(WorkflowEvent.event_type).where(WorkflowEvent.workflow_id == wid)
            )
        )
        assert {
            "APPROVAL_REQUESTED",
            "APPROVAL_GRANTED",
            "WRITE_STARTED",
            "WRITE_SUCCEEDED",
            "DUPLICATE_PREVENTED",
        } <= events


async def test_foreign(harness, browser):
    wid, url = await harness.pending()
    browser.headers["Authorization"] = p4.old.bearer(p4.B)
    assert (await browser.get("/approvals")).json() == []
    assert (await browser.get(url)).status_code == 404
    for action in ("approve", "reject"):
        assert (await browser.post(url + "/" + action)).status_code == 404


async def test_reject_branches(harness, browser, clean):
    h = harness
    wid = await h.create(write(), read(), read("child", ["write"]))
    await h.tick(wid)
    assert h.calls == [(p4.A, "one")]
    aid = (await browser.get("/approvals")).json()[0]["id"]
    url = f"/approvals/{aid}/reject"
    assert (
        await browser.post(url, json={"reason": "Bearer private"})
    ).status_code == 422
    assert (await browser.post(url, json={"reason": "cancel"})).status_code == 200
    await h.tick(wid)
    async with clean() as db:
        assert (await db.get(Workflow, wid)).status == "FAILED"
    assert not h.sent and len(h.calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        "expired",
        "disconnected",
        "repo",
        "permissions",
        "args",
        "record",
        "generation",
        "step",
    ],
)
async def test_invalidated(harness, browser, clean, change):
    h = harness
    wid, url = await h.pending()
    if change != "expired":
        assert (await browser.post(url + "/approve")).status_code == 200
    async with clean.begin() as db:
        a = await db.scalar(select(Approval).where(Approval.workflow_id == wid))
        step = await db.get(WorkflowStep, a.step_pk)
        if change == "expired":
            a.expires_at = approvals.now() - timedelta(seconds=1)
        if change == "args":
            step.tool_args = ARGS | {"title": "Changed"}
        if change == "record":
            a.arguments = ARGS | {"body": "tampered"}
        if change == "step":
            a.step_id = "different"
        if change == "generation":
            a.generation = uuid4()
    if change == "repo":
        h.blocked = True
    if change == "permissions":
        h.permissions["issues"] = "read"
    if change == "disconnected":
        await browser.post(p4.old.PREFIX + "/disconnect")
    if change == "expired":
        assert (await browser.post(url + "/approve")).status_code == 410
    await h.tick(wid)
    assert (await browser.get(url)).json()["status"] in ("INVALIDATED", "EXPIRED")
    assert not h.sent


@pytest.mark.parametrize("mode", ["timeout", "empty", "reject", "crash"])
async def test_no_retry(harness, browser, clean, mode):
    h = harness
    wid, url = await h.pending()
    await browser.post(url + "/approve")
    h.mode = mode
    if mode == "crash":
        with pytest.raises(asyncio.CancelledError):
            await h.tick(wid)
        async with clean.begin() as db:
            a = await db.scalar(select(Approval).where(Approval.workflow_id == wid))
            a.started_at = approvals.now() - timedelta(minutes=5)
            await db.flush()
            await approvals.sweep(db)
    else:
        await h.tick(wid)
    await h.tick(wid)
    assert len(h.sent) == 1
    assert (await browser.get(url)).json()["execution"] == (
        "FAILED" if mode == "reject" else "UNCERTAIN"
    )


async def test_dynamic_and_multiple(harness, browser):
    h = harness
    wid = await h.create(
        read(),
        write("first", {"title": ctx.ref("read", "content", 0, "text")}, ["read"]),
        write("second"),
    )
    await h.tick(wid)
    await h.tick(wid)
    rows = (await browser.get("/approvals")).json()
    assert len(rows) == 2 and not h.sent
    assert (
        next(a for a in rows if a["step_id"] == "first")["arguments"]["title"] == "read"
    )
    await browser.post("/approvals/" + rows[0]["id"] + "/approve")
    await h.tick(wid)
    assert len(h.sent) == 1 and h.sent[0] == rows[0]["arguments"]


@pytest.mark.parametrize("method", ["delete", "merge", "update", "create", "unknown"])
async def test_direct(harness, method):
    with pytest.raises(Forbidden):
        await harness.tools.call(p4.A, "issue_write", ARGS | {"method": method})
    assert not harness.sent


@pytest.mark.parametrize("pr", [True, False])
async def test_update(harness, monkeypatch, browser, pr):
    h = harness
    gh = h.tools.grants.gh
    original = gh.request

    async def request(model, path, **kw):
        if model == policy.Target:
            return policy.Target(
                number=12,
                html_url="https://github.com/org/one/issues/12",
                pull_request={} if pr else None,
            )
        return await original(model, path, **kw)

    monkeypatch.setattr(gh, "request", request)
    wid = await h.create(write(changes={"method": "update", "issue_number": 12}))
    await h.tick(wid)
    rows = (await browser.get("/approvals")).json()
    if pr:
        assert not rows
    else:
        await browser.post("/approvals/" + rows[0]["id"] + "/approve")
        await h.tick(wid)
        assert len(h.sent) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"labels": ["danger"]},
        {"assignees": ["other"]},
        {"method": "close"},
        {"issue_number": 1},
        {"state": "closed"},
        {"owner": "foo/../org"},
    ],
)
async def test_unsupported_arguments(harness, browser, changes):
    h = harness
    wid = await h.create(write(changes=changes))
    await h.tick(wid)
    assert not h.sent and (await browser.get("/approvals")).json() == []


async def test_discovery(harness):
    h = harness
    assert policy.TOOL in {t["name"] for t in await h.tools.catalog(p4.A)}
    h.permissions["issues"] = "read"
    assert policy.TOOL not in {t["name"] for t in await h.tools.catalog(p4.A)}


async def test_crash_before_reserve(harness, browser, clean):
    h = harness
    wid, url = await h.pending()
    await browser.post(url + "/approve")
    async with clean() as db:
        repo = WorkflowRepository(db)
        claimed = await repo.claim_ready_steps(await repo.get_workflow(wid))
        assert len(claimed) == 1
        claimed[0].claimed_at = approvals.now() - timedelta(minutes=11)
        await db.commit()
    async with clean() as db:
        await WorkflowRepository(db).reset_stale_claims()
    await h.tick(wid)
    assert len(h.sent) == 1


async def test_separate_workflows(harness, browser):
    h = harness
    first, url = await h.pending()
    second = await h.create()
    await h.tick(second)
    await browser.post(url + "/approve")
    await h.tick(second)
    assert not h.sent
    await h.tick(first)
    assert len(h.sent) == 1
    rows = (await browser.get("/approvals")).json()
    assert (
        next(a for a in rows if a["workflow_id"] == str(second))["status"] == "PENDING"
    )


async def test_after_reserve_before_send(harness, browser, clean, monkeypatch):
    h = harness
    wid, url = await h.pending()
    await browser.post(url + "/approve")
    reserve = approvals.reserve

    async def crash(*args):
        assert await reserve(*args)
        raise asyncio.CancelledError()

    monkeypatch.setattr(approvals, "reserve", crash)
    with pytest.raises(asyncio.CancelledError):
        await h.tick(wid)
    async with clean.begin() as db:
        row = await db.scalar(select(Approval).where(Approval.workflow_id == wid))
        assert row.execution == "STARTED"
        row.started_at = approvals.now() - timedelta(minutes=4)
    assert (await browser.get(url)).json()["execution"] == "UNCERTAIN"
    await h.tick(wid)
    assert not h.sent


async def test_receipt_safety():
    for url in [
        "https://github.com/org/other/issues/1",
        "https://github.com/org/one/pull/2",
        "https://github.com/org/one/issues/1?token=hidden",
    ]:
        assert (
            approvals.receipt(
                CallToolResult(content=[], structuredContent={"url": url}), ARGS
            )
            is None
        )
