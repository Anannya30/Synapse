"""add user_id to workflows

Revision ID: 101c9fea9907
Revises: 3d91b1eba83c
Create Date: 2026-07-22 13:38:58.244312

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '101c9fea9907'
down_revision: Union[str, Sequence[str], None] = '3d91b1eba83c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'workflows',
        sa.Column('user_id', sa.String(length=200), nullable=False),
    )
    op.execute( #fill in existing rows with unkonwn user thus they stay invisible to every logged in user
        "UPDATE workflows SET user_id = 'legacy-unknown' WHERE user_id IS NULL"
    )
    op.alter_column('workflows', 'user_id', nullable=False)



def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('workflows', 'user_id')
