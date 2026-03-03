"""add_message_sources

Revision ID: 8678c48d9ff2
Revises: aa7e14e24833
Create Date: 2026-03-02 13:30:31.111628

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8678c48d9ff2'
down_revision: Union[str, Sequence[str], None] = 'aa7e14e24833'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
