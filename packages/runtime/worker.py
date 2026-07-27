from packages.runtime.repository import WorkflowRepository
from packages.runtime.executor import StepExecutor
from packages.runtime.models import WorkflowStep , Workflow
from packages.runtime.errors import ErrorType
from packages.runtime.database import SessionLocal
from sqlalchemy.ext.asyncio import async_sessionmaker
import asyncio
import time
import logging

logger = logging.getLogger(__name__)

class WorkflowWorker:
    def __init__(
        self ,
        repository : WorkflowRepository ,
        executor : StepExecutor ,
        session_factory : async_sessionmaker = SessionLocal ,
    ):
        self.repository = repository
        self.executor = executor
        self.session_factory = session_factory

    async def process_step(self , step: WorkflowStep):
        if isinstance(self.repository, WorkflowRepository):
            async with self.session_factory() as session:
                repository = WorkflowRepository(session)
                db_step = await session.get(WorkflowStep, step.id)
                if db_step is None:
                    db_step = step
                await repository.append_event(
                    workflow_id=db_step.workflow_id,
                    step_id=db_step.step_id,
                    event_type="STEP_STARTED",
                    payload={
                        "tool": db_step.tool_name,
                    },
                )
                result = await self.executor.execute_step(db_step)
                if result.success:
                    await repository.mark_step_success(db_step,result.output)
                    await repository.append_event(
                        workflow_id=db_step.workflow_id,
                        step_id=db_step.step_id,
                        event_type="STEP_SUCCEEDED",
                        payload={
                            "output": result.output,
                        },
                    )
                else:
                    await repository.mark_step_failed(db_step, result.error or "Unknown error", result.error_type or ErrorType.UNKNOWN)
                    await repository.append_event(
                        workflow_id=db_step.workflow_id,
                        step_id=db_step.step_id,
                        event_type="STEP_FAILED",
                        payload={
                            "error": result.error,
                            "error_type": (
                                result.error_type or ErrorType.UNKNOWN
                            ).value,
                        },
                    )
                    if db_step.status == "PENDING":
                        await repository.append_event(
                        workflow_id=db_step.workflow_id,
                        step_id=db_step.step_id,
                        event_type="STEP_RETRY_SCHEDULED",
                        payload={
                            "retry_after": db_step.retry_after.isoformat(),
                            "attempt": db_step.attempt_count,
                        },
                    )
            return
        await self.repository.append_event(
            workflow_id=step.workflow_id,
            step_id=step.step_id,
            event_type="STEP_STARTED",
            payload={
                "tool": step.tool_name,
            },
        )
        result = await self.executor.execute_step(step)
        if result.success:
            await self.repository.mark_step_success(step, result.output)
            await self.repository.append_event(
                workflow_id=step.workflow_id,
                step_id=step.step_id,
                event_type="STEP_SUCCEEDED",
                payload={
                    "output": result.output,
                },
            )
        else:
            await self.repository.mark_step_failed(step,result.error or "Unknown error",result.error_type or ErrorType.UNKNOWN)
            await self.repository.append_event(
                workflow_id=step.workflow_id,
                step_id=step.step_id,
                event_type="STEP_FAILED",
                payload={
                    "error": result.error,
                    "error_type": (
                        result.error_type or ErrorType.UNKNOWN
                    ).value,
                },
            )
            if step.status == "PENDING":
                await self.repository.append_event(
                    workflow_id=step.workflow_id,
                    step_id=step.step_id,
                    event_type="STEP_RETRY_SCHEDULED",
                    payload={
                        "retry_after": step.retry_after.isoformat(),
                        "attempt": step.attempt_count,
                    },
                )
    


    async def process_workflow(self , workflow: Workflow):
        steps = await self.repository.claim_ready_steps(workflow)
        if not steps:
            return False
        await asyncio.gather(
            *[self.process_step(step) for step in steps]
        )
        return bool(steps)

    async def burst_execute(self , timeout_seconds:int = 180) -> bool:
        deadline = time.monotonic() + timeout_seconds
        any_work = False  
        await self.repository.reset_stale_claims()#cleaning up all the stale steps in previous worker run
        while time.monotonic()<deadline:
            workflows = await self.repository.get_active_workflows()
            if not workflows:
                break
            work_done=False
            for workflow in workflows:
                try:
                    processed = await self.process_workflow(workflow)
                    if processed:
                        work_done=True
                        any_work = True 
                    await self.repository.maybe_complete_workflow(workflow)
                except Exception as exc:
                    logger.warning("Skipping workflow %s due to error: %r", workflow.id, exc)
                    try:
                        await self.repository.session.rollback()
                    except Exception:
                        logger.warning("Rollback failed for workflow %s, continuing" , workflow.id)
            if not work_done:
                    break
        return any_work 
            
                
        
