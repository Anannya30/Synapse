from typing import Any
from pydantic import BaseModel , Field

class PlanStep(BaseModel): #single expecutable step in a workflow plan (single node in DAG)
    id : str = Field(
        min_length = 1,
        description = "Unique identifier for this step"
    )

    tool: str = Field(
        min_length = 1,
        description = "fully qualified tool name to invoke"
    )

    args : dict[str , Any] = Field(
        default_factory = dict,
        description = "Arguments passed to the tool"
    )
    depends_on : list[str] = Field(
        default_factory = list,
        description = "IDs of steps that must complete before this one"
    )

class WorkflowPlan(BaseModel): #complete workflow represented as a directed acyclic graph (DAG)
    steps : list[PlanStep] = Field(
        description = "Ordered collection of workflow steps"
    )