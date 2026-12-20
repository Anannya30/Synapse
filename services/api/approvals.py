from uuid import UUID
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select
from services.api.github import Owner, Database
from services.api.worker_runner import ensure_running
from packages.runtime.models import Approval
from packages.runtime.approvals import decide, sweep, fingerprint, digest
from packages.runtime.context_resolver import check_data
from packages.gateway_core.references import ReferenceErrorCode

router = APIRouter(prefix="/approvals", tags=["Approvals"])


def view(a):
    data = {
        k: getattr(a, k)
        for k in (
            "id",
            "workflow_id",
            "step_id",
            "tool",
            "repository",
            "status",
            "execution",
            "created_at",
            "expires_at",
            "decided_at",
            "started_at",
            "actor",
            "reason",
        )
    }
    if a.binding == fingerprint(a) and digest(a.arguments) == a.digest:
        data["arguments"] = a.arguments
    try:
        check_data(data)
    except ReferenceErrorCode:
        raise HTTPException(409, "Unsafe approval content") from None
    return data


@router.get("")
async def approvals(owner: Owner, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    await sweep(db, owner)
    return [
        view(a)
        for a in await db.scalars(
            select(Approval)
            .where(Approval.owner == owner)
            .order_by(Approval.created_at.desc())
        )
    ]


@router.get("/{aid}")
async def detail(aid: UUID, owner: Owner, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    await sweep(db, owner)
    a = await db.scalar(
        select(Approval).where(Approval.owner == owner, Approval.id == aid)
    )
    if not a:
        raise HTTPException(404, "Approval not found")
    return view(a)


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(None, max_length=500)


async def action(request, db, owner, aid, approve, reason=None):
    try:
        check_data(reason)
    except ReferenceErrorCode:
        raise HTTPException(422, "Remove sensitive information") from None
    code = await decide(db, owner, aid, approve, reason)
    if code != 200:
        raise HTTPException(
            code,
            {
                404: "Approval not found",
                409: "Decision unavailable",
                410: "Approval expired",
            }[code],
        )
    ensure_running(request.app.state.gateway)
    return {"status": "APPROVED" if approve else "REJECTED"}


@router.post("/{aid}/approve")
async def approve(aid: UUID, owner: Owner, db: Database, request: Request):
    return await action(request, db, owner, aid, True)


@router.post("/{aid}/reject")
async def reject(
    aid: UUID, owner: Owner, db: Database, request: Request, body: Reason | None = None
):
    return await action(request, db, owner, aid, False, body.reason if body else None)
