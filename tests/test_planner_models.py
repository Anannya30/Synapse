from packages.gateway_core.planner_models import PlanStep , WorkflowPlan
import pytest
from pydantic import ValidationError
from packages.gateway_core.planner_utils import get_workflow_plan_schema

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

def test_schema_is_dictionary():
    schema = get_workflow_plan_schema()
    assert isinstance(schema , dict)

def test_schema_has_steps_properly(): # verifies that workflowplan structure is correct 
    schema = get_workflow_plan_schema()

    assert "properties" in schema
    assert "steps" in schema["properties"]
# pydantic stores nested models under "$defs"
def test_schema_contains_plan_step_definition():
    schema = get_workflow_plan_schema()
    assert "$defs" in schema
    assert "PlanStep" in schema["$defs"]

def test_schema_contains_descriptions():
    schema = get_workflow_plan_schema()
    plan_step = schema["$defs"]["PlanStep"]

    assert "properties" in plan_step

    tool_property = plan_step["properties"]["tool"]

    assert "description" in tool_property
    assert isinstance(tool_property["description"], str)
    assert tool_property["description"] != ""