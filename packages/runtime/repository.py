from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from packages.runtime.models import Workflow , WorkflowStep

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
    
    async def create_workflow_steps(self , workflow_id , dag) -> list[WorkflowStep]:
        steps = []

        for node in dag.nodes.values():
            step = WorkflowStep(
                workflow_id = workflow_id,
                step_id = node.id,
                tool_name = node.tool,
                tool_args=node.args,
            )
            steps.append(step)

        self.session.add_all(steps)
        await self.session.commit()
        return steps
    
    async def get_active_workflows(self):
        result = await self.session.execute(
            select(Workflow).where(
                Workflow.status.in_(
                    [
                        "PENDING",
                        "RUNNING",
                    ]
                )
            )
        )
        return list(result.scalars())