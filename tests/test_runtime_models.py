import pytest
from packages.runtime.models import Workflow , WorkflowStep , WorkflowEvent , DeadLetterStep
from packages.runtime.repository import WorkflowRepository
from packages.gateway_core.dag import WorkflowDAG
from packages.gateway_core.dag_models import ToolCallNode
from uuid import uuid4
from packages.runtime.executor import StepExecutor , StepExecutionResult
from unittest.mock import AsyncMock
from packages.runtime.worker import WorkflowWorker
from packages.runtime.errors import ErrorType
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.gateway import MCPGateway
from datetime import datetime, timezone, timedelta
from sqlalchemy import select


def build_real_executor():
    registry = ServerRegistry("config/mcp-servers.yaml")
    registry.load()
    gateway = MCPGateway(registry)
    return gateway, StepExecutor(gateway)


async def close_gateway(gateway):
    for manager in gateway.sessions.values():
        await manager.close()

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

@pytest.mark.asyncio
async def test_repository_create_workflow(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(
        user_id=str(uuid4()),
        plan={"steps": []},
        dag={"nodes": []},
    )

    created = await repo.create_workflow(workflow)
    assert created.id is not None
    assert created.plan == {"steps": []}

@pytest.mark.asyncio
async def test_repository_get_workflow(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(
        user_id=str(uuid4()),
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
        user_id=str(uuid4()),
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
    gateway = AsyncMock(spec=MCPGateway)
    gateway.get_tool_schema.return_value = {"type": "object", "additionalProperties": False}
    gateway.call_tool.return_value = { #return value of every fake tool call created
        "branch" : "feature/test"
    }
    executor = StepExecutor(gateway)
    step = WorkflowStep(
        workflow_id = uuid4(),
        step_id = "step1",
        tool_name = "github::create_branch",
        tool_args = {},
    )
    result = await executor.execute_step(step)
    assert result.success
    assert result.error is None
    assert result.output["branch"] == "feature/test"

    gateway.get_tool_schema.assert_awaited_once_with("github", "create_branch")
    gateway.call_tool.assert_awaited_once_with("github", "create_branch", {})

@pytest.mark.asyncio
async def test_execute_step_failure():
    gateway = AsyncMock(spec=MCPGateway)
    gateway.get_tool_schema.return_value = {"type": "object", "additionalProperties": False}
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
    gateway.get_tool_schema.assert_awaited_once_with("jira", "create_ticket")
    gateway.call_tool.assert_awaited_once_with("jira", "create_ticket", {})

@pytest.mark.asyncio
async def test_mark_step_success(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan = {} , dag = {})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep( #creates a workflow + step
        workflow_id = workflow.id,
        step_id = "step1",
        tool_name = "github::create_branch",
        tool_args = {},
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step) #refetch from DB
    await repo.mark_step_success(
        step,
        output = {"branch" : "feature/test"},
    )
    await db_session.refresh(step)#confirm status , output everything after refresh
    assert step.status == "SUCCEEDED"
    assert step.output == {"branch": "feature/test"}
    assert step.completed_at is not None

@pytest.mark.asyncio
async def test_mark_step_failed_retries_before_max_attempts(db_session):
    repo = WorkflowRepository(db_session)

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        max_attempts=3, #defines a step with max attempts 3 
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    await repo.mark_step_failed(step, error="fail 1" , error_type=ErrorType.TRANSIENT) #deliberately fails the test

    await db_session.refresh(step)

    assert step.attempt_count == 1#checks if the attempted count is 1 and status is PENDING not FAILED
    assert step.error == "fail 1"
    assert step.status == "PENDING"

@pytest.mark.asyncio
async def test_mark_step_failed_permanently_after_max_attempts(db_session):
    repo = WorkflowRepository(db_session)

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        max_attempts=2, #create a step in workflow with max attempst 2 
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    await repo.mark_step_failed(step, error="fail 1" , error_type=ErrorType.TRANSIENT) #first fail
    await db_session.refresh(step)
    assert step.status == "PENDING"
    assert step.attempt_count == 1

    await repo.mark_step_failed(step, error="fail 2" , error_type=ErrorType.TRANSIENT)#2nd fail
    await db_session.refresh(step)

    assert step.attempt_count == 2 #makes sure the status FAILED after failing max attempts of times
    assert step.status == "FAILED"
    assert step.error == "fail 2"
    assert step.completed_at is not None

@pytest.mark.asyncio
async def test_append_event(db_session):
    repo = WorkflowRepository(db_session)

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    event = await repo.append_event(
        workflow_id=workflow.id,
        event_type="STEP_STARTED",
        payload={"step_id": "step1"},
        step_id="step1",
    )

    assert event.id is not None
    assert event.workflow_id == workflow.id
    assert event.event_type == "STEP_STARTED"
    assert event.payload == {"step_id": "step1"}
    assert event.step_id == "step1"

@pytest.mark.asyncio
async def test_update_workflow_status_completed_sets_timestamp(db_session):
    repo = WorkflowRepository(db_session)

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    assert workflow.completed_at is None

    await repo.update_workflow_status(workflow, "COMPLETED")

    await db_session.refresh(workflow)

    assert workflow.status == "COMPLETED"
    assert workflow.completed_at is not None

@pytest.mark.asyncio
async def test_update_workflow_status_running_no_timestamp(db_session):
    repo = WorkflowRepository(db_session)

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    await repo.update_workflow_status(workflow, "RUNNING")

    await db_session.refresh(workflow)

    assert workflow.status == "RUNNING"
    assert workflow.completed_at is None

@pytest.mark.asyncio
async def test_process_step_success_real_db(db_session, session_factory):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="A",
        tool_name="notes::list_notes",
        tool_args={},
        status="RUNNING",
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    gateway, executor = build_real_executor()
    worker = WorkflowWorker(repo, executor, session_factory=session_factory)
    try:
        await worker.process_step(step)
    finally:
        await close_gateway(gateway)

    result = await db_session.execute(
        select(WorkflowStep.status).where(WorkflowStep.id == step.id)
    )
    assert result.scalar_one() == "SUCCEEDED"

@pytest.mark.asyncio
async def test_process_step_failure_real_db(db_session, session_factory):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="A",
        tool_name="nonexistent::tool",
        tool_args={},
        status="RUNNING",
        max_attempts=1,
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    gateway, executor = build_real_executor()
    worker = WorkflowWorker(repo, executor, session_factory=session_factory)
    try:
        await worker.process_step(step)
    finally:
        await close_gateway(gateway)

    result = await db_session.execute(
        select(WorkflowStep.status).where(WorkflowStep.id == step.id)
    )
    assert result.scalar_one() == "FAILED"

@pytest.mark.asyncio
async def test_process_workflow_returns_false_when_no_ready_steps():
    repository = AsyncMock()
    executor = AsyncMock()
    repository.claim_ready_steps.return_value=[]
    worker = WorkflowWorker(repository , executor)
    workflow = Workflow(plan = {} , dag={})
    result = await worker.process_workflow(workflow)

    assert result is False
    executor.execute_step.assert_not_awaited()

@pytest.mark.asyncio
async def test_process_workflow_branching_runs_steps_concurrently(db_session, session_factory):
    repo = WorkflowRepository(db_session)

    dag = WorkflowDAG()
    dag.add_node(ToolCallNode(id="A", tool="notes::list_notes", args={}))
    dag.add_node(ToolCallNode(id="B", tool="notes::list_notes", args={}))
    dag.add_node(ToolCallNode(id="C", tool="notes::list_notes", args={}))
    dag.add_edges("A", "B")
    dag.add_edges("A", "C")

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag=dag.dag_to_json())
    workflow = await repo.create_workflow(workflow)
    await repo.create_workflow_steps(workflow.id, dag)

    gateway, executor = build_real_executor()
    worker = WorkflowWorker(repo, executor, session_factory=session_factory)
    try:
        await gateway.list_tools("notes")
        while await worker.process_workflow(workflow):
            pass
        await repo.maybe_complete_workflow(workflow)
    finally:
        await close_gateway(gateway)

    result = await db_session.execute(
        select(WorkflowStep.step_id, WorkflowStep.status).where(
            WorkflowStep.workflow_id == workflow.id
        )
    )
    statuses = {row.step_id: row.status for row in result}
    assert statuses == {"A": "SUCCEEDED", "B": "SUCCEEDED", "C": "SUCCEEDED"}

    await db_session.refresh(workflow)
    assert workflow.status == "COMPLETED"

@pytest.mark.asyncio
async def test_burst_execute_exits_immediately_when_no_active_workflows():
    repository = AsyncMock()
    executor = AsyncMock()

    repository.get_active_workflows.return_value = [] #zero active workflows hence when called  burst_execute immediate break 

    worker = WorkflowWorker(repository, executor)

    await worker.burst_execute(timeout_seconds=5)

    repository.get_active_workflows.assert_awaited_once()


@pytest.mark.asyncio
async def test_burst_execute_processes_active_workflow_once_then_stops():
    repository = AsyncMock()
    executor = AsyncMock()

    workflow = Workflow(plan={}, dag={})

    repository.get_active_workflows.return_value = [workflow] #this time one active workflow

    worker = WorkflowWorker(repository, executor)
    worker.process_workflow = AsyncMock(return_value=False)

    await worker.burst_execute(timeout_seconds=5)

    worker.process_workflow.assert_awaited_once_with(workflow)

def test_step_execution_result_error_type():
    result = StepExecutionResult(
        success=False,
        error="Connection timeout",
        error_type=ErrorType.TRANSIENT,
    )

    assert result.success is False
    assert result.error == "Connection timeout"
    assert result.error_type == ErrorType.TRANSIENT

@pytest.mark.asyncio
async def test_mark_step_failed_sets_retry_information(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)
    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        max_attempts=3,
    )

    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)
    await repo.mark_step_failed(
        step,
        error="connection timeout",
        error_type=ErrorType.TRANSIENT,
    )
    await db_session.refresh(step)

    assert step.attempt_count == 1
    assert step.status == "PENDING"
    assert step.error == "connection timeout"
    assert step.error_type == "TRANSIENT"
    assert step.retry_after is not None
    assert step.claimed_at is None

@pytest.mark.asyncio
async def test_mark_step_success_clears_retry_information(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)
    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        retry_after=datetime.now(tz=timezone.utc),
        error_type="TRANSIENT",
        claimed_at=datetime.now(tz=timezone.utc),
    )
    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    await repo.mark_step_success(
        step,
        output={"branch": "feature/test"},
    )
    await db_session.refresh(step)

    assert step.status == "SUCCEEDED"
    assert step.retry_after is None
    assert step.error_type is None
    assert step.claimed_at is None
@pytest.mark.asyncio
async def test_dead_letter_step_defaults(db_session):
    dead_step = DeadLetterStep(
        original_step_id = uuid4(),
        workflow_id=uuid4(),
        tool_name="github::create_branch",
        final_error="tool not found"
    )
    db_session.add(dead_step)
    await db_session.commit()
    await db_session.refresh(dead_step)
    assert dead_step.tool_name == "github::create_branch"
    assert dead_step.final_error == "tool not found"
    assert dead_step.all_attempts == {}
    assert dead_step.created_at is not None

@pytest.mark.asyncio
async def test_mark_step_failed_adds_to_dead_letter_queue(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        max_attempts=1,
    )

    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    await repo.mark_step_failed(
        step,
        error="tool crashed",
        error_type=ErrorType.PERMANENT,
    )
    result = await db_session.execute(
        select(DeadLetterStep).where(
            DeadLetterStep.original_step_id == step.id
        )
    )

    dead_step = result.scalar_one_or_none()

    assert dead_step is not None
    assert dead_step.original_step_id == step.id
    assert dead_step.workflow_id == workflow.id
    assert dead_step.tool_name == "github::create_branch"
    assert dead_step.final_error == "tool crashed"
    assert dead_step.all_attempts["attempt_count"] == 1
    assert dead_step.all_attempts["max_attempts"] == 1

@pytest.mark.asyncio
async def test_mark_step_failed_does_not_add_to_dead_letter_queue_before_max_attempts(db_session):
    repo = WorkflowRepository(db_session)
    workflow = Workflow(user_id=str(uuid4()), plan={}, dag={})
    workflow = await repo.create_workflow(workflow)

    step = WorkflowStep(
        workflow_id=workflow.id,
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
        max_attempts=3,
    )

    db_session.add(step)
    await db_session.commit()
    await db_session.refresh(step)

    await repo.mark_step_failed(
        step,
        error="temporary timeout",
        error_type=ErrorType.TRANSIENT,
    )
    result = await db_session.execute(
        select(DeadLetterStep).where(
            DeadLetterStep.original_step_id == step.id
        )
    )

    dead_step = result.scalar_one_or_none()
    assert dead_step is None

@pytest.mark.asyncio
async def test_claim_ready_steps_claims_ready_step(db_session):
    repo = WorkflowRepository(db_session)

    dag = WorkflowDAG()
    dag.add_node(ToolCallNode(id="A", tool="notes::list_notes", args={}))

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag=dag.dag_to_json())
    workflow = await repo.create_workflow(workflow)
    steps = await repo.create_workflow_steps(workflow.id, dag)

    assert steps[0].retry_after is None

    claimed = await repo.claim_ready_steps(workflow)

    assert len(claimed) == 1
    assert claimed[0].step_id == "A"
    assert claimed[0].status == "RUNNING"
    assert claimed[0].claimed_at is not None

@pytest.mark.asyncio
async def test_claim_ready_steps_skips_future_retry(db_session):
    repo = WorkflowRepository(db_session)

    dag = WorkflowDAG()
    dag.add_node(ToolCallNode(id="A", tool="notes::list_notes", args={}))

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag=dag.dag_to_json())
    workflow = await repo.create_workflow(workflow)
    steps = await repo.create_workflow_steps(workflow.id, dag)

    steps[0].retry_after = datetime.now(timezone.utc) + timedelta(hours=1)
    await db_session.commit()

    claimed = await repo.claim_ready_steps(workflow)

    assert claimed == []

    await db_session.refresh(steps[0])
    assert steps[0].status == "PENDING"
    assert steps[0].claimed_at is None

@pytest.mark.asyncio
async def test_claim_ready_steps_dependency_and_retry(db_session):
    repo = WorkflowRepository(db_session)

    dag = WorkflowDAG()
    dag.add_node(ToolCallNode(id="A", tool="notes::list_notes", args={}))
    dag.add_node(ToolCallNode(id="B", tool="notes::list_notes", args={}))
    dag.add_edges("A", "B")

    workflow = Workflow(user_id=str(uuid4()), plan={}, dag=dag.dag_to_json())
    workflow = await repo.create_workflow(workflow)
    steps = await repo.create_workflow_steps(workflow.id, dag)

    steps_by_id = {step.step_id: step for step in steps}
    steps_by_id["A"].status = "SUCCEEDED"
    steps_by_id["B"].retry_after = None
    await db_session.commit()

    claimed = await repo.claim_ready_steps(workflow)

    assert len(claimed) == 1
    assert claimed[0].step_id == "B"
    assert claimed[0].status == "RUNNING"
    assert claimed[0].claimed_at is not None

@pytest.mark.asyncio
async def test_process_step_logs_started_event():
    repository = AsyncMock()
    executor = AsyncMock()
    executor.execute_step.return_value = StepExecutionResult(
        success=True,
        output={},
    )
    worker = WorkflowWorker(repository, executor)
    step = WorkflowStep(
        workflow_id=uuid4(),
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
    )
    await worker.process_step(step)
    repository.append_event.assert_any_await(
        workflow_id=step.workflow_id,
        step_id="step1",
        event_type="STEP_STARTED",
        payload={
            "tool": "github::create_branch",
        },
    )

@pytest.mark.asyncio
async def test_process_step_logs_success_event():
    repository = AsyncMock()
    executor = AsyncMock()

    executor.execute_step.return_value = StepExecutionResult(
        success=True,
        output={"branch": "feature/login"},
    )

    worker = WorkflowWorker(repository, executor)

    step = WorkflowStep(
        workflow_id=uuid4(),
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
    )

    await worker.process_step(step)

    repository.append_event.assert_any_await(
        workflow_id=step.workflow_id,
        step_id="step1",
        event_type="STEP_SUCCEEDED",
        payload={
            "output": {"branch": "feature/login"},
        },
    )

@pytest.mark.asyncio
async def test_process_step_logs_failed_event():
    repository = AsyncMock()
    executor = AsyncMock()
    executor.execute_step.return_value = StepExecutionResult(
        success=False,
        error="network timeout",
        error_type=ErrorType.TRANSIENT,
    )
    worker = WorkflowWorker(repository, executor)
    step = WorkflowStep(
        workflow_id=uuid4(),
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
    )
    await worker.process_step(step)
    repository.append_event.assert_any_await(
        workflow_id=step.workflow_id,
        step_id="step1",
        event_type="STEP_FAILED",
        payload={
            "error": "network timeout",
            "error_type": "TRANSIENT",
        },
    )

@pytest.mark.asyncio
async def test_process_step_logs_retry_scheduled_event():
    repository = AsyncMock()
    executor = AsyncMock()
    executor.execute_step.return_value = StepExecutionResult(
        success=False,
        error="temporary network error",
        error_type=ErrorType.TRANSIENT,
    )
    step = WorkflowStep(
        workflow_id=uuid4(),
        step_id="step1",
        tool_name="github::create_branch",
        tool_args={},
    )
    async def mock_mark_step_failed(step, error, error_type):
        step.status = "PENDING"
        step.attempt_count = 1
        step.retry_after = datetime.now(timezone.utc) + timedelta(seconds=10)

    repository.mark_step_failed.side_effect = mock_mark_step_failed
    worker = WorkflowWorker(repository, executor)
    await worker.process_step(step)
    repository.append_event.assert_any_await(
        workflow_id=step.workflow_id,
        step_id="step1",
        event_type="STEP_RETRY_SCHEDULED",
        payload={
            "retry_after": step.retry_after.isoformat(),
            "attempt": 1,
        },
    )