"""Сводный отчёт по всем маркетплейсам: значения общих полей (is_general), просуммированные по выбранным магазинам.

Каждый маркетплейс считается по своей формуле общего поля, затем значения за период складываются; проценты и отношения пересчитываются
по той же формуле над сложенными итогами (см. Merger). Маркетплейс без магазинов в выборе (или без формулы поля) в сводку не входит."""
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.calc.expr import SCALAR_FUNCS, Bin, Calc, Call, Cmp, Neg, Num, parse
from app.models import SellerAccount
from app.services import calculations as calc


def _is_pure(node) -> bool:
    """Выражение только из чисел, ссылок {код}, арифметики и ABS/ROUND/MIN/MAX/IF — его можно пересчитать над итогами."""
    if isinstance(node, (Num, Calc)):
        return True
    if isinstance(node, Neg):
        return _is_pure(node.x)
    if isinstance(node, (Bin, Cmp)):
        return _is_pure(node.l) and _is_pure(node.r)
    return isinstance(node, Call) and node.name in SCALAR_FUNCS and all(_is_pure(a) for a in node.args)


def _has_div(node) -> bool:
    if isinstance(node, Bin):
        return node.op == "/" or _has_div(node.l) or _has_div(node.r)
    if isinstance(node, Neg):
        return _has_div(node.x)
    return isinstance(node, Call) and any(_has_div(a) for a in node.args)


def _calc(node, get) -> Decimal | None:
    """Значение выражения над итогами; None — если какого-то значения нет или деление на ноль (как NULLIF в SQL)."""
    if isinstance(node, Num):
        return node.value
    if isinstance(node, Calc):
        return get(node.code)
    if isinstance(node, Neg):
        v = _calc(node.x, get)
        return None if v is None else -v
    if isinstance(node, Bin):
        a, b = _calc(node.l, get), _calc(node.r, get)
        if a is None or b is None:
            return None
        if node.op == "/":
            return None if b == 0 else a / b
        return a + b if node.op == "+" else a - b if node.op == "-" else a * b
    if node.name == "IF":
        c = node.args[0]
        a, b = _calc(c.l, get), _calc(c.r, get)
        if a is None or b is None:
            return None
        ok = {"=": a == b, "<>": a != b, ">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[c.op]
        return _calc(node.args[1 if ok else 2], get)
    if node.name == "ROUND":
        v = _calc(node.args[0], get)
        return None if v is None else v.quantize(Decimal(1).scaleb(-int(node.args[1].value)), rounding=ROUND_HALF_UP)
    vals = [_calc(x, get) for x in node.args]
    if any(v is None for v in vals):
        return None
    return abs(vals[0]) if node.name == "ABS" else (min(vals) if node.name == "MIN" else max(vals))


class Merger:
    """Итог по нескольким маркетплейсам для общих полей.

    Суммы (деньги, штуки) складываются. Проценты и отношения (формула с делением) не складываются — их пересчитывают по той же
    формуле над уже сложенными итогами: «Маржа %» = Прибыль / Выручка по всем магазинам, а не среднее по маркетплейсам.
    Это возможно, если формула у всех маркетплейсов одинакова и состоит только из ссылок {код}, чисел и арифметики; иначе процент
    в сводке — «—» (по маркетплейсу он виден в его отчёте). Если в выборке один маркетплейс, берётся его значение как есть."""

    def __init__(self, defs: dict[str, dict], metas: dict[str, dict]):          # defs: маркетплейс → {код → CalculationField}; metas: код → описание поля (output_type, decimals)
        self.defs, self.metas = defs, metas
        self._ast: dict[str, object | None] = {}

    def _formula(self, code: str):
        if code not in self._ast:
            exprs = {d[code].expression.strip() for d in self.defs.values() if code in d}
            ast = None
            if len(exprs) == 1:
                try:
                    a = parse(next(iter(exprs)))
                    ast = a if _is_pure(a) else None
                except Exception:
                    ast = None
            self._ast[code] = ast
        return self._ast[code]

    def value(self, per_mp: dict[str, dict[str, str | None]], code: str, meta: dict, _seen: frozenset = frozenset()) -> str | None:
        """per_mp: маркетплейс → {код → значение} (на один период/итог)."""
        vals = [v[code] for v in per_mp.values() if v.get(code) is not None]
        n = meta["decimals"] if meta["decimals"] is not None else (0 if meta["output_type"] == "integer" else 2)
        if len(per_mp) == 1:
            return next(iter(per_mp.values())).get(code)
        ast = self._formula(code)
        ratio = meta["output_type"] == "percent" or (ast is not None and _has_div(ast))
        if not ratio:
            return _add(vals, meta["decimals"], meta["output_type"])
        if ast is None or code in _seen:
            return None
        metas = self.metas

        def get(c: str):
            if c not in metas:
                return None
            r = self.value(per_mp, c, metas[c], _seen | {code})
            return None if r is None else Decimal(r)

        res = _calc(ast, get)
        return None if res is None else str(res.quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


def _add(values: list[str | None], decimals: int | None, output_type: str) -> str | None:
    vals = [Decimal(v) for v in values if v is not None]
    if not vals or output_type == "percent":
        return None
    n = decimals if decimals is not None else (0 if output_type == "integer" else 2)
    return str(sum(vals, Decimal(0)).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


async def scope(db: AsyncSession, org_id: uuid.UUID, picked: list[uuid.UUID] | None, marketplace: str | None = None) -> dict[str, list[SellerAccount]]:
    """Магазины в выборке по маркетплейсам: все подключённые или выбранные (+ необязательный фильтр маркетплейса)."""
    accounts = list((await db.execute(select(SellerAccount).where(SellerAccount.organization_id == org_id, SellerAccount.status != "disconnected").order_by(SellerAccount.created_at))).scalars())
    if marketplace is not None:
        if marketplace not in REPORTS:
            raise HTTPException(422, "Неизвестный маркетплейс")
        accounts = [a for a in accounts if a.marketplace == marketplace]
    if picked:
        accounts = [a for a in accounts if a.id in picked]
    return {mp: [a for a in accounts if a.marketplace == mp] for mp in REPORTS if any(a.marketplace == mp for a in accounts)}


async def evaluate_all(db: AsyncSession, *, org_id: uuid.UUID, d1: date, d2: date, granularity: str, account_id: list[uuid.UUID] | None = None,
                       row_filters: list | None = None) -> dict:
    by_mp = await scope(db, org_id, account_id)
    if not by_mp:
        raise HTTPException(409, "Нет подключённых магазинов. Подключите маркетплейс в разделе «Подключения».")
    parts: list[tuple[str, dict]] = []
    meta: dict[str, dict] = {}
    defs: dict[str, dict] = {}
    for mp, accs in by_mp.items():
        gen = {d.code: d for d in await calc.list_defs(db, mp, only_active=True) if d.is_general}
        codes = tuple(gen)
        defs[mp] = gen
        if not codes:
            continue
        r = await calc.evaluate(db, org_id=org_id, report=mp, d1=d1, d2=d2, granularity=granularity, account_id=[a.id for a in accs] if account_id else None,
                                codes=codes, row_filters=row_filters)
        parts.append((mp, r))
        pos = {d.code: d.position for d in await calc.list_defs(db, mp)}
        for f in r["fields"]:
            m = meta.setdefault(f["code"], {**{k: v for k, v in f.items() if k not in ("values", "error")}, "position": pos.get(f["code"], 0), "errors": []})
            m["position"] = min(m["position"], pos.get(f["code"], 0))
            if f["error"]:
                m["errors"].append(f"{REPORTS[mp]}: {f['error']}")
    periods: list[str] = []
    for _, r in parts:
        periods += [p for p in r["periods"] if p not in periods]
    periods.sort()
    merger = Merger(defs, meta)
    keyed = {mp: {f["code"]: f["values"] for f in r["fields"]} for mp, r in parts}
    fields = []
    for code, m in sorted(meta.items(), key=lambda kv: kv[1]["position"]):
        if m.get("hidden"):                                           # служебное общее поле участвует в расчётах, но в сводке не показывается
            continue
        cells = {k: merger.value({mp: {c: v.get(k) for c, v in vals.items()} for mp, vals in keyed.items()}, code, m) for k in [*periods, "total"]}
        holders = {mp for mp, d in defs.items() if code in d}
        gaps = [f"{REPORTS[mp]}: нет формулы" for mp in by_mp if mp not in holders]                    # маркетплейс в выборке, но поле для него не задано
        gaps += [e for e in m["errors"]]                                                              # формула маркетплейса не вычислилась
        warn = f"Итог неполный — {'; '.join(gaps)}" if gaps and any(c is not None for c in cells.values()) else None
        fields.append({**{k: v for k, v in m.items() if k not in ("position", "errors")}, "error": "; ".join(m["errors"]) or None, "warning": warn, "values": cells})
    return {"periods": periods, "fields": fields}


# ------------------------------- доступная детализация -------------------------------
FULL = ["day", "week", "month", "quarter", "total"]
MONTHLY = ["month", "total"]


async def granularities(db: AsyncSession, org_id: uuid.UUID, picked: list[uuid.UUID] | None, marketplace: str | None = None) -> dict:
    """Какие разбивки по периодам имеет смысл показывать — по тем данным, что реально загружены.

    Wildberries отдаёт строки по датам операций: дни, недели, месяцы, кварталы и итог. Ozon: если загружены дневные отчёты — то же самое;
    если только месячные — месяцы и итог. Для нескольких магазинов — пересечение: период, которого нет хотя бы у одного, не показывается
    (иначе месячные данные Ozon «прилипли» бы к последнему дню месяца рядом с дневными данными Wildberries)."""
    from app.integrations.ozon.client import DAY_ENDPOINT
    from app.models import RawRecord
    by_mp = await scope(db, org_id, picked, marketplace)
    allowed = list(FULL)
    for mp, accs in by_mp.items():
        if mp != "ozon":
            continue
        for a in accs:
            daily = (await db.execute(select(RawRecord.id).where(RawRecord.seller_account_id == a.id, RawRecord.source_endpoint == DAY_ENDPOINT).limit(1))).first()
            if not daily:
                allowed = [g for g in allowed if g in MONTHLY]
    return {"granularities": allowed, "default": "month" if "month" in allowed else allowed[0]}
