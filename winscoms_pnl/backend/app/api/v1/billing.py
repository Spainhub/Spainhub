"""Тарифы и подписка. Кабинет видит свой тариф и использование; суперадмин управляет тарифами и назначает их организациям."""
import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_platform_admin
from app.core.config import get_settings
from app.db.session import get_session
from app.models import Organization, Plan
from app.services import audit, billing
from app.services.auth import AuthContext

org_router = APIRouter(prefix="/orgs/{org_id}", tags=["billing"])
admin_router = APIRouter(prefix="/admin", tags=["billing-admin"])


@org_router.get("/subscription")
async def my_subscription(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    sub = await billing.state(db, oc.org_id)
    return {"plan": billing.plan_out(sub.plan) if sub.plan else None, "status": sub.status, "effective_status": sub.effective,
            "paid_until": sub.paid_until.isoformat() if sub.paid_until else None, "days_left": (sub.paid_until - date.today()).days if sub.paid_until else None,
            "pay_url": get_settings().payment_url, "usage": await billing.usage(db, oc.org_id)}


class PlanIn(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    max_accounts: int | None = Field(default=None, ge=0, le=100000)
    max_members: int | None = Field(default=None, ge=0, le=100000)
    history_days: int | None = Field(default=None, ge=1, le=36500)
    price_month: Decimal | None = Field(default=None, ge=0, le=100_000_000)
    currency: str = Field(default="RUB", pattern="^[A-Z]{3}$")
    note: str | None = Field(default=None, max_length=500)
    position: int = 0
    is_active: bool = True


@admin_router.get("/plans")
async def list_plans(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return [billing.plan_out(p) for p in (await db.execute(select(Plan).order_by(Plan.position, Plan.code))).scalars()]


@admin_router.put("/plans/{code}")
async def upsert_plan(code: str, body: PlanIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    if not code.replace("_", "").isalnum() or not code.islower() or len(code) > 32:
        raise HTTPException(422, "Код тарифа: латинские строчные буквы, цифры и _ (до 32 символов)")
    p = await db.get(Plan, code)
    if p is None:
        p = Plan(code=code, **body.model_dump())
        db.add(p)
    else:
        for k, v in body.model_dump().items():
            setattr(p, k, v)
    await db.flush()
    audit.record(db, "plan.saved", actor=ctx.user.id, ip=client_ip(request), code=code)
    return billing.plan_out(p)


@admin_router.delete("/plans/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_plan(code: str, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)) -> Response:
    p = await db.get(Plan, code)
    if p is None:
        raise HTTPException(404, "Тариф не найден")
    used = (await db.execute(select(func.count()).select_from(Organization).where(Organization.plan_code == code))).scalar_one()
    if used:
        raise HTTPException(409, f"Тариф назначен организациям ({used}) — сначала переведите их на другой")
    await db.delete(p)
    audit.record(db, "plan.deleted", actor=ctx.user.id, ip=client_ip(request), code=code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class SubIn(BaseModel):
    plan_code: str
    status: str = Field(default="active", pattern="^(active|suspended)$")
    paid_until: date | None = None


@admin_router.get("/subscriptions")
async def subscriptions(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    out = []
    for o in (await db.execute(select(Organization).order_by(Organization.name))).scalars():
        sub = await billing.state(db, o.id)
        out.append({"organization_id": str(o.id), "organization": o.name, "plan_code": o.plan_code, "status": o.subscription_status, "effective_status": sub.effective,
                    "paid_until": o.paid_until.isoformat() if o.paid_until else None, "usage": await billing.usage(db, o.id)})
    return out


@admin_router.put("/organizations/{org_id}/subscription")
async def set_subscription(org_id: uuid.UUID, body: SubIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    o = await db.get(Organization, org_id)
    if o is None:
        raise HTTPException(404, "Организация не найдена")
    if await db.get(Plan, body.plan_code) is None:
        raise HTTPException(422, "Нет такого тарифа")
    o.plan_code, o.subscription_status, o.paid_until = body.plan_code, body.status, body.paid_until
    audit.record(db, "subscription.changed", actor=ctx.user.id, org=org_id, ip=client_ip(request), plan=body.plan_code, status=body.status, paid_until=str(body.paid_until) if body.paid_until else None)
    sub = await billing.state(db, org_id)
    return {"organization_id": str(org_id), "plan_code": o.plan_code, "status": o.subscription_status, "effective_status": sub.effective, "paid_until": body.paid_until.isoformat() if body.paid_until else None}
