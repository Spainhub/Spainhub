"""Себестоимость по артикулу продавца: nm_id необязателен (ручной ввод по артикулу), уникальность записей по артикулу.

Revision ID: 0013
Revises: 0012
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("product_costs", "nm_id", nullable=True)
    op.execute("CREATE UNIQUE INDEX uq_product_costs_article ON product_costs (organization_id, marketplace, vendor_code, currency, valid_from) WHERE nm_id IS NULL")
    op.execute("CREATE INDEX ix_product_costs_vendor ON product_costs (organization_id, marketplace, vendor_code)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_product_costs_vendor")
    op.execute("DROP INDEX IF EXISTS uq_product_costs_article")
    op.execute("DELETE FROM product_costs WHERE nm_id IS NULL")
    op.alter_column("product_costs", "nm_id", nullable=False)
