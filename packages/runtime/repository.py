from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from packages.runtime.models import Workflow 

class WorkflowRepository: #handles all database operations for workflow execution
    def __init__(self , session: AsyncSession):
        self.session = session

    async def create_workflow(self , workflow : Workflow) -> Workflow:
        self.session.add(workflow)
        await self.session.commit()
        await self.session.refresh(workflow)
        return workflow
    
    async def get_workflow(self , workflow_id) -> Workflow | None:
        result = await self.session.execute(
            select(Workflow).where(
                Workflow.id == workflow_id
            )
        )
        return result.scalar_one_or_none()