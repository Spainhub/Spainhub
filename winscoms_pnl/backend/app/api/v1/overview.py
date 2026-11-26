from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, org_context
from app.db.session import get_session
from app.services import overview

router = APIRouter(prefix="/orgs/{org_id}", tags=["overview"])


@router.get("/reports/overview")
async def overview_report(
    date_from: date, date_to: date, granularity: str = Query("month", pattern="^(total|month|day)$"),
    currency: str | None = Query(None, pattern=r"^[A-Z]{3}$"),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Единый дашборд по всем магазинам организации: выручка, логистика, прибыль и дополнительные метрики
    по каждому маркетплейсу и в целом, со сравнением с предыдущим периодом."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    return await overview.build_overview(db, org_id=oc.org_id, d1=date_from, d2=date_to, granularity=granularity, currency=currency)
