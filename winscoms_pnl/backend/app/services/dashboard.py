"""Дашборд целиком из формул администратора: виджеты, диаграммы по магазинам, комбинированная и круговая, динамика.

Здесь нет встроенных расчётов: берутся активные расчётные поля с отметками
  on_dashboard — виджет (ключевой показатель),   in_chart — сегмент столбцов «по магазинам»,
  in_combo — комбинированная диаграмма (столбцы + линия),   in_pie — круговая диаграмма.
Итоги по всем магазинам — только общие поля (вкладка «Общие формулы»): значения маркетплейсов суммируются; проценты не суммируются (в итоге «—»).
Если в выборке магазины одного маркетплейса, добавляются и его собственные поля.
Диаграмма без значений не отдаётся — интерфейс её не рисует."""
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import SellerAccount
from app.services import calculations as calc

_FLAGS = ("on_dashboard", "in_chart", "in_combo", "in_pie")      # combo_line — не самостоятельный флаг, а вид поля в диаграмме сравнения


def _sum(values: list[str | None], decimals: int | None, output_type: str) -> str | None:
    vals = [Decimal(v) for v in values if v is not None]
    if not vals or output_type == "percent":
        return None
    n = decimals if decimals is not None else (0 if output_type == "integer" else 2)
    return str(sum(vals, Decimal(0)).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


def _look(f: dict, **extra) -> dict:
    return {"code": f["code"], "name": f["name"], "color": f["color"], "unit": f["unit"], "output_type": f["output_type"], "decimals": f["decimals"], **extra}


async def build_dashboard(db: AsyncSession, *, org_id: uuid.UUID, d1: date, d2: date, granularity: str, account_id: uuid.UUID | list[uuid.UUID] | None = None, marketplace: str | None = None,
                          row_filters: list | None = None) -> dict:
    accounts = list((await db.execute(select(SellerAccount).where(
        SellerAccount.organization_id == org_id, SellerAccount.status != "disconnected").order_by(SellerAccount.created_at))).scalars())
    if not accounts:
        raise HTTPException(409, "Нет подключённых магазинов. Подключите маркетплейс в разделе «Подключения».")
    picked = [account_id] if isinstance(account_id, uuid.UUID) else (list(account_id) if account_id else [])
    if marketplace is not None:
        if marketplace not in REPORTS:
            raise HTTPException(422, "Неизвестный маркетплейс")
        accounts = [a for a in accounts if a.marketplace == marketplace]
    if picked:
        accounts = [a for a in accounts if a.id in picked]
    if (picked or marketplace is not None) and not accounts:
        raise HTTPException(404, "Магазин не найден")
    single = len({a.marketplace for a in accounts}) == 1             # в выборке один маркетплейс — доступны и его собственные (не общие) поля
    prev_len = (d2 - d1).days + 1
    p1, p2 = d1 - timedelta(days=prev_len), d1 - timedelta(days=1)

    kpi: dict[str, dict] = {}           # код → виджет (общий для маркетплейсов)
    chart: dict[str, dict] = {}         # код → сегмент столбца «по магазинам»
    combo: dict[str, dict] = {}         # код → ряд комбинированной диаграммы
    pie: dict[str, dict] = {}           # код → сектор круговой диаграммы
    stores: list[dict] = []
    periods: list[str] = []
    has_formulas = False
    for mp in REPORTS:
        mp_accounts = [a for a in accounts if a.marketplace == mp]
        if not mp_accounts:
            continue
        defs = [d for d in await calc.list_defs(db, mp, only_active=True) if d.row_style != "header" and any(getattr(d, f) for f in _FLAGS) and (d.is_general or single)]
        if not defs:
            continue
        has_formulas = True
        by_code = {d.code: d for d in defs}
        codes = tuple(by_code)
        account_id = [a.id for a in mp_accounts] if (picked or marketplace is not None) else None     # агрегат по выбранным магазинам этого маркетплейса
        cur = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, account_id=account_id, codes=codes, row_filters=row_filters)
        before = await calc.evaluate(db, org_id=org_id, report=mp, d1=p1, d2=p2, granularity="total", account_id=account_id, codes=codes, row_filters=row_filters)
        periods = cur["periods"] or periods
        prev_by = {f["code"]: f for f in before["fields"]}
        for f in cur["fields"]:
            d = by_code[f["code"]]
            if d.on_dashboard:
                k = kpi.setdefault(f["code"], {**_look(f, description=f["description"], negative_style=f["negative_style"]), "position": d.position,
                                               "by_marketplace": [], "errors": []})
                k["by_marketplace"].append({"marketplace": mp, "title": REPORTS[mp], "value": f["values"].get("total"),
                                            "previous": prev_by[f["code"]]["values"].get("total"), "series": {p: f["values"].get(p) for p in cur["periods"]}})
                if f["error"]:
                    k["errors"].append(f"{REPORTS[mp]}: {f['error']}")
            if d.in_chart:
                chart.setdefault(f["code"], {**_look(f), "position": d.position})
            if d.in_combo:
                c = combo.setdefault(f["code"], {**_look(f), "position": d.position, "by_mp": {}, "line": bool(d.combo_line) or f["output_type"] == "percent"})
                c["by_mp"][mp] = {p: f["values"].get(p) for p in cur["periods"]}
            if d.in_pie:
                pc = pie.setdefault(f["code"], {**_look(f), "position": d.position, "values": []})
                pc["values"].append(f["values"].get("total"))
        for a in mp_accounts:                                     # значения по каждому магазину отдельно
            per = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity="total", account_id=a.id, codes=codes, row_filters=row_filters)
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
    chart_fields = [{k: v for k, v in f.items() if k != "position"} for f in chart_fields]
    if not chart_fields:                                          # сегменты не отмечены — столбцы по виджетам
        chart_fields = [{x: k[x] for x in ("code", "name", "color", "unit", "output_type", "decimals")} for k in kpis if k["output_type"] != "percent"]

    # комбинированная: ряд = сумма по маркетплейсам; процент — только если его задаёт один маркетплейс (иначе не складывается)
    combo_fields = []
    for c in sorted(combo.values(), key=lambda x: x["position"]):
        mps = c["by_mp"]
        if c["output_type"] == "percent":
            series = dict(next(iter(mps.values()))) if len(mps) == 1 else {}
        else:
            series = {p: _sum([m.get(p) for m in mps.values()], c["decimals"], c["output_type"]) for p in periods}
        if any(v is not None for v in series.values()):
            combo_fields.append({**{k: v for k, v in c.items() if k not in ("by_mp", "position")}, "series": series})
    # круговая: сектор = итог поля по выбранным магазинам; рисуются только положительные значения
    slices, pie_fields = [], []
    for pc in sorted(pie.values(), key=lambda x: x["position"]):
        pie_fields.append({k: v for k, v in pc.items() if k not in ("values", "position")})     # поля для разбивки по магазинам (значения — в stores)
        total = _sum(pc["values"], pc["decimals"], pc["output_type"])
        if total is not None and Decimal(total) > 0:
            slices.append({**{k: v for k, v in pc.items() if k not in ("values", "position")}, "value": total})
    return {
        "date_from": d1.isoformat(), "date_to": d2.isoformat(), "previous_from": p1.isoformat(), "previous_to": p2.isoformat(),
        "granularity": granularity, "periods": periods, "has_formulas": has_formulas, "account_ids": [str(x) for x in picked], "marketplace": marketplace,
        "has_data": any(v is not None for k in kpis for v in [k["total"], *(m["value"] for m in k["by_marketplace"])]) or bool(slices),
        "kpis": kpis, "chart_fields": chart_fields, "stores": stores,
        "combo": {"periods": periods, "fields": combo_fields} if combo_fields and periods else None,
        "pie": {"slices": slices, "fields": pie_fields} if slices else None,
    }
