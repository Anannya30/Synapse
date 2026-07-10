import pytest
from packages.runtime.models import Workflow , WorkflowStep , WorkflowEvent
from packages.runtime.repository import WorkflowRepository
from packages.gateway_core.dag import WorkflowDAG
from packages.gateway_core.dag_models import ToolCallNode
from uuid import uuid4
from packages.runtime.executor import StepExecutor
from unittest.mock import AsyncMock

def test_create_workflow():
    workflow = Workflow(
        plan={"steps": []},
        dag={"nodes": []},
    )

    assert workflow.plan == {"steps": []}
    assert workflow.dag == {"nodes": []}

def test_workflow_step_relationship():
    workflow = Workflow(
        plan={},
        dag={},
    )
    step = WorkflowStep(
        step_id="s1",
        workflow=workflow,
    )

    assert step.workflow is workflow
    assert workflow.steps[0] is step

def test_workflow_event_relationship():
    workflow = Workflow(
        plan={},
        dag={},
    )
    event = WorkflowEvent(
        event_type="STEP_STARTED",
        workflow=workflow,
    )

    assert event.workflow is workflow
    assert workflow.events[0] is event

@pytest.mark.asyncio(loop_scope="session")
async def test_repository_create_workflow(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(
        plan={"steps": []},
        dag={"nodes": []},
    )

    created = await repo.create_workflow(workflow)
    assert created.id is not None
    assert created.plan == {"steps": []}

@pytest.mark.asyncio(loop_scope="session")
async def test_repository_get_workflow(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(
        plan={},
        dag={},
    )

    created = await repo.create_workflow(workflow)
    fetched = await repo.get_workflow(created.id)
    assert fetched is not None
    assert fetched.id == created.id

@pytest.mark.asyncio
async def test_create_workflow_steps(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(
        plan = {},
        dag = {},
    )
    workflow = await repo.create_workflow(workflow)
    dag = WorkflowDAG()
    dag.add_node(
        ToolCallNode(
            id = "step1",
            tool = "github::create_branch",
            args = {},
        )
    )
    dag.add_node(
        ToolCallNode(
            id = "step2",
            tool="jira::create_ticket",
            args={},
        )
    )
    steps = await repo.create_workflow_steps(
        workflow.id,
        dag,
    )
    assert len(steps) == 2
    assert steps[0].status == "PENDING"

@pytest.mark.asyncio
async def test_execute_step_success():
    gateway = AsyncMock() #creates a fake mcpgateway any mthod called on it is also a mock
    gateway.call_tool.return_value = { #return value of every fake tool call created
        "branch" : "feature/test"
    }
    executor = StepExecutor(gateway)
    step = WorkflowStep(
        workflow_id = uuid4,
        step_id = "step1",
        tool_name = "github::create_branch",
        tool_args = {},
    )
    result = await executor.execute_step(step)
    assert result.success
    assert result.error is None
    assert result.output["branch"] == "feature/test"

    gateway.call_tool.assert_awaited_once_with(
        tool_name = "github::create_branch",
        arguments = {},
    )

@pytest.mark.asyncio
async def test_execute_step_failure():
    gateway = AsyncMock()
    gateway.call_tool.side_effect = RuntimeError("boom")
    executor = StepExecutor(gateway)

    step = WorkflowStep(
        workflow_id = uuid4(),
        step_id="step1",
        tool_name="jira::create_ticket",
        tool_args= {},
    )
    result = await executor.execute_step(step)

    assert result.success is False
    assert result.output is None
    assert result.error == "boom"
