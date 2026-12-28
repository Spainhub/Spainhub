"""Журнал обращений к ИИ-помощнику.

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("user_id", sa.UUID, nullable=True),
        sa.Column("organization_id", sa.UUID, nullable=True),
        sa.Column("feature", sa.String(40), nullable=False),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),          # ok | error
        sa.Column("prompt_chars", sa.Integer, nullable=False, server_default="0"),
        sa.Column("response_chars", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error", sa.String(300), nullable=True),
    )
    op.create_index("ix_ai_calls_created", "ai_calls", ["created_at"])


def downgrade() -> None:
    op.drop_table("ai_calls")
