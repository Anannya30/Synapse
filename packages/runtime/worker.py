from packages.runtime.repository import WorkflowRepository 
from packages.runtime.executor import StepExecutor
from packages.runtime.models import WorkflowStep , Workflow
import asyncio

class WorkflowWorker:
    def __init__(self , repository : WorkflowRepository , executor : StepExecutor):
        self.repository = repository
        self.executor = executor

    async def process_step(self , step: WorkflowStep):
        result = await self.executor.execute_step(step)

        if result.success:
            await self.repository.mark_step_success(step , result.output)
        else:
            await self.repository.mark_step_failed(step , result.error or "Unkown error")
        
    async def process_workflow(self , workflow:Workflow):
        steps = await self.repository.claim_ready_steps(workflow) 
        if not steps:
            return False
        
        await asyncio.gather( #asyncio gather used here as if B, both are executable they should run simultaneously not serially
            *[
                self.process_step(step) for step in steps
            ]
        )
        return bool(steps)
        
