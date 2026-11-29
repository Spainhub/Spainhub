"""Фильтры отчётов, создаваемые администратором (панель фильтров дашборда и P&L).

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    uuid_t = postgresql.UUID(as_uuid=True)
    op.create_table(
        "report_filters",
        sa.Column("id", uuid_t, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("report", sa.String(32), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("field", sa.String(80), nullable=False),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", uuid_t, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("report", "name", name="uq_report_filters_report_name"),
    )


def downgrade() -> None:
    op.drop_table("report_filters")
