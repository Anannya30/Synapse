from dataclasses import dataclass 
from packages.gateway_core.gateway import MCPGateway
from packages.runtime.models import WorkflowStep
from packages.runtime.errors import ErrorType, classify_error
from packages.gateway_core.validator import validate_tool_args
from jsonschema import ValidationError

def _result_text(result) -> str:
        parts = []
        for block in getattr(result, "content", []) or []:
            text = getattr(block, "text", None)
            if text:
                parts.append(text)
        return "\n".join(parts)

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
            args = step.tool_args or {}

            schema = await self.gateway.get_tool_schema(server_name, tool)
            if schema is None:
                return StepExecutionResult(
                    success=False,
                    error=f"No schema found for tool '{step.tool_name}'; refusing to call.",
                    error_type=ErrorType.PERMANENT,
                )
            validate_tool_args(schema, args)  # raises jsonschema.ValidationError on mismatch
            
            result = await self.gateway.call_tool(server_name,tool,args)
            if getattr(result, "isError", False):
                message = _result_text(result) or "Tool reported an error"
                error_type = classify_error(RuntimeError(message))
                if error_type != ErrorType.TRANSIENT:
                    error_type = ErrorType.PERMANENT
                return StepExecutionResult(
                    success=False,
                    error=message,
                    error_type=error_type,
                )

            return StepExecutionResult(
                success = True,
                output = result,
            )
        except ValidationError as exc:
            return StepExecutionResult(
                success=False,
                error=str(exc),
                error_type = ErrorType.PERMANENT,
            )
        except Exception as exc:
            error_type = classify_error(exc)
            return StepExecutionResult(
                success=False,
                error = str(exc),
                error_type=error_type,
            )