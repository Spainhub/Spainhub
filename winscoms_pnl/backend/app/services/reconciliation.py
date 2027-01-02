"""Сверка наших расчётов со сводками самих маркетплейсов.

WB: итоги каждого отчёта (/sales-reports/list) сравниваются с суммами наших загруженных строк (raw_records) по reportId.
Ozon: баланс (/v1/finance/balance) показывает начисления, комиссии, услуги и выплаты; сравнивается с нашей реализацией,
но базы разные (баланс — начисления/кассовый, реализация — по отчёту), поэтому расхождение — повод посмотреть, а не ошибка.
"""
import calendar
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FinanceSummary, ReconciliationRule

TOLERANCE = Decimal("1.00")          # допуск по умолчанию; у каждого правила свой (reconciliation_rules.tolerance)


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


_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


def dig(payload, path: str):
    """Значение по пути a.b.0.c в JSON сводки; нет — None."""
    cur = payload
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
        if cur is None:
            return None
    return cur


def theirs_value(payload: dict, rule: ReconciliationRule):
    v = dig(payload, rule.theirs_path)
    if rule.agg == "text":
        return None if v in (None, "") else (v if isinstance(v, (str, int, float)) else str(v))
    if rule.agg == "sum" and isinstance(v, list):
        x = sum((num(i if not isinstance(i, dict) or "value" in i else i.get("amount")) for i in v), Decimal(0))
    else:
        x = num(v)
    return abs(x) if rule.theirs_abs else x


def _row(rule: ReconciliationRule, theirs: Decimal, mine: Decimal) -> dict:
    diff = mine - theirs
    tol = Decimal(rule.tolerance)
    return {"code": rule.code, "title": rule.title, "marketplace": theirs, "ours": mine, "diff": diff, "status": "ok" if abs(diff) <= tol else "diff",
            "pct": (float(diff / abs(theirs) * 100) if theirs else None), "hint": rule.hint}


async def load_rules(db: AsyncSession, source: str, only_enabled: bool = True) -> list[ReconciliationRule]:
    q = select(ReconciliationRule).where(ReconciliationRule.source == source)
    if only_enabled:
        q = q.where(ReconciliationRule.enabled.is_(True))
    return list((await db.execute(q.order_by(ReconciliationRule.position, ReconciliationRule.id))).scalars())


def render(payload: dict, rules: list[ReconciliationRule], ours: dict[int, Decimal]) -> tuple[list[dict], list[dict], list[dict]]:
    """Правила + сводка маркетплейса + наши суммы по правилам → (строки сравнения, справочные поля, списки)."""
    items, info, lists = [], [], []
    for r in rules:
        if r.kind == "compare":
            t = theirs_value(payload, r)
            if isinstance(t, Decimal):
                items.append(_row(r, t, ours.get(r.id, Decimal(0))))
        elif r.kind == "info":
            v = theirs_value(payload, r)
            if v is not None:
                info.append({"code": r.code, "title": r.title, "value": v, "text": r.agg == "text"})
        elif r.kind == "list":
            arr = dig(payload, r.theirs_path)
            if isinstance(arr, list) and arr:
                lists.append({"code": r.code, "title": r.title, "rows": [{"name": str(x.get("name") or x.get("title") or "—"), "value": num(x.get("amount", x.get("value")))}
                                                                         for x in arr if isinstance(x, dict)]})
    return items, info, lists


def _ours_sum(rule: ReconciliationRule, raw: dict[str, Decimal], entries: dict[str, Decimal], accr: dict[str, Decimal] | None = None) -> Decimal:
    if rule.ours_kind == "raw_sum" and rule.ours_ref:
        x = raw.get(rule.ours_ref, Decimal(0))
    elif rule.ours_kind == "entry_sum" and rule.ours_ref:
        x = sum((entries.get(t.strip(), Decimal(0)) for t in rule.ours_ref.split(",")), Decimal(0))
    elif rule.ours_kind == "accrual_sum" and rule.ours_ref:             # начисления Ozon по статьям суперадмина; «*» — все строки
        a = accr or {}
        x = sum(a.values(), Decimal(0)) if rule.ours_ref.strip() == "*" else sum((a.get(t.strip(), Decimal(0)) for t in rule.ours_ref.split(",")), Decimal(0))
    else:
        x = Decimal(0)
    return abs(x) if rule.ours_abs else x


async def compare(db: AsyncSession, org_id: uuid.UUID, d1: date, d2: date, accounts: list[uuid.UUID] | None) -> dict:
    q = select(FinanceSummary).where(FinanceSummary.organization_id == org_id, FinanceSummary.excluded.is_(False),
                                     FinanceSummary.period_to >= d1, FinanceSummary.period_from <= d2)
    if accounts:
        q = q.where(FinanceSummary.seller_account_id.in_(accounts))
    rows = (await db.execute(q.order_by(FinanceSummary.period_from))).scalars().all()
    names = {str(r[0]): r[1] for r in (await db.execute(text("SELECT id, name FROM seller_accounts WHERE organization_id = :o"), {"o": org_id})).all()}
    wb_rules, oz_rules = await load_rules(db, "wb_report"), await load_rules(db, "ozon_balance")

    wb_reports, ozon = [], []
    raw_fields = sorted({r.ours_ref for r in wb_rules if r.ours_kind == "raw_sum" and r.ours_ref and _IDENT.match(r.ours_ref)})
    for s in (x for x in rows if x.kind == "wb_report"):
        p = s.payload
        sel = "count(*)" + "".join(f", coalesce(sum(CASE WHEN jsonb_typeof(payload->'{f}') IN ('number','string') AND payload->>'{f}' ~ '^-?[0-9.]+$' THEN (payload->>'{f}')::numeric END), 0)" for f in raw_fields)
        got = (await db.execute(text(f"SELECT {sel} FROM raw_records WHERE organization_id = :o AND seller_account_id = :a AND source_endpoint = 'wb:sales-reports/detailed' AND payload->>'reportId' = :r"),
                                {"o": org_id, "a": s.seller_account_id, "r": s.external_id})).one()
        raw = {f: Decimal(got[i + 1]) for i, f in enumerate(raw_fields)}
        entries = {r[0]: Decimal(r[1]) for r in (await db.execute(text("""
            SELECT e.line_type, coalesce(sum(e.amount), 0) FROM financial_entries e JOIN financial_transactions t ON t.id = e.transaction_id
            WHERE t.organization_id = :o AND t.seller_account_id = :a AND t.source_report_id = :r GROUP BY 1"""), {"o": org_id, "a": s.seller_account_id, "r": s.external_id})).all()}
        items, info, lists = render(p, wb_rules, {r.id: _ours_sum(r, raw, entries) for r in wb_rules})
        loaded = int(got[0]) > 0
        wb_reports.append({
            "summary_id": s.id, "account_id": str(s.seller_account_id), "account": names.get(str(s.seller_account_id), ""), "report_id": s.external_id,
            "date_from": s.period_from.isoformat(), "date_to": s.period_to.isoformat(), "created": p.get("createDate"), "type": p.get("reportType"),
            "rows_loaded": int(got[0]), "payout": num(p.get("bankPaymentSum")), "currency": p.get("currency"), "loaded": loaded,
            "items": items, "info": info, "lists": lists, "diff_total": sum((abs(i["diff"]) for i in items if i["status"] == "diff"), Decimal(0)),
            "status": "missing" if not loaded else ("diff" if any(i["status"] == "diff" for i in items) else "ok")})

    for s in (x for x in rows if x.kind == "ozon_balance"):
        p = s.payload
        entries = {r[0]: Decimal(r[1]) for r in (await db.execute(text("""
            SELECT line_type, coalesce(sum(amount), 0) FROM financial_entries
            WHERE organization_id = :o AND seller_account_id = :a AND entry_date BETWEEN :d1 AND :d2 GROUP BY line_type"""),
            {"o": org_id, "a": s.seller_account_id, "d1": s.period_from, "d2": s.period_to})).all()}
        accr = {r[0]: Decimal(r[1]) for r in (await db.execute(text("""
            SELECT coalesce(m.class_code, '_none'), coalesce(sum(l.amount), 0) FROM accrual_lines l
            LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code
            WHERE l.organization_id = :o AND l.seller_account_id = :a AND l.entry_date BETWEEN :d1 AND :d2 GROUP BY 1"""),
            {"o": org_id, "a": s.seller_account_id, "d1": s.period_from, "d2": s.period_to})).all()} if any(r.ours_kind == "accrual_sum" for r in oz_rules) else {}
        items, info, lists = render(p, oz_rules, {r.id: _ours_sum(r, {}, entries, accr) for r in oz_rules})
        cf = p.get("cashflows") or {}
        services_sum = sum((num(x.get("amount")) for x in (cf.get("services") or []) if isinstance(x, dict)), Decimal(0))
        computed = sum((num(dig(p, k)) for k in ("cashflows.sales.amount", "cashflows.sales.fee", "cashflows.returns.amount", "cashflows.returns.fee")), Decimal(0)) + services_sum
        accrued = num(dig(p, "total.accrued"))
        ozon.append({
            "summary_id": s.id, "account_id": str(s.seller_account_id), "account": names.get(str(s.seller_account_id), ""),
            "date_from": s.period_from.isoformat(), "date_to": s.period_to.isoformat(), "info": info, "lists": lists,
            "accrued": accrued, "computed_accrued": computed, "self_check_diff": computed - accrued, "items": items,
            "status": "diff" if any(i["status"] == "diff" for i in items) else "ok"})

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
               "wb_diff_total": sum((r["diff_total"] for r in wb_reports), Decimal(0)),
               "ozon_diff_total": sum((abs(i["diff"]) for o in ozon for i in o["items"] if i["status"] == "diff"), Decimal(0))}
    fetched = max((r.fetched_at for r in rows), default=None)
    return {"summary": summary, "unmatched": unmatched, "wildberries": wb_reports, "ozon": ozon,
            "fetched_at": fetched.isoformat() if fetched else None,
            "note": "Ozon: баланс (начисления/кассовый) и отчёт реализации построены на разных основаниях — расхождение не обязательно ошибка."}
