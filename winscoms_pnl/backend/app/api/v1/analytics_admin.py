"""Блоки раздела «Аналитика»: суперадмин выбирает вид диаграммы, поля и порядок. Значения считаются теми же формулами, что и дашборд."""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_platform_admin
from app.db.session import get_session
from app.models import AnalyticsWidget
from app.services import audit
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/analytics-widgets", tags=["analytics-admin"])


class WidgetIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    kind: Literal["combo", "pie", "stores"]
    fields: list[str] = Field(min_length=1, max_length=12)
    wide: bool = True
    position: int = 0
    is_active: bool = True


def out(w: AnalyticsWidget) -> dict:
    return {"id": str(w.id), "title": w.title, "kind": w.kind, "fields": w.fields or [], "wide": w.wide, "position": w.position, "is_active": w.is_active}


@router.get("")
async def list_widgets(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return [out(w) for w in (await db.execute(select(AnalyticsWidget).order_by(AnalyticsWidget.position, AnalyticsWidget.created_at))).scalars()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_widget(body: WidgetIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    w = AnalyticsWidget(**body.model_dump())
    db.add(w)
    await db.flush()
    audit.record(db, "analytics_widget.created", actor=ctx.user.id, ip=client_ip(request), widget=str(w.id), title=w.title)
    return out(w)


@router.put("/{widget_id}")
async def update_widget(widget_id: uuid.UUID, body: WidgetIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    w = await db.get(AnalyticsWidget, widget_id)
    if w is None:
        raise HTTPException(404, "Блок не найден")
    for k, v in body.model_dump().items():
        setattr(w, k, v)
    await db.flush()
    audit.record(db, "analytics_widget.updated", actor=ctx.user.id, ip=client_ip(request), widget=str(w.id), title=w.title)
    return out(w)


@router.delete("/{widget_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_widget(widget_id: uuid.UUID, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)) -> Response:
    w = await db.get(AnalyticsWidget, widget_id)
    if w is None:
        raise HTTPException(404, "Блок не найден")
    await db.delete(w)
    audit.record(db, "analytics_widget.deleted", actor=ctx.user.id, ip=client_ip(request), widget=str(widget_id), title=w.title)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
