"""Участники: должность и список доступных разделов.

Revision ID: 0026
Revises: 0025
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("memberships", sa.Column("position", sa.String(20), nullable=True))
    op.add_column("memberships", sa.Column("sections", postgresql.JSONB, nullable=True))     # NULL — все разделы


def downgrade() -> None:
    op.drop_column("memberships", "sections")
    op.drop_column("memberships", "position")
