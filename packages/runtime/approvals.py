"""One approval per persisted workflow step. The approval UUID is the operation ID."""

import asyncio
import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4
from sqlalchemy import select
from packages.gateway_core import issue_policy as policy
from packages.runtime.context_resolver import resolve_arguments, check_data
from packages.runtime.github_errors import Forbidden, Reauthorize
from packages.runtime.models import (
    Approval,
    WorkflowStep,
    Workflow,
    WorkflowEvent,
    UserIntegration,
    GitHubGrant,
)


def now():
    return datetime.now(UTC)


def digest(value) -> str:
    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(data.encode()).hexdigest()


def fingerprint(a):
    return digest(
        [
            str(a.id),
            str(a.workflow_id),
            str(a.step_pk),
            a.step_id,
            a.owner,
            str(a.integration),
            str(a.generation),
            a.installation,
            a.tool,
            a.repository,
            a.digest,
            a.expires_at.astimezone(UTC).isoformat(),
        ]
    )


def audit(db, a, event, actor="worker"):
    db.add(
        WorkflowEvent(
            workflow_id=a.workflow_id,
            step_id=a.step_id,
            event_type=event,
            payload={"actor": actor, "operation": str(a.id), "tool": policy.TOOL},
        )
    )


def terminate(db, a, step, status, actor="worker"):
    a.status = status
    a.decided_at = a.decided_at or now()
    step.status = "FAILED"
    step.error = "GitHub approval " + status.lower()
    step.completed_at = now()
    step.claimed_at = None
    audit(db, a, "APPROVAL_" + status, actor)


def uncertain(db, a, step):
    a.execution = "UNCERTAIN"
    step.status = "UNCERTAIN"
    step.claimed_at = None
    step.error = (
        "GitHub outcome unknown. Inspect the issue history manually. Do not retry."
    )
    audit(db, a, "WRITE_UNCERTAIN")


async def locked(db, pk):
    step = await db.get(WorkflowStep, pk, with_for_update=True, populate_existing=True)
    a = await db.scalar(
        select(Approval)
        .where(Approval.step_pk == pk)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return step, a


async def valid(db, a, step):
    if (
        not step
        or (a.workflow_id, a.step_id, a.tool)
        != (step.workflow_id, step.step_id, step.tool_name)
        or a.tool != policy.TOOL
    ):
        return False
    if a.digest != digest(a.arguments) or a.binding != fingerprint(a):
        return False
    if a.owner != await db.scalar(
        select(Workflow.user_id).where(
            Workflow.id == a.workflow_id, Workflow.status.in_(["PENDING", "RUNNING"])
        )
    ):
        return False
    return bool(
        await db.scalar(
            select(UserIntegration.id)
            .join(GitHubGrant)
            .where(
                UserIntegration.id == a.integration,
                UserIntegration.user_id == a.owner,
                UserIntegration.provider == "github",
                UserIntegration.status == "active",
                UserIntegration.installation_id == a.installation,
                GitHubGrant.generation == a.generation,
                GitHubGrant.expires_at > now(),
            )
            .with_for_update()
        )
    )


async def refresh(db, a, step):
    if a.execution == "STARTED" and a.started_at < now() - timedelta(minutes=3):
        uncertain(db, a, step)
    elif a.status in ("PENDING", "APPROVED") and a.execution == "READY":
        if a.expires_at <= now():
            terminate(db, a, step, "EXPIRED")
        elif not await valid(db, a, step):
            terminate(db, a, step, "INVALIDATED")


async def sweep(db, owner=None):
    stmt = select(Approval.step_pk).where(
        Approval.status.in_(["PENDING", "APPROVED"]),
        Approval.execution.in_(["READY", "STARTED"]),
    )
    if owner:
        stmt = stmt.where(Approval.owner == owner)
    pending = (await db.scalars(stmt.order_by(Approval.step_pk))).all()
    if not pending:
        await db.commit()
        return
    for pk in pending:
        step, a = await locked(db, pk)
        if a and (owner is None or a.owner == owner):
            await refresh(db, a, step)
        # Release integration locks before acquiring the next step lock.
        await db.commit()


async def decide(db, owner, aid, approve, reason):
    pk = await db.scalar(
        select(Approval.step_pk).where(Approval.id == aid, Approval.owner == owner)
    )
    if not pk:
        return 404
    step, a = await locked(db, pk)
    if not a or a.id != aid or a.owner != owner:
        return 404
    await refresh(db, a, step)
    if a.status != "PENDING" or step.status != "AWAITING_APPROVAL":
        audit(db, a, "DUPLICATE_PREVENTED", owner)
        await db.commit()
        return 410 if a.status == "EXPIRED" else 409
    a.actor = owner
    a.decided_at = now()
    if approve:
        a.status = "APPROVED"
        step.status = "PENDING"
        audit(db, a, "APPROVAL_GRANTED", owner)
    else:
        a.reason = reason
        terminate(db, a, step, "REJECTED", owner)
    await db.commit()
    return 200


async def reserve(repo, original, owner, auth, args, target):
    db = repo.session
    claimed_at = original.claimed_at
    step, a = await locked(db, original.id)
    if not step or step.status != "RUNNING" or step.claimed_at != claimed_at:
        if a:
            audit(db, a, "DUPLICATE_PREVENTED")
        await db.commit()
        return None
    if a and a.execution != "READY":
        audit(db, a, "DUPLICATE_PREVENTED")
        await db.commit()
        return None

    async def load(ids):
        return await repo.dependency_outputs(step, owner, ids)

    current = await resolve_arguments(step.tool_args or {}, policy.SCHEMA, load)
    if digest(current) != digest(args):
        raise Forbidden()
    if not a:
        t = now()
        a = Approval(
            id=uuid4(),
            workflow_id=step.workflow_id,
            step_pk=step.id,
            step_id=step.step_id,
            owner=owner,
            integration=auth.integration,
            generation=auth.generation,
            installation=auth.installation,
            tool=policy.TOOL,
            repository=target,
            arguments=args,
            digest=digest(args),
            created_at=t,
            expires_at=t
            + timedelta(seconds=max(1, int(os.getenv("APPROVAL_TTL_SECONDS", "900")))),
            status="PENDING",
            execution="READY",
        )
        a.binding = fingerprint(a)
        if not await valid(db, a, step):
            raise Forbidden()
        db.add(a)
        step.status = "AWAITING_APPROVAL"
        step.claimed_at = None
        audit(db, a, "APPROVAL_REQUESTED")
        await db.commit()
        return None
    await refresh(db, a, step)
    if (
        a.status == "APPROVED"
        and a.actor == owner == a.owner
        and a.generation == auth.generation
        and a.integration == auth.integration
        and a.repository == target
        and a.digest == digest(args)
    ):
        a.execution = "STARTED"
        a.started_at = now()
        audit(db, a, "WRITE_STARTED")
        await db.commit()
        return a.id
    if a.status in ("APPROVED", "PENDING"):
        terminate(db, a, step, "INVALIDATED")
    await db.commit()
    return None


def receipt(result, args):
    # Persist only a confirmed issue URL. Text, form stubs and malformed successes are ambiguous.
    if getattr(result, "isError", True):
        return None
    data = result.structuredContent
    if not data and len(result.content) == 1:
        data = json.loads(result.content[0].text)
    url = data.get("url") or data.get("html_url")
    prefix = "https://github.com/" + args["owner"] + "/" + args["repo"] + "/issues/"
    if not isinstance(url, str) or not url.lower().startswith(prefix.lower()):
        return None
    n = url[len(prefix) :]
    if not re.fullmatch("[1-9][0-9]*", n) or int(n) != args.get("issue_number", int(n)):
        return None
    check_data(url)
    return {"structuredContent": {"url": url, "number": int(n)}}


async def execute(repo, original, owner, load, tools):
    db = repo.session
    pk = original.id
    operation = None
    result = None
    rejected = False
    try:
        async with asyncio.timeout(90):
            args = await resolve_arguments(
                original.tool_args or {}, policy.SCHEMA, load
            )
            await db.commit()
            auth = await tools.grants.verify(await tools.grants.credentials(owner))
            async with policy.channel(auth) as (remote, schema):
                target = await policy.verify_target(tools.grants, auth, args, schema)
                operation = await reserve(repo, original, owner, auth, args, target)
                if not operation:
                    return
                try:
                    response = await remote._send_reserved(args)
                    result = receipt(response, args)
                except (Forbidden, Reauthorize):
                    rejected = True
    except Exception:
        await db.rollback()
    step, a = await locked(db, pk)
    if not operation:
        if step.status == "RUNNING":
            if a and a.execution == "READY":
                terminate(db, a, step, "INVALIDATED")
            elif not a:
                step.status = "FAILED"
                step.error = "Issue write blocked. Check arguments, authorization and Issues write permission."
                step.claimed_at = None
                step.completed_at = now()
                db.add(
                    WorkflowEvent(
                        workflow_id=step.workflow_id,
                        step_id=step.step_id,
                        event_type="WRITE_FAILED",
                        payload={"actor": "worker", "operation": str(pk)},
                    )
                )
    elif a and a.id == operation and a.execution == "STARTED":
        if result:
            step.output = result
            step.status = a.execution = "SUCCEEDED"
            step.completed_at = now()
            step.claimed_at = None
            audit(db, a, "WRITE_SUCCEEDED")
            audit(db, a, "STEP_SUCCEEDED")
        elif rejected:
            step.status = a.execution = "FAILED"
            step.error = "GitHub rejected the write"
            step.completed_at = now()
            step.claimed_at = None
            audit(db, a, "WRITE_FAILED")
        else:
            uncertain(db, a, step)
    await db.commit()
