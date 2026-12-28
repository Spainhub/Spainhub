"""Суперадминистратор настраивает сверку: правила (что показывать и с чем сравнивать), каталог доступных полей и просмотр всех сырых данных."""
import re
from collections import defaultdict
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_platform_admin
from app.db.session import get_session
from app.models import FinanceSummary, ReconciliationRule
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/reconciliation", tags=["reconciliation-admin"])
SOURCES = ("wb_report", "ozon_balance")
RAW_ENDPOINTS = {"wb_report": "wb:sales-reports/detailed"}


class RuleIn(BaseModel):
    source: str = Field(pattern="^(wb_report|ozon_balance)$")
    code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_]+$")
    title: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(compare|info|list)$")
    theirs_path: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$")
    agg: str = Field(default="number", pattern="^(number|sum|text)$")
    ours_kind: str = Field(default="none", pattern="^(none|raw_sum|entry_sum|accrual_sum)$")
    ours_ref: str | None = Field(default=None, max_length=200, pattern=r"^(\*|[A-Za-z0-9_]+(,\s*[A-Za-z0-9_]+)*)$")
    theirs_abs: bool = False
    ours_abs: bool = False
    tolerance: Decimal = Field(default=Decimal("1.00"), ge=0, le=1_000_000)
    hint: str | None = Field(default=None, max_length=1000)
    enabled: bool = True
    position: int | None = None


class OrderIn(BaseModel):
    ids: list[int] = Field(max_length=500)


def _out(r: ReconciliationRule) -> dict:
    return {c.name: getattr(r, c.name) for c in ReconciliationRule.__table__.columns if c.name != "updated_at"}


def _check(b: RuleIn) -> None:
    if b.kind == "compare" and b.ours_kind == "none":
        raise HTTPException(422, "Для сравнения укажите, с чем сравнивать у нас (поле строк отчёта или типы сумм)")
    if b.ours_kind != "none" and not b.ours_ref:
        raise HTTPException(422, "Укажите поле или типы сумм для нашей стороны")
    if b.ours_kind == "raw_sum" and b.source != "wb_report":
        raise HTTPException(422, "Сумма по строкам отчёта доступна только для сводок Wildberries; для Ozon используйте типы сумм")
    if b.ours_ref == "*" and b.ours_kind != "accrual_sum":
        raise HTTPException(422, "«*» (все статьи) допустимо только для начислений")
    if b.ours_kind == "accrual_sum" and b.source != "ozon_balance":
        raise HTTPException(422, "Начисления есть только у Ozon")


@router.get("/rules")
async def list_rules(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(ReconciliationRule).order_by(ReconciliationRule.source, ReconciliationRule.position, ReconciliationRule.id))).scalars()
    return [_out(r) for r in rows]


@router.post("/rules", status_code=status.HTTP_201_CREATED)
async def create_rule(body: RuleIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    _check(body)
    pos = body.position if body.position is not None else ((await db.execute(select(func.coalesce(func.max(ReconciliationRule.position), 0)).where(ReconciliationRule.source == body.source))).scalar() + 10)
    r = ReconciliationRule(**{**body.model_dump(), "position": pos})
    db.add(r)
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Правило с таким кодом уже есть")
    return _out(r)


@router.put("/rules/{rule_id}")
async def update_rule(rule_id: int, body: RuleIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    _check(body)
    r = await db.get(ReconciliationRule, rule_id)
    if r is None:
        raise HTTPException(404, "Правило не найдено")
    for k, v in body.model_dump().items():
        if k == "position" and v is None:
            continue
        setattr(r, k, v)
    r.updated_at = func.now()
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Правило с таким кодом уже есть")
    await db.refresh(r)
    return _out(r)


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(rule_id: int, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await db.execute(delete(ReconciliationRule).where(ReconciliationRule.id == rule_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/rules-order", status_code=status.HTTP_204_NO_CONTENT)
async def reorder(body: OrderIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    for i, rid in enumerate(body.ids):
        await db.execute(update(ReconciliationRule).where(ReconciliationRule.id == rid).values(position=(i + 1) * 10))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _flatten(v, prefix: str, out: dict, depth: int = 0) -> None:
    if isinstance(v, dict) and depth < 5:
        for k, x in v.items():
            _flatten(x, f"{prefix}.{k}" if prefix else str(k), out, depth + 1)
    elif isinstance(v, list) and depth < 5:
        out.setdefault(prefix, v)
        for i, x in enumerate(v[:3]):
            _flatten(x, f"{prefix}.{i}", out, depth + 1)
    else:
        out[prefix] = v


@router.get("/catalog")
async def catalog(source: str = Query(pattern="^(wb_report|ozon_balance)$"), _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Что можно выбрать при настройке: пути в сводке маркетплейса (из реально полученных сводок), поля строк отчёта и типы сумм (наша сторона)."""
    pay = (await db.execute(select(FinanceSummary.payload).where(FinanceSummary.kind == source).order_by(FinanceSummary.fetched_at.desc()).limit(300))).scalars().all()
    paths: dict[str, dict] = {}
    for p in pay:
        flat: dict = {}
        _flatten(p, "", flat)
        for k, v in flat.items():
            e = paths.setdefault(k, {"path": k, "type": type(v).__name__, "sample": None, "count": 0})
            e["count"] += 1
            if e["sample"] is None and v not in (None, ""):
                e["sample"] = str(v)[:80]
    raw_fields = []
    if source in RAW_ENDPOINTS:
        raw_fields = [r[0] for r in (await db.execute(text("SELECT field FROM schema_fields WHERE endpoint = :e AND value_type IN ('int','float','str') ORDER BY field"), {"e": RAW_ENDPOINTS[source]})).all()]
    line_types = [r[0] for r in (await db.execute(text("SELECT DISTINCT line_type FROM financial_entries ORDER BY 1 LIMIT 200"))).all()]
    classes = [r[0] for r in (await db.execute(text("SELECT code FROM accrual_classes ORDER BY position, code"))).all()] + ["_none"] if source == "ozon_balance" else []
    return {"paths": sorted(paths.values(), key=lambda x: x["path"]), "raw_fields": raw_fields, "line_types": line_types, "accrual_classes": classes}


@router.get("/raw")
async def raw_list(source: str = Query(pattern="^(wb_report|ozon_balance)$"), org_id: str | None = None, account_id: str | None = None,
                   limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                   _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Все полученные сводки маркетплейсов (по всем организациям) с полным содержимым — чтобы выбрать, что сверять."""
    where, args = ["f.kind = :k"], {"k": source, "lim": limit, "off": offset}
    if org_id:
        where.append("f.organization_id::text = :org")
        args["org"] = org_id
    if account_id:
        where.append("f.seller_account_id::text = :acc")
        args["acc"] = account_id
    w = " AND ".join(where)
    total = (await db.execute(text(f"SELECT count(*) FROM finance_summaries f WHERE {w}"), args)).scalar()
    rows = (await db.execute(text(f"""SELECT f.id, o.name, a.name, f.external_id, f.period_from, f.period_to, f.fetched_at, f.excluded, f.payload, f.seller_account_id::text
        FROM finance_summaries f JOIN organizations o ON o.id = f.organization_id JOIN seller_accounts a ON a.id = f.seller_account_id
        WHERE {w} ORDER BY f.period_from DESC, f.id DESC LIMIT :lim OFFSET :off"""), args)).all()
    return {"total": total, "items": [{"id": r[0], "org": r[1], "account": r[2], "external_id": r[3], "period_from": r[4].isoformat(), "period_to": r[5].isoformat(),
                                      "fetched_at": r[6].isoformat(), "excluded": r[7], "payload": r[8], "account_id": r[9]} for r in rows]}


class ExcludeIn(BaseModel):
    excluded: bool


@router.put("/raw/{summary_id}", status_code=status.HTTP_204_NO_CONTENT)
async def set_excluded(summary_id: int, body: ExcludeIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Включить или исключить сводку из сверки (она остаётся в списке сырых данных)."""
    await db.execute(update(FinanceSummary).where(FinanceSummary.id == summary_id).values(excluded=body.excluded))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/records")
async def records(account_id: str, report_id: str | None = None, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                  _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Сырые строки отчёта WB магазина (по умолчанию — все; report_id — только одного отчёта) с нашей нормализацией рядом."""
    where, args = ["r.seller_account_id::text = :acc", "r.source_endpoint = 'wb:sales-reports/detailed'"], {"acc": account_id, "lim": limit, "off": offset}
    if report_id:
        where.append("r.payload->>'reportId' = :rid")
        args["rid"] = report_id
    w = " AND ".join(where)
    total = (await db.execute(text(f"SELECT count(*) FROM raw_records r WHERE {w}"), args)).scalar()
    rows = (await db.execute(text(f"""SELECT r.id, r.source_id, r.payload, t.entry_date, t.category, t.status
        FROM raw_records r LEFT JOIN financial_transactions t ON t.raw_record_id = r.id WHERE {w} ORDER BY r.source_id DESC LIMIT :lim OFFSET :off"""), args)).all()
    return {"total": total, "items": [{"id": r[0], "source_id": r[1], "payload": r[2], "entry_date": r[3].isoformat() if r[3] else None, "category": r[4], "status": r[5]} for r in rows]}
