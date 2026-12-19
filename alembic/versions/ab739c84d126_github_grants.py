"""Owner-bound, encrypted expiring GitHub App grants."""

import sqlalchemy as sa

from alembic import op

revision = "ab739c84d126"
down_revision = "d74a361e982f"


def upgrade() -> None:
    op.create_table(
        "github_user_grants",
        sa.Column(
            "integration_id",
            sa.Uuid(),
            sa.ForeignKey("user_integrations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("refresh_until", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("github_user_grants")
