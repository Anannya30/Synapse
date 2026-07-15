from dataclasses import dataclass 
from packages.gateway_core.gateway import MCPGateway
from packages.runtime.models import WorkflowStep
from packages.runtime.errors import ErrorType, classify_error

@dataclass(slots=True)
class StepExecutionResult: #stores the output success , output error , plain data holder 
    success : bool
    output : dict | None=None
    error : str | None=None
    error_type: ErrorType | None = None

class StepExecutor:
    def __init__(self , gateway : MCPGateway):
        self.gateway = gateway

    async def execute_step(self , step: WorkflowStep) -> StepExecutionResult:
        if step.tool_name is None:
            return StepExecutionResult(
                success=False,
                error="Step has no tool_name set",
                error_type=ErrorType.PERMANENT,
            )
        try:
            server_name, tool = step.tool_name.split("::", maxsplit=1)

            result = await self.gateway.call_tool(
                server_name=server_name,
                tool=tool,
                args = step.tool_args or {}
            )
            return StepExecutionResult(
                success = True,
                output = result,
            )
        except Exception as exc:
            error_type = classify_error(exc)
            return StepExecutionResult(
                success=False,
                error = str(exc),
                error_type=error_type,
            )