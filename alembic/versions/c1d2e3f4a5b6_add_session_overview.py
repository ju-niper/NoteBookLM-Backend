"""add_session_overview

Revision ID: c1d2e3f4a5b6
Revises: 8678c48d9ff2
Create Date: 2026-03-02

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "8678c48d9ff2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("notebook_sessions", sa.Column("summary", sa.Text(), nullable=True))
    op.add_column("notebook_sessions", sa.Column("suggested_questions", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("notebook_sessions", "suggested_questions")
    op.drop_column("notebook_sessions", "summary")
