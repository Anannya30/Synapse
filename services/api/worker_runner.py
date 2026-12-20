import asyncio
import logging
from datetime import UTC, datetime, timedelta
from sqlalchemy import select, func
from packages.runtime.models import WorkflowStep, Workflow, Approval

from packages.gateway_core.gateway import MCPGateway
from packages.runtime.database import SessionLocal
from packages.runtime.executor import StepExecutor
from packages.runtime.repository import WorkflowRepository
from packages.runtime.worker import WorkflowWorker

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
IDLE_PASSES_BEFORE_STOP = 2
MAX_PASSES = 200
_wake: asyncio.TimerHandle | None = None
_running = False
_task: asyncio.Task | None = None


def is_running() -> bool:
    return _running


async def loop(gateway: MCPGateway):
    global _running, _wake
    idle_passes = 0
    passes = 0
    try:
        while idle_passes < IDLE_PASSES_BEFORE_STOP and passes < MAX_PASSES:
            passes += 1
            try:
                async with SessionLocal() as session:
                    repository = WorkflowRepository(session)
                    executor = StepExecutor(gateway)
                    worker = WorkflowWorker(
                        repository, executor, session_factory=SessionLocal
                    )
                    active = await repository.get_active_workflows()
                    if not active:
                        idle_passes += 1
                    else:
                        did_work = await worker.burst_execute(timeout_seconds=30)
                        if did_work:
                            idle_passes = 0
                        else:
                            idle_passes += 1
                            if idle_passes >= IDLE_PASSES_BEFORE_STOP:
                                due = await next_retry(session)
                                if due is not None:
                                    _wake = asyncio.get_running_loop().call_later(
                                        max(
                                            POLL_SECONDS,
                                            (due - datetime.now(UTC)).total_seconds(),
                                        ),
                                        ensure_running,
                                        gateway,
                                    )
                                    return
            except Exception as exc:
                logger.warning(
                    "worker pass failed , continuing: %s", type(exc).__name__
                )
                idle_passes += 1
            await asyncio.sleep(POLL_SECONDS)
    finally:
        _running = False
        logger.info("worker loop stopped(idle = %d , passes=%d)", idle_passes, passes)


def ensure_running(gateway: MCPGateway):
    global _running, _task
    if _running:
        return
    cancel_wake()
    _running = True
    logger.info("worker loop starting")
    _task = asyncio.create_task(loop(gateway))


async def next_retry(session):
    return await session.scalar(
        select(func.min(WorkflowStep.retry_after))
        .join(Workflow, Workflow.id == WorkflowStep.workflow_id)
        .where(
            Workflow.status.in_(["PENDING", "RUNNING"]),
            WorkflowStep.status == "PENDING",
            WorkflowStep.retry_after.is_not(None),
        )
    )


def cancel_wake() -> None:
    global _wake
    if _wake:
        _wake.cancel()
        _wake = None


async def shutdown() -> None:
    cancel_wake()
    if _task and not _task.done():
        _task.cancel()
        await asyncio.gather(_task, return_exceptions=True)


async def recover_approvals(gateway):
    """Restart the existing burst worker only when approval work needs attention."""
    while True:
        try:
            async with SessionLocal() as db:
                now = datetime.now(UTC)
                due = await db.scalar(
                    select(Approval.id)
                    .join(Workflow, Workflow.id == Approval.workflow_id)
                    .join(WorkflowStep, WorkflowStep.id == Approval.step_pk)
                    .where(
                        Workflow.status.in_(["PENDING", "RUNNING"]),
                        (
                            (Approval.execution == "READY")
                            & (Approval.status.in_(["PENDING", "APPROVED"]))
                            & (Approval.expires_at <= now)
                        )
                        | (
                            (Approval.execution == "STARTED")
                            & (Approval.started_at < now - timedelta(minutes=3))
                        )
                        | (
                            WorkflowStep.status.in_(
                                ["FAILED", "UNCERTAIN", "SUCCEEDED", "PENDING"]
                            )
                        )
                        | (
                            (WorkflowStep.status == "RUNNING")
                            & (WorkflowStep.claimed_at < now - timedelta(minutes=10))
                        ),
                    )
                    .limit(1)
                )
                if due:
                    ensure_running(gateway)
        except Exception as exc:
            logger.warning("Approval recovery unavailable (%s)", type(exc).__name__)
        await asyncio.sleep(30)
