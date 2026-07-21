from packages.gateway_core.planner_models import WorkflowPlan 
import json 

# return JSOn schema for workflowplan , this schema is then provided to the LLM so it produces structured output matching our planning models
def get_workflow_plan_schema() -> dict:
    return WorkflowPlan.model_json_schema()

def tool_to_compact_repr(tool: dict) -> str: #converts tool def into a compact , human readable format for planner prompts
    tool_name = tool["name"]
    description = tool.get("description", "No description available.")
    input_schema = tool.get("input_schema", {})
    properties = input_schema.get("properties", {})
    required = input_schema.get("required", [])

    lines = []

    lines.append(f"Tool: {tool_name}")
    lines.append(f"Description: {description}")
    lines.append("")
    lines.append("Parameters:")
    for parameter_name , parameter_info in properties.items():
        parameter_type = parameter_info.get("type", "unknown")
        
        if parameter_name in required:
            lines.append(f"- {parameter_name} ({parameter_type}) [required]")
        else:
            lines.append(f"- {parameter_name} ({parameter_type})")
    
    return"\n".join(lines)

def build_planner_prompt(task:str , tools : list[dict])->str:
    compact_tools = []

    for tool in tools:
        compact_tools.append(tool_to_compact_repr(tool))

    tool_section = "\n\n".join(compact_tools)

    schema = json.dumps(get_workflow_plan_schema() , indent = 2)

    prompt = f"""
    You are a workflow planning engine.
    Your task is to create a workflow plan.
    Task:
    {task}

    Available Tools:
    {tool_section}

    Output JSON Schema:
    {schema}

    Rules:
    - Only use the provided tools.
    - Do not invent tool names.
    - Every dependency must reference an existing step.
    - If the task requires a capability that none of the available tools provide, return a plan with an empty "steps" list.
    - Do NOT substitute an unrelated tool to fake a capability. For example, do not use a note or file tool to pretend to send a message, make a phone call, search the web, or perform any action the listed tools cannot actually do.
    - Only create steps that use the tools above for their real, described purpose.
    - Return ONLY raw JSON.
    - Do NOT wrap the JSON in markdown.
    - Do NOT use ```json fences.
    - Do NOT include explanations.
    """
    return prompt

def plan_to_dot(plan : WorkflowPlan) ->str:
    lines = [
        "digraph Workflow {"
    ]
    for step in plan.steps:
        lines.append(
            f'   "{step.id}" [label="{step.tool}"];'
        )
    for step in plan.steps:
        for dependency in step.depends_on:
            lines.append(
                f'   "{dependency}" -> "{step.id}";'
            )

    lines.append("}")
    return "\n".join(lines)