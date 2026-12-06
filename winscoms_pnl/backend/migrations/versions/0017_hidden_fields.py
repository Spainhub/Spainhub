"""Служебные поля (hidden): считаются и доступны по {код}, но не показываются в отчётах и диаграммах.

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calculation_fields", sa.Column("hidden", sa.Boolean(), server_default=sa.text("false"), nullable=False))


def downgrade() -> None:
    op.drop_column("calculation_fields", "hidden")
