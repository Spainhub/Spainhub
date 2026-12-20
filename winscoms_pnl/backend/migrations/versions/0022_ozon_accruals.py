"""Начисления Ozon: справочник типов, строки начислений, статьи и их привязка (настраивает суперадминистратор).

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

_POLICY = """
CREATE POLICY accrual_lines_isolation ON accrual_lines
USING (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
WITH CHECK (organization_id = nullif(current_setting('app.current_org', true), '')::uuid
       OR current_setting('app.is_platform_admin', true) = 'on')
"""


def upgrade() -> None:
    u, ts = postgresql.UUID(as_uuid=True), sa.DateTime(timezone=True)
    op.create_table(
        "accrual_types",
        sa.Column("marketplace", sa.String(32), nullable=False),
        sa.Column("type_id", sa.Integer, nullable=False),
        sa.Column("name", sa.Text),
        sa.Column("description", sa.Text),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("first_seen_at", ts, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("marketplace", "type_id"),
    )
    op.create_table(
        "accrual_classes",
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("note", sa.Text),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "accrual_line_map",
        sa.Column("marketplace", sa.String(32), nullable=False),
        sa.Column("line_code", sa.String(80), nullable=False),
        sa.Column("class_code", sa.String(40), sa.ForeignKey("accrual_classes.code", ondelete="CASCADE", onupdate="CASCADE"), nullable=False),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("marketplace", "line_code"),
    )
    op.create_table(
        "accrual_lines",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("organization_id", u, sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seller_account_id", u, sa.ForeignKey("seller_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raw_record_id", sa.BigInteger, sa.ForeignKey("raw_records.id", ondelete="CASCADE"), nullable=False),
        sa.Column("marketplace", sa.String(32), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),            # by_day | posting
        sa.Column("scope", sa.String(24), nullable=False),
        sa.Column("line_code", sa.String(80), nullable=False),
        sa.Column("type_id", sa.Integer),
        sa.Column("component", sa.String(40)),
        sa.Column("accrual_id", sa.BigInteger),
        sa.Column("accrued_category", sa.String(60)),
        sa.Column("unit_number", sa.Text),                              # номер отправления (по данным Ozon)
        sa.Column("entry_date", sa.Date),
        sa.Column("sku", sa.BigInteger),
        sa.Column("quantity", sa.Integer),
        sa.Column("amount", sa.Numeric(20, 6), nullable=False),
        sa.Column("currency", sa.String(8)),
        sa.Column("seller_price", sa.Numeric(20, 6)),
        sa.Column("issues", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("version", sa.Integer, nullable=False),
    )
    op.create_index("ix_accrual_lines_report", "accrual_lines", ["organization_id", "seller_account_id", "entry_date", "line_code"])
    op.create_index("ix_accrual_lines_raw", "accrual_lines", ["raw_record_id"])
    op.create_index("ix_accrual_lines_unit", "accrual_lines", ["seller_account_id", "unit_number"])
    # быстрый поиск сырых строк по дню и по отправлению (замена данных дня, выбор отправлений для догрузки)
    op.execute("""CREATE INDEX ix_raw_accrual_day ON raw_records (seller_account_id, (payload->>'_day'))
                  WHERE source_endpoint = 'ozon:accrual/by-day'""")
    op.execute("""CREATE INDEX ix_raw_accrual_posting ON raw_records (seller_account_id, (payload->>'_posting'))
                  WHERE source_endpoint = 'ozon:accrual/postings'""")
    op.execute("ALTER TABLE accrual_lines ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE accrual_lines FORCE ROW LEVEL SECURITY")
    op.execute(_POLICY)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_raw_accrual_posting")
    op.execute("DROP INDEX IF EXISTS ix_raw_accrual_day")
    op.drop_table("accrual_lines")
    op.drop_table("accrual_line_map")
    op.drop_table("accrual_classes")
    op.drop_table("accrual_types")
