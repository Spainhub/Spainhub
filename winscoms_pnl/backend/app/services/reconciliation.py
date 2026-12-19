"""Сверка наших расчётов со сводками самих маркетплейсов.

WB: итоги каждого отчёта (/sales-reports/list) сравниваются с суммами наших загруженных строк (raw_records) по reportId.
Ozon: баланс (/v1/finance/balance) показывает начисления, комиссии, услуги и выплаты; сравнивается с нашей реализацией,
но базы разные (баланс — начисления/кассовый, реализация — по отчёту), поэтому расхождение — повод посмотреть, а не ошибка.
"""
import calendar
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FinanceSummary

# поле сводки WB → поле строки детализации WB (суммируем наши строки того же reportId)
WB_PAIRS = [
    ("retailAmountSum", "retailAmount", "Розничные продажи"),
    ("forPaySum", "forPay", "К перечислению за товар"),
    ("deliveryServiceSum", "deliveryService", "Логистика"),
    ("paidStorageSum", "paidStorage", "Хранение"),
    ("paidAcceptanceSum", "paidAcceptance", "Приёмка"),
    ("deductionSum", "deduction", "Удержания"),
    ("penaltySum", "penalty", "Штрафы"),
    ("additionalPaymentSum", "additionalPayment", "Доплаты"),
]
HINTS = {
    "retailAmountSum": "Розничные продажи: расхождение — не все строки продаж загружены или WB пересчитал отчёт после загрузки.",
    "forPaySum": "К перечислению за товар: сначала проверьте продажи и комиссию; расхождение здесь обычно следствие расхождения выше.",
    "deliveryServiceSum": "Логистика: у нас меньше — часть строк «Логистика» не загружена; больше — строки попали в другой отчёт.",
    "paidStorageSum": "Хранение: WB начисляет его отдельными строками — проверьте загрузку за последние дни отчёта.",
    "paidAcceptanceSum": "Приёмка: строки «Обработка товара».",
    "deductionSum": "Удержания (в т.ч. реклама «WB Продвижение»): знак у WB может отличаться от нашего.",
    "penaltySum": "Штрафы: знак строки у WB не подтверждён — проверьте на первой реальной выгрузке.",
    "additionalPaymentSum": "Доплаты: знак строки у WB не подтверждён.",
    "sales": "Продажи: Ozon считает по начислениям, мы — по отчёту реализации; небольшое расхождение на стыке месяцев — норма.",
    "returns": "Возвраты: сравниваем модуль суммы.",
    "commission": "Комиссия с продаж: сравниваем модуль суммы.",
}
WB_INFO = [("bankPaymentSum", "К выплате на банк"), ("avgSalePercent", "Средний процент продаж"), ("cashbackAmountSum", "Кешбэк"),
           ("cashbackDiscountSum", "Скидка по кешбэку"), ("cashbackCommissionChangeSum", "Изменение комиссии из-за кешбэка"), ("paymentSchedule", "График выплат")]
TOLERANCE = Decimal("1.00")          # ₽: ниже — считаем совпадением (округления WB)


def num(v) -> Decimal:
    """Число из строки/числа/{'value':…}; мусор → 0."""
    if isinstance(v, dict):
        v = v.get("value")
    try:
        return Decimal(str(v)) if v not in (None, "") else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def ozon_windows(d1: date, d2: date) -> list[tuple[date, date]]:
    """Окна для /v1/finance/balance: по календарным месяцам, каждое ≤ 30 дней."""
    out, cur = [], d1
    while cur <= d2:
        end = min(d2, date(cur.year, cur.month, calendar.monthrange(cur.year, cur.month)[1]), cur + timedelta(days=29))
        out.append((cur, end))
        cur = end + timedelta(days=1)
    return out


def _d(v, default: date) -> date:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return default


async def save_wb(db: AsyncSession, org_id: uuid.UUID, account_id: uuid.UUID, rows: list[dict], d1: date, d2: date) -> int:
    n = 0
    for r in rows:
        if r.get("reportId") is None:
            continue
        vals = dict(organization_id=org_id, seller_account_id=account_id, marketplace="wildberries", kind="wb_report",
                    external_id=str(r["reportId"]), period_from=_d(r.get("dateFrom"), d1), period_to=_d(r.get("dateTo"), d2), payload=r)
        await db.execute(insert(FinanceSummary).values(**vals).on_conflict_do_update(
            constraint="uq_finance_summaries", set_={"payload": r, "period_from": vals["period_from"], "period_to": vals["period_to"], "fetched_at": text("now()")}))
        n += 1
    return n


async def save_ozon(db: AsyncSession, org_id: uuid.UUID, account_id: uuid.UUID, d1: date, d2: date, data: dict) -> None:
    vals = dict(organization_id=org_id, seller_account_id=account_id, marketplace="ozon", kind="ozon_balance",
                external_id=f"{d1}:{d2}", period_from=d1, period_to=d2, payload=data)
    await db.execute(insert(FinanceSummary).values(**vals).on_conflict_do_update(
        constraint="uq_finance_summaries", set_={"payload": data, "fetched_at": text("now()")}))


def _status(diff: Decimal) -> str:
    return "ok" if abs(diff) <= TOLERANCE else "diff"


async def compare(db: AsyncSession, org_id: uuid.UUID, d1: date, d2: date, accounts: list[uuid.UUID] | None) -> dict:
    flt = FinanceSummary.organization_id == org_id
    q = select(FinanceSummary).where(flt, FinanceSummary.period_to >= d1, FinanceSummary.period_from <= d2)
    if accounts:
        q = q.where(FinanceSummary.seller_account_id.in_(accounts))
    rows = (await db.execute(q.order_by(FinanceSummary.period_from))).scalars().all()
    names = {str(r[0]): r[1] for r in (await db.execute(text("SELECT id, name FROM seller_accounts WHERE organization_id = :o"), {"o": org_id})).all()}

    wb_reports, ozon = [], []
    for s in (x for x in rows if x.kind == "wb_report"):
        p = s.payload
        ours = (await db.execute(text("""
            SELECT count(*), """ + ", ".join(f"coalesce(sum(nullif(payload->>'{f}', '')::numeric), 0)" for _, f, _ in WB_PAIRS) + """
            FROM raw_records WHERE organization_id = :o AND seller_account_id = :a AND source_endpoint = 'wb:sales-reports/detailed'
              AND payload->>'reportId' = :r"""), {"o": org_id, "a": s.seller_account_id, "r": s.external_id})).one()
        items = []
        for i, (sf, _f, title) in enumerate(WB_PAIRS):
            theirs, mine = num(p.get(sf)), Decimal(ours[i + 1])
            items.append({"code": sf, "title": title, "marketplace": theirs, "ours": mine, "diff": mine - theirs, "status": _status(mine - theirs),
                          "pct": (float((mine - theirs) / abs(theirs) * 100) if theirs else None), "hint": HINTS.get(sf)})
        wb_reports.append({
            "account_id": str(s.seller_account_id), "account": names.get(str(s.seller_account_id), ""), "report_id": s.external_id,
            "date_from": s.period_from.isoformat(), "date_to": s.period_to.isoformat(), "created": p.get("createDate"),
            "type": p.get("reportType"), "rows_loaded": int(ours[0]), "payout": num(p.get("bankPaymentSum")), "currency": p.get("currency"),
            "loaded": int(ours[0]) > 0, "items": items,
            "info": [{"code": c, "title": t, "value": p.get(c)} for c, t in WB_INFO if p.get(c) not in (None, "")],
            "diff_total": sum(abs(i["diff"]) for i in items if i["status"] == "diff"),
            "status": "missing" if int(ours[0]) == 0 else ("diff" if any(i["status"] == "diff" for i in items) else "ok")})

    for s in (x for x in rows if x.kind == "ozon_balance"):
        p, cf = s.payload, (s.payload.get("cashflows") or {})
        sales, rets, tot = cf.get("sales") or {}, cf.get("returns") or {}, s.payload.get("total") or {}
        ours = dict((await db.execute(text("""
            SELECT line_type, coalesce(sum(amount), 0) FROM financial_entries
            WHERE organization_id = :o AND seller_account_id = :a AND entry_date BETWEEN :d1 AND :d2
              AND line_type IN ('sale_revenue', 'return_revenue', 'commission_gross') GROUP BY line_type"""),
            {"o": org_id, "a": s.seller_account_id, "d1": s.period_from, "d2": s.period_to})).all())
        pairs = []
        for code, title, theirs, mine in (("sales", "Продажи", num(sales.get("amount")), Decimal(ours.get("sale_revenue", 0))),
                                          ("returns", "Возвраты", abs(num(rets.get("amount"))), Decimal(abs(ours.get("return_revenue", 0)))),
                                          ("commission", "Комиссия с продаж", abs(num(sales.get("fee"))), Decimal(abs(ours.get("commission_gross", 0))))):
            pairs.append({"code": code, "title": title, "marketplace": theirs, "ours": mine, "diff": mine - theirs, "status": _status(mine - theirs),
                          "pct": (float((mine - theirs) / abs(theirs) * 100) if theirs else None), "hint": HINTS.get(code)})
        services_sum = sum((num(x.get("amount")) for x in (cf.get("services") or []) if isinstance(x, dict)), Decimal(0))
        computed = num(sales.get("amount")) + num(sales.get("fee")) + num(rets.get("amount")) + num(rets.get("fee")) + services_sum
        ozon.append({
            "account_id": str(s.seller_account_id), "account": names.get(str(s.seller_account_id), ""),
            "date_from": s.period_from.isoformat(), "date_to": s.period_to.isoformat(),
            "sales": {"amount": num(sales.get("amount")), "fee": num(sales.get("fee"))},
            "returns": {"amount": num(rets.get("amount")), "fee": num(rets.get("fee"))},
            "services": [{"name": x.get("name"), "amount": num(x.get("amount"))} for x in (cf.get("services") or []) if isinstance(x, dict)],
            "accrued": num(tot.get("accrued")), "opening_balance": num(tot.get("opening_balance")), "closing_balance": num(tot.get("closing_balance")),
            "payments": sum((num(x) if not isinstance(x, dict) else num(x.get("amount") if "amount" in x else x)) for x in (tot.get("payments") or [])),
            "services_total": services_sum, "computed_accrued": computed, "self_check_diff": computed - num(tot.get("accrued")),
            "items": pairs, "status": "diff" if any(i["status"] == "diff" for i in pairs) else "ok"})

    have = {(str(r.seller_account_id), r.external_id) for r in rows if r.kind == "wb_report"}
    unmatched = []
    for acc_id, rid, n, d_from, d_to in (await db.execute(text("""
            SELECT seller_account_id::text, payload->>'reportId', count(*), min(left(payload->>'rrDate', 10)), max(left(payload->>'rrDate', 10))
            FROM raw_records WHERE organization_id = :o AND source_endpoint = 'wb:sales-reports/detailed' AND payload->>'reportId' IS NOT NULL
              AND left(payload->>'rrDate', 10) BETWEEN :d1 AND :d2 """ + ("AND seller_account_id = ANY(:acc) " if accounts else "") + """
            GROUP BY 1, 2 ORDER BY 4"""), {"o": org_id, "d1": d1.isoformat(), "d2": d2.isoformat(), **({"acc": accounts} if accounts else {})})).all():
        if (acc_id, rid) not in have:
            unmatched.append({"account_id": acc_id, "account": names.get(acc_id, ""), "report_id": rid, "rows": int(n), "date_from": d_from, "date_to": d_to})

    def cnt(lst, st):
        return sum(1 for x in lst if x["status"] == st)
    summary = {"wb_reports": len(wb_reports), "wb_ok": cnt(wb_reports, "ok"), "wb_diff": cnt(wb_reports, "diff"), "wb_missing": cnt(wb_reports, "missing"),
               "wb_unmatched": len(unmatched), "ozon_windows": len(ozon), "ozon_ok": cnt(ozon, "ok"), "ozon_diff": cnt(ozon, "diff"),
               "wb_diff_total": sum((r["diff_total"] for r in wb_reports), Decimal(0))}
    fetched = max((r.fetched_at for r in rows), default=None)
    return {"summary": summary, "unmatched": unmatched, "wildberries": wb_reports, "ozon": ozon, "fetched_at": fetched.isoformat() if fetched else None, "tolerance": TOLERANCE,
            "note": "Ozon: баланс (начисления/кассовый) и отчёт реализации построены на разных основаниях — расхождение не обязательно ошибка."}
