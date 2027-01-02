"""Конструктор отчётов: значения общих полей расчётов, разрезанные по измерению (артикул, бренд, магазин…) и/или по периодам.

Измерения — белый список (app.calc.compile.DIMENSIONS), меры — общие поля расчётов; отчёт, заданный суперадмином, клиент лишь запрашивает
за свой период и свои магазины. Каждая сумма — та же формула, что в дашборде и P&L; проценты пересчитываются над итогами (Merger)."""
import re
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.calc.compile import DIMENSIONS
from app.models import SellerAccount
from app.services import calculations as calc
from app.services.combined import Merger, scope
from app.services.pnl import MAX_DAYS_DAILY

KINDS = ("bar", "columns", "line", "pie", "pivot", "table", "kpi", "abc", "waterfall", "xyz", "abcxyz")
GRANULARITIES = ("day", "week", "month", "quarter")
MAX_ROWS = 2000                                                     # строк без топ-N: защита от тяжёлых разрезов
MAX_GROUPS = 50000                                                  # групп в разрезе, из которых берётся топ-N


_CACHE: dict[tuple, tuple[float, dict]] = {}
CACHE_TTL = 120.0                                                    # секунд: повторное открытие «Аналитики» не пересчитывает тяжёлые разрезы
CACHE_MAX = 300


def cache_get(key: tuple) -> dict | None:
    hit = _CACHE.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    _CACHE.pop(key, None)
    return None


def cache_put(key: tuple, value: dict) -> None:
    if len(_CACHE) >= CACHE_MAX:
        now = time.monotonic()
        for k in [k for k, (t, _) in _CACHE.items() if t <= now] or [next(iter(_CACHE))]:
            _CACHE.pop(k, None)
    _CACHE[key] = (time.monotonic() + CACHE_TTL, value)


def prepare(kind: str, cfg: dict) -> dict:
    """Настройки с учётом вида. ABC: разрез по строке (не период), один показатель, без свёртки в «Прочее» — нужны все строки."""
    if kind == "abc":
        if cfg.get("rows") == "period" or cfg.get("columns") != "measures" or len(cfg.get("measures", [])) != 1:
            raise HTTPException(422, "ABC-анализ: выберите разрез в строках и один показатель")
        cfg = {**cfg, "top_n": 0, "other": False}
    if kind in ("xyz", "abcxyz"):
        two = kind == "abcxyz"
        if cfg.get("rows") == "period" or len(cfg.get("measures", [])) != (2 if two else 1):
            raise HTTPException(422, "ABC-XYZ: выберите разрез в строках, первым — показатель для ABC, вторым — для XYZ" if two else "XYZ: выберите разрез в строках и один показатель")
        if cfg.get("granularity", "month") == "total":
            raise HTTPException(422, "XYZ: нужна детализация по периодам (неделя, месяц…)")
        if not 0 < int(cfg.get("xyz_x", 10)) < int(cfg.get("xyz_y", 25)) <= 100:
            raise HTTPException(422, "XYZ: граница X должна быть меньше границы Y")
        cfg = {**cfg, "top_n": 0, "other": False, "columns": "measures" if two else "period"}
    if kind == "waterfall":
        if len(cfg.get("measures", [])) < 2:
            raise HTTPException(422, "Водопад: выберите начальный показатель и хотя бы один шаг")
        cfg = {**cfg, "rows": "period", "columns": "measures", "totals_only": True, "top_n": 0}
        cfg["negate"] = [m for m in cfg.get("negate", []) if m in cfg["measures"][1:]]
    return cfg


def period_keys(d1: date, d2: date, gran: str) -> list[str]:
    """Все ключи периодов в интервале — в том же виде, что отдаёт движок (нули для периодов без продаж нужны для коэффициента вариации)."""
    out: list[str] = []
    d = d1
    while d <= d2:
        if gran == "day":
            k = d.isoformat()
        elif gran == "week":
            y, w, _ = d.isocalendar()
            k = f"{y}-W{w:02d}"
        elif gran == "quarter":
            k = f"{d.year}-Q{(d.month - 1) // 3 + 1}"
        else:
            k = f"{d.year}-{d.month:02d}"
        if not out or out[-1] != k:
            out.append(k)
        d += timedelta(days=1)
    return out


def xyz(res: dict, cfg: dict) -> dict:
    """XYZ: коэффициент вариации (σ/среднее) ряда по периодам; периоды без значения — нули. X ≤ границы X %, Y ≤ границы Y %, Z — выше."""
    code = res["measures"][0]["code"]
    x_lim, y_lim = Decimal(str(cfg.get("xyz_x", 10))), Decimal(str(cfg.get("xyz_y", 25)))
    keys = period_keys(date.fromisoformat(res["date_from"]), date.fromisoformat(res["date_to"]), res["periods"] or cfg.get("granularity", "month"))
    enough = len(keys) >= 3
    rows, counts = {}, {"X": 0, "Y": 0, "Z": 0, "-": 0}
    for r in res["table"]:
        vs = [Decimal(r["cells"].get(k, {}).get(code) or 0) for k in keys]
        mean = sum(vs, Decimal(0)) / len(vs) if vs else Decimal(0)
        if not enough or mean <= 0:
            cls, cv = "-", None
        else:
            var = sum(((v - mean) ** 2 for v in vs), Decimal(0)) / len(vs)
            cv = var.sqrt() / mean * 100
            cls = "X" if cv <= x_lim else "Y" if cv <= y_lim else "Z"
        counts[cls] += 1
        rows[r["key"]] = {"mean": str(mean.quantize(Decimal("0.01"))), "cv": None if cv is None else str(cv.quantize(Decimal("0.1"))), "cls": cls, "series": [str(v.quantize(Decimal("0.01"))) for v in vs]}
    return {"rows": rows, "counts": counts, "periods": keys, "enough": enough, "limits": [int(x_lim), int(y_lim)]}


async def run_report(db: AsyncSession, kind: str, cfg: dict, **kw) -> dict:
    """Расчёт отчёта любого вида (включая ABC/XYZ/ABC-XYZ, которые собираются из одного или двух запросов)."""
    cfg = prepare(kind, cfg)
    if kind != "abcxyz":
        return finish(kind, await run(db, cfg=cfg, **kw), cfg)
    m_abc, m_xyz = cfg["measures"]
    a = finish("abc", await run(db, cfg={**cfg, "measures": [m_abc], "columns": "measures"}, **kw))
    x = await run(db, cfg={**cfg, "measures": [m_xyz], "columns": "period"}, **kw)
    z = xyz(x, cfg)
    matrix = {f"{i}{j}": {"count": 0, "amount": Decimal(0)} for i in "ABC" for j in "XYZ"}
    rows = {}
    for r in x["table"]:
        ab = a["abc"]["rows"].get(r["key"])
        zr = z["rows"][r["key"]]
        rows[r["key"]] = {**zr, "abc": ab["cls"] if ab else "-", "share": ab["share"] if ab else None}
        if ab and zr["cls"] in "XYZ" and ab["cls"] in "ABC":
            cell = matrix[f"{ab['cls']}{zr['cls']}"]
            cell["count"] += 1
            cell["amount"] += Decimal(next((t["cells"]["total"][m_abc] for t in a["table"] if t["key"] == r["key"]), None) or 0)
    return {**x, "xyz": {**z, "rows": rows}, "abc_measure": a["measures"][0], "matrix": {k: {"count": v["count"], "amount": str(v["amount"])} for k, v in matrix.items()}}


def finish(kind: str, res: dict, cfg: dict | None = None) -> dict:
    """ABC-анализ: доля и накопленная доля положительных значений, класс A — до 80 %, B — до 95 %, C — остальное. Строки уже по убыванию."""
    if kind == "waterfall":
        ms = res["measures"]
        if any(m["output_type"] == "percent" for m in ms):
            raise HTTPException(422, "Водопад: проценты не складываются — выберите суммы")
        return res
    if kind == "xyz":
        return {**res, "xyz": xyz(res, cfg or {})}
    if kind != "abc":
        return res
    m = res["measures"][0]["code"]
    vals = [(r["key"], Decimal(r["cells"]["total"][m])) for r in res["table"] if r["cells"]["total"][m] is not None and Decimal(r["cells"]["total"][m]) > 0]
    total = sum((v for _, v in vals), Decimal(0))
    acc, rows, counts = Decimal(0), {}, {"A": 0, "B": 0, "C": 0}
    for k, v in vals:
        before = acc / total * 100 if total else Decimal(0)         # класс по накопленной доле ДО строки: самый крупный всегда A
        acc += v
        cls = "A" if before < 80 else "B" if before < 95 else "C"
        counts[cls] += 1
        rows[k] = {"share": str((v / total * 100).quantize(Decimal("0.01"))), "cum": str((acc / total * 100).quantize(Decimal("0.01"))), "cls": cls}
    return {**res, "abc": {"rows": rows, "counts": counts, "positive_total": str(total)}}


def dimension_catalog() -> list[dict]:
    return [{"key": k, "title": v["title"], "reports": list(v["reports"])} for k, v in DIMENSIONS.items()]


def check_config(cfg: dict) -> None:
    """Проверка настроек отчёта (вызывается при сохранении): неизвестные измерения, число мер, сочетания «строки × столбцы»."""
    rows, cols = cfg.get("rows"), cfg.get("columns", "measures")
    if rows != "period" and rows not in DIMENSIONS:
        raise HTTPException(422, "Неизвестное измерение для строк")
    if cols not in ("measures", "period"):
        raise HTTPException(422, "Столбцы: показатели или периоды")
    if rows == "period" and cols == "period":
        raise HTTPException(422, "Периоды нельзя выбрать и в строки, и в столбцы")
    if cols == "period" and len(cfg.get("measures", [])) != 1:
        raise HTTPException(422, "Для столбцов-периодов выберите один показатель")
    if cfg.get("granularity", "month") not in GRANULARITIES:
        raise HTTPException(422, "Неизвестная детализация периода")


def _closure(general: dict, measures: list[str]) -> tuple[str, ...]:
    """Показатели + все поля, на которые они ссылаются через {код} (рекурсивно)."""
    out, todo = set(), list(measures)
    while todo:
        c = todo.pop()
        if c in out or c not in general:
            continue
        out.add(c)
        todo += re.findall(r"\{([A-Za-z0-9_]+)\}", general[c].expression or "")
    return tuple(out)


async def run(db: AsyncSession, *, org_id: uuid.UUID, cfg: dict, d1: date, d2: date, account_ids: list[uuid.UUID] | None = None,
              marketplace: str | None = None, row_filters: list | None = None) -> dict:
    check_config(cfg)
    rows_dim, cols = cfg["rows"], cfg.get("columns", "measures")
    measures: list[str] = list(cfg["measures"])
    gran = cfg.get("granularity", "month")
    if gran == "day" and (d2 - d1).days + 1 > MAX_DAYS_DAILY:       # длинный период по дням движок не считает: автоматически крупнее — по неделям
        gran = "week"
    by_period = rows_dim == "period" or cols == "period"
    sc = await scope(db, org_id, account_ids, marketplace)
    if rows_dim != "period":
        sc = {mp: a for mp, a in sc.items() if mp in DIMENSIONS[rows_dim]["reports"]}
    if not sc:
        raise HTTPException(409, "Нет подключённых магазинов, для которых доступен этот разрез")
    defs_by_mp: dict[str, dict] = {}
    metas: dict[str, dict] = {}
    data: dict[str, dict] = {}                                      # маркетплейс → ключ строки → код → ключ столбца → значение
    totals_mp: dict[str, dict] = {}
    for mp, accs in sc.items():
        defs = [d for d in await calc.list_defs(db, mp, only_active=True) if d.row_style != "header"]
        general = {d.code: d for d in defs if d.is_general}
        if any(m not in general for m in measures):
            continue                                                # у маркетплейса нет формулы одной из мер — в отчёт он не входит
        defs_by_mp[mp] = general
        codes = _closure(general, measures)                        # показатели и поля, на которые они ссылаются (проценты пересчитываются над итогами): лишнее не считаем
        aid = [a.id for a in accs] if (account_ids or marketplace) else None
        kw = dict(org_id=org_id, report=mp, d1=d1, d2=d2, account_id=aid, codes=codes, row_filters=row_filters)
        tot = await calc.evaluate(db, granularity="total", **kw)
        totals_mp[mp] = {f["code"]: f["values"].get("total") for f in tot["fields"]}
        for f in tot["fields"]:
            if f["code"] in general:
                metas.setdefault(f["code"], {"code": f["code"], "name": f["name"], "color": f["color"], "unit": f["unit"], "output_type": f["output_type"], "decimals": f["decimals"]})
        if cfg.get("totals_only"):                                  # водопад и карточки: нужны только итоги
            data[mp] = {}
        elif rows_dim == "period":
            r = await calc.evaluate(db, granularity=gran, **kw)
            data[mp] = {p: {f["code"]: {"total": f["values"].get(p)} for f in r["fields"]} for p in r["periods"]}
        else:
            r = await calc.evaluate(db, granularity=gran if cols == "period" else "total", dimension=rows_dim, **kw)
            data[mp] = {dv: {c: dict(vs) for c, vs in g.items()} for dv, g in r["groups"].items()}
            if len(data[mp]) > (MAX_GROUPS if cfg.get("top_n") else MAX_ROWS):
                raise HTTPException(422, "Слишком много строк: задайте «Топ строк» или выберите другое измерение")
    if not data:
        raise HTTPException(409, "Для выбранных показателей нет формул ни у одного подключённого маркетплейса")
    merger = Merger(defs_by_mp, metas)
    rkeys = sorted({k for d in data.values() for k in d})
    if rows_dim == "period":
        cols_keys = ["total"]
    elif cols == "period":
        cols_keys = sorted({b for d in data.values() for g in d.values() for vs in g.values() for b in vs if b != "total"}) + ["total"]
    else:
        cols_keys = ["total"]

    def merged(rk: str, ck: str, code: str) -> str | None:
        return merger.value({mp: {c: data[mp].get(rk, {}).get(c, {}).get(ck) for c in defs_by_mp[mp]} for mp in data}, code, metas[code])

    use = measures[:1] if cols == "period" else measures
    table = [{"key": rk, "cells": {ck: {m: merged(rk, ck, m) for m in use} for ck in cols_keys}} for rk in rkeys]
    totals = {m: merger.value({mp: dict(totals_mp[mp]) for mp in data}, m, metas[m]) for m in measures}
    if rows_dim != "period":                                        # порядок: по убыванию первой меры (или заданной), пустые в конце
        sort_code = cfg.get("sort") if cfg.get("sort") in use else use[0]
        ck = "total"
        table.sort(key=lambda r: (r["cells"][ck][sort_code] is None, -Decimal(r["cells"][ck][sort_code] or 0)))
    top = int(cfg.get("top_n") or 0)
    hidden = 0
    if rows_dim != "period" and top and len(table) > top:
        rest, table = table[top:], table[:top]
        hidden = len(rest)
        if cfg.get("other", True):                                  # «Прочее»: суммируемые меры складываются, проценты не складываются — «—»
            other = {"key": "__other__", "cells": {}}
            for ck in cols_keys:
                other["cells"][ck] = {}
                for m in use:
                    vs = [Decimal(r["cells"][ck][m]) for r in rest if r["cells"][ck][m] is not None]
                    other["cells"][ck][m] = None if (not vs or metas[m]["output_type"] == "percent") else str(sum(vs, Decimal(0)))
            table.append(other)
    labels: dict[str, str] = {}
    if rows_dim == "store":
        ids = [uuid.UUID(k) for k in rkeys]
        labels = {str(a.id): a.name for a in (await db.execute(select(SellerAccount).where(SellerAccount.id.in_(ids)))).scalars()} if ids else {}
    for r in table:
        r["label"] = "Прочее" if r["key"] == "__other__" else labels.get(r["key"], r["key"])
    return {"rows": rows_dim, "columns": [{"key": k, "label": "Итого" if k == "total" else k} for k in cols_keys], "measures": [metas[m] for m in use],
            "table": table, "totals": totals, "hidden_rows": hidden, "periods": gran if by_period else None,
            "date_from": d1.isoformat(), "date_to": d2.isoformat(), "marketplaces": [REPORTS[mp] for mp in data]}
