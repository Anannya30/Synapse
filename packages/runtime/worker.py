import asyncio
import logging
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from packages.runtime.context_resolver import Loader
from packages.runtime import approvals
from packages.gateway_core.issue_policy import TOOL
from packages.runtime.database import SessionLocal
from packages.runtime.errors import ErrorType
from packages.runtime.executor import StepExecutor
from packages.runtime.models import Workflow, WorkflowStep
from packages.runtime.repository import WorkflowRepository

logger = logging.getLogger(__name__)


class WorkflowWorker:
    def __init__(
        self,
        repository: WorkflowRepository,
        executor: StepExecutor,
        session_factory: async_sessionmaker = SessionLocal,
    ):
        self.repository = repository
        self.executor = executor
        self.session_factory = session_factory

    async def process_step(self, step: WorkflowStep):
        if isinstance(self.repository, WorkflowRepository):
            async with self.session_factory() as session:
                repository = WorkflowRepository(session)
                claimed = await session.execute(
                    select(WorkflowStep, Workflow.user_id)
                    .join(Workflow, Workflow.id == WorkflowStep.workflow_id)
                    .where(
                        WorkflowStep.id == step.id,
                        WorkflowStep.workflow_id == step.workflow_id,
                        WorkflowStep.status == "RUNNING",
                    )
                )
                pair = claimed.one_or_none()
                if pair is None:
                    return
                db_step, owner = pair

                async def load(sources: set[str]) -> dict:
                    outputs = await repository.dependency_outputs(
                        db_step, owner, sources
                    )
                    await (
                        session.commit()
                    )  # release the read transaction before MCP I/O
                    return outputs

                if db_step.tool_name==TOOL:
                    await approvals.execute(repository,db_step,owner,load,self.executor.gateway.github)
                    return
                await self._execute_claim(repository, db_step, load, owner)
            return
        await self._execute_claim(self.repository, step)

    async def _execute_claim(
        self,
        repository: WorkflowRepository,
        step: WorkflowStep,
        load: Loader | None = None,
        owner: str | None = None,
    ) -> None:
        async def event(name: str, payload: dict) -> None:
            await repository.append_event(
                workflow_id=step.workflow_id,
                step_id=step.step_id,
                event_type=name,
                payload=payload,
            )

        await event("STEP_STARTED", {"tool": step.tool_name})
        context = (
            {"owner": owner}
            if owner and (step.tool_name or "").startswith("github::")
            else {}
        )
        result = await self.executor.execute_step(step, load=load, **context)
        if result.success:
            await repository.mark_step_success(step, result.output)
            # Persistent repositories can rebuild the API payload from WorkflowStep.
            payload = {"tool": step.tool_name} if load else {"output": result.output}
            await event("STEP_SUCCEEDED", payload)
            return

        category = result.error_type or ErrorType.UNKNOWN
        await repository.mark_step_failed(
            step,
            result.error or "Unknown error",
            category,
            **(
                {"retry_after_seconds": result.retry_after_seconds}
                if result.retry_after_seconds
                else {}
            ),
        )
        await event(
            "STEP_FAILED", {"error": result.error, "error_type": category.value}
        )
        if step.status == "PENDING" and step.retry_after is not None:
            await event(
                "STEP_RETRY_SCHEDULED",
                {
                    "retry_after": step.retry_after.isoformat(),
                    "attempt": step.attempt_count,
                },
            )

    async def process_workflow(self, workflow: Workflow):
        steps = await self.repository.claim_ready_steps(workflow)
        if not steps:
            return False
        await asyncio.gather(*[self.process_step(step) for step in steps])
        return bool(steps)

    async def burst_execute(self, timeout_seconds: int = 180) -> bool:
        deadline = time.monotonic() + timeout_seconds
        any_work = False
        await (
            self.repository.reset_stale_claims()
        )  # cleaning up all the stale steps in previous worker run
        while time.monotonic() < deadline:
            workflows = await self.repository.get_active_workflows()
            if not workflows:
                break
            work_done = False
            for workflow in workflows:
                try:
                    processed = await self.process_workflow(workflow)
                    if processed:
                        work_done = True
                        any_work = True
                    await self.repository.maybe_complete_workflow(workflow)
                except Exception as exc:
                    logger.warning(
                        "Skipping workflow %s due to %s",
                        workflow.id,
                        type(exc).__name__,
                    )
                    try:
                        await self.repository.session.rollback()
                    except Exception:
                        logger.warning(
                            "Rollback failed for workflow %s, continuing", workflow.id
                        )
            if not work_done:
                break
        return any_work
