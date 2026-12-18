"""Create user-owned integrations."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "8b21db44eb17"
down_revision = "1a196a444dcc"


def upgrade() -> None:
    op.create_table(
        "user_integrations",
        sa.Column("id", sa.Uuid(), nullable=False, primary_key=True),
        sa.Column("user_id", sa.String(200), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_username", sa.String(255), nullable=True),
        sa.Column("provider_account_id", sa.String(255), nullable=True),
        sa.Column("installation_id", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column(
            "provider_metadata",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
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


def downgrade() -> None:
    op.drop_table("user_integrations")
