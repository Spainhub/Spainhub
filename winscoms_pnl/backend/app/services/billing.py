"""Тарифы и лимиты. Платежей пока нет: тариф, статус и «оплачено до» выставляет суперадминистратор.

Лимиты: число магазинов, число участников, глубина истории отчётов (дней назад от сегодня). NULL — без ограничения.
Приостановленная подписка (или истёкшее «оплачено до») переводит кабинет в режим чтения: данные видны, изменения закрыты."""
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Membership, Organization, Plan, SellerAccount


@dataclass
class Sub:
    plan: Plan | None
    status: str                    # active | suspended
    paid_until: date | None
    effective: str                 # active | suspended | expired

    @property
    def read_only(self) -> bool:
        return self.effective != "active"

    def history_floor(self, today: date | None = None) -> date | None:
        if not self.plan or not self.plan.history_days:
            return None
        return (today or date.today()) - timedelta(days=self.plan.history_days)


async def state(db: AsyncSession, org_id: uuid.UUID, today: date | None = None) -> Sub:
    row = (await db.execute(select(Organization.plan_code, Organization.subscription_status, Organization.paid_until).where(Organization.id == org_id))).one_or_none()
    if row is None:
        return Sub(None, "active", None, "active")
    plan = await db.get(Plan, row[0]) if row[0] else None
    eff = "suspended" if row[1] == "suspended" else ("expired" if row[2] and row[2] < (today or date.today()) else "active")
    return Sub(plan, row[1], row[2], eff)


async def usage(db: AsyncSession, org_id: uuid.UUID) -> dict:
    accounts = (await db.execute(select(func.count()).select_from(SellerAccount).where(SellerAccount.organization_id == org_id, SellerAccount.status != "disconnected"))).scalar_one()
    members = (await db.execute(select(func.count()).select_from(Membership).where(Membership.organization_id == org_id))).scalar_one()
    return {"accounts": int(accounts), "members": int(members)}


async def ensure_capacity(db: AsyncSession, org_id: uuid.UUID, what: str) -> None:
    """what: accounts | members. 403 с понятным текстом, если лимит тарифа исчерпан."""
    sub = await state(db, org_id)
    limit = getattr(sub.plan, f"max_{what}", None) if sub.plan else None
    if limit is None:
        return
    if (await usage(db, org_id))[what] >= limit:
        label = "магазинов" if what == "accounts" else "участников"
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Лимит тарифа «{sub.plan.title}»: не более {limit} {label}. Обратитесь к администратору платформы")


def plan_out(p: Plan) -> dict:
    return {"code": p.code, "title": p.title, "max_accounts": p.max_accounts, "max_members": p.max_members, "history_days": p.history_days,
            "price_month": str(p.price_month) if p.price_month is not None else None, "currency": p.currency, "note": p.note, "position": p.position, "is_active": p.is_active}
