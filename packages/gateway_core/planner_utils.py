from packages.gateway_core.planner_models import WorkflowPlan 

# return JSOn schema for workflowplan , this schema is then provided to the LLM so it produces structured output matching our planning models
def get_workflow_plan_schema() -> dict:
    return WorkflowPlan.model_json_schema()