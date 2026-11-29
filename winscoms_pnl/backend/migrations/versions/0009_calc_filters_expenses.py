"""Расчёты: фильтры строк, флаги комбинированной и круговой диаграмм; расходы: период (день/месяц) и НДС.

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    t = "calculation_fields"
    op.add_column(t, sa.Column("in_combo", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.add_column(t, sa.Column("in_pie", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.add_column(t, sa.Column("filters", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))

    m = "manual_entries"
    op.add_column(m, sa.Column("granularity", sa.String(8), nullable=False, server_default="day"))
    op.add_column(m, sa.Column("vat_included", sa.Boolean))
    op.add_column(m, sa.Column("vat_rate", sa.Numeric(7, 3)))
    op.add_column(m, sa.Column("amount_net", sa.Numeric(20, 6)))
    op.add_column(m, sa.Column("amount_vat", sa.Numeric(20, 6)))
    op.create_check_constraint("ck_manual_entries_granularity_valid", m, "granularity in ('day','month')")


def downgrade() -> None:
    m = "manual_entries"
    op.drop_constraint("ck_manual_entries_granularity_valid", m, type_="check")
    for c in ("amount_vat", "amount_net", "vat_rate", "vat_included", "granularity"):
        op.drop_column(m, c)
    for c in ("filters", "in_pie", "in_combo"):
        op.drop_column("calculation_fields", c)
