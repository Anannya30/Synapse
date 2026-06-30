from packages.gateway_core.planner_models import PlanStep , WorkflowPlan
import pytest
from pydantic import ValidationError

def test_create_plan_step():
    step = PlanStep(
        id = "s1",
        tool = "filesystem::read_file",
        args = {"path" : "notes.txt"},
        depends_on=[],
    )

    assert step.id == "s1"
    assert step.tool == "filesystem::read_file"
    assert step.args == {"path" : "notes.txt"}
    assert step.depends_on == []

def test_create_workflow_plan():
    step = PlanStep(
        id="s1",
        tool="filesystem::read_file",
        args={"path": "notes.txt"},
    )

    plan = WorkflowPlan(steps=[step])

    assert len(plan.steps) == 1
    assert plan.steps[0].id == "s1"

def test_default_values():
    step = PlanStep(
        id="s1",
        tool="filesystem::read_file",
    )

    assert step.args == {}
    assert step.depends_on == []

def test_empty_tool_name():
    with pytest.raises(ValidationError):
        PlanStep(
            id="s1",
            tool="",
        )

def test_empty_step_id():
    with pytest.raises(ValidationError):
        PlanStep(
            id="",
            tool="filesystem::read_file",
        )