"""Wire format shared by planning, persisted DAGs and runtime resolution."""

from collections.abc import Callable
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

MAX_DEPTH = 32
MAX_REFERENCES = 128
MAX_PATH = 16
Arguments = Annotated[
    dict[str, Any],
    Field(
        description='JSON arguments. Any value may be {"$ref":{"step_id":"source","path":["field",0]}}.'
    ),
]


class ReferenceErrorCode(ValueError):
    """A permanent, safe-to-report failure with no argument or output values."""


class OutputReference(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    step_id: str = Field(min_length=1, max_length=100, pattern=r"\S")
    path: list[
        Annotated[str, Field(min_length=1, max_length=256)]
        | Annotated[int, Field(ge=0, le=2147483647)]
    ] = Field(default_factory=list, max_length=MAX_PATH)


def map_arguments(
    value: Any, replace: Callable[[OutputReference], Any], depth: int = 0
) -> Any:
    """Walk the template only. A replacement is always terminal data."""
    if depth > MAX_DEPTH:
        raise ReferenceErrorCode("context.depth_limit")
    if isinstance(value, dict):
        if "$ref" in value:
            if len(value) != 1:
                raise ReferenceErrorCode("context.malformed_reference")
            try:
                ref = OutputReference.model_validate(value["$ref"])
            except ValidationError:
                raise ReferenceErrorCode("context.malformed_reference") from None
            return replace(ref)
        return {k: map_arguments(v, replace, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return [map_arguments(v, replace, depth + 1) for v in value]
    return value


def output_references(args: Arguments) -> list[OutputReference]:
    refs: list[OutputReference] = []

    def collect(ref: OutputReference) -> None:
        if len(refs) >= MAX_REFERENCES:
            raise ReferenceErrorCode("context.reference_limit")
        refs.append(ref)

    map_arguments(args, collect)
    return refs


def references(args: Arguments) -> set[str]:
    return {ref.step_id for ref in output_references(args)}
