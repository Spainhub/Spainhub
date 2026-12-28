"""Сверка: наша сторона может быть суммой начислений Ozon по статьям.

Revision ID: 0024
Revises: 0023
"""
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_recon_ours_kind", "reconciliation_rules", type_="check")
    op.create_check_constraint("ck_recon_ours_kind", "reconciliation_rules", "ours_kind in ('none','raw_sum','entry_sum','accrual_sum')")


def downgrade() -> None:
    op.execute("UPDATE reconciliation_rules SET ours_kind = 'none', enabled = false WHERE ours_kind = 'accrual_sum'")
    op.drop_constraint("ck_recon_ours_kind", "reconciliation_rules", type_="check")
    op.create_check_constraint("ck_recon_ours_kind", "reconciliation_rules", "ours_kind in ('none','raw_sum','entry_sum')")
