import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, org_context, require_org_role
from app.api.v1.calculations import parse_accounts
from app.core.crypto import decrypt
from app.db.session import get_session, set_rls_context
from app.integrations.errors import MarketplaceError
from app.integrations.registry import get_clients
from app.models import Role, SellerAccount
from app.services import reconciliation as rec
from app.services import seller_accounts as svc

router = APIRouter(prefix="/orgs/{org_id}/reconciliation", tags=["reconciliation"])
_manage = require_org_role(Role.admin)


class RefreshIn(BaseModel):
    date_from: date
    date_to: date
    account_ids: list[uuid.UUID] | None = None


@router.get("")
async def reconciliation(date_from: date, date_to: date, account_ids: str | None = Query(None, max_length=1000),
                         oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Сверка с итогами маркетплейсов за период (по сохранённым сводкам; свежие — через POST /refresh)."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    return await rec.compare(db, oc.org_id, date_from, date_to, parse_accounts(None, account_ids))


@router.post("/refresh")
async def refresh(body: RefreshIn, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session), clients=Depends(get_clients)):
    """Загрузить сводки у маркетплейсов за период. WB отдаёт список отчётов не чаще 1 раза в минуту на токен —
    магазины, у которых лимит ещё не истёк, пропускаются и указаны в results."""
    if body.date_to < body.date_from:
        raise HTTPException(422, "date_to раньше date_from")
    if (body.date_to - body.date_from).days > 400:
        raise HTTPException(422, "Период для сверки — не более 400 дней")
    q = select(SellerAccount).where(SellerAccount.organization_id == oc.org_id, SellerAccount.status != "disconnected")
    if body.account_ids:
        q = q.where(SellerAccount.id.in_(body.account_ids))
    accs = (await db.execute(q.order_by(SellerAccount.name))).scalars().all()
    results = []
    try:
        for acc in accs:
            res = {"account_id": str(acc.id), "account": acc.name, "marketplace": acc.marketplace, "ok": False, "message": "", "saved": 0}
            results.append(res)
            if not acc.encrypted_token:
                res["message"] = "Нет токена"
                continue
            client = clients[acc.marketplace]
            try:
                token = decrypt(acc.encrypted_token)
                if acc.marketplace == "wildberries":
                    wait = svc.slot_wait_seconds(acc)
                    if wait > 0:
                        res["message"] = f"Лимит WB: повторите через {int(wait) + 1} с"
                        continue
                    svc.reserve_slot(acc)
                    await db.commit()
                    await set_rls_context(db, org_id=oc.org_id)
                    rows = await client.sales_reports(token, date_from=body.date_from, date_to=body.date_to)
                    res["saved"] = await rec.save_wb(db, oc.org_id, acc.id, rows, body.date_from, body.date_to)
                else:
                    for w1, w2 in rec.ozon_windows(body.date_from, body.date_to):
                        data = await client.finance_balance(token, client_id=acc.client_id, date_from=w1, date_to=w2)
                        await rec.save_ozon(db, oc.org_id, acc.id, w1, w2, data)
                        res["saved"] += 1
                res["ok"] = True
            except MarketplaceError as e:
                res["message"] = e.message
            except Exception as e:                                  # noqa: BLE001 — токен/ключ не должен попасть в ответ
                res["message"] = f"Не удалось получить сводку ({type(e).__name__})"
        await db.commit()
    finally:
        for c in clients.values():
            if hasattr(c, "aclose"):
                await c.aclose()
    return {"results": results}
