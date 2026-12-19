from pydantic import BaseModel, Field, field_validator

from packages.gateway_core.references import Arguments, references


class PlanStep(BaseModel):
    id: str = Field(
        min_length=1,
        max_length=100,
        pattern=r"\S",
        description="Unique stable identifier for this step",
    )
    tool: str = Field(min_length=1, description="Fully qualified tool name to invoke")
    args: Arguments = Field(default_factory=dict)
    depends_on: list[str] = Field(
        default_factory=list,
        description="IDs of steps that must complete before this one",
    )

    @field_validator("args")
    @classmethod
    def validate_template(cls, value: Arguments) -> Arguments:
        references(value)
        return value


class WorkflowPlan(BaseModel):
    steps: list[PlanStep] = Field(description="Ordered collection of workflow steps")
