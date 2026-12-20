"""Настраиваемая сверка: правила (что показывать и с чем сравнивать) и флаг «исключена из сверки» у сводок.

Revision ID: 0021
Revises: 0020
"""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

WB = "wb_report"
OZ = "ozon_balance"
# (source, code, title, kind, theirs_path, agg, ours_kind, ours_ref, theirs_abs, ours_abs, hint)
SEED = [
    (WB, "retailAmountSum", "Розничные продажи", "compare", "retailAmountSum", "number", "raw_sum", "retailAmount", False, False, "Расхождение — не все строки продаж загружены или WB пересчитал отчёт после загрузки."),
    (WB, "forPaySum", "К перечислению за товар", "compare", "forPaySum", "number", "raw_sum", "forPay", False, False, "Обычно следствие расхождения в продажах и комиссии."),
    (WB, "deliveryServiceSum", "Логистика", "compare", "deliveryServiceSum", "number", "raw_sum", "deliveryService", False, False, "У нас меньше — часть строк «Логистика» не загружена; больше — строки попали в другой отчёт."),
    (WB, "paidStorageSum", "Хранение", "compare", "paidStorageSum", "number", "raw_sum", "paidStorage", False, False, "Хранение начисляется отдельными строками — проверьте загрузку за последние дни отчёта."),
    (WB, "paidAcceptanceSum", "Приёмка", "compare", "paidAcceptanceSum", "number", "raw_sum", "paidAcceptance", False, False, "Строки «Обработка товара»."),
    (WB, "deductionSum", "Удержания", "compare", "deductionSum", "number", "raw_sum", "deduction", False, False, "Удержания, в т.ч. реклама «WB Продвижение»: знак у WB может отличаться."),
    (WB, "penaltySum", "Штрафы", "compare", "penaltySum", "number", "raw_sum", "penalty", False, False, "Знак строки у WB не подтверждён — проверьте на реальной выгрузке."),
    (WB, "additionalPaymentSum", "Доплаты", "compare", "additionalPaymentSum", "number", "raw_sum", "additionalPayment", False, False, "Знак строки у WB не подтверждён."),
    (WB, "bankPaymentSum", "К выплате на банк", "info", "bankPaymentSum", "number", "none", None, False, False, None),
    (WB, "avgSalePercent", "Средний процент продаж", "info", "avgSalePercent", "text", "none", None, False, False, None),
    (WB, "cashbackAmountSum", "Кешбэк", "info", "cashbackAmountSum", "number", "none", None, False, False, None),
    (WB, "cashbackDiscountSum", "Скидка по кешбэку", "info", "cashbackDiscountSum", "number", "none", None, False, False, None),
    (WB, "cashbackCommissionChangeSum", "Изменение комиссии из-за кешбэка", "info", "cashbackCommissionChangeSum", "number", "none", None, False, False, None),
    (WB, "paymentSchedule", "График выплат", "info", "paymentSchedule", "text", "none", None, False, False, None),
    (OZ, "sales", "Продажи", "compare", "cashflows.sales.amount", "number", "entry_sum", "sale_revenue", True, True, "Ozon считает по начислениям, мы — по отчёту реализации; небольшое расхождение на стыке месяцев — норма."),
    (OZ, "returns", "Возвраты", "compare", "cashflows.returns.amount", "number", "entry_sum", "return_revenue", True, True, "Сравниваем модуль суммы."),
    (OZ, "commission", "Комиссия с продаж", "compare", "cashflows.sales.fee", "number", "entry_sum", "commission_gross", True, True, "Сравниваем модуль суммы."),
    (OZ, "sales_fee", "Продажи: комиссия", "info", "cashflows.sales.fee", "number", "none", None, False, False, None),
    (OZ, "returns_amount", "Возвраты", "info", "cashflows.returns.amount", "number", "none", None, False, False, None),
    (OZ, "returns_fee", "Возвраты: комиссия", "info", "cashflows.returns.fee", "number", "none", None, False, False, None),
    (OZ, "services", "Услуги", "list", "cashflows.services", "number", "none", None, False, False, None),
    (OZ, "accrued", "Начислено", "info", "total.accrued", "number", "none", None, False, False, None),
    (OZ, "payments", "Выплачено", "info", "total.payments", "sum", "none", None, False, False, None),
    (OZ, "opening_balance", "Баланс на начало", "info", "total.opening_balance", "number", "none", None, False, False, None),
    (OZ, "closing_balance", "Баланс на конец", "info", "total.closing_balance", "number", "none", None, False, False, None),
]


def upgrade() -> None:
    ts = sa.DateTime(timezone=True)
    t = op.create_table(
        "reconciliation_rules",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("source", sa.String(32), nullable=False),            # wb_report | ozon_balance
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),              # compare | info | list
        sa.Column("theirs_path", sa.String(200), nullable=False),      # путь в сводке маркетплейса: a.b.c
        sa.Column("agg", sa.String(8), nullable=False, server_default="number"),   # number | sum | text
        sa.Column("ours_kind", sa.String(16), nullable=False, server_default="none"),  # none | raw_sum | entry_sum
        sa.Column("ours_ref", sa.String(200)),                         # raw_sum: поле строки отчёта; entry_sum: типы сумм через запятую
        sa.Column("theirs_abs", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("ours_abs", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("tolerance", sa.Numeric(12, 2), nullable=False, server_default="1.00"),
        sa.Column("hint", sa.Text),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("position", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", ts, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source", "code", name="uq_reconciliation_rules"),
        sa.CheckConstraint("kind in ('compare','info','list')", name="ck_recon_kind"),
        sa.CheckConstraint("ours_kind in ('none','raw_sum','entry_sum')", name="ck_recon_ours_kind"),
        sa.CheckConstraint("agg in ('number','sum','text')", name="ck_recon_agg"),
    )
    op.bulk_insert(t, [dict(source=s, code=c, title=ti, kind=k, theirs_path=tp, agg=a, ours_kind=ok, ours_ref=ref, theirs_abs=ta, ours_abs=oa, hint=h, position=i * 10)
                       for i, (s, c, ti, k, tp, a, ok, ref, ta, oa, h) in enumerate(SEED)])
    op.add_column("finance_summaries", sa.Column("excluded", sa.Boolean, nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    op.drop_column("finance_summaries", "excluded")
    op.drop_table("reconciliation_rules")
