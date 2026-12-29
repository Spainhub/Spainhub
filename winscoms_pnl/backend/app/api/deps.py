import uuid
from datetime import date
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import tokens_equal
from app.db.session import get_session, set_rls_context
from app.models import Membership, Organization, Role
from app.services import access, billing
from app.services.auth import AuthContext, resolve_session

SESSION_COOKIE = "wc_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

_UNAUTH = HTTPException(status.HTTP_401_UNAUTHORIZED, "Требуется вход")


def client_ip(request: Request) -> str | None:
    # X-Real-IP задаёт доверенный nginx; бэкенд снаружи напрямую недоступен.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else None)


async def current_auth(request: Request, db: AsyncSession = Depends(get_session)) -> AuthContext:
    """Аутентификация по cookie + CSRF для изменяющих запросов + контекст RLS."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise _UNAUTH
    ctx = await resolve_session(db, token)
    if ctx is None:
        raise _UNAUTH
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("x-csrf-token", "")
        if not tokens_equal(sent, ctx.session.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Неверный CSRF-токен")
    await set_rls_context(db, user_id=ctx.user.id, platform_admin=ctx.user.is_platform_admin)
    return ctx


async def require_platform_admin(ctx: AuthContext = Depends(current_auth)) -> AuthContext:
    if not ctx.user.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")
    return ctx


@dataclass
class OrgContext:
    org_id: uuid.UUID
    role: str
    auth: AuthContext
    sections: list[str] | None = None        # доступные разделы (None — все)


async def org_context(
    request: Request,
    org_id: uuid.UUID,
    ctx: AuthContext = Depends(current_auth),
    db: AsyncSession = Depends(get_session),
) -> OrgContext:
    """Доступ к организации только для её участников. Чужая организация выглядит как 404."""
    row = (
        await db.execute(
            select(Membership.role, Membership.sections).where(
                Membership.organization_id == org_id, Membership.user_id == ctx.user.id
            )
        )
    ).one_or_none()
    role, sections = (row[0], row[1]) if row else (None, None)
    if role is None:
        # Суперадминистратор может открыть любой личный кабинет, но только для просмотра (роль viewer).
        if ctx.user.is_platform_admin and await db.get(Organization, org_id) is not None:
            role = "viewer"
        else:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация не найдена")
    if not access.allowed(role, sections, request.url.path):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Нет доступа к этому разделу")
    if row is not None:                                               # тариф и подписка действуют на участников; суперадмин в режиме просмотра не ограничивается
        sub = await billing.state(db, org_id)
        if sub.read_only and request.method not in ("GET", "HEAD", "OPTIONS"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Подписка приостановлена или истекла: данные доступны для просмотра, изменения закрыты. Обратитесь к администратору платформы")
        floor = sub.history_floor()
        if floor and access.sections_for(request.url.path):          # глубина истории — только для отчётов
            raw = request.query_params.get("date_from")
            try:
                d1 = date.fromisoformat(raw[:10]) if raw else None
            except ValueError:
                d1 = None
            if d1 and d1 < floor:
                raise HTTPException(status.HTTP_403_FORBIDDEN, f"Тариф «{sub.plan.title}» открывает историю за {sub.plan.history_days} дн. (с {floor.isoformat()})")
    await set_rls_context(db, org_id=org_id)
    return OrgContext(org_id=org_id, role=role, auth=ctx, sections=sections)


def require_org_role(*roles: Role):
    allowed = {r.value for r in roles}

    async def dep(oc: OrgContext = Depends(org_context)) -> OrgContext:
        if oc.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")
        return oc

    return dep
