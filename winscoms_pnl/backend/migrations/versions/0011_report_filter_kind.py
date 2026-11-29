"""Тип фильтра отчёта: select (список значений) | text (поле ввода для поиска).

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("report_filters", sa.Column("kind", sa.String(16), nullable=False, server_default="select"))
    op.create_check_constraint("report_filters_kind_valid", "report_filters", "kind in ('select','text')")


def downgrade() -> None:
    op.drop_constraint("report_filters_kind_valid", "report_filters", type_="check")
    op.drop_column("report_filters", "kind")
