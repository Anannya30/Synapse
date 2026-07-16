from packages.runtime.repository import WorkflowRepository 
from packages.runtime.executor import StepExecutor
from packages.runtime.models import WorkflowStep , Workflow
from packages.runtime.errors import ErrorType
import asyncio
import time

class WorkflowWorker:
    def __init__(self , repository : WorkflowRepository , executor : StepExecutor):
        self.repository = repository
        self.executor = executor

    async def process_step(self , step: WorkflowStep):
        result = await self.executor.execute_step(step)

        if result.success:
            await self.repository.mark_step_success(step , result.output)
        else:
            await self.repository.mark_step_failed(step , result.error or "Unkown error" , result.error_type or ErrorType.UNKNOWN,)
        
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
    
    async def burst_execute(self , timeout_seconds:int = 180):
        deadline = time.monotonic() + timeout_seconds
        await self.repository.reset_stale_claims()#cleaning up all the stale steps in previous worker run
        while time.monotonic()<deadline:
            workflows = await self.repository.get_active_workflows()
            if not workflows:
                break
            work_done=False
            for workflow in workflows:
                processed = await self.process_workflow(workflow)#for each active workflow try to process it 
                if processed:
                    work_done=True
                await self.repository.maybe_complete_workflow(workflow)#check if the workflow is complete 
            if not work_done:
                    break
            
                
        
