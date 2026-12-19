"""Дрейф структуры отчётов маркетплейсов: реестр наблюдавшихся полей и псевдонимы переименованных полей.

Revision ID: 0020
Revises: 0019
"""
import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    op.create_table(
        "schema_fields",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("endpoint", sa.String(100), nullable=False),
        sa.Column("field", sa.String(160), nullable=False),
        sa.Column("baseline", sa.Boolean, nullable=False, server_default=sa.text("false")),   # поле было в самой первой загрузке метода
        sa.Column("value_type", sa.String(16)),
        sa.Column("first_seen", ts, nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen", ts, nullable=False, server_default=sa.func.now()),
        sa.Column("seen_count", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("acknowledged_at", ts),
        sa.UniqueConstraint("endpoint", "field", name="uq_schema_fields"),
    )
    op.create_table(
        "field_aliases",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("marketplace", sa.String(32), nullable=False),
        sa.Column("canonical", sa.String(80), nullable=False),     # имя поля, которое читает нормализатор
        sa.Column("alias", sa.String(160), nullable=False),        # новое имя поля у маркетплейса
        sa.Column("created_at", ts, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("marketplace", "alias", name="uq_field_aliases"),
    )


def downgrade() -> None:
    op.drop_table("field_aliases")
    op.drop_table("schema_fields")
