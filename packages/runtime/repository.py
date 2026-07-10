from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from packages.runtime.models import Workflow , WorkflowStep
from packages.gateway_core.dag import WorkflowDAG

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
    
    async def load_workflow_dag(self , workflow: Workflow) -> WorkflowDAG: #reconstruct the dag stored in the workflow
        return WorkflowDAG.dag_from_json(
            workflow.dag
        )
    
    async def sync_step_statuses(self , workflow: Workflow , dag: WorkflowDAG):
        result = await self.session.execute(
            select(WorkflowStep).where(
                WorkflowStep.workflow_id == workflow.id
            )
        )

        steps = result.scalars()
        for step in steps:
            node = dag.get_node(step.step_id)
            node.status = step.status

    async def claim_ready_steps(self , workflow : Workflow) -> list[WorkflowStep]:
        dag = await self.load_workflow_dag(workflow) #converting the workflow into dag
        await self.sync_step_statuses(workflow , dag) #getting the current status of all nodes in dag
        ready_nodes = dag.get_executable_nodes()

        if not ready_nodes: #nothing can be executed
            return[]
        
        stmt = ( #stmt - > variable name holds the sql query that hasen't been run yet , only writes query does not update db
            select(WorkflowStep).where(
                WorkflowStep.workflow_id == workflow.id,
                WorkflowStep.step_id.in_( 
                    [node.id for node in ready_nodes]#nodes which belong to the workflow are executable but bit executed yet
                ),
                WorkflowStep.status == "PENDING",
            )
            .with_for_updates(skip_locked=True)#puts a lock on the rows selected so no other workflow can use it untill tis finishes , if locked by some other workflow do not return
        )
        result = await self.session.executed(stmt) #writes a query to postgres and gets a response back 
        steps = list(result.scalars())
        for step in steps:
            step.status = "RUNNING"
            step.claimed_at = datetime.now(timezone.utc)

        await self.session.commit()
        return steps