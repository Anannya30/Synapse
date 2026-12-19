from packages.gateway_core.planner_models import WorkflowPlan
from packages.gateway_core.dag import WorkflowDAG
from packages.gateway_core.dag_models import ToolCallNode
from packages.runtime.context_resolver import check_data
from packages.runtime.models import Workflow
from packages.runtime.repository import WorkflowRepository


async def plan_to_workflow(plan: WorkflowPlan, repository: WorkflowRepository, user_id: str , task:str | None = None):
    check_data(task)
    check_data(plan.model_dump())
    dag = WorkflowDAG()

    for step in plan.steps:
        dag.add_node(
            ToolCallNode(
                id=step.id,
                tool=step.tool,
                args=step.args,
            )
        )

    for step in plan.steps:
        for dependency in step.depends_on:
            dag.add_edges(dependency, step.id)

    workflow = Workflow(
        status="PENDING",
        user_id=user_id,
        task=task,
        plan=plan.model_dump(),
        dag=dag.dag_to_json(),
        context={},
    )
    workflow = await repository.create_workflow(workflow)
    await repository.create_workflow_steps(workflow.id, dag)

    return workflow.id
