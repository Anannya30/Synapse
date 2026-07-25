import asyncio
import logging

from packages.gateway_core.gateway import MCPGateway
from packages.runtime.database import SessionLocal
from packages.runtime.executor import StepExecutor
from packages.runtime.repository import WorkflowRepository
from packages.runtime.worker import WorkflowWorker

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
IDLE_PASSES_BEFORE_STEP = 2
_running = False

def is_running() -> bool :
    return _running

async def loop(gateway: MCPGateway):
    global _running 
    idle_passes = 0
    try:
        while idle_passes < IDLE_PASSES_BEFORE_STEP:
            try:
                async with SessionLocal() as session:
                    repository = WorkflowRepository(session)
                    executor = StepExecutor(gateway)
                    worker = WorkflowWorker(repository , executor , session_factory = SessionLocal)
                    active = await repository.get_active_workflows()
                    if not active:
                        idle_passes += 1
                    else:
                        idle_passes=0
                        await worker.burst_execute(timeout_seconds=30)
            except Exception as exc:
                logger.warning("worker pass failed , continuing: %s" , exc)
                idle_passes +=1
            await asyncio.sleep(POLL_SECONDS)
    finally:
        _running=False
        logger.info("worker loop stopped(idle)")

def ensure_running(gateway: MCPGateway):
    global _running
    if _running:
        return
    _running=True
    logger.info("worker loop starting")
    asyncio.create_task(loop(gateway))