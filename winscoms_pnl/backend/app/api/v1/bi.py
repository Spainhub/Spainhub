"""Конструктор отчётов: суперадмин создаёт диаграммы и сводные таблицы (admin), клиенты запрашивают готовые данные за свой период (org)."""
import uuid
from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_platform_admin
from app.api.v1.calculations import parse_accounts
from app.db.session import get_session
from app.models import BiReport
from app.services import audit, bi
from app.services.bi_export import build_bi_xlsx
from app.services import report_filters as rfs
from app.services.auth import AuthContext

admin_router = APIRouter(prefix="/admin/bi", tags=["bi-admin"])
org_router = APIRouter(prefix="/orgs/{org_id}/bi", tags=["bi"])


class Config(BaseModel):
    rows: str = Field(max_length=32)                                        # period | ключ измерения
    columns: Literal["measures", "period"] = "measures"
    measures: list[str] = Field(min_length=1, max_length=8)
    granularity: Literal["day", "week", "month", "quarter"] = "month"
    sort: str | None = Field(default=None, max_length=64)
    top_n: int = Field(default=20, ge=0, le=200)                            # 0 — без ограничения
    other: bool = True                                                      # хвост за пределами топ-N → строка «Прочее»
    totals: bool = True
    xyz_x: int = Field(default=10, ge=1, le=99)                              # XYZ: граница класса X, % вариации
    xyz_y: int = Field(default=25, ge=2, le=100)
    negate: list[str] = Field(default_factory=list, max_length=8)           # водопад: эти шаги вычитаются (берётся модуль значения)
    heat: bool = False                                                      # тепловая заливка (сводная)


class ReportIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    kind: Literal["bar", "columns", "line", "pie", "pivot", "table", "kpi", "abc", "waterfall", "xyz", "abcxyz"]
    config: Config
    wide: bool = True
    position: int = 0
    is_active: bool = True


def out(r: BiReport) -> dict:
    return {"id": str(r.id), "title": r.title, "kind": r.kind, "config": r.config, "wide": r.wide, "position": r.position, "is_active": r.is_active}


@admin_router.get("/catalog")
async def catalog(_: AuthContext = Depends(require_platform_admin)):
    return {"dimensions": bi.dimension_catalog(), "kinds": list(bi.KINDS), "granularities": list(bi.GRANULARITIES)}


@admin_router.get("/reports")
async def list_reports(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return [out(r) for r in (await db.execute(select(BiReport).order_by(BiReport.position, BiReport.created_at))).scalars()]


@admin_router.post("/reports", status_code=status.HTTP_201_CREATED)
async def create_report(body: ReportIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    cfg = bi.prepare(body.kind, body.config.model_dump())
    bi.check_config(cfg)
    r = BiReport(title=body.title, kind=body.kind, config=cfg, wide=body.wide, position=body.position, is_active=body.is_active)
    db.add(r)
    await db.flush()
    audit.record(db, "bi_report.created", actor=ctx.user.id, ip=client_ip(request), report=str(r.id), title=r.title)
    return out(r)


@admin_router.put("/reports/{report_id}")
async def update_report(report_id: uuid.UUID, body: ReportIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    r = await db.get(BiReport, report_id)
    if r is None:
        raise HTTPException(404, "Отчёт не найден")
    cfg = bi.prepare(body.kind, body.config.model_dump())
    bi.check_config(cfg)
    r.title, r.kind, r.config, r.wide, r.position, r.is_active = body.title, body.kind, cfg, body.wide, body.position, body.is_active
    r.updated_at = datetime.now(timezone.utc)
    await db.flush()
    audit.record(db, "bi_report.updated", actor=ctx.user.id, ip=client_ip(request), report=str(r.id), title=r.title)
    return out(r)


@admin_router.delete("/reports/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report(report_id: uuid.UUID, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)) -> Response:
    r = await db.get(BiReport, report_id)
    if r is None:
        raise HTTPException(404, "Отчёт не найден")
    await db.delete(r)
    audit.record(db, "bi_report.deleted", actor=ctx.user.id, ip=client_ip(request), report=str(report_id), title=r.title)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PreviewIn(BaseModel):
    kind: str = "table"
    config: Config


@org_router.get("/reports")
async def published(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Опубликованные отчёты для раздела «Аналитика» (без данных: данные — отдельным запросом по периоду)."""
    return [out(r) for r in (await db.execute(select(BiReport).where(BiReport.is_active).order_by(BiReport.position, BiReport.created_at))).scalars()]


@org_router.get("/reports/{report_id}/data")
async def data(report_id: uuid.UUID, date_from: date, date_to: date, account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000),
               marketplace: str | None = None, filters: str | None = Query(None, max_length=4000),
               oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Данные готового отчёта за период клиента и его магазины: поля и разрезы клиент не задаёт."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    r = await db.get(BiReport, report_id)
    if r is None or not r.is_active:
        raise HTTPException(404, "Отчёт не найден")
    accs = parse_accounts(account_id, account_ids)
    key = (str(oc.org_id), str(r.id), r.updated_at.isoformat() if r.updated_at else "", date_from, date_to, tuple(sorted(map(str, accs or []))), marketplace or "", filters or "")
    res = bi.cache_get(key)
    if res is None:
        res = await bi.run_report(db, r.kind, r.config, org_id=oc.org_id, d1=date_from, d2=date_to, account_ids=accs, marketplace=marketplace or None, row_filters=await rfs.selected(db, filters))
        bi.cache_put(key, res)
    return {"id": str(r.id), "title": r.title, "kind": r.kind, "wide": r.wide, "config": r.config, **res}


@org_router.get("/reports/{report_id}/export")
async def export(report_id: uuid.UUID, date_from: date, date_to: date, account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000),
                 marketplace: str | None = None, filters: str | None = Query(None, max_length=4000),
                 oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Тот же отчёт, что на экране, — файлом Excel (.xlsx): параметры и права те же, что у просмотра."""
    payload = await data(report_id, date_from, date_to, account_id, account_ids, marketplace, filters, oc, db)
    body = build_bi_xlsx(payload, payload["title"])
    name = f"report_{date_from.isoformat()}_{date_to.isoformat()}.xlsx"
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@org_router.post("/preview")
async def preview(body: PreviewIn, date_from: date, date_to: date, account_ids: str | None = Query(None, max_length=1000),
                  oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Предпросмотр несохранённого отчёта на данных организации — только суперадмин (в режиме просмотра кабинета)."""
    if not oc.auth.user.is_platform_admin:
        raise HTTPException(403, "Недостаточно прав")
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    res = await bi.run_report(db, body.kind, body.config.model_dump(), org_id=oc.org_id, d1=date_from, d2=date_to, account_ids=parse_accounts(None, account_ids))
    return {"kind": body.kind, "config": body.config.model_dump(), **res}
