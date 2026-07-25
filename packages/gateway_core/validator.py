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
                        f"Unknown dependency '{dependency}' in step '{step.id}'."
                    )
                
    def validate_no_cycles(self, plan: WorkflowPlan) -> None: #Raise PlanningError if there is a cycle in step dependencies.
        graph = {step.id: step.depends_on for step in plan.steps}
        visited = set()
        visiting = set()

        def dfs(node):
            if node in visiting:
                raise PlanningError(f"Circular dependency detected at '{node}'.")
            if node in visited:
                return
            visiting.add(node)

            for dependency in graph.get(node, []):
                dfs(dependency)

            visiting.remove(node)
            visited.add(node)

        for node in graph:
            dfs(node)

    def validate(self , plan:WorkflowPlan , available_tools : list[dict]): #creting one public method which calls all the individual validating methods
        self.validate_tools(plan , available_tools)
        self.validate_dependencies(plan)
        self.validate_no_cycles(plan)