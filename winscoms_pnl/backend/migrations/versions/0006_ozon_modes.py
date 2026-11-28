"""Ozon: режим загрузки (premium/base), покрытие дней дневным методом, режим задания.

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_POLICY = """
CREATE POLICY {t}_isolation ON {t}
USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
"""


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    uuid_t = postgresql.UUID(as_uuid=True)
    op.add_column("seller_accounts", sa.Column("ozon_mode", sa.String(16)))
    op.add_column("seller_accounts", sa.Column("ozon_mode_checked_at", ts))
    op.add_column("sync_jobs", sa.Column("mode", sa.String(16)))
    op.create_check_constraint("ck_seller_accounts_ozon_mode_valid", "seller_accounts", "ozon_mode is null or ozon_mode in ('premium','base')")
    op.create_table(
        "ozon_loaded_days",
        sa.Column("seller_account_id", uuid_t, sa.ForeignKey("seller_accounts.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("organization_id", uuid_t, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("loaded_at", ts, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ozon_loaded_days_organization_id", "ozon_loaded_days", ["organization_id"])
    op.execute("ALTER TABLE ozon_loaded_days ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ozon_loaded_days FORCE ROW LEVEL SECURITY")
    op.execute(_POLICY.format(t="ozon_loaded_days"))


def downgrade() -> None:
    op.drop_table("ozon_loaded_days")
    op.drop_constraint("ck_seller_accounts_ozon_mode_valid", "seller_accounts", type_="check")
    op.drop_column("sync_jobs", "mode")
    op.drop_column("seller_accounts", "ozon_mode_checked_at")
    op.drop_column("seller_accounts", "ozon_mode")
