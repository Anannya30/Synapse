"""make dead_letter_steps tool_name nullable

Revision ID: 3d91b1eba83c
Revises: 95ada4301910
Create Date: 2026-07-18 13:19:40.579502

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3d91b1eba83c'
down_revision: Union[str, Sequence[str], None] = '95ada4301910'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        'dead_letter_steps',
        'tool_name',
        existing_type=sa.String(length=200),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        'dead_letter_steps',
        'tool_name',
        existing_type=sa.String(length=200),
        nullable=False,
    )
