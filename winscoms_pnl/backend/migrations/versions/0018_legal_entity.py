"""Юрлицо магазина (seller_accounts.legal_entity): группировка и фильтр отчётов по юрлицам.

Revision ID: 0018
Revises: 0017
"""
import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("seller_accounts", sa.Column("legal_entity", sa.String(200), nullable=True))


def downgrade() -> None:
    op.drop_column("seller_accounts", "legal_entity")
