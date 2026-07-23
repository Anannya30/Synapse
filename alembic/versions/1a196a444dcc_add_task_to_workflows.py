"""add task to workflows

Revision ID: 1a196a444dcc
Revises: 101c9fea9907
Create Date: 2026-07-24 00:15:15.408696

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '1a196a444dcc'
down_revision: Union[str, Sequence[str], None] = '101c9fea9907'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'workflows',
        sa.Column('task', sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('workflows', 'task')
