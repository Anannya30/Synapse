from datetime import datetime, timezone , timedelta
from sqlalchemy import select
from packages.gateway_core.references import ReferenceErrorCode
from sqlalchemy.ext.asyncio import AsyncSession
from packages.runtime.models import Workflow , WorkflowStep , WorkflowEvent , DeadLetterStep
from packages.gateway_core.dag import WorkflowDAG , NodeStatus
from packages.runtime.errors import ErrorType 
from sqlalchemy import or_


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
    
    async def dependency_outputs(
        self, step: WorkflowStep, owner: str, sources: set[str]
    ) -> dict[str, object]:
        """Check the persisted edges, then read only this owner's committed JSONB."""
        scope = (Workflow.id == step.workflow_id, Workflow.user_id == owner)
        dag = await self.session.scalar(select(Workflow.dag).where(*scope))
        if not dag:
            raise ReferenceErrorCode("context.unavailable_output")
        node = next((n for n in dag["nodes"] if n["id"] == step.step_id), None)
        if not node or step.step_id in sources or not sources.issubset(node["depends_on"]):
            raise ReferenceErrorCode("context.undeclared_dependency")
        outputs = await self.successful_outputs(step.workflow_id, owner, sources)
        if outputs.keys() != sources:
            raise ReferenceErrorCode("context.unavailable_output")
        return outputs

    async def successful_outputs(
        self, workflow_id, owner: str, sources: set[str]
    ) -> dict[str, object]:
        """Load selected values for resolution or an authenticated event response."""
        if not sources:
            return {}
        rows = await self.session.execute(
            select(WorkflowStep.step_id, WorkflowStep.output)
            .join(Workflow, Workflow.id == WorkflowStep.workflow_id)
            .where(
                Workflow.user_id == owner,
                WorkflowStep.workflow_id == workflow_id,
                WorkflowStep.step_id.in_(sources),
                WorkflowStep.status == "SUCCEEDED",
                WorkflowStep.output.is_not(None),
            )
        )
        return {name: value for name, value in rows}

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
            select(WorkflowStep.step_id, WorkflowStep.status).where(
                WorkflowStep.workflow_id == workflow.id
            )
        )
        for step_id, status in result:
            dag.get_node(step_id).status = NodeStatus("running" if status in ("AWAITING_APPROVAL","UNCERTAIN") else status.lower())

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
                or_(
                    WorkflowStep.retry_after.is_(None),
                    WorkflowStep.retry_after <= datetime.now(timezone.utc),
                ),
            )
            .execution_options(populate_existing=True)
            .with_for_update(skip_locked=True)#puts a lock on the rows selected so no other workflow can use it untill tis finishes , if locked by some other workflow do not return
        )
        result = await self.session.execute(stmt) #writes a query to postgres and gets a response back 
        steps = list(result.scalars())
        for step in steps:
            step.status = "RUNNING"
            step.claimed_at = datetime.now(timezone.utc)

        await self.session.commit()
        return steps
    
    async def mark_step_success(self , step: WorkflowStep , output : dict | None):
        step.status = "SUCCEEDED"
        step.output = output
        step.completed_at = datetime.now(timezone.utc)
        step.retry_after = None
        step.error_type = None
        step.claimed_at = None

        await self.session.commit()

    async def mark_step_failed(self , step: WorkflowStep , error : str , error_type: ErrorType, *, retry_after_seconds:int=0):
        step.attempt_count +=1
        step.error = error
        step.error_type = error_type.value
        if error_type == ErrorType.PERMANENT or step.attempt_count >= step.max_attempts:
            step.status = "FAILED"
            step.completed_at = datetime.now(timezone.utc)
            step.retry_after = None
            step.claimed_at = None  
            await self.add_to_dead_letter_queue(step) #once failed call the below func to save the the fail details and then commit all together
        else:
            step.status = "PENDING"
            step.claimed_at = None
            step.retry_after = (
                datetime.now(timezone.utc)+ timedelta(seconds=max(retry_after_seconds,min(300, (2 ** step.attempt_count) * 10)))
            )
        await self.session.commit()

    async def add_to_dead_letter_queue(self , step: WorkflowStep):
        dead_step = DeadLetterStep(
            original_step_id = step.id,
            workflow_id = step.workflow_id,
            tool_name=step.tool_name,
            final_error=step.error,
            all_attempts={
                "attempt_count": step.attempt_count,
                "max_attempts": step.max_attempts,
            }
        )
        self.session.add(dead_step)

    async def append_event(self , workflow_id , event_type , payload , step_id = None):
        event = WorkflowEvent(
            workflow_id = workflow_id,
            step_id = step_id,
            event_type = event_type,
            payload = payload,
        )
        self.session.add(event)
        await self.session.commit()
        return event
    
    async def update_workflow_status(self , workflow : Workflow , status : str):
        workflow.status = status
        if status == "COMPLETED":
            workflow.completed_at = datetime.now(timezone.utc)
        await self.session.commit()

    async def maybe_complete_workflow(self , workflow:Workflow)->bool : #returns true if workflow transitioned into terminal state
        result = await self.session.execute( #get the status of every step in a workflow 
            select(WorkflowStep.status).where(
                WorkflowStep.workflow_id == workflow.id
            )
        )
        statuses = list(result.scalars())
        if not statuses:
            return False
        if all(status == "SUCCEEDED" for status in statuses): #if all succeed return true(workflow ended) and workflow->completed
            await self.update_workflow_status(
                workflow,
                "COMPLETED",
            )
            return True
        if "UNCERTAIN" in statuses:
            await self.update_workflow_status(workflow,"UNCERTAIN")
            return True
        if "AWAITING_APPROVAL" in statuses:
            return False
        if any(status == "FAILED" for status in statuses):#if any one is failed return true(workflow ended) false workflow->failed
            await self.update_workflow_status(
                workflow,
                "FAILED",
            )
            return True
        return False #none of the conditions match meaning workflow is still going not complete return false 
    
    async def reset_stale_claims(self , timeout_minutes :int = 10):
        from packages.runtime.approvals import sweep
        await sweep(self.session)
        cutoff = datetime.now(timezone.utc) - timedelta(minutes = timeout_minutes) #any step started before 10 minutes
        result = await self.session.execute(#any step which is stuck at running for more than 10 minutes is a stale step
            select(WorkflowStep).where(
                WorkflowStep.status == "RUNNING",
                WorkflowStep.claimed_at < cutoff,
            ).with_for_update(skip_locked=True)
        )
        steps = list(result.scalars())
        for step in steps:
            step.status = "PENDING" #reset it back to pending 
            step.claimed_at = None
        await self.session.commit()
        return len(steps)
    
    async def get_workflow_with_steps(self , workflow_id , user_id) -> tuple[Workflow | None , list[WorkflowStep]]:
        workflow = (
            await self.session.execute(
                select(Workflow).where(
                    Workflow.id == workflow_id,
                    Workflow.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if workflow is None:
            return None , []
        steps = list(
            (
                await self.session.execute(
                    select(WorkflowStep)
                    .where(WorkflowStep.workflow_id == workflow_id)
                    .order_by(WorkflowStep.created_at)   
                )
            ).scalars()
        )
        return workflow , steps
    async def get_events(self , workflow_id , user_id) -> list[WorkflowEvent] | None:
        owner_check = await self.session.execute(
            select(Workflow.id).where(
                Workflow.id == workflow_id,
                Workflow.user_id == user_id,
            )
        )
        if owner_check.scalar_one_or_none() is None:
            return None
        
        result = await self.session.execute(
            select(WorkflowEvent)
            .where(WorkflowEvent.workflow_id == workflow_id)
            .order_by(WorkflowEvent.created_at , WorkflowEvent.id)
        )
        return list(result.scalars())

    async def list_workflows(self, user_id, limit: int = 50) -> list[Workflow]:
        result = await self.session.execute(
            select(Workflow)
            .where(Workflow.user_id == user_id)
            .order_by(Workflow.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars())