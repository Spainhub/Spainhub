"""Системное расчётное поле «Себестоимость (COGS)»: отдельная строка отчёта, на неё можно ссылаться в формулах как {cogs}.

Считается только по строкам с продажами и только по проданным артикулам (цена берётся из раздела «Себестоимость» по артикулу строки).
Администратор может изменить формулу, отображение и флаги дашборда/диаграмм, как у любого другого поля. Существующее поле с кодом cogs не затрагивается.

Revision ID: 0014
Revises: 0013
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

_FIELDS = [
    ("wildberries", 'SUMIFS([_cost] * [quantity], [docTypeName], "Продажа")'),
    ("ozon", "SUM([_cost] * [delivery_commission.quantity])"),
]
_DESC = "Себестоимость проданных единиц: количество в строках продаж × себестоимость артикула из раздела «Себестоимость». Артикулы без продаж не учитываются."


def upgrade() -> None:
    for report, expr in _FIELDS:
        op.execute(f"""
            WITH ins AS (
                INSERT INTO calculation_fields (report, code, name, expression, output_type, position, negative_style, description, unit, is_active)
                SELECT '{report}', 'cogs', 'Себестоимость (COGS)', $e${expr}$e$, 'currency', COALESCE((SELECT max(position) FROM calculation_fields WHERE report = '{report}'), 0) + 1,
                       'plain', $d${_DESC}$d$, '₽', true
                WHERE NOT EXISTS (SELECT 1 FROM calculation_fields WHERE report = '{report}' AND code = 'cogs')
                RETURNING id, report, code, name, expression, output_type, is_active
            )
            INSERT INTO calculation_field_versions (field_id, report, code, version, action, name, expression, output_type, is_active)
            SELECT id, report, code, 1, 'create', name, expression, output_type, is_active FROM ins""")


def downgrade() -> None:
    op.execute("DELETE FROM calculation_fields WHERE code = 'cogs' AND name = 'Себестоимость (COGS)'")
