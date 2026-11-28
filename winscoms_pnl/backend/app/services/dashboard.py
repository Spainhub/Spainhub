"""Дашборд целиком из формул администратора: ключевые показатели, столбцы «по магазинам», динамика.

Здесь нет встроенных расчётов выручки/прибыли: берутся активные расчётные поля, помеченные «на дашборде» (on_dashboard)
и «в диаграмме» (in_chart). Одинаковые коды у разных маркетплейсов суммируются в «итого по всем магазинам»;
проценты не суммируются (в итоге — «—», по маркетплейсам и магазинам значения есть)."""
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import SellerAccount
from app.services import calculations as calc


def _sum(values: list[str | None], decimals: int | None, output_type: str) -> str | None:
    vals = [Decimal(v) for v in values if v is not None]
    if not vals or output_type == "percent":
        return None
    n = decimals if decimals is not None else (0 if output_type == "integer" else 2)
    return str(sum(vals, Decimal(0)).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


async def build_dashboard(db: AsyncSession, *, org_id: uuid.UUID, d1: date, d2: date, granularity: str) -> dict:
    accounts = list((await db.execute(select(SellerAccount).where(
        SellerAccount.organization_id == org_id, SellerAccount.status != "disconnected").order_by(SellerAccount.created_at))).scalars())
    if not accounts:
        raise HTTPException(409, "Нет подключённых магазинов. Подключите маркетплейс в разделе «Подключения».")
    prev_len = (d2 - d1).days + 1
    p1, p2 = d1 - timedelta(days=prev_len), d1 - timedelta(days=1)

    kpi: dict[str, dict] = {}           # код → показатель (общий для маркетплейсов)
    chart: dict[str, dict] = {}         # код → сегмент столбца «по магазинам»
    stores: list[dict] = []
    periods: list[str] = []
    has_formulas = False
    for mp in REPORTS:
        mp_accounts = [a for a in accounts if a.marketplace == mp]
        if not mp_accounts:
            continue
        defs = [d for d in await calc.list_defs(db, mp, only_active=True) if d.row_style != "header" and (d.on_dashboard or d.in_chart)]
        if not defs:
            continue
        has_formulas = True
        codes = tuple(d.code for d in defs)
        cur = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, codes=codes)
        before = await calc.evaluate(db, org_id=org_id, report=mp, d1=p1, d2=p2, granularity="total", codes=codes)
        periods = cur["periods"] or periods
        prev_by = {f["code"]: f for f in before["fields"]}
        for f in cur["fields"]:
            d = next(x for x in defs if x.code == f["code"])
            if d.on_dashboard:
                k = kpi.setdefault(f["code"], {
                    "code": f["code"], "name": f["name"], "output_type": f["output_type"], "decimals": f["decimals"], "unit": f["unit"],
                    "description": f["description"], "color": f["color"], "negative_style": f["negative_style"], "position": d.position,
                    "by_marketplace": [], "errors": []})
                k["by_marketplace"].append({
                    "marketplace": mp, "title": REPORTS[mp], "value": f["values"].get("total"), "previous": prev_by[f["code"]]["values"].get("total"),
                    "series": {p: f["values"].get(p) for p in cur["periods"]}})
                if f["error"]:
                    k["errors"].append(f"{REPORTS[mp]}: {f['error']}")
            if d.in_chart:
                chart.setdefault(f["code"], {"code": f["code"], "name": f["name"], "color": f["color"], "unit": f["unit"],
                                             "output_type": f["output_type"], "decimals": f["decimals"], "position": d.position})
        for a in mp_accounts:                                     # значения по каждому магазину отдельно
            per = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity="total", account_id=a.id, codes=codes)
            stores.append({"id": str(a.id), "name": a.name, "marketplace": mp, "title": REPORTS[mp],
                           "values": {f["code"]: f["values"].get("total") for f in per["fields"]}})

    kpis = []
    for k in sorted(kpi.values(), key=lambda x: x["position"]):
        mps = k["by_marketplace"]
        t = lambda key: _sum([m[key] for m in mps], k["decimals"], k["output_type"])
        series = {p: _sum([m["series"].get(p) for m in mps], k["decimals"], k["output_type"]) for p in periods}
        kpis.append({**{x: k[x] for x in ("code", "name", "output_type", "decimals", "unit", "description", "color", "negative_style", "errors")},
                     "total": t("value"), "previous": t("previous"), "by_marketplace": [{x: m[x] for x in ("marketplace", "title", "value", "previous")} for m in mps],
                     "series": series, "series_by_marketplace": {m["marketplace"]: m["series"] for m in mps}})
    chart_fields = sorted(chart.values(), key=lambda x: x["position"])
    if not chart_fields:                                          # не отмечены сегменты — столбцы строятся по ключевым показателям
        chart_fields = [{x: k[x] for x in ("code", "name", "color", "unit", "output_type", "decimals")} for k in kpis if k["output_type"] != "percent"]
    return {
        "date_from": d1.isoformat(), "date_to": d2.isoformat(), "previous_from": p1.isoformat(), "previous_to": p2.isoformat(),
        "granularity": granularity, "periods": periods, "has_formulas": has_formulas,
        "has_data": any(v is not None for k in kpis for v in [k["total"], *(m["value"] for m in k["by_marketplace"])]),
        "kpis": kpis, "chart_fields": chart_fields, "stores": stores,
    }
