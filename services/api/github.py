import asyncio
import re
import secrets
from functools import lru_cache
from typing import Annotated

from asyncpg import PostgresError  # type: ignore[import-untyped]
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import QueryParams
from starlette.types import ASGIApp, Receive, Scope, Send

from packages.runtime.database import get_session
from packages.runtime.github_authorization import (
    AlreadyConnected,
    Authorization,
    disconnect,
    verifier,
)
from packages.runtime.github_client import PREFIX, GitHub, GitHubError
from packages.runtime.github_errors import Unavailable, explain
from packages.runtime.github_tokens import tokens
from packages.runtime.integration_repository import IntegrationRepository
from services.api.auth import require_user

router = APIRouter(prefix=PREFIX, tags=["GitHub"])
Owner = Annotated[str, Depends(require_user)]
Database = Annotated[AsyncSession, Depends(get_session)]
COOKIE = "synapse_github"
SAFE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
DB_ERRORS = (SQLAlchemyError, PostgresError, OSError)


class ProtectCallbacks:
    """Remove credentials from the ASGI request target before Uvicorn logs it."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].rstrip("/") in {
            PREFIX + "/callback",
            PREFIX + "/setup",
        }:
            scope.setdefault("state", {})["github_query"] = QueryParams(
                scope["query_string"]
            )
            scope["query_string"] = b""
        await self.app(scope, receive, send)


@lru_cache(maxsize=1)
def configured() -> GitHub | None:
    return GitHub.configured()


def require_github() -> GitHub:
    gh = configured()
    if not gh:
        raise HTTPException(503, "GitHub App is not configured")
    return gh


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    installation_id: str | None = Field(None, pattern=r"^[1-9][0-9]{0,19}$")


class GitHubStatus(BaseModel):
    configured: bool
    status: str
    username: str | None


@router.post("/connect")
async def connect(
    owner: Owner, db: Database, response: Response, choice: Choice | None = None
) -> dict[str, str]:
    gh = require_github()
    cookie = secrets.token_urlsafe(32)
    try:
        url = await Authorization(db, gh).start(
            owner, cookie, choice.installation_id if choice else None
        )
    except AlreadyConnected:
        raise HTTPException(
            409, "Disconnect GitHub before replacing this connection"
        ) from None
    except DB_ERRORS:
        raise HTTPException(503, "Integration storage unavailable") from None
    response.headers.update(SAFE)
    response.set_cookie(
        COOKIE,
        cookie,
        httponly=True,
        samesite="lax",
        secure=gh.settings.callback_url.startswith("https:"),
        path=PREFIX,
        max_age=1800,
    )
    return {"authorization_url": url}


@router.get("/status")
async def status(owner: Owner, db: Database, response: Response) -> GitHubStatus:
    response.headers.update(SAFE)
    try:
        row = await IntegrationRepository(db).get_by_provider(owner, "github")
    except DB_ERRORS:
        raise HTTPException(503, "Integration storage unavailable") from None
    return GitHubStatus(
        configured=configured() is not None,
        status=row.status if row else "disconnected",
        username=row.provider_username if row and row.status == "active" else None,
    )


@router.post("/disconnect", status_code=204)
async def remove(owner: Owner, db: Database, request: Request) -> Response:
    try:
        await disconnect(db, owner)
    except DB_ERRORS:
        raise HTTPException(503, "Integration storage unavailable") from None
    tokens.invalidate(owner)
    tools = getattr(getattr(request.app.state, "gateway", None), "github", None)
    if tools:
        await tools.sessions.invalidate(owner)
    return Response(status_code=204, headers=SAFE)


async def complete(request: Request, db: AsyncSession, stage: str) -> RedirectResponse:
    gh = require_github()
    flow = Authorization(db, gh)
    query: QueryParams = request.state.github_query
    cookie = request.cookies.get(COOKIE, "")
    state = query.get("state", "")
    destination = gh.settings.dashboard_url + "?github=failed"
    try:
        if any(len(query.getlist(k)) > 1 for k in query):
            raise GitHubError()
        owner, target = await flow.consume(state, cookie, stage)
        try:
            if "error" in query:
                raise GitHubError()
            if stage == "install":
                installation = query.get("installation_id", "")
                if not re.fullmatch("[1-9][0-9]{0,19}", installation) or query.get(
                    "setup_action", "install"
                ) not in {"install", "update"}:
                    raise GitHubError()
                url = await flow.finish(
                    owner, state, cookie, next_stage="oauth", target=installation
                )
            else:
                code = query.get("code", "")
                if not code or len(code) > 1024:
                    raise GitHubError()
                try:
                    async with asyncio.timeout(45):
                        info = await gh.authorize(
                            code,
                            verifier(cookie, state),
                            int(target) if target else None,
                        )
                except TimeoutError:
                    raise GitHubError() from None
                url = await flow.finish(
                    owner,
                    state,
                    cookie,
                    connection=info,
                    next_stage=None if info else "install",
                )
            destination = url or gh.settings.dashboard_url + "?github=connected"
        except GitHubError:
            await flow.finish(owner, state, cookie)
    except (GitHubError, *DB_ERRORS):
        pass
    return RedirectResponse(destination, status_code=303, headers=SAFE)


@router.get("/callback", response_class=RedirectResponse)
async def callback(request: Request, db: Database) -> RedirectResponse:
    return await complete(request, db, "oauth")


@router.get("/setup", response_class=RedirectResponse)
async def setup(request: Request, db: Database) -> RedirectResponse:
    return await complete(request, db, "install")


async def discover(gateway, owner: str) -> list[dict]:
    tools = getattr(gateway, "github", None)
    if not tools:
        raise HTTPException(
            503, "GitHub execution is not configured. Check the backend encryption key."
        )
    try:
        return await tools.catalog(owner)
    except GitHubError as exc:
        status = (
            429
            if isinstance(exc, Unavailable) and exc.delay
            else 503
            if isinstance(exc, Unavailable)
            else 403
        )
        raise HTTPException(status, explain(exc)) from None


@router.get("/tools")
async def list_github_tools(
    owner: Owner, request: Request, response: Response
) -> list[dict]:
    response.headers.update(SAFE)
    return await discover(request.app.state.gateway, owner)
