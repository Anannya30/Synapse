from jsonschema import validate
from packages.gateway_core.planner_models import WorkflowPlan

def validate_tool_args(schema : dict , args:dict):
    validate(instance=args , schema = schema)

class PlanningError(Exception): #raised when a workflow plan isinvalid
    pass

class PlanValidator:

    def validate_tools(self , plan:WorkflowPlan , available_tools : list[dict]) ->None:
        valid_tools = {
            tool["name"]
            for tool in available_tools
        }

        for step in plan.steps:
            if step.tool not in valid_tools:
                raise PlanningError(
                    f"Unknown tool : {step.tool}"
                )
            
    def validate_dependencies(self , plan: WorkflowPlan) ->None: #Ensureing every dependency refers to an existing step
        step_ids = {step.id for step in plan.steps}

        for step in plan.steps:
            for dependency in step.depends_on:
                if dependency not in step_ids:
                    raise PlanningError(
                        f"Unkown dependency '{dependency}' in step '{step.id}'."
                    )