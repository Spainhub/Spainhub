"""Логи — только администратор платформы: статус загрузок данных и активность пользователей.

  /admin/logs/uploads — задания синхронизации всех организаций (статус, режим, ошибки);
  /admin/logs/users   — пользователи: когда входили, были ли активны, сколько активных сессий;
  /admin/logs/events  — журнал действий (аудит): входы, неудачные входы, создание пользователей, замена ключей, изменения расчётов…
Обычные пользователи эти разделы не видят: все маршруты требуют require_platform_admin."""
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_platform_admin
from app.db.session import get_session
from app.models import AuditEvent, AuthSession, Membership, Organization, SellerAccount, SyncJob, User
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/logs", tags=["logs"])
ONLINE = timedelta(minutes=5)
JOB_STATUSES = "^(queued|running|succeeded|failed|partial|cancelled)$"


@router.get("/uploads")
async def uploads(
    status: str | None = Query(None, pattern=JOB_STATUSES), organization_id: uuid.UUID | None = None,
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
):
    """Загрузки данных по всем магазинам: кто, когда, какой режим, чем закончилось; сверху — сводка по статусам."""
    q = (select(SyncJob, SellerAccount.name, SellerAccount.marketplace, Organization.name)
         .join(SellerAccount, SellerAccount.id == SyncJob.seller_account_id).join(Organization, Organization.id == SyncJob.organization_id))
    cnt = select(func.count()).select_from(SyncJob)
    if status:
        q, cnt = q.where(SyncJob.status == status), cnt.where(SyncJob.status == status)
    if organization_id:
        q, cnt = q.where(SyncJob.organization_id == organization_id), cnt.where(SyncJob.organization_id == organization_id)
    rows = (await db.execute(q.order_by(SyncJob.created_at.desc()).limit(limit).offset(offset))).all()
    summary = dict((await db.execute(select(SyncJob.status, func.count()).group_by(SyncJob.status))).all())
    return {
        "total": (await db.execute(cnt)).scalar_one(), "summary": summary,
        "items": [{
            "id": str(j.id), "organization_id": str(j.organization_id), "organization_name": org, "account_id": str(j.seller_account_id), "account_name": acc,
            "marketplace": mp, "kind": j.kind, "status": j.status, "mode": j.mode, "period_from": j.period_from.isoformat(), "period_to": j.period_to.isoformat(),
            "pages_fetched": j.pages_fetched, "records_fetched": j.records_fetched, "records_saved": j.records_saved, "attempts": j.attempts,
            "error_code": j.error_code, "error_message": j.error_message, "created_at": j.created_at, "started_at": j.started_at, "finished_at": j.finished_at,
        } for j, acc, mp, org in rows],
    }


@router.get("/users")
async def users(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Активность пользователей: статус (в сети / сегодня / давно / не входил / отключён), последний вход и активность, число активных сессий."""
    now = datetime.now(timezone.utc)
    us = list((await db.execute(select(User).where(User.is_platform_admin.is_(False)).order_by(User.email))).scalars())
    seen = {uid: (last, total) for uid, last, total in (await db.execute(
        select(AuthSession.user_id, func.max(AuthSession.last_seen_at), func.count()).group_by(AuthSession.user_id))).all()}
    live = dict((await db.execute(select(AuthSession.user_id, func.count()).where(
        AuthSession.revoked_at.is_(None), AuthSession.expires_at > now, AuthSession.last_seen_at > now - timedelta(hours=12)).group_by(AuthSession.user_id))).all())
    logins = dict((await db.execute(select(AuditEvent.actor_user_id, func.max(AuditEvent.created_at)).where(AuditEvent.action == "auth.login").group_by(AuditEvent.actor_user_id))).all())
    failed = dict((await db.execute(select(AuditEvent.actor_user_id, func.count()).where(
        AuditEvent.action == "auth.login_failed", AuditEvent.created_at > now - timedelta(hours=24)).group_by(AuditEvent.actor_user_id))).all())
    orgs: dict[uuid.UUID, list[dict]] = {}
    for uid, name, role in (await db.execute(select(Membership.user_id, Organization.name, Membership.role).join(Organization, Organization.id == Membership.organization_id))).all():
        orgs.setdefault(uid, []).append({"organization_name": name, "role": role})
    out = []
    for u in us:
        last_seen = seen.get(u.id, (None, 0))[0]
        if not u.is_active:
            st = "disabled"
        elif last_seen is None:
            st = "never"
        elif live.get(u.id) and now - last_seen <= ONLINE:
            st = "online"
        elif now - last_seen <= timedelta(hours=24):
            st = "today"
        else:
            st = "inactive"
        out.append({"id": str(u.id), "email": u.email, "full_name": u.full_name, "is_active": u.is_active, "is_platform_admin": u.is_platform_admin,
                    "memberships": orgs.get(u.id, []), "status": st, "last_login_at": logins.get(u.id), "last_seen_at": last_seen,
                    "active_sessions": live.get(u.id, 0), "failed_logins_24h": failed.get(u.id, 0), "created_at": u.created_at})
    out.sort(key=lambda r: (r["last_seen_at"] is None, -(r["last_seen_at"].timestamp() if r["last_seen_at"] else 0)))
    return out


@router.get("/events")
async def events(
    user_id: uuid.UUID | None = None, action: str | None = Query(None, max_length=60),
    limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
    _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
):
    """Журнал действий: входы и неудачные входы, управление доступом, ключи магазинов, загрузки, изменения расчётов. Пароли и токены в журнал не попадают."""
    base = select(AuditEvent)
    cnt = select(func.count()).select_from(AuditEvent)
    if user_id:
        base, cnt = base.where(AuditEvent.actor_user_id == user_id), cnt.where(AuditEvent.actor_user_id == user_id)
    if action:
        like = action.replace("%", "").replace("_", r"\_") + "%"
        base, cnt = base.where(AuditEvent.action.ilike(like)), cnt.where(AuditEvent.action.ilike(like))
    rows = (await db.execute(
        base.add_columns(User.email, Organization.name).outerjoin(User, User.id == AuditEvent.actor_user_id).outerjoin(Organization, Organization.id == AuditEvent.organization_id)
        .order_by(AuditEvent.created_at.desc()).limit(limit).offset(offset))).all()
    return {"total": (await db.execute(cnt)).scalar_one(), "items": [{
        "id": str(e.id), "created_at": e.created_at, "action": e.action, "actor_email": email, "organization_name": org, "ip": e.ip, "details": e.details,
    } for e, email, org in rows]}
