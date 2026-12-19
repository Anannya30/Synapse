from dataclasses import dataclass

from packages.gateway_core.gateway import MCPGateway
from packages.gateway_core.references import ReferenceErrorCode
from packages.runtime.context_resolver import Loader, check_data, resolve_arguments
from packages.runtime.errors import ErrorType, classify_error
from packages.runtime.models import WorkflowStep


@dataclass(slots=True)
class StepExecutionResult:
    success: bool
    output: dict | None = None
    error: str | None = None
    error_type: ErrorType | None = None


class StepExecutor:
    def __init__(self, gateway: MCPGateway):
        self.gateway = gateway

    async def execute_step(
        self, step: WorkflowStep, *, load: Loader | None = None
    ) -> StepExecutionResult:
        if step.tool_name is None:
            return StepExecutionResult(
                False, error="Step has no tool_name set", error_type=ErrorType.PERMANENT
            )
        dynamic = False
        try:
            server_name, tool = step.tool_name.split("::", maxsplit=1)
            schema = await self.gateway.get_tool_schema(server_name, tool)
            if schema is None:
                return StepExecutionResult(
                    False,
                    error="Tool schema unavailable",
                    error_type=ErrorType.PERMANENT,
                )

            async def upstream(ids: set[str]) -> dict:
                nonlocal dynamic
                dynamic = True
                if load is None:
                    raise ReferenceErrorCode("context.unavailable_output")
                return await load(ids)

            args = await resolve_arguments(step.tool_args or {}, schema, upstream)
            result = await self.gateway.call_tool(server_name, tool, args)
            if getattr(result, "isError", False):
                message = "\n".join(
                    getattr(block, "text", "") or "" for block in result.content
                )
                category = classify_error(RuntimeError(message))
                if category != ErrorType.TRANSIENT:
                    category = ErrorType.PERMANENT
                return StepExecutionResult(
                    False, error="Tool reported an error", error_type=category
                )
            output = (
                result.model_dump(mode="json")
                if hasattr(result, "model_dump")
                else result
            )
            check_data(output)
            return StepExecutionResult(True, output=output)
        except ReferenceErrorCode as exc:
            return StepExecutionResult(
                False, error=str(exc), error_type=ErrorType.PERMANENT
            )
        except Exception as exc:
            category = classify_error(exc)
            message = "Dynamic tool execution failed" if dynamic else str(exc)
            try:
                check_data(message)
            except ReferenceErrorCode:
                message = "Tool execution failed"
            return StepExecutionResult(False, error=message, error_type=category)
