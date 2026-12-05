"""Общие формулы: признак is_general у расчётных полей.

Общее поле — один код в отчётах всех маркетплейсов (название, отображение и флаги общие, формула у каждого маркетплейса своя).
Итоги по всем магазинам на дашборде и в P&L строятся только по общим полям. Поля, у которых одинаковый код уже есть в обоих
отчётах (раньше дашборд складывал их по коду), становятся общими автоматически — состав дашборда не меняется.

Revision ID: 0015
Revises: 0014
"""
import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calculation_fields", sa.Column("is_general", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.execute("""UPDATE calculation_fields SET is_general = true
                  WHERE code IN (SELECT code FROM calculation_fields GROUP BY code HAVING count(DISTINCT report) >= 2)""")


def downgrade() -> None:
    op.drop_column("calculation_fields", "is_general")
