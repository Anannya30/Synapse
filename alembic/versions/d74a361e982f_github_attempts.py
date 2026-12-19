"""One rotating, single-use GitHub authorization attempt per integration."""

import sqlalchemy as sa

from alembic import op

revision = "d74a361e982f"
down_revision = "8b21db44eb17"


def upgrade() -> None:
    op.create_table(
        "github_authorization_attempts",
        sa.Column("user_id", sa.String(200), primary_key=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("state_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("browser_hash", sa.String(64), nullable=False),
        sa.Column("stage", sa.String(12), nullable=False),
        sa.Column("installation_id", sa.String(20)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("provider = 'github'", name="ck_github_attempt_provider"),
        sa.ForeignKeyConstraint(
            ["user_id", "provider"],
            ["user_integrations.user_id", "user_integrations.provider"],
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("github_authorization_attempts")
