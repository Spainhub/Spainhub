"""Тарифы и подписка организации (без приёма платежей): лимиты, статус, оплачено до.

Revision ID: 0029
Revises: 0028
"""
import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    t = op.create_table(
        "plans",
        sa.Column("code", sa.String(32), primary_key=True),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("max_accounts", sa.Integer, nullable=True),        # NULL — без ограничения
        sa.Column("max_members", sa.Integer, nullable=True),
        sa.Column("history_days", sa.Integer, nullable=True),
        sa.Column("price_month", sa.Numeric(12, 2), nullable=True),  # справочно; платежей пока нет
        sa.Column("currency", sa.String(8), nullable=False, server_default="RUB"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
    )
    op.bulk_insert(t, [
        dict(code="pilot", title="Пилот", max_accounts=None, max_members=None, history_days=None, note="Без ограничений на время пилота", position=0),
        dict(code="start", title="Старт", max_accounts=3, max_members=3, history_days=365, note=None, position=10),
        dict(code="business", title="Бизнес", max_accounts=10, max_members=10, history_days=1095, note=None, position=20),
    ])
    op.add_column("organizations", sa.Column("plan_code", sa.String(32), sa.ForeignKey("plans.code"), nullable=True, server_default="pilot"))
    op.add_column("organizations", sa.Column("subscription_status", sa.String(16), nullable=False, server_default="active"))      # active | suspended
    op.add_column("organizations", sa.Column("paid_until", sa.Date, nullable=True))
    op.create_check_constraint("ck_org_subscription_status", "organizations", "subscription_status in ('active','suspended')")
    op.execute("UPDATE organizations SET plan_code = 'pilot' WHERE plan_code IS NULL")


def downgrade() -> None:
    op.drop_constraint("ck_org_subscription_status", "organizations", type_="check")
    op.drop_column("organizations", "paid_until")
    op.drop_column("organizations", "subscription_status")
    op.drop_column("organizations", "plan_code")
    op.drop_table("plans")
