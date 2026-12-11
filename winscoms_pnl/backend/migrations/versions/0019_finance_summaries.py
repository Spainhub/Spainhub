"""Сводки маркетплейсов для сверки: WB «список отчётов» и Ozon «баланс».

Revision ID: 0019
Revises: 0018
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

_POLICY = """
CREATE POLICY finance_summaries_isolation ON finance_summaries
USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
"""


def upgrade() -> None:
    u = postgresql.UUID(as_uuid=True)
    op.create_table(
        "finance_summaries",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("organization_id", u, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seller_account_id", u, sa.ForeignKey("seller_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("marketplace", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),            # wb_report | ozon_balance
        sa.Column("external_id", sa.String(64), nullable=False),     # WB: reportId; Ozon: «с:по»
        sa.Column("period_from", sa.Date, nullable=False),
        sa.Column("period_to", sa.Date, nullable=False),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("seller_account_id", "kind", "external_id", name="uq_finance_summaries"),
    )
    op.create_index("ix_finance_summaries_org_period", "finance_summaries", ["organization_id", "period_from", "period_to"])
    op.execute("ALTER TABLE finance_summaries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE finance_summaries FORCE ROW LEVEL SECURITY")
    op.execute(_POLICY)


def downgrade() -> None:
    op.drop_table("finance_summaries")
