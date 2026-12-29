"""Дашборд целиком из формул администратора: виджеты, диаграммы по магазинам, комбинированная и круговая, динамика.

Здесь нет встроенных расчётов: берутся активные расчётные поля с отметками
  on_dashboard — виджет (ключевой показатель),   in_chart — сегмент столбцов «по магазинам» (только общие поля),
  in_pie — круговая и её столбцы-показатели (только общие поля),   in_dynamics — диаграмма «Динамика»,
  in_combo — диаграмма «Сравнение по периодам» (столбцы + линия).
Итоги по всем магазинам — общие поля (вкладка «Общие формулы»): суммы складываются, проценты и отношения пересчитываются по формуле над итогами
(Merger). Если в выборке один маркетплейс, в виджеты, «Динамику» и «Сравнение» добавляются и его собственные поля.
Динамика и сравнение отдают три среза: итог по выборке, по маркетплейсам и по магазинам.
Диаграмма без значений не отдаётся — интерфейс её не рисует."""
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import AnalyticsWidget, SellerAccount
from app.services import calculations as calc
from app.services.combined import Merger

_FLAGS = ("on_dashboard", "in_chart", "in_combo", "in_pie", "in_dynamics", "in_analytics")      # combo_line — не самостоятельный флаг, а вид поля в диаграмме сравнения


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
    widgets = list((await db.execute(select(AnalyticsWidget).where(AnalyticsWidget.is_active).order_by(AnalyticsWidget.position, AnalyticsWidget.created_at))).scalars())
    wcodes = {c for w in widgets for c in (w.fields or [])}          # поля блоков «Аналитики» считаются даже без отметок в формулах
    single = len({a.marketplace for a in accounts}) == 1             # в выборке один маркетплейс — доступны и его собственные (не общие) поля
    prev_len = (d2 - d1).days + 1
    p1, p2 = d1 - timedelta(days=prev_len), d1 - timedelta(days=1)

    kpi: dict[str, dict] = {}           # код → виджет (общий для маркетплейсов)
    flags: dict[str, dict] = {}         # код → флаги и описание поля для диаграмм
    metas: dict[str, dict] = {}         # код → вид поля (для пересчёта итогов)
    defs_by_mp: dict[str, dict] = {}
    cur_v: dict[str, dict[str, dict]] = {}      # маркетплейс → код → {период|total → значение}
    prev_v: dict[str, dict[str, dict]] = {}
    store_v: dict[str, dict[str, dict]] = {}    # id магазина → код → {период|total → значение}
    stores: list[dict] = []
    periods: set[str] = set()
    has_formulas = False
    for mp in REPORTS:
        mp_accounts = [a for a in accounts if a.marketplace == mp]
        if not mp_accounts:
            continue
        all_defs = [d for d in await calc.list_defs(db, mp, only_active=True) if d.row_style != "header"]
        flagged = {d.code: d for d in all_defs if (any(getattr(d, f) for f in _FLAGS) or d.code in wcodes) and (d.is_general or single)}
        if not flagged:
            continue
        has_formulas = True
        defs_by_mp[mp] = {d.code: d for d in all_defs if d.is_general or d.code in flagged}
        codes = tuple(defs_by_mp[mp])                          # + остальные общие поля: на них ссылаются проценты (пересчёт итога)
        account_id = [a.id for a in mp_accounts] if (picked or marketplace is not None) else None     # агрегат по выбранным магазинам этого маркетплейса
        cur = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, account_id=account_id, codes=codes, row_filters=row_filters)
        before = await calc.evaluate(db, org_id=org_id, report=mp, d1=p1, d2=p2, granularity="total", account_id=account_id, codes=codes, row_filters=row_filters)
        periods |= set(cur["periods"])
        cur_v[mp] = {f["code"]: f["values"] for f in cur["fields"]}
        prev_v[mp] = {f["code"]: f["values"] for f in before["fields"]}
        for f in cur["fields"]:
            d = flagged.get(f["code"])
            if d is None:
                if f["code"] in defs_by_mp[mp]:
                    metas.setdefault(f["code"], {**_look(f), "general": True})
                continue
            m = metas.setdefault(f["code"], {**_look(f), "general": bool(d.is_general)})
            fl = flags.setdefault(f["code"], {**_look(f), "position": d.position, "general": bool(d.is_general), "line": bool(d.combo_line) or f["output_type"] == "percent",
                                              **{x: False for x in _FLAGS}})
            for x in _FLAGS:
                fl[x] = fl[x] or bool(getattr(d, x))
            if d.on_dashboard:
                k = kpi.setdefault(f["code"], {**m, "description": f["description"], "negative_style": f["negative_style"], "position": d.position, "by_marketplace": [], "errors": []})
                k["by_marketplace"].append({"marketplace": mp, "title": REPORTS[mp], "value": f["values"].get("total"), "previous": prev_v[mp][f["code"]].get("total")})
                if f["error"]:
                    k["errors"].append(f"{REPORTS[mp]}: {f['error']}")
        for a in mp_accounts:                                     # значения по каждому магазину отдельно (итог и по периодам)
            per = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, account_id=a.id, codes=codes, row_filters=row_filters)
            store_v[str(a.id)] = {f["code"]: f["values"] for f in per["fields"]}
            stores.append({"id": str(a.id), "name": a.name, "marketplace": mp, "title": REPORTS[mp], "legal_entity": a.legal_entity,
                           "values": {f["code"]: f["values"].get("total") for f in per["fields"]}})
    plist = sorted(periods)
    merger = Merger(defs_by_mp, metas)

    def merged(source: dict[str, dict[str, dict]], code: str, key: str) -> str | None:        # итог по выборке: суммы складываются, проценты пересчитываются
        return merger.value({mp: {c: v.get(key) for c, v in vals.items()} for mp, vals in source.items()}, code, metas[code])

    def series_of(code: str) -> dict:
        by_mp = {mp: {p: v[code].get(p) for p in plist} for mp, v in cur_v.items() if code in v}
        by_store = {s["id"]: {p: store_v[s["id"]][code].get(p) for p in plist} for s in stores if code in store_v[s["id"]]}
        return {"series": {p: merged(cur_v, code, p) for p in plist}, "by_marketplace": by_mp, "by_store": by_store}

    in_scope = {a.marketplace for a in accounts}
    kpis = []
    for k in sorted(kpi.values(), key=lambda x: x["position"]):
        have = {m["marketplace"] for m in k["by_marketplace"]}
        k["errors"] += [f"{REPORTS[mp]}: нет формулы — маркетплейс в итог не входит" for mp in REPORTS if mp in in_scope and mp not in have and metas[k["code"]]["general"]]
        kpis.append({**{x: k[x] for x in ("code", "name", "output_type", "decimals", "unit", "description", "color", "negative_style", "errors")},
                     "total": merged(cur_v, k["code"], "total"), "previous": merged(prev_v, k["code"], "total"),
                     "by_marketplace": k["by_marketplace"], "series": {p: merged(cur_v, k["code"], p) for p in plist},
                     "series_by_marketplace": {m["marketplace"]: {p: cur_v[m["marketplace"]][k["code"]].get(p) for p in plist} for m in k["by_marketplace"]}})
    ordered = sorted(flags.values(), key=lambda x: x["position"])
    plain = lambda f: {k: v for k, v in f.items() if k not in ("position", "general", "line", *_FLAGS)}
    chart_fields = [plain(f) for f in ordered if f["in_chart"] and f["general"]]       # «По магазинам» — только общие формулы
    if not chart_fields:                                          # сегменты не отмечены — столбцы по виджетам
        chart_fields = [{x: k[x] for x in ("code", "name", "color", "unit", "output_type", "decimals")} for k in kpis if k["output_type"] != "percent" and metas[k["code"]]["general"]]

    # сравнение по периодам: итог по выборке + срезы по маркетплейсам и магазинам; процент пересчитывается над итогами
    combo_fields = []
    for f in ordered:
        if f["in_combo"]:
            c = {**plain(f), "line": f["line"], **series_of(f["code"])}
            if any(v is not None for v in c["series"].values()):
                combo_fields.append(c)
    # динамика: то же для полей с отметкой «Динамика»
    dyn_fields = []
    for f in ordered:
        if f["in_dynamics"]:
            c = {**plain(f), **series_of(f["code"])}
            if any(v is not None for v in c["series"].values()):
                dyn_fields.append(c)
    # круговая: сектор = итог поля по выбранным магазинам (только общие неотрицательные суммы); остальные отмеченные поля — столбцы справа
    pie_fields = [plain(f) for f in ordered if f["in_pie"] and f["general"] and f["output_type"] != "percent"]
    slices = []
    for f in pie_fields:
        total = merged(cur_v, f["code"], "total")
        if total is not None and Decimal(total) > 0:
            slices.append({**f, "value": total})
    # структура (раздел «Аналитика»): общие поля с отметкой, порядок — как задал суперадмин; значение и прошлый период по выборке
    structure = [{**plain(f), "total": merged(cur_v, f["code"], "total"), "previous": merged(prev_v, f["code"], "total")}
                 for f in ordered if f["in_analytics"] and f["general"]]
    structure = [s for s in structure if s["total"] is not None]
    out_widgets = []                                              # блоки, собранные суперадмином (раздел «Аналитика»)
    for w in widgets:
        fs = [flags[c] for c in (w.fields or []) if c in flags]
        item = {"id": str(w.id), "title": w.title, "kind": w.kind, "wide": w.wide, "fields": [plain(f) for f in fs], "data": None}
        if w.kind == "combo":
            cf = [{**plain(f), "line": f["line"], **series_of(f["code"])} for f in fs]
            cf = [c for c in cf if any(v is not None for v in c["series"].values())]
            item["data"] = {"periods": plist, "fields": cf} if cf and plist else None
        elif w.kind == "pie":
            sl = []
            for f in fs:
                t = merged(cur_v, f["code"], "total")
                if f["output_type"] != "percent" and t is not None and Decimal(t) > 0:
                    sl.append({**plain(f), "value": t})
            item["data"] = {"slices": sl} if sl else None
        elif w.kind == "stores":
            item["fields"] = [x for x in item["fields"] if x["output_type"] != "percent"]
            item["data"] = {} if item["fields"] and stores else None
        if item["data"] is not None:
            out_widgets.append(item)
    return {
        "widgets": out_widgets,
        "date_from": d1.isoformat(), "date_to": d2.isoformat(), "previous_from": p1.isoformat(), "previous_to": p2.isoformat(),
        "granularity": granularity, "periods": plist, "has_formulas": has_formulas, "account_ids": [str(x) for x in picked], "marketplace": marketplace,
        "has_data": any(v is not None for k in kpis for v in [k["total"], *(m["value"] for m in k["by_marketplace"])]) or bool(slices),
        "kpis": kpis, "chart_fields": chart_fields, "stores": stores,
        "combo": {"periods": plist, "fields": combo_fields} if combo_fields and plist else None,
        "dynamics": {"periods": plist, "fields": dyn_fields} if dyn_fields and plist else None,
        "pie": {"slices": slices, "fields": pie_fields} if slices else None,
        "structure": structure,
    }
