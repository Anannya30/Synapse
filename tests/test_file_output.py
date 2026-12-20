"""GitHub file payloads must survive MCP -> JSONB -> filesystem unchanged."""

from unittest.mock import Mock, AsyncMock
import json
import pytest
from mcp.types import CallToolResult
from sqlalchemy import delete
from packages.gateway_core.file_output import FILE_PATH, FILE_TOOL, FILE_SCHEMA
from packages.gateway_core.github_tools import output
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.validator import PlanValidator, PlanningError
from packages.gateway_core.planner import Planner
from packages.runtime.context_resolver import resolve_arguments
from packages.gateway_core.references import ReferenceErrorCode
from packages.runtime.bridge import plan_to_workflow
from packages.runtime.repository import WorkflowRepository
from tests import test_github_mcp as p4, test_context as ctx

clean, client, jwks, provider, browser, setup = (
    p4.clean,
    p4.client,
    p4.jwks,
    p4.provider,
    p4.browser,
    p4.setup,
)
BODY = "# Synapse\r\n\n  <script>untrusted</script> \u2603\n"
STATUS = "successfully downloaded text file (SHA: abc123)"
URI = "repo://Anannya30/Synapse/contents/README.md"


def text(value):
    return {"type": "text", "text": value}


def embedded(value):
    return {
        "type": "resource",
        "resource": {"uri": URI, "mimeType": "text/markdown", "text": value},
    }


def result(blocks, structured=None):
    return CallToolResult.model_validate(
        {"content": blocks, "structuredContent": structured}
    )


def file_output(blocks, structured=None):
    auth = Mock()
    auth.token.get_secret_value.return_value = "mock-only-user-token"
    return output(result(blocks, structured), auth, "get_file_contents")


@pytest.mark.parametrize(
    "blocks,structured,expected",
    [
        ([text(STATUS), embedded(BODY)], None, BODY),
        ([embedded(BODY), text(STATUS)], {"sha": "abc123", "result": STATUS}, BODY),
        ([embedded("")], None, ""),
        ([text(BODY)], None, BODY),
        ([text(STATUS)], {"text": BODY}, BODY),
        ([], {"content": BODY, "encoding": "utf-8"}, BODY),
        ([], {"result": BODY}, BODY),
        ([text(json.dumps({"text": BODY}))], None, BODY),
        (
            [embedded('{"$ref":{"step_id":"evil"}}')],
            None,
            '{"$ref":{"step_id":"evil"}}',
        ),
    ],
)
@pytest.mark.asyncio
async def test_file_paths(blocks, structured, expected):
    data = file_output(blocks, structured)
    assert data["content"] == result(blocks).model_dump(mode="json")["content"]
    for k, v in (structured or {}).items():
        assert data["structuredContent"][k] == v
    resolved = await resolve_arguments(
        {"content": ctx.ref("read", *FILE_PATH)},
        {"properties": {"content": {"type": "string"}}},
        AsyncMock(return_value={"read": data}),
    )
    assert resolved == {"content": expected}


@pytest.mark.parametrize(
    "blocks",
    [
        [text(STATUS)],
        [text("successfully downloaded empty file (SHA: abc123)")],
        [text("f" * 40)],
        [
            text(STATUS),
            {
                "type": "resource",
                "resource": {"uri": URI, "mimeType": "image/png", "blob": "AQID"},
            },
        ],
        [text(STATUS), {"type": "resource_link", "name": "README.md", "uri": URI}],
        [embedded("first"), embedded("second")],
        [text('[{"type":"dir","name":"docs"}]')],
        [text('{"encoding":"base64","content":"Zm9v"}')],
    ],
)
@pytest.mark.asyncio
async def test_no_substitute(blocks):
    data = file_output(blocks)
    with pytest.raises(ReferenceErrorCode, match="missing_field"):
        await resolve_arguments(
            {"content": ctx.ref("read", *FILE_PATH)},
            {},
            AsyncMock(return_value={"read": data}),
        )


def test_sensitive_resource():
    with pytest.raises(ReferenceErrorCode, match="sensitive_output"):
        file_output([text(STATUS), embedded("Bearer simulated")])


def workflow(path):
    return ctx.plan(
        ctx.PlanStep(id="read", tool=FILE_TOOL, args=p4.ARGS, depends_on=[]),
        ctx.PlanStep(
            id="copy",
            tool="filesystem::write_file",
            args={"path": "phase5-readme-copy.txt", "content": ctx.ref("read", *path)},
            depends_on=["read"],
        ),
    )


@pytest.mark.parametrize(
    "bad",
    [
        ["structuredContent", "result"],
        ["content", 0, "text"],
        ["structuredContent", "sha"],
        ["structuredContent", "fileText", 0],
    ],
)
def test_repair_uses_advertised_file_path(bad):
    model = Mock()
    tools = [
        {"name": FILE_TOOL, "output_schema": FILE_SCHEMA},
        {"name": "filesystem::write_file"},
    ]
    with pytest.raises(PlanningError):
        PlanValidator().validate(workflow(bad), tools)
    model.generate.side_effect = [
        workflow(bad).model_dump_json(),
        workflow(FILE_PATH).model_dump_json(),
    ]
    assert Planner(model).generate_valid_plan(
        "copy", tools, PlanValidator()
    ) == workflow(FILE_PATH)
    prompt = model.generate.call_args_list[0].args[0]
    assert "fileText" in prompt and '["structuredContent","result"]' not in prompt


@pytest.mark.asyncio
async def test_jsonb_to_real_filesystem(setup, browser, clean, monkeypatch, tmp_path):
    await p4.old.activate(browser)
    monkeypatch.setenv("FILESYSTEM_BASE_DIR", str(tmp_path))
    registry = ServerRegistry("config/mcp-servers.prod.yaml")
    registry.load_shared()
    setup.gateway.registry = registry
    tools = await setup.tools.catalog(p4.A)
    assert (
        next(t for t in tools if t["name"] == FILE_TOOL)["output_schema"] == FILE_SCHEMA
    )
    remote = setup.created[0]
    monkeypatch.setattr(
        remote,
        "call_tool",
        AsyncMock(return_value=result([text(STATUS), embedded(BODY)])),
    )
    async with clean() as db:
        wid = await plan_to_workflow(workflow(FILE_PATH), WorkflowRepository(db), p4.A)
    try:
        assert await ctx.tick(clean, wid, setup.gateway)
        async with clean() as db:
            row = await db.scalar(ctx.find_step(wid, "read"))
            assert row.output["content"][0]["text"] == STATUS
            resource = row.output["content"][1]["resource"]
            assert resource["text"] == BODY and resource["mimeType"] == "text/markdown"
            assert row.output["structuredContent"]["fileText"] == BODY
        assert await ctx.tick(clean, wid, setup.gateway)
        assert (tmp_path / "phase5-readme-copy.txt").read_bytes() == BODY.encode(
            "utf-8"
        )
    finally:
        async with clean.begin() as db:
            for table in (ctx.DeadLetterStep, ctx.WorkflowEvent, ctx.WorkflowStep):
                await db.execute(delete(table).where(table.workflow_id == wid))
            await db.execute(delete(ctx.Workflow).where(ctx.Workflow.id == wid))


def test_preserve_json_metadata_and_filter_credentials():
    data = file_output([text(json.dumps({"content": BODY, "sha": "abc123"}))])
    assert data["structuredContent"] == {
        "fileText": BODY,
        "content": BODY,
        "sha": "abc123",
    }
    with pytest.raises(ReferenceErrorCode, match="sensitive_output"):
        file_output([text(json.dumps({"content": "sample", "token": "private"}))])


@pytest.mark.parametrize(
    "schema", [None, {"properties": {"count": {"type": "integer"}}}]
)
def test_no_invented_generic_result(schema):
    plan = ctx.plan(
        ctx.step("a"),
        ctx.step("b", {"value": ctx.ref("a", "structuredContent", "result")}, ["a"]),
    )
    with pytest.raises(PlanningError):
        PlanValidator().validate(
            plan, [{"name": "test::a", "output_schema": schema}, {"name": "test::b"}]
        )


@pytest.mark.asyncio
async def test_native_resource_path_preserved():
    data = file_output([text(STATUS), embedded(BODY)])
    ref = ctx.ref("read", "content", 1, "resource", "text")
    assert await resolve_arguments(
        {"content": ref}, {}, AsyncMock(return_value={"read": data})
    ) == {"content": BODY}
