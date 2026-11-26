"""Несколько маркетплейсов: Client-Id аккаунта (Ozon) и маркетплейс в себестоимости.

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("seller_accounts", sa.Column("client_id", sa.String(64)))
    # себестоимость: nmId (WB) и SKU (Ozon) — разные пространства идентификаторов
    op.add_column("product_costs", sa.Column("marketplace", sa.String(32), nullable=False, server_default="wildberries"))
    op.drop_index("uq_product_costs_nm_from", table_name="product_costs")
    op.create_index(
        "uq_product_costs_mp_nm_from", "product_costs",
        ["organization_id", "marketplace", "nm_id", "currency", "valid_from"], unique=True,
    )
    op.create_index("ix_seller_accounts_org_marketplace", "seller_accounts", ["organization_id", "marketplace"])


def downgrade() -> None:
    op.drop_index("ix_seller_accounts_org_marketplace", table_name="seller_accounts")
    op.drop_index("uq_product_costs_mp_nm_from", table_name="product_costs")
    op.create_index("uq_product_costs_nm_from", "product_costs", ["organization_id", "nm_id", "currency", "valid_from"], unique=True)
    op.drop_column("product_costs", "marketplace")
    op.drop_column("seller_accounts", "client_id")
