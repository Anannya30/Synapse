from datetime import datetime, timezone
import uuid
import sqlalchemy as sa
from uuid import uuid4
from sqlalchemy import DateTime , String , ForeignKey , Integer , Text
from sqlalchemy.dialects.postgresql import JSONB , UUID
from sqlalchemy.orm import Mapped , mapped_column , relationship
from packages.runtime.database import Base
from packages.gateway_core.references import Arguments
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

    tool_args: Mapped[Arguments | None] = mapped_column(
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


class UserIntegration(Base):
    __tablename__ = "user_integrations"
    __table_args__ = (
        sa.CheckConstraint(
            "user_id ~ '[^[:space:]]'", name="ck_user_integrations_owner"
        ),
        sa.CheckConstraint("provider = 'github'", name="ck_user_integrations_provider"),
        sa.CheckConstraint(
            "status IN ('pending','active','disconnected','error')",
            name="ck_user_integrations_status",
        ),
        sa.CheckConstraint(
            'provider_metadata IN (\'{}\'::jsonb, \'{"account_type": "User"}\'::jsonb, \'{"account_type": "Organization"}\'::jsonb)',
            name="ck_user_integrations_metadata",
        ),
        sa.UniqueConstraint(
            "user_id", "provider", name="uq_user_integrations_owner_provider"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(sa.Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[str] = mapped_column(sa.String(200))
    provider: Mapped[str] = mapped_column(sa.String(40))
    provider_username: Mapped[str | None] = mapped_column(sa.String(255))
    provider_account_id: Mapped[str | None] = mapped_column(sa.String(255))
    installation_id: Mapped[str | None] = mapped_column(sa.String(255))
    status: Mapped[str] = mapped_column(sa.String(20), server_default="pending")
    provider_metadata: Mapped[dict[str, str]] = mapped_column(
        JSONB, server_default=sa.text("'{}'::jsonb"), default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.clock_timestamp(),
    )
    connected_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    disconnected_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))


class GitHubAttempt(Base):
    """One current attempt per owner. Rotating the digest supersedes old links."""

    __tablename__ = "github_authorization_attempts"
    __table_args__ = (
        sa.CheckConstraint("provider = 'github'", name="ck_github_attempt_provider"),
        sa.ForeignKeyConstraint(
            ["user_id", "provider"],
            ["user_integrations.user_id", "user_integrations.provider"],
            ondelete="CASCADE",
        ),
    )
    user_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    browser_hash: Mapped[str] = mapped_column(String(64))
    stage: Mapped[str] = mapped_column(String(12))
    installation_id: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GitHubGrant(Base):
    __tablename__ = "github_user_grants"

    integration_id: Mapped[uuid.UUID] = mapped_column(
        sa.Uuid(),
        ForeignKey("user_integrations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    generation: Mapped[uuid.UUID] = mapped_column(sa.Uuid())
    sealed: Mapped[bytes] = mapped_column(sa.LargeBinary())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    refresh_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    __tablename__="approvals"
    __table_args__=(sa.UniqueConstraint("workflow_id","step_id"),sa.Index("ix_approval_owner","owner","created_at"))
    id:Mapped[uuid.UUID]=mapped_column(sa.Uuid(),primary_key=True,nullable=False)
    workflow_id:Mapped[uuid.UUID]=mapped_column(sa.Uuid(),sa.ForeignKey("workflows.id",ondelete="CASCADE"),nullable=False)
    step_pk:Mapped[uuid.UUID]=mapped_column(sa.Uuid(),sa.ForeignKey("workflow_steps.id",ondelete="CASCADE"),unique=True,nullable=False)
    step_id:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    owner:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    integration:Mapped[uuid.UUID]=mapped_column(sa.Uuid(),nullable=False)
    generation:Mapped[uuid.UUID]=mapped_column(sa.Uuid(),nullable=False)
    installation:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    tool:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    repository:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    arguments:Mapped[dict]=mapped_column(JSONB(),nullable=False)
    digest:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    binding:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    status:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    execution:Mapped[str]=mapped_column(sa.Text(),nullable=False)
    created_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(sa.DateTime(timezone=True),nullable=False)
    decided_at:Mapped[datetime | None]=mapped_column(sa.DateTime(timezone=True),nullable=True)
    started_at:Mapped[datetime | None]=mapped_column(sa.DateTime(timezone=True),nullable=True)
    actor:Mapped[str | None]=mapped_column(sa.Text(),nullable=True)
    reason:Mapped[str | None]=mapped_column(sa.Text(),nullable=True)
