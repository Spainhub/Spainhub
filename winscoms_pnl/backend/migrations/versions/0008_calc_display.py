"""Расчёты: параметры отображения строк (стиль, отступ, знаки, единицы, дашборд, диаграмма) и снимок их в журнале версий.

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    t = "calculation_fields"
    op.add_column(t, sa.Column("row_style", sa.String(16), nullable=False, server_default="normal"))
    op.add_column(t, sa.Column("level", sa.Integer, nullable=False, server_default="0"))
    op.add_column(t, sa.Column("decimals", sa.Integer))
    op.add_column(t, sa.Column("unit", sa.String(16)))
    op.add_column(t, sa.Column("negative_style", sa.String(12), nullable=False, server_default="red"))
    op.add_column(t, sa.Column("show_total", sa.Boolean, nullable=False, server_default=sa.text("true")))
    op.add_column(t, sa.Column("description", sa.Text))
    op.add_column(t, sa.Column("color", sa.String(7)))
    op.add_column(t, sa.Column("on_dashboard", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.add_column(t, sa.Column("in_chart", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.create_check_constraint("ck_calculation_fields_row_style_valid", t, "row_style in ('normal','subtotal','header','memo')")
    op.create_check_constraint("ck_calculation_fields_negative_style_valid", t, "negative_style in ('red','parens','plain')")
    op.create_check_constraint("ck_calculation_fields_level_valid", t, "level between 0 and 3")
    op.create_check_constraint("ck_calculation_fields_decimals_valid", t, "decimals is null or decimals between 0 and 6")
    op.add_column("calculation_field_versions", sa.Column("display", postgresql.JSONB))


def downgrade() -> None:
    op.drop_column("calculation_field_versions", "display")
    t = "calculation_fields"
    for c in ("decimals_valid", "level_valid", "negative_style_valid", "row_style_valid"):
        op.drop_constraint(f"ck_calculation_fields_{c}", t, type_="check")
    for c in ("in_chart", "on_dashboard", "color", "description", "show_total", "negative_style", "unit", "decimals", "level", "row_style"):
        op.drop_column(t, c)
