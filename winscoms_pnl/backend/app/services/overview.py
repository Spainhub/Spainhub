"""Сводка по всем магазинам организации: единый дашборд и сравнение маркетплейсов.

Каждый маркетплейс считается тем же движком P&L (financial/engine.py) в срезе по маркетплейсу, поэтому цифры
дашборда совпадают с отчётом P&L. Итог по организации — сумма по маркетплейсам, а не отдельный расчёт:
так видно, откуда взялось каждое число.

Метрики (все в валюте отчёта, суммы — строки Decimal):
  revenue   — чистая выручка (продажи минус возвраты; при ОСНО без НДС)
  logistics — логистика маркетплейса
  profit    — валовая прибыль: чистая выручка − затраты маркетплейса − себестоимость
Дополнительные: returns, units_sold, units_returned, return_rate_pct, avg_price, commission, commission_pct,
  marketplace_costs, cogs, profit_margin_pct, payout (начислено к выплате по данным маркетплейса).
Нет данных ≠ 0: недоступная метрика — value=null со статусом и причиной.
"""
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.financial import engine
from app.financial.engine import CENT, ZERO, LineResult, PeriodInputs
from app.integrations.registry import DATA_GAPS, GAP_NOTE, LOGISTICS_LINE_TYPES, MARKETPLACE_TITLES
from app.models import SellerAccount
from app.services import calculations as calc_service
from app.services import pnl as pnl_service

ADDITIVE = ["revenue", "returns", "sales_gross", "commission", "marketplace_costs", "logistics", "cogs", "profit", "payout"]
COUNTS = ["units_sold", "units_returned"]
LINE_FOR = {
    "revenue": "net_revenue", "returns": "returns", "sales_gross": "sales_gross", "commission": "commission",
    "marketplace_costs": "marketplace_costs", "logistics": "logistics", "cogs": "cogs", "profit": "gross_profit",
    "payout": "wb_for_pay",
}
SERIES_KEYS = ("revenue", "logistics", "profit")


def _m(value: Decimal | None, status: str, notes: list[str] | None = None, preliminary: Decimal | None = None) -> dict:
    return {"value": None if value is None else str(value), "status": status, "notes": notes or [],
            "preliminary": None if preliminary is None else str(preliminary)}


def _from_line(r: LineResult | None) -> dict:
    if r is None:
        return _m(None, "missing", ["Нет данных"])
    return _m(r.value, r.status, list(r.notes), r.preliminary)


def _ratio(num: Decimal | None, den: Decimal | None) -> Decimal | None:
    if num is None or den is None or den == 0:
        return None
    return (num / den * 100).quantize(CENT, rounding=ROUND_HALF_UP)


def _dec(m: dict) -> Decimal | None:
    return None if m["value"] is None else Decimal(m["value"])


def _sales_base(metrics: dict[str, dict]) -> Decimal | None:
    """База для процентов: продажи без НДС и без возвратов = чистая выручка + возвраты (при УСН = продажи)."""
    rev, ret = _dec(metrics["revenue"]), _dec(metrics["returns"])
    return None if rev is None else rev + (ret or ZERO)


def marketplace_metrics(inp: PeriodInputs, cfg: engine.Settings, marketplace: str) -> dict[str, dict]:
    """Метрики одного маркетплейса за один период (колонку)."""
    res = engine.compute_period(inp, cfg)
    out = {k: _from_line(res.get(line)) for k, line in LINE_FOR.items()}
    if not inp.has_import_data:                                            # нет импорта за период — «нет данных», не нули и не «заблокировано»
        out = {k: _m(None, "missing", ["Нет импортированных данных за период"]) for k in out}
    gap_types = DATA_GAPS.get(marketplace, frozenset())
    if gap_types & set(LOGISTICS_LINE_TYPES) and inp.has_import_data:
        out["logistics"] = _m(None, "missing", [GAP_NOTE[marketplace]])     # логистики в методе API нет — не 0
    if out["profit"]["value"] is not None and gap_types and inp.has_import_data:
        out["profit"]["notes"].append(GAP_NOTE[marketplace])               # прибыль без услуг вне отчёта — только ориентир
        if out["profit"]["status"] == "ok":
            out["profit"]["status"] = "incomplete"
    for k in COUNTS:
        v = inp.imports.get(k)
        out[k] = _m(None if v is None else v.quantize(Decimal(1)), "ok" if inp.has_import_data else "missing")
    if not inp.has_import_data:                                            # нет импорта за период — «нет данных», не нули
        for k in ("units_sold", "units_returned"):
            out[k] = _m(None, "missing", ["Нет импортированных данных за период"])
    units_sold, units_ret = _dec(out["units_sold"]), _dec(out["units_returned"])
    out["return_rate_pct"] = _m(_ratio(units_ret, units_sold), "ok" if units_sold else "missing")
    net_units = None if units_sold is None else units_sold - (units_ret or ZERO)
    revenue = _dec(out["revenue"])
    out["avg_price"] = _m(
        (revenue / net_units).quantize(CENT, rounding=ROUND_HALF_UP) if revenue is not None and net_units and net_units > 0 else None,
        "ok" if net_units and net_units > 0 else "missing")
    out["commission_pct"] = _m(_ratio(_dec(out["commission"]), _sales_base(out)),
                               out["commission"]["status"] if _dec(out["commission"]) is not None else "missing")
    out["profit_margin_pct"] = _m(_ratio(_dec(out["profit"]), _dec(out["revenue"])),
                                  out["profit"]["status"] if _dec(out["profit"]) is not None else "blocked")
    return out


def combine(per_mp: dict[str, dict[str, dict]]) -> dict[str, dict]:
    """Итог по организации = сумма по маркетплейсам; неполные части не прячутся."""
    total: dict[str, dict] = {}
    for k in ADDITIVE + COUNTS:
        vals, notes, bad, prelim = [], [], False, ZERO
        for mp, metrics in per_mp.items():
            m = metrics[k]
            title = MARKETPLACE_TITLES.get(mp, mp)
            v = _dec(m)
            if v is not None:
                vals.append(v)
                prelim += v
                if m["status"] not in ("ok",):
                    bad = True
                    notes.append(f"{title}: данные неполные")
            else:
                bad = True
                p = None if m["preliminary"] is None else Decimal(m["preliminary"])
                prelim += p or ZERO
                notes.append(f"{title}: {m['notes'][0] if m['notes'] else 'нет данных'}")
        if not vals:
            total[k] = _m(None, "missing" if not any(per_mp[mp][k]["status"] == "blocked" for mp in per_mp) else "blocked", notes,
                          prelim if prelim != ZERO else None)
        elif k == "profit" and any(_dec(per_mp[mp][k]) is None for mp in per_mp):
            total[k] = _m(None, "blocked", notes, prelim)             # прибыль нельзя выдавать по части магазинов
        else:
            total[k] = _m(sum(vals, ZERO), "incomplete" if bad else "ok", notes)
    us, ur = _dec(total["units_sold"]), _dec(total["units_returned"])
    total["return_rate_pct"] = _m(_ratio(ur, us), "ok" if us else "missing")
    net = None if us is None else us - (ur or ZERO)
    rev = _dec(total["revenue"])
    total["avg_price"] = _m((rev / net).quantize(CENT, rounding=ROUND_HALF_UP) if rev is not None and net and net > 0 else None, "ok" if net else "missing")
    total["commission_pct"] = _m(_ratio(_dec(total["commission"]), _sales_base(total)), "ok" if _dec(total["commission"]) is not None else "missing")
    total["profit_margin_pct"] = _m(_ratio(_dec(total["profit"]), rev), total["profit"]["status"] if _dec(total["profit"]) is not None else "blocked")
    return total


def _override(metrics: dict[str, dict], code: str, field: dict, value: str | None) -> None:
    """Подмена встроенного показателя значением расчётного поля администратора (вкладка «Расчёты»)."""
    note = f"Рассчитано по формуле администратора: {field['name']}"
    metrics[code] = _m(None if value is None else Decimal(value), "ok" if value is not None else "missing",
                       [note] if value is not None else [note, "Нет данных за период или деление на ноль"])
    rev, prof = _dec(metrics["revenue"]), _dec(metrics["profit"])
    if code in ("revenue", "profit"):
        metrics["profit_margin_pct"] = _m(_ratio(prof, rev), "ok" if prof is not None else "blocked")


async def apply_calculations(db: AsyncSession, *, org_id: uuid.UUID, mp: str, d1: date, d2: date, p1: date, p2: date, granularity: str,
                             total: dict, prev: dict, series: dict[str, dict]) -> list[str]:
    """Если у отчёта есть активные расчётные поля revenue / logistics / profit — дашборд берёт их значения вместо встроенных формул.
    Возвращает коды подменённых показателей. Ошибка в формуле не ломает дашборд: остаётся встроенный расчёт."""
    defs = {d.code for d in await calc_service.list_defs(db, mp, only_active=True)} & set(calc_service.DASHBOARD_CODES)
    if not defs:
        return []
    codes = tuple(sorted(defs))
    cur = await calc_service.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, codes=codes)
    before = await calc_service.evaluate(db, org_id=org_id, report=mp, d1=p1, d2=p2, granularity="total", codes=codes)
    done: list[str] = []
    for f in cur["fields"]:
        if f["error"]:
            continue
        done.append(f["code"])
        _override(total, f["code"], f, f["values"].get("total"))
        for k, m in series.items():
            _override(m, f["code"], f, f["values"].get(k))
    for f in before["fields"]:
        if not f["error"]:
            _override(prev, f["code"], f, f["values"].get("total"))
    return sorted(done)


@dataclass
class _Slice:
    periods: list[PeriodInputs]
    total: PeriodInputs
    quality: dict


async def build_overview(db: AsyncSession, *, org_id: uuid.UUID, d1: date, d2: date, granularity: str, currency: str | None) -> dict:
    cfg = await pnl_service.load_settings(db, org_id)
    counts = dict((await db.execute(
        select(SellerAccount.marketplace, func.count()).where(
            SellerAccount.organization_id == org_id, SellerAccount.status != "disconnected").group_by(SellerAccount.marketplace))).all())
    if not counts:
        raise HTTPException(409, "Нет подключённых магазинов. Подключите маркетплейс в разделе «Подключения».")
    cur = await pnl_service.resolve_currency(db, org_id, None, d1, d2, currency)
    prev_len = (d2 - d1).days + 1
    p1, p2 = d1 - timedelta(days=prev_len), d1 - timedelta(days=1)

    keys: list[str] = []
    marketplaces: list[dict] = []
    per_total: dict[str, dict[str, dict]] = {}
    per_prev: dict[str, dict[str, dict]] = {}
    series_by_mp: dict[str, dict[str, dict[str, dict]]] = {}
    coverage: dict[str, dict] = {}
    for mp in sorted(counts, key=lambda m: list(MARKETPLACE_TITLES).index(m) if m in MARKETPLACE_TITLES else 99):
        data = await pnl_service.load_report_data(db, org_id=org_id, account_id=None, d1=d1, d2=d2, granularity=granularity, currency=cur, marketplace=mp)
        prev = await pnl_service.load_report_data(db, org_id=org_id, account_id=None, d1=p1, d2=p2, granularity="total", currency=cur, marketplace=mp)
        per_total[mp] = marketplace_metrics(data.total, cfg, mp)
        per_prev[mp] = marketplace_metrics(prev.total, cfg, mp)
        keys = [p.key for p in data.periods]
        series_by_mp[mp] = {p.key: marketplace_metrics(p, cfg, mp) for p in data.periods}
        calculated = await apply_calculations(db, org_id=org_id, mp=mp, d1=d1, d2=d2, p1=p1, p2=p2, granularity=granularity,
                                              total=per_total[mp], prev=per_prev[mp], series=series_by_mp[mp])
        coverage[mp] = data.coverage
        marketplaces.append({
            "marketplace": mp, "title": MARKETPLACE_TITLES.get(mp, mp), "accounts": counts[mp],
            "has_data": data.total.has_import_data, "metrics": per_total[mp], "previous": {k: per_prev[mp][k] for k in per_prev[mp]},
            "series": {k: {m: series_by_mp[mp][k][m] for m in SERIES_KEYS} for k in keys},
            "coverage": {"days_in_range": data.coverage["days_in_range"], "days_with_data": data.coverage["days_with_data"],
                         "missing_days_count": data.coverage["missing_days_count"]},
            "needs_attention": data.quality["import_issues"], "calculated": calculated,
        })
    total = combine(per_total)
    total_prev = combine(per_prev)
    return {
        "date_from": d1.isoformat(), "date_to": d2.isoformat(), "previous_from": p1.isoformat(), "previous_to": p2.isoformat(),
        "granularity": granularity, "currency": cur, "tax_regime": cfg.regime, "periods": keys,
        "total": {"metrics": total, "previous": total_prev,
                  "series": {k: {m: combine({mp: series_by_mp[mp][k] for mp in series_by_mp})[m] for m in SERIES_KEYS} for k in keys}},
        "marketplaces": marketplaces,
        "has_any_data": any(m["has_data"] for m in marketplaces),
    }
