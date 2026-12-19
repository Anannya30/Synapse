"""Offline context tests. PostgreSQL fixtures use the root isolation guard."""

import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
import pytest_asyncio
from jsonschema import validate
from pydantic import ValidationError
from sqlalchemy import delete, null, select, update

from packages.gateway_core.gateway import MCPGateway
from packages.gateway_core.planner import Planner
from packages.gateway_core.planner_models import PlanStep, WorkflowPlan
from packages.gateway_core.planner_utils import get_workflow_plan_schema
from packages.gateway_core.references import ReferenceErrorCode
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.validator import PlanningError, PlanValidator
from packages.runtime.bridge import plan_to_workflow
from packages.runtime.context_resolver import MAX_BYTES, resolve_arguments
from packages.runtime.executor import StepExecutor
from packages.runtime.models import (
    DeadLetterStep,
    Workflow,
    WorkflowEvent,
    WorkflowStep,
)
from packages.runtime.repository import WorkflowRepository
from packages.runtime.worker import WorkflowWorker
from services.api.main import build_catalog


def ref(source="a", *path):
    return {"$ref": {"step_id": source, "path": list(path)}}


def step(name, args=None, deps=()):
    return PlanStep(
        id=name, tool="test::" + name, args=args or {}, depends_on=list(deps)
    )


def plan(*steps):
    return WorkflowPlan(steps=list(steps))


def validate_plan(p):
    PlanValidator().validate(p, [{"name": s.tool} for s in p.steps])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        "",
        0,
        False,
        True,
        101,
        1.5,
        "hello",
        [],
        {},
        [None, False],
        None,
        {"$ref": {"step_id": "not-a-dependency"}},
        "{{run('never')}}",
    ],
)
async def test_types_and_terminal_data(value):
    load = AsyncMock(return_value={"a": value})
    template = {"static": "same", "mixed": [{"v": {"$ref": {"step_id": "a"}}}]}
    result = await resolve_arguments(template, {}, load)
    actual = result["mixed"][0]["v"]
    assert actual == value and type(actual) is type(value)
    assert result["static"] == "same" and "$ref" in template["mixed"][0]["v"]
    load.assert_awaited_once_with({"a"})


@pytest.mark.asyncio
async def test_multiple():
    load = AsyncMock(
        return_value={"a": {"content": [{"text": "line"}]}, "b": {"count": 3}}
    )
    assert await resolve_arguments(
        {"values": [ref("a", "content", 0, "text"), ref("b", "count"), ref("b")]},
        {},
        load,
    ) == {"values": ["line", 3, {"count": 3}]}
    load.assert_awaited_once_with({"a", "b"})
    assert await resolve_arguments(ref("b"), {}, load) == {"count": 3}


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        1,
        "a",
        {"step_id": " "},
        {"step_id": "a", "workflow_id": "foreign"},
        *[
            {"step_id": "a", "path": path}
            for path in ("content.0", [-1], [False], [1.5], [""], [None], ["a"] * 17)
        ],
    ],
)
def test_bad_reference(bad):
    with pytest.raises(ValidationError, match="malformed_reference"):
        step("b", {"v": {"$ref": bad}})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args,outputs,error",
    [
        ({"v": ref()}, {}, "unavailable_output"),
        ({"v": ref("a", "no")}, {"a": {}}, "missing_field"),
        ({"v": ref("a", 1)}, {"a": [0]}, "invalid_index"),
        ({"v": ref("a", "0")}, {"a": [0]}, "path_type"),
        ({"v": ref("a", 0)}, {"a": {"0": "wrong"}}, "path_type"),
        ({"v": ref("a", "a")}, {"a": None}, "path_type"),
        ({"v": {**ref(), "extra": 0}}, {}, "malformed_reference"),
        ({"v": [ref()] * 129}, {}, "reference_limit"),
        ({"v": [ref(), ref()]}, {"a": "x" * (MAX_BYTES // 2)}, "size_limit"),
        ({"v": ref()}, {"a": "\u754c" * MAX_BYTES}, "size_limit"),
        (
            {"v": ref("a", "access_token")},
            {"a": {"access_token": "hidden"}},
            "sensitive_output",
        ),
        ({"v": ref()}, {"a": [{"client_secret": "hidden"}]}, "sensitive_output"),
        ({"v": ref()}, {"a": "Bearer hidden"}, "sensitive_output"),
        (ref(), {"a": 1}, "argument_type"),
    ],
)
async def test_invalid_runtime(args, outputs, error):
    with pytest.raises(ReferenceErrorCode, match=error):
        await resolve_arguments(args, {}, AsyncMock(return_value=outputs))


@pytest.mark.asyncio
async def test_depth_limit():
    data = ref()
    for _ in range(33):
        data = {"v": data}
    with pytest.raises(ReferenceErrorCode, match="depth_limit"):
        await resolve_arguments(data, {})
    with pytest.raises(ReferenceErrorCode, match="depth_limit"):
        await resolve_arguments({"v": ref()}, {}, AsyncMock(return_value={"a": data}))


@pytest.mark.parametrize(
    "case", ["unknown", "self", "undeclared", "later", "duplicate", "cycle", "indirect"]
)
def test_invalid_plan(case):
    a = step("a")
    b = step("b", {"v": ref()}, ["a"])
    invalid = {
        "unknown": plan(a, step("b", {"v": ref("other")}, ["a"])),
        "self": plan(a, step("b", {"v": ref("b")}, ["b"])),
        "undeclared": plan(a, step("b", {"v": ref()})),
        "later": plan(b, a),
        "duplicate": plan(a, a),
        "cycle": plan(step("a", deps=["b"]), b),
        "indirect": plan(a, b, step("c", {"nested": [ref()]}, ["b"])),
    }
    with pytest.raises(PlanningError):
        validate_plan(invalid[case])


def test_planner_repair_and_schema():
    model = Mock()
    p = plan(step("a"), step("b", {"n": ref("a", "structuredContent", "count")}, ["a"]))
    tools = [
        {
            "name": "test::a",
            "output_schema": {"properties": {"count": {"type": "integer"}}},
        },
        {"name": "test::b"},
    ]
    model.generate.side_effect = [
        plan(step("a", {"n": ref("other")})).model_dump_json(),
        p.model_dump_json(),
    ]
    assert Planner(model).generate_valid_plan("pass count", tools, PlanValidator()) == p
    prompt = model.generate.call_args_list[0].args[0]
    assert (
        "structuredContent schema" in prompt and "count" in prompt and "$ref" in prompt
    )
    validate(p.model_dump(), get_workflow_plan_schema())
    validate_plan(plan(step("static", {"message": "literal"})))


@pytest_asyncio.fixture
async def runtime(session_factory):
    ids = []

    async def create(p):
        validate_plan(p)
        async with session_factory() as s:
            wid = await plan_to_workflow(p, WorkflowRepository(s), str(uuid4()))
            ids.append(wid)
            return wid

    try:
        yield create
    finally:
        async with session_factory.begin() as s:
            for table in (DeadLetterStep, WorkflowEvent, WorkflowStep):
                await s.execute(delete(table).where(table.workflow_id.in_(ids)))
            await s.execute(delete(Workflow).where(Workflow.id.in_(ids)))


async def tick(factory, wid, gateway):
    # A fresh coordinator and session each round simulates a worker restart.
    async with factory() as s:
        repo = WorkflowRepository(s)
        w = await repo.get_workflow(wid)
        worker = WorkflowWorker(repo, StepExecutor(gateway), factory)
        work = await worker.process_workflow(w)
        await repo.maybe_complete_workflow(w)
        return work


def fake_gateway(call):
    gateway = AsyncMock(spec=MCPGateway)
    gateway.get_tool_schema.return_value = {"type": "object"}
    gateway.call_tool.side_effect = call
    return gateway


def find_step(wid, name):
    return select(WorkflowStep).where(
        WorkflowStep.workflow_id == wid, WorkflowStep.step_id == name
    )


@pytest.mark.asyncio
async def test_fan_out_in_and_restart(runtime, session_factory):
    p = plan(
        step("a"),
        step("b", {"data": ref("a", "n")}, ["a"]),
        step("c", {"data": ref("a", "n")}, ["a"]),
        step("d", {"both": [ref("b"), ref("c")]}, ["b", "c"]),
    )
    wid = await runtime(p)
    barrier = asyncio.Barrier(2)

    async def call(server, name, args):
        if name == "a":
            return {"n": 7}
        if name in ("b", "c"):
            await asyncio.wait_for(barrier.wait(), timeout=5)
            return {name: args["data"]}
        return args

    gateway = fake_gateway(call)
    for _ in range(3):
        assert await tick(session_factory, wid, gateway)
    async with session_factory() as s:
        w = await s.get(Workflow, wid)
        assert w.status == "COMPLETED" and w.context == {} and w.plan == p.model_dump()
        d = await s.scalar(find_step(wid, "d"))
        assert (
            d.output == {"both": [{"b": 7}, {"c": 7}]}
            and d.tool_args == p.steps[-1].args
        )


@pytest.mark.asyncio
async def test_retry(runtime, session_factory):
    wid = await runtime(plan(step("a"), step("b", {"v": ref()}, ["a"])))
    gateway = fake_gateway(
        [{"count": 42}, TimeoutError("timeout private"), {"ok": True}]
    )
    for _ in range(2):
        assert await tick(session_factory, wid, gateway)
    assert not await tick(session_factory, wid, gateway)
    async with session_factory.begin() as s:
        b = await s.scalar(find_step(wid, "b"))
        assert b.retry_after and b.attempt_count == 1 and "private" not in b.error
        b.retry_after = None
    assert await tick(session_factory, wid, gateway)
    attempts = gateway.call_tool.await_args_list
    assert attempts[1] == attempts[2] and attempts[2].args[-1] == {"v": {"count": 42}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", ["missing_field", "input_schema", "sensitive_output"]
)
async def test_permanent_failure(runtime, session_factory, failure):
    path = "nothing" if failure == "missing_field" else "text"
    wid = await runtime(
        plan(step("a"), step("b", {"v": ref("a", path)}, ["a"]), step("c", deps=["b"]))
    )
    gateway = fake_gateway(
        [{"text": "Bearer private" if failure == "sensitive_output" else "private"}]
    )
    gateway.get_tool_schema.side_effect = [
        {},
        {"properties": {"v": {"type": "integer"}}},
    ]
    assert await tick(session_factory, wid, gateway)
    if failure != "sensitive_output":
        assert await tick(session_factory, wid, gateway)
    assert not await tick(session_factory, wid, gateway)
    assert gateway.call_tool.await_count == 1
    async with session_factory() as s:
        assert (await s.get(Workflow, wid)).status == "FAILED"
        dead = (
            await s.scalars(
                select(DeadLetterStep).where(DeadLetterStep.workflow_id == wid)
            )
        ).one()
        assert (
            dead.final_error == "context." + failure
            and dead.all_attempts["attempt_count"] == 1
        )
        events = list(
            await s.scalars(
                select(WorkflowEvent.payload).where(WorkflowEvent.workflow_id == wid)
            )
        )
        assert "private" not in str(events) and failure in str(events)


@pytest.mark.asyncio
async def test_owner_scope(runtime, session_factory):
    p = plan(step("a"), step("b", {"v": ref()}, ["a"]))
    w1, w2 = await runtime(p), await runtime(p)
    await tick(session_factory, w1, fake_gateway([{"only": "one"}]))
    async with session_factory.begin() as s:
        repo = WorkflowRepository(s)
        owner = (await s.get(Workflow, w1)).user_id
        other = await s.get(Workflow, w2)
        one, two = [await s.scalar(find_step(wid, "b")) for wid in (w1, w2)]
        with pytest.raises(ReferenceErrorCode):
            await repo.dependency_outputs(one, other.user_id, {"a"})
        with pytest.raises(ReferenceErrorCode):
            await repo.dependency_outputs(one, owner, {"b"})
        other.user_id = owner
        await s.flush()
        for state in ["PENDING", "FAILED", "RUNNING", "SUCCEEDED"]:
            await s.execute(
                update(WorkflowStep)
                .where(WorkflowStep.workflow_id == w2, WorkflowStep.step_id == "a")
                .values(
                    status=state, output=null() if state == "SUCCEEDED" else {"bad": 1}
                )
            )
            with pytest.raises(ReferenceErrorCode):
                await repo.dependency_outputs(two, owner, {"a"})
        await s.execute(
            update(WorkflowStep)
            .where(WorkflowStep.workflow_id == w2, WorkflowStep.step_id == "a")
            .values(output=None)
        )
        assert await repo.dependency_outputs(two, owner, {"a"}) == {"a": None}
        assert await repo.dependency_outputs(one, owner, {"a"}) == {
            "a": {"only": "one"}
        }


@pytest.mark.asyncio
async def test_filesystem_to_notes(runtime, session_factory, tmp_path, monkeypatch):
    monkeypatch.setenv("FILESYSTEM_BASE_DIR", str(tmp_path))
    registry = ServerRegistry("config/mcp-servers.prod.yaml")
    registry.load_shared()
    gateway = MCPGateway(registry)
    try:
        tools = await build_catalog(registry, gateway)
        catalog = {t["name"]: t for t in tools}
        read = catalog["filesystem::read_file"]
        add = catalog["notes::add_note"]
        listing = catalog["notes::list_notes"]
        assert "path" in read["input_schema"]["required"]
        assert "note" in add["input_schema"]["required"]
        assert read["output_schema"]["properties"]["result"]["type"] == "string"
        llm = Mock()
        llm.generate.return_value = plan(
            PlanStep(id="a", tool=read["name"], args={"path": "source.txt"}),
            PlanStep(
                id="b",
                tool=add["name"],
                args={"note": ref("a", "structuredContent", "result")},
                depends_on=["a"],
            ),
            PlanStep(id="c", tool=listing["name"], depends_on=["b"]),
        ).model_dump_json()
        p = Planner(llm).generate_valid_plan(
            "Read source.txt, put the exact contents in a note, then list notes.",
            tools,
            PlanValidator(),
        )
        assert "$ref" in llm.generate.call_args.args[0]
        wid = await runtime(p)
        text = "phase-three-" + uuid4().hex
        (tmp_path / "source.txt").write_text(text)
        for _ in range(3):
            assert await tick(session_factory, wid, gateway)
        async with session_factory() as s:
            w = await s.get(Workflow, wid)
            a, b, c = [await s.scalar(find_step(wid, name)) for name in "abc"]
            assert w.status == "COMPLETED"
            assert a.output["structuredContent"]["result"] == text
            assert (
                b.tool_args == p.steps[1].args
                and text in b.output["content"][0]["text"]
            )
            assert c.output["structuredContent"]["result"] == [text]
    finally:
        for manager in gateway.sessions.values():
            await manager.close()


def test_planner_repairs_unwrapped_output_field():
    producer = step("a")
    wrong = plan(producer, step("b", {"v": ref("a", "result")}, ["a"]))
    right = plan(
        producer, step("b", {"v": ref("a", "structuredContent", "result")}, ["a"])
    )
    model = Mock()
    model.generate.side_effect = [wrong.model_dump_json(), right.model_dump_json()]
    tools = [
        {
            "name": "test::a",
            "output_schema": {"properties": {"result": {"type": "string"}}},
        },
        {"name": "test::b"},
    ]
    assert Planner(model).generate_valid_plan("copy", tools, PlanValidator()) == right
    assert (
        model.generate.call_count == 2
        and "Output path for result" in model.generate.call_args.args[0]
    )


@pytest.mark.asyncio
async def test_event_api_preserves_output(runtime, session_factory):
    from fastapi import HTTPException
    from services.api.main import get_workflow_events, get_workflow

    p = plan(step("a"), step("b", {"data": ref()}, ["a"]))
    wid = await runtime(p)
    gateway = fake_gateway([{"items": [1]}, {"ok": True}])
    for _ in range(2):
        assert await tick(session_factory, wid, gateway)
    async with session_factory() as session:
        w = await session.get(Workflow, wid)
        detail = await get_workflow(str(wid), session, w.user_id)
        assert detail["steps"][1]["tool_args"] == p.steps[1].args
        events = await get_workflow_events(str(wid), session, w.user_id)
        successes = [
            e["payload"] for e in events if e["event_type"] == "STEP_SUCCEEDED"
        ]
        assert successes == [{"output": {"items": [1]}}, {"output": {"ok": True}}]
        with pytest.raises(HTTPException) as exc:
            await get_workflow_events(str(wid), session, str(uuid4()))
        assert exc.value.status_code == 404
