"""add_raw_content_to_documents

Revision ID: aa7e14e24833
Revises: a5b406cf546e
Create Date: 2026-03-02

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "aa7e14e24833"
down_revision: Union[str, None] = "a5b406cf546e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("raw_content", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "raw_content")
