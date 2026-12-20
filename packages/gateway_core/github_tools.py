"""Read-only GitHub policy at the authenticated gateway boundary."""

import asyncio
from .file_output import FILE_SCHEMA, normalize_file
from . import issue_policy as policy
import json
import re
from typing import Any
from collections.abc import Awaitable, Callable
from packages.gateway_core.github_sessions import Sessions, Entry
from packages.runtime.github_grants import Access, Grants
from packages.runtime.github_errors import (
    GitHubError,
    Forbidden,
    Reauthorize,
    Unavailable,
)
from packages.runtime.context_resolver import check_data, size
from packages.gateway_core.references import ReferenceErrorCode
from packages.gateway_core.validator import validate_tool_args
from jsonschema import ValidationError, SchemaError

LIST = "list_authorized_repositories"
READS = {
    "get_file_contents": ("contents", {"path", "ref", "sha"}),
    "list_commits": ("contents", {"sha", "page", "perPage"}),
    "get_commit": ("contents", {"sha", "page", "perPage"}),
    "list_issues": ("issues", {"state", "perPage"}),
    "issue_read": ("issues", {"method", "issue_number"}),
    "list_pull_requests": ("pull_requests", {"state", "page", "perPage"}),
}
LIST_SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def allowed(auth: Access) -> tuple[str, ...]:
    return tuple(
        name
        for name, (permission, _) in READS.items()
        if permission in auth.permissions and auth.repositories
    )


def listing() -> dict:
    return {
        "name": "github::" + LIST,
        "description": "List only this user's repositories in the selected GitHub App installation.",
        "input_schema": LIST_SCHEMA,
        "output_schema": {
            "type": "object",
            "properties": {
                "repositories": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "owner": {"type": "string"},
                            "repo": {"type": "string"},
                        },
                    },
                }
            },
        },
    }


def describe(entry: Entry) -> dict[str, dict]:
    catalog = {}
    for tool in entry.tools:
        name = tool.name
        if name not in allowed(entry.access):
            continue
        fields = READS[name][1] | {"owner", "repo"}
        props = tool.inputSchema.get("properties", {})
        required = set(tool.inputSchema.get("required", [])) | {"owner", "repo"}
        if not required <= fields or not required <= props.keys():
            continue
        schema = {
            **tool.inputSchema,
            "additionalProperties": False,
            "required": sorted(required),
            "properties": {k: v for k, v in props.items() if k in fields},
        }
        if name == "issue_read":
            schema["properties"]["method"] = {"type": "string", "const": "get"}
            schema["required"] = sorted(required | {"method", "issue_number"})
        catalog[name] = {
            "name": "github::" + name,
            "description": tool.description or name,
            "input_schema": schema,
            "output_schema": FILE_SCHEMA
            if name == "get_file_contents"
            else getattr(tool, "outputSchema", None),
        }
    return catalog


def enforce(auth: Access, name: str, args: dict, schema: dict) -> None:
    if name not in allowed(auth) or set(args) - READS[name][1] - {"owner", "repo"}:
        raise Forbidden()
    try:
        check_data(args)
        size(args)
        validate_tool_args(schema, args)
    except (ValidationError, SchemaError, ReferenceErrorCode):
        raise Forbidden() from None
    for key in ("owner", "repo"):
        if (
            not isinstance(args.get(key), str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", args[key])
            or args[key] in {".", ".."}
        ):
            raise Forbidden()
    full = args["owner"] + "/" + args["repo"]
    if full.lower() not in {r.lower() for r in auth.repositories}:
        raise Forbidden()
    if name == "issue_read" and args.get("method") != "get":
        raise Forbidden()
    for k in ("page", "perPage", "issue_number"):
        if k in args and (
            type(args[k]) is not int
            or args[k] < 1
            or (k == "perPage" and args[k] > 100)
        ):
            raise Forbidden()
    for k in ("path", "sha", "ref"):
        if k in args and (
            not isinstance(args[k], str)
            or re.search(r"[\\%?#\x00-\x1f]", args[k])
            or args[k].startswith("/")
            or ".." in args[k].split("/")
        ):
            raise Forbidden()


def output(result: Any, auth: Access, name: str = "") -> dict:
    if getattr(result, "isError", False):
        message = " ".join(getattr(b, "text", "") or "" for b in result.content).lower()
        if "rate limit" in message:
            raise Unavailable(60)
        if "bad credentials" in message or "401 unauthorized" in message:
            raise Reauthorize()
        if any(
            k in message
            for k in (
                "timeout",
                "temporarily unavailable",
                "bad gateway",
                "server error",
            )
        ):
            raise Unavailable()
        raise Forbidden()
    data = result.model_dump(mode="json")
    # Some remote versions put JSON in one text block. Expose it as data only.
    blocks = data.get("content", [])
    if data.get("structuredContent") is None and len(blocks) == 1:
        text = blocks[0].get("text", "")
        if text.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(text)
                data["structuredContent"] = (
                    parsed if isinstance(parsed, dict) else {"items": parsed}
                )
            except ValueError:
                pass
    if name == "get_file_contents":
        normalize_file(data)
    if auth.token.get_secret_value() in json.dumps(data):
        raise Forbidden()
    check_data(data)
    return data


class GitHubTools:
    def __init__(self, grants: Grants, sessions: Sessions | None = None):
        self.grants = grants
        self.sessions = sessions or Sessions()

    async def run(self, owner: str, work: Callable[[Access], Awaitable[Any]]) -> Any:
        refresh = None
        for attempt in range(2):
            try:
                async with asyncio.timeout(65):
                    token = await self.grants.credentials(owner, refresh)
                    try:
                        auth = await self.grants.verify(token)
                        return await work(auth)
                    except Reauthorize:
                        if attempt:
                            raise
                        refresh = token.generation
            except asyncio.CancelledError:
                await self.sessions.invalidate(owner)
                raise
            except (GitHubError, ReferenceErrorCode):
                await self.sessions.invalidate(owner)
                raise
            except Exception:
                await self.sessions.invalidate(owner)
                raise Unavailable() from None
            await self.sessions.invalidate(owner)
        raise Reauthorize()

    async def catalog(self, owner: str) -> list[dict]:
        async def discover(auth: Access) -> list[dict]:
            names = allowed(auth)
            if not names:
                await self.sessions.invalidate(owner)
                return [listing()]

            async def read(item: Entry) -> list[dict]:
                await self.grants.current(auth)
                return [listing(), *describe(item).values()]

            reads = await self.sessions.use(auth, names, read)
            try:
                async with asyncio.timeout(15):
                    return reads + await policy.metadata(auth)
            except Exception:
                return reads

        return await self.run(owner, discover)

    async def schema(self, owner: str, name: str) -> dict:
        if name == LIST:
            return LIST_SCHEMA
        if name not in READS:
            raise Forbidden()
        for tool in await self.catalog(owner):
            if tool["name"] == "github::" + name:
                return tool["input_schema"]
        raise Forbidden()

    async def call(self, owner: str, name: str, args: dict) -> dict:
        if policy.classify(name, args.get("method")) != policy.Risk.READ:
            raise Forbidden()

        async def execute(auth: Access) -> dict:
            if name == LIST:
                if args:
                    raise Forbidden()
                await self.grants.current(auth)
                return {
                    "structuredContent": {
                        "repositories": [
                            dict(zip(("owner", "repo"), s.split("/"), strict=True))
                            for s in auth.repositories
                        ]
                    }
                }
            if name not in allowed(auth):
                raise Forbidden()

            async def invoke(item: Entry) -> dict:
                tool = describe(item).get(name)
                if not tool:
                    raise Forbidden()
                enforce(auth, name, args, tool["input_schema"])
                await self.grants.current(auth)
                result = await item.session.call_tool(name, args)
                await self.grants.current(auth)
                return output(result, auth, name)

            return await self.sessions.use(auth, allowed(auth), invoke)

        return await self.run(owner, execute)


def configured_tools(gh):
    if gh is None or not gh.settings.token_key:
        return None
    from packages.runtime.database import SessionLocal

    return GitHubTools(Grants(gh, SessionLocal))
