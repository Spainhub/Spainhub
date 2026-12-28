"""Черновики формул и комментарий к версии.

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid_t = postgresql.UUID(as_uuid=True)
    op.add_column("calculation_field_versions", sa.Column("comment", sa.String(500)))
    op.create_table(
        "calculation_drafts",
        sa.Column("id", uuid_t, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("report", sa.String(32), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("base_version", sa.Integer, nullable=False),            # версия поля, с которой снят черновик
        sa.Column("payload", postgresql.JSONB, nullable=False),            # name, expression, output_type, is_active, display, filters
        sa.Column("comment", sa.String(500)),
        sa.Column("created_by", uuid_t, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("report", "code", name="uq_calculation_drafts_report_code"),
    )


def downgrade() -> None:
    op.drop_table("calculation_drafts")
    op.drop_column("calculation_field_versions", "comment")
