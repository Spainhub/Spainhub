import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field, SecretStr
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_org_role
from app.db.session import get_session, set_rls_context
from app.integrations.errors import AuthError, MarketplaceError
from app.integrations.registry import get_clients
from app.core.crypto import decrypt
from app.models import Role, SellerAccount, SyncJob
from app.schemas.marketplace import (
    LastJobOut, SellerAccountCreate, SellerAccountOut, SyncJobOut, SyncStart, ValidateOut,
)
from app.services import audit, billing
from app.services import normalization
from app.services import seller_accounts as svc

router = APIRouter(prefix="/orgs/{org_id}/seller-accounts", tags=["marketplace"])
_manage = require_org_role(Role.admin)


class TokenUpdate(BaseModel):
    token: SecretStr = Field(min_length=10, max_length=4096)
    client_id: str | None = Field(default=None, max_length=64, pattern=r"^[0-9A-Za-z_-]+$")


async def _out(db: AsyncSession, org_id: uuid.UUID, accounts: list[SellerAccount]) -> list[SellerAccountOut]:
    """Аккаунты + статус последней загрузки каждого (токен в ответ не попадает)."""
    ids = [a.id for a in accounts]
    last: dict = {}
    if ids:
        rows = (await db.execute(select(SyncJob).where(SyncJob.organization_id == org_id, SyncJob.seller_account_id.in_(ids))
                                 .distinct(SyncJob.seller_account_id).order_by(SyncJob.seller_account_id, SyncJob.created_at.desc()))).scalars()
        last = {j.seller_account_id: j for j in rows}
    out = []
    for a in accounts:
        o = SellerAccountOut.model_validate(a)
        o.last_job = LastJobOut.model_validate(last[a.id]) if a.id in last else None
        out.append(o)
    return out


async def _check_key(clients, marketplace: str, token: str, client_id: str | None) -> None:
    """Проверка ключа перед сохранением: невалидный ключ не сохраняется."""
    try:
        await clients[marketplace].validate(token, client_id=client_id)
    except AuthError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, e.message)
    except MarketplaceError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Не удалось проверить ключ: {e.message}")
    finally:
        for c in clients.values():
            if hasattr(c, "aclose"):
                await c.aclose()


@router.get("", response_model=list[SellerAccountOut])
async def list_accounts(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    q = select(SellerAccount).where(SellerAccount.organization_id == oc.org_id, SellerAccount.status != "disconnected")
    return await _out(db, oc.org_id, list((await db.execute(q.order_by(SellerAccount.created_at))).scalars()))


@router.post("", response_model=SellerAccountOut, status_code=status.HTTP_201_CREATED)
async def create_account(body: SellerAccountCreate, request: Request, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session), clients=Depends(get_clients)):
    await billing.ensure_capacity(db, oc.org_id, "accounts")
    await _check_key(clients, body.marketplace, body.token.get_secret_value(), body.client_id)
    acc = await svc.create_account(
        db, org_id=oc.org_id, user_id=oc.auth.user.id, marketplace=body.marketplace, name=body.name,
        token=body.token.get_secret_value(), ip=client_ip(request), client_id=body.client_id, legal_entity=body.legal_entity,
    )
    acc.last_validated_at = datetime.now(timezone.utc)
    await svc.ensure_initial(db, acc, user_id=oc.auth.user.id, ip=client_ip(request))       # автоимпорт за 3 месяца при первом подключении
    return (await _out(db, oc.org_id, [acc]))[0]


class AccountPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    legal_entity: str | None = Field(default=None, max_length=200)      # пустая строка — снять юрлицо


@router.patch("/{account_id}", response_model=SellerAccountOut)
async def update_account(account_id: uuid.UUID, body: AccountPatch, request: Request, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session)):
    """Название магазина и юрлицо (для группировки и фильтра отчётов). Ключи не затрагиваются."""
    acc = await svc.get_account(db, oc.org_id, account_id)
    if body.name is not None:
        acc.name = body.name.strip()
    if "legal_entity" in body.model_fields_set:
        acc.legal_entity = (body.legal_entity or "").strip() or None
    audit.record(db, "seller_account.updated", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), account_id=str(acc.id))
    return (await _out(db, oc.org_id, [acc]))[0]


@router.put("/{account_id}/token", response_model=SellerAccountOut)
async def replace_token(account_id: uuid.UUID, body: TokenUpdate, request: Request, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session), clients=Depends(get_clients)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    new_token = body.token.get_secret_value().strip()
    new_client_id = body.client_id if (acc.marketplace == "ozon" and body.client_id) else acc.client_id
    await _check_key(clients, acc.marketplace, new_token, new_client_id)      # старый ключ остаётся, если новый не прошёл проверку
    svc.set_token(acc, new_token)
    acc.client_id = new_client_id
    acc.last_validated_at = datetime.now(timezone.utc)
    acc.ozon_mode = acc.ozon_mode_checked_at = None                       # новый ключ — другая подписка: режим определится заново
    audit.record(db, "seller_account.token_replaced", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), account_id=str(acc.id))
    await svc.ensure_initial(db, acc, user_id=oc.auth.user.id, ip=client_ip(request))       # если первичной загрузки ещё не было — запустить
    return (await _out(db, oc.org_id, [acc]))[0]


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect_account(account_id: uuid.UUID, request: Request, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    await svc.disconnect(db, acc, user_id=oc.auth.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{account_id}/validate", response_model=ValidateOut)
async def validate_account(account_id: uuid.UUID, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session), clients=Depends(get_clients)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    wait = svc.slot_wait_seconds(acc)
    if wait > 0:  # проверка тоже расходует лимит API — не нарушаем его
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"Лимит запросов WB: повторите через {int(wait) + 1} с",
                            headers={"Retry-After": str(int(wait) + 1)})
    svc.reserve_slot(acc)
    await db.commit()                       # слот резервируется до запроса
    await set_rls_context(db, org_id=oc.org_id)
    client = clients[acc.marketplace]
    try:
        await client.validate(decrypt(acc.encrypted_token), client_id=acc.client_id)
    except AuthError as e:
        acc.status = "auth_error"
        return ValidateOut(valid=False, message=e.message)
    except MarketplaceError as e:
        return ValidateOut(valid=False, message=e.message)
    finally:
        for c in clients.values():
            if hasattr(c, "aclose"):
                await c.aclose()
    acc.status, acc.last_validated_at = "active", datetime.now(timezone.utc)
    return ValidateOut(valid=True, message="Подключение работает")


@router.post("/{account_id}/sync", response_model=SyncJobOut, status_code=status.HTTP_202_ACCEPTED)
async def start_sync(account_id: uuid.UUID, request: Request, body: SyncStart | None = None, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    return await svc.start_sync(db, acc, kind="initial", months=(body.months if body else None), user_id=oc.auth.user.id, ip=client_ip(request))


@router.get("/{account_id}/sync-jobs", response_model=list[SyncJobOut])
async def list_jobs(account_id: uuid.UUID, oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    q = select(SyncJob).where(SyncJob.seller_account_id == acc.id, SyncJob.organization_id == oc.org_id)
    return list((await db.execute(q.order_by(SyncJob.created_at.desc()).limit(50))).scalars())


@router.post("/{account_id}/sync-jobs/{job_id}/retry", response_model=SyncJobOut)
async def retry(account_id: uuid.UUID, job_id: uuid.UUID, request: Request, oc: OrgContext = Depends(_manage), db: AsyncSession = Depends(get_session)):
    acc = await svc.get_account(db, oc.org_id, account_id)
    job = (await db.execute(select(SyncJob).where(SyncJob.id == job_id, SyncJob.seller_account_id == acc.id, SyncJob.organization_id == oc.org_id))).scalar_one_or_none()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Задание не найдено")
    return await svc.retry_job(db, acc, job, user_id=oc.auth.user.id, ip=client_ip(request))


@router.get("/{account_id}/normalization")
async def normalization_summary(account_id: uuid.UUID, oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Полнота данных: сколько строк разобрано, сколько требует внимания (review/inconsistent/unclassified)."""
    acc = await svc.get_account(db, oc.org_id, account_id)
    return await normalization.summary(db, org_id=oc.org_id, account_id=acc.id)
