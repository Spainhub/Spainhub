"""Флаг in_dynamics: поле участвует в диаграмме «Динамика» (раньше бралась первая карточка дашборда).

Revision ID: 0016
Revises: 0015
"""
import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calculation_fields", sa.Column("in_dynamics", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.execute("UPDATE calculation_fields SET in_dynamics = true WHERE on_dashboard AND output_type <> 'percent' AND row_style <> 'header'")


def downgrade() -> None:
    op.drop_column("calculation_fields", "in_dynamics")
