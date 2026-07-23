from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import DateTime , String , ForeignKey , Integer , Text
from sqlalchemy.dialects.postgresql import JSONB , UUID
from sqlalchemy.orm import Mapped , mapped_column , relationship
from packages.runtime.database import Base
from sqlalchemy import BigInteger

class Workflow(Base):
    __tablename__ = "workflows"

    id:Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    user_id: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    status : Mapped[str] = mapped_column(
        String(20),
        default="PENDING",
        nullable=False,
    )

    plan:Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    dag : Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )

    context: Mapped[dict] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    steps: Mapped[list["WorkflowStep"]] = relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
    )

    events: Mapped[list["WorkflowEvent"]] = relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
    )

    task : Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

class WorkflowStep(Base):
    __tablename__ = "workflow_steps"

    id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    workflow_id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workflows.id"),
        nullable=False,
    )

    step_id: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    tool_name: Mapped[str | None] = mapped_column(
        String(200),
    )

    tool_args: Mapped[dict | None] = mapped_column(
        JSONB,
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="PENDING",
        nullable=False,
    )

    output: Mapped[dict | None] = mapped_column(
        JSONB,
    )

    error: Mapped[str | None] = mapped_column(
        Text,
    )

    attempt_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=3,
        nullable=False,
    )

    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

    workflow: Mapped["Workflow"] = relationship(
        back_populates="steps"
    )

    retry_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    error_type: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )

class WorkflowEvent(Base):
    __tablename__ = "workflow_events"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )

    workflow_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflows.id"),
        nullable=False,
    )

    step_id: Mapped[str | None] = mapped_column(
        String(100),
    )

    event_type: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    payload: Mapped[dict] = mapped_column(
        JSONB,
        default=dict,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )

    workflow: Mapped["Workflow"] = relationship(
        back_populates="events"
    )

class DeadLetterStep(Base):
    __tablename__ = "dead_letter_steps"

    id: Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    
    original_step_id : Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    workflow_id : Mapped[UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )

    tool_name : Mapped[str | None] = mapped_column(
        String(200)
    )

    final_error: Mapped[str | None] = mapped_column(
        Text
    )

    all_attempts:Mapped[dict] = mapped_column(
        JSONB,
        default=dict,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda:datetime.now(timezone.utc),
    )
