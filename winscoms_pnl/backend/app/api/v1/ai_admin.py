"""Суперадминистратор: ИИ-помощник. Только предложения — применяются отдельными действиями (PUT /admin/accruals/mapping и т.д.)."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_platform_admin
from app.db.session import get_session
from app.services import ai, audit
from app.services import reconciliation as recon
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/ai", tags=["ai-admin"])


class ExplainIn(BaseModel):
    org_id: uuid.UUID
    summary_id: int
    date_from: date
    date_to: date


@router.get("/status")
async def status(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return {**ai.status_info(), **await ai.usage(db)}


@router.post("/accruals/suggest-mapping")
async def suggest_mapping(org_id: uuid.UUID | None = None, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Предложения статей для строк начислений Ozon без привязки. Ничего не сохраняет: проверьте через /mapping/preview и примените PUT /mapping."""
    res = await ai.suggest_mapping(db, user_id=ctx.user.id, org_id=org_id)
    audit.record(db, "ai.suggest_mapping", actor=ctx.user.id, org=org_id, suggestions=len(res["suggestions"]))
    return res


@router.post("/reconciliation/explain")
async def explain(body: ExplainIn, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Версии причин расхождений одной сводки сверки (суммы и подписи; без названий магазинов и идентификаторов)."""
    ai.ensure_enabled()
    data = await recon.compare(db, body.org_id, body.date_from, body.date_to, None)
    rep = next((r for r in [*data["wildberries"], *data["ozon"]] if r["summary_id"] == body.summary_id), None)
    if rep is None:
        raise HTTPException(404, "Сводка не найдена за этот период")
    text = await ai.chat(db, user_id=ctx.user.id, org_id=body.org_id, feature="reconciliation_explain", prompt=ai.explain_prompt(rep, body.date_from, body.date_to))
    audit.record(db, "ai.explain_reconciliation", actor=ctx.user.id, org=body.org_id)
    return {"text": text}


class FormulaIn(BaseModel):
    report: str
    description: str = Field(min_length=5, max_length=1000)


@router.post("/formulas/suggest")
async def suggest_formula(body: FormulaIn, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Формула по описанию. Проверена валидатором (valid=false — ИИ не смог составить рабочую). Ничего не сохраняется: результат подставляется в редактор,
    дальше обычный путь «Сохранить черновик» → «Что изменится» → «Опубликовать»."""
    res = await ai.suggest_formula(db, user_id=ctx.user.id, report=body.report, description=body.description)
    audit.record(db, "ai.suggest_formula", actor=ctx.user.id, report=body.report, valid=res["valid"])
    return res
