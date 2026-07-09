import pytest
from packages.runtime.models import Workflow , WorkflowStep , WorkflowEvent
from packages.runtime.repository import WorkflowRepository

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