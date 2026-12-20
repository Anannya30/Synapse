"""Closed GitHub policy, independent of planner and MCP annotations."""

import re
from enum import StrEnum
from contextlib import asynccontextmanager
from pydantic import BaseModel, ConfigDict
from jsonschema import validate
from packages.runtime.context_resolver import check_data, size
from packages.runtime.github_errors import Forbidden
from packages.gateway_core.github_sessions import RemoteSession


class Risk(StrEnum):
    READ = "READ"
    WRITE = "WRITE"
    BLOCKED = "BLOCKED"


WRITE = "issue_write"
TOOL = "github::" + WRITE
FIELDS = {
    "method": {"type": "string", "enum": ["create", "update"]},
    "owner": {"type": "string"},
    "repo": {"type": "string"},
    "title": {"type": "string", "minLength": 1, "maxLength": 256},
    "body": {"type": "string", "maxLength": 65536},
    "issue_number": {"type": "integer", "minimum": 1},
}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": FIELDS,
    "required": ["owner", "repo", "method"],
    "oneOf": [
        {
            "properties": {"method": {"const": "create"}},
            "required": ["title"],
            "not": {"required": ["issue_number"]},
        },
        {
            "properties": {"method": {"const": "update"}},
            "required": ["issue_number"],
            "anyOf": [{"required": ["title"]}, {"required": ["body"]}],
        },
    ],
}


def classify(name: str, method=None) -> Risk:
    from .github_tools import LIST, READS

    if name == WRITE and method in ("create", "update"):
        return Risk.WRITE
    if name == "issue_read":
        return Risk.READ if method == "get" else Risk.BLOCKED
    if (name == LIST or name in READS) and method is None:
        return Risk.READ
    return Risk.BLOCKED


class Target(BaseModel):
    model_config = ConfigDict(strict=True)
    number: int
    html_url: str
    pull_request: dict | None = None


class IssueSession(RemoteSession):
    endpoint = "https://api.githubcopilot.com/mcp/"
    readonly = False

    async def call_tool(self, tool, args):
        # Never expose mutations through the ordinary gateway/session API.
        raise Forbidden()

    async def _send_reserved(self, args):
        if getattr(self, "_sent", False):
            raise Forbidden()
        self._sent = True
        return await self._run(lambda s: s.call_tool(WRITE, args))


@asynccontextmanager
async def channel(auth):
    if not auth.issue_write or not auth.repositories:
        raise Forbidden()
    session = IssueSession(auth, (WRITE,))
    try:
        await session.connect()
        for tool in await session.discover():
            if tool.name != WRITE:
                continue
            schema = tool.inputSchema
            props = schema.get("properties", {})
            if (
                FIELDS.keys() <= props.keys()
                and set(schema.get("required", [])) <= set(SCHEMA["required"])
                and {"create", "update"} <= set(props["method"].get("enum", []))
            ):
                yield session, schema
                return
        raise Forbidden()
    finally:
        await session.close()


async def metadata(auth):
    if not auth.issue_write or not auth.repositories:
        return []
    async with channel(auth):
        return [
            {
                "name": TOOL,
                "description": "Human approval required. Create an issue or update only its title or body. No pull requests.",
                "input_schema": SCHEMA,
                "output_schema": None,
            }
        ]


async def verify_target(grants, auth, args, schema):
    validate(args, SCHEMA)
    validate(args, schema)
    check_data(args)
    size(args)
    if classify(WRITE, args["method"]) != Risk.WRITE:
        raise Forbidden()
    for k in ("owner", "repo"):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", args[k]) or args[k] in (".", ".."):
            raise Forbidden()
    repo = args["owner"] + "/" + args["repo"]
    if not auth.issue_write or repo.lower() not in {
        n.lower() for n in auth.repositories
    }:
        raise Forbidden()
    if "title" in args and not args["title"].strip():
        raise Forbidden()
    if args["method"] == "update":
        n = args["issue_number"]
        if type(n) is not int:
            raise Forbidden()
        issue = await grants.gh.request(
            Target, f"/repos/{repo}/issues/{n}", token=auth.token.get_secret_value()
        )
        if (
            issue.pull_request is not None
            or issue.number != n
            or issue.html_url.lower() != f"https://github.com/{repo}/issues/{n}".lower()
        ):
            raise Forbidden()
    await grants.current(auth)
    return repo
