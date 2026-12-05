"""Сводный отчёт по всем маркетплейсам: значения общих полей (is_general), просуммированные по выбранным магазинам.

Каждый маркетплейс считается по своей формуле общего поля, затем значения за период складываются. Проценты не складываются — в сводке
у них «—» (процент по маркетплейсу виден в его отчёте). Маркетплейс без магазинов в выборе (или без формулы поля) в сводку не входит."""
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import SellerAccount
from app.services import calculations as calc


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
    for mp, accs in by_mp.items():
        codes = tuple(d.code for d in await calc.list_defs(db, mp, only_active=True) if d.is_general)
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
    fields = []
    for code, m in sorted(meta.items(), key=lambda kv: kv[1]["position"]):
        cells = {k: _add([r_f["values"].get(k) for _, r in parts for r_f in r["fields"] if r_f["code"] == code], m["decimals"], m["output_type"]) for k in [*periods, "total"]}
        fields.append({**{k: v for k, v in m.items() if k not in ("position", "errors")}, "error": "; ".join(m["errors"]) or None, "values": cells})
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
