from __future__ import annotations
from enum import Enum
from .references import Arguments
from pydantic import BaseModel, Field

class NodeStatus(str, Enum): #represents the execution state of a workflow node
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

class DAGNode(BaseModel):#base class for all workflow nodes
    id: str = Field(min_length=1)
    depends_on: list[str] = Field(default_factory=list)
    status: NodeStatus = NodeStatus.PENDING

class ToolCallNode(DAGNode):
    tool :str = Field(min_length=1)
    args: Arguments = Field(default_factory=dict)