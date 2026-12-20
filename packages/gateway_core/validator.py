from jsonschema import validate
from .file_output import FILE_TOOL, FILE_PATH

from packages.gateway_core.planner_models import WorkflowPlan
from packages.gateway_core.references import ReferenceErrorCode, output_references


def validate_tool_args(schema: dict, args: dict):
    validate(instance=args, schema=schema)


class PlanningError(Exception):
    pass


class PlanValidator:
    def validate_tools(self, plan: WorkflowPlan, available_tools: list[dict]) -> None:
        valid_tools = {tool["name"] for tool in available_tools}

        for step in plan.steps:
            if step.tool not in valid_tools:
                raise PlanningError(f"Unknown tool : {step.tool}")

    def validate_dependencies(
        self, plan: WorkflowPlan, tools: list[dict] | None = None
    ) -> None:
        schemas = {t["name"]: t.get("output_schema") for t in tools or []}
        described = {t["name"] for t in tools or [] if "output_schema" in t}
        producers = {s.id: s.tool for s in plan.steps}
        step_ids = {step.id for step in plan.steps}
        if len(step_ids) != len(plan.steps):
            raise PlanningError("Duplicate step identifier")
        seen: set[str] = set()
        for step in plan.steps:
            for dependency in step.depends_on:
                if dependency not in step_ids:
                    raise PlanningError(
                        f"Unknown dependency '{dependency}' in step '{step.id}'."
                    )
            try:
                refs = output_references(step.args)
            except ReferenceErrorCode as exc:
                raise PlanningError(str(exc)) from None
            for ref in refs:
                source = ref.step_id
                if source == step.id:
                    raise PlanningError("Self-reference is forbidden")
                if source not in step_ids:
                    raise PlanningError("Unknown output reference")
                if source not in step.depends_on:
                    raise PlanningError("Output references require a direct dependency")
                if source not in seen:
                    raise PlanningError(
                        "Referenced producers must appear before consumers"
                    )
                producer = producers[source]
                schema = schemas.get(producer)
                if producer == FILE_TOOL and ref.path and ref.path != FILE_PATH:
                    raise PlanningError(
                        'Use ["structuredContent","fileText"] for GitHub file text.'
                    )
                if (
                    producer != FILE_TOOL
                    and producer in described
                    and len(ref.path) > 1
                    and ref.path[0] == "structuredContent"
                ):
                    fields = (schema or {}).get("properties", {})
                    if not schema or (fields and ref.path[1] not in fields):
                        raise PlanningError(
                            "Use a declared output field of the referenced producer."
                        )
                if (
                    schema
                    and ref.path
                    and ref.path[0]
                    not in {"structuredContent", "content", "isError", "_meta"}
                ):
                    raise PlanningError("Use a declared MCP output path.")
            seen.add(step.id)

    def validate_no_cycles(
        self, plan: WorkflowPlan
    ) -> None:  # Raise PlanningError if there is a cycle in step dependencies.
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

    def validate(self, plan: WorkflowPlan, available_tools: list[dict]) -> None:
        self.validate_tools(plan, available_tools)
        self.validate_dependencies(plan, available_tools)
        self.validate_no_cycles(plan)
