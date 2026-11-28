"""Настраиваемые расчёты: определения расчётных полей и журнал версий.

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    uuid_t = postgresql.UUID(as_uuid=True)
    op.create_table(
        "calculation_fields",
        sa.Column("id", uuid_t, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("report", sa.String(32), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("expression", sa.Text, nullable=False),
        sa.Column("output_type", sa.String(16), nullable=False, server_default="number"),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("created_by", uuid_t, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_by", uuid_t, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("report", "code", name="uq_calculation_fields_report_code"),
        sa.CheckConstraint("output_type in ('number','integer','currency','percent')", name="ck_calculation_fields_output_type_valid"),
    )
    op.create_table(
        "calculation_field_versions",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("field_id", uuid_t, nullable=False),
        sa.Column("report", sa.String(32), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("expression", sa.Text, nullable=False),
        sa.Column("output_type", sa.String(16), nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False),
        sa.Column("changed_by", uuid_t, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("changed_at", ts, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_calc_versions_field", "calculation_field_versions", ["field_id", "version"])


def downgrade() -> None:
    op.drop_table("calculation_field_versions")
    op.drop_table("calculation_fields")
