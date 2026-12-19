from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import AuthContext, require_platform_admin
from app.db.session import get_session
from app.models import FieldAlias, FinancialTransaction, SchemaField
from app.services import schema_drift as svc

router = APIRouter(prefix="/admin/schema-drift", tags=["schema-drift"])


class AliasIn(BaseModel):
    marketplace: str = Field(pattern="^(wildberries)$")
    canonical: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_]+$")
    alias: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.\- ]+$")


@router.get("")
async def get_report(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Новые и пропавшие поля отчётов маркетплейсов, их использование в формулах, заданные псевдонимы."""
    return await svc.report(db)


@router.post("/aliases", status_code=status.HTTP_201_CREATED)
async def add_alias(body: AliasIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Маркетплейс переименовал поле: нормализатор будет читать и новое имя. Уже загруженные строки пересчитаются при ближайшей загрузке."""
    db.add(FieldAlias(**body.model_dump()))
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(409, "Такой псевдоним уже задан")
    await db.execute(update(FinancialTransaction).where(FinancialTransaction.marketplace == body.marketplace).values(normalizer_version=0))
    return await svc.report(db)


@router.delete("/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alias(alias_id: int, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await db.execute(delete(FieldAlias).where(FieldAlias.id == alias_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/fields/{field_id}/ack", status_code=status.HTTP_204_NO_CONTENT)
async def ack(field_id: int, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await db.execute(update(SchemaField).where(SchemaField.id == field_id).values(acknowledged_at=datetime.now(timezone.utc)))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
