from packages.gateway_core.planner_models import PlanStep , WorkflowPlan
import pytest
from pydantic import ValidationError
from packages.gateway_core.planner_utils import get_workflow_plan_schema
from packages.gateway_core.planner_utils import tool_to_compact_repr
from packages.gateway_core.planner_utils import build_planner_prompt, plan_to_dot
from packages.gateway_core.planner import Planner
from packages.gateway_core.validator import PlanValidator, PlanningError

#testing plan creation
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

#testing dictionary formation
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

sample_tool = {
    "name": "filesystem::read_file",
    "description": "Reads a text file.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string"
            },
            "encoding": {
                "type": "string"
            }
        },
        "required": ["path"]
    }
}
#testing the function compact_repr_basic
def test_tool_to_compact_repr_basic():
    compact = tool_to_compact_repr(sample_tool)

    assert "Tool: filesystem::read_file" in compact
    assert "Description: Reads a text file." in compact
    assert "Parameters:" in compact
    assert "- path (string)" in compact
    assert "- encoding (string)" in compact
    assert "- path (string) [required]" in compact
    assert "- encoding (string) [required]" not in compact

def test_missing_description():
    tool = {
        "name": "filesystem::ping",
        "input_schema": {
            "properties": {},
            "required": []
        }
    }

    compact = tool_to_compact_repr(tool)
    assert "No description available." in compact

def test_no_required_parameters():
    tool = {
        "name": "filesystem::list",
        "description": "Lists files.",
        "input_schema": {
            "properties": {
                "path": {
                    "type": "string"
                }
            }
        }
    }

    compact = tool_to_compact_repr(tool)

    assert "- path (string)" in compact
    assert "[required]" not in compact

def test_tool_with_no_parameters():
    tool = {
        "name": "system::health_check",
        "description": "Checks system health.",
        "input_schema": {
            "properties": {},
            "required": []
        }
    }

    compact = tool_to_compact_repr(tool)
    assert "Parameters:" in compact

def test_prompt_contains_task():
    prompt = build_planner_prompt(
        task = "Read notes.txt",
        tools = [sample_tool],
    )
    assert "Read notes.txt" in prompt
    assert "filesystem::read_file" in prompt
    assert "Reads a text file" in prompt
    assert '"steps"' in prompt
    assert "Only use the provided tools." in prompt

def test_planner_build_prompt():
    planner = Planner()

    prompt = planner.build_prompt(
        task="Read notes.txt",
        tools=[sample_tool],
    )

    assert "Read notes.txt" in prompt
    assert "filesystem::read_file" in prompt

#validating tools
def test_validate_tools_success():
    validator = PlanValidator()

    plan = WorkflowPlan(
        steps = [
            PlanStep(
                id = "s1",
                tool = "filesystem::read_file",
                args = {},
            )
        ]
    )

    tools = [
        {
            "name" : "filesystem::read_file"
        }
    ]
    validator.validate_tools(plan , tools)

def test_validate_tools_failure():
    validator = PlanValidator()
    plan = WorkflowPlan(
        steps = [
            PlanStep(
                id = "s1",
                tool = "github::create_branch",
                args = {},
            )
        ]
    )
    tools = [
        {
            "name": "filesystem::read_file"
        }
    ]

    with pytest.raises(PlanningError):
        validator.validate_tools(plan, tools)

#testing dependencies
def test_validate_dependencies():
    validator = PlanValidator()
    plan = WorkflowPlan(
        steps=[
            PlanStep(
                id="s1",
                tool="filesystem::read_file",
                args={}
            ),
            PlanStep(
                id="s2",
                tool="filesystem::write_file",
                args={},
                depends_on=["s1"]
            )
        ]
    )

    validator.validate_dependencies(plan)

def test_invalid_dependency():

    validator = PlanValidator()

    plan = WorkflowPlan(
        steps=[
            PlanStep(
                id="s1",
                tool="filesystem::read_file",
                args={},
                depends_on=["does_not_exist"]
            )
        ]
    )

    with pytest.raises(PlanningError):
        validator.validate_dependencies(plan)

def test_cycle_detection():
    validator = PlanValidator()

    plan = WorkflowPlan(
        steps = [
            PlanStep(
                id = "s1",
                tool = "filesystem::read_file",
                args = {},
                depends_on=["s2"]
                ),
            PlanStep(
                id = "s2",
                tool = "filesystem::write_file",
                args = {},
                depends_on=["s1"]
            )
        ]
    )
    with pytest.raises(PlanningError):
        validator.validate_no_cycles(plan)

#testing graphvz dot generator
def test_plan_to_dot():

    plan = WorkflowPlan(
        steps=[
            PlanStep(
                id="s1",
                tool="filesystem::read_file",
                args={}
            ),
            PlanStep(
                id="s2",
                tool="filesystem::write_file",
                args={},
                depends_on=["s1"]
            )
        ]
    )

    dot = plan_to_dot(plan)

    assert "digraph Workflow" in dot
    assert '"s1" -> "s2"' in dot