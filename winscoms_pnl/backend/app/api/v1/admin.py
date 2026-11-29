import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_platform_admin
from app.core.security import hash_password
from app.db.session import get_session
from app.models import Membership, Organization, SyncJob, User
from app.schemas.marketplace import SyncJobOut
from app.schemas.auth import (
    MemberAdd,
    MemberRoleUpdate,
    UserAdminOut,
    OrganizationCreate,
    OrganizationRename,
    OrganizationOut,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services import audit
from app.services.auth import AuthContext, create_user, get_user_by_email, revoke_all_user_sessions

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/organizations", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
async def create_organization(
    body: OrganizationCreate,
    request: Request,
    ctx: AuthContext = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_session),
) -> Organization:
    org = Organization(name=body.name)
    db.add(org)
    await db.flush()
    audit.record(db, "organization.created", actor=ctx.user.id, org=org.id, ip=client_ip(request))
    return org


@router.get("/organizations", response_model=list[OrganizationOut])
async def list_organizations(
    _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)
) -> list[Organization]:
    return list((await db.execute(select(Organization).order_by(Organization.name))).scalars())


@router.patch("/organizations/{org_id}", response_model=OrganizationOut)
async def rename_organization(
    org_id: uuid.UUID, body: OrganizationRename, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> Organization:
    org = await db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация не найдена")
    org.name = body.name.strip()
    audit.record(db, "organization.renamed", actor=ctx.user.id, org=org.id, ip=client_ip(request))
    return org


@router.delete("/organizations/{org_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_organization(
    org_id: uuid.UUID, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> Response:
    """Удалить личный кабинет вместе с магазинами, данными и составом участников. Сами пользователи остаются (без кабинета)."""
    org = await db.get(Organization, org_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация не найдена")
    audit.record(db, "organization.deleted", actor=ctx.user.id, ip=client_ip(request), name=org.name)
    await db.delete(org)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/organizations/{org_id}/view", status_code=status.HTTP_204_NO_CONTENT)
async def open_organization_view(
    org_id: uuid.UUID, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> Response:
    """Фиксирует в журнале вход суперадминистратора в личный кабинет (только просмотр)."""
    if await db.get(Organization, org_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация не найдена")
    audit.record(db, "organization.viewed", actor=ctx.user.id, org=org_id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def admin_create_user(
    body: UserCreate,
    request: Request,
    ctx: AuthContext = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_session),
) -> User:
    if await get_user_by_email(db, body.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь с таким email уже существует")
    if body.organization_id and await db.get(Organization, body.organization_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация не найдена")
    user = await create_user(
        db, email=body.email, password=body.password, full_name=body.full_name,
        actor=ctx.user.id, ip=client_ip(request),
    )
    if body.organization_id:
        db.add(Membership(organization_id=body.organization_id, user_id=user.id, role=body.role))
        audit.record(db, "membership.added", actor=ctx.user.id, org=body.organization_id,
                     ip=client_ip(request), user_id=str(user.id), role=body.role)
    return user


@router.get("/users", response_model=list[UserAdminOut])
async def list_users(
    _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)
) -> list[UserAdminOut]:
    """Пользователи с организациями и ролями — для управления доступом."""
    users = list((await db.execute(select(User).where(User.is_platform_admin.is_(False)).order_by(User.email))).scalars())
    rows = (await db.execute(select(Membership.user_id, Membership.organization_id, Organization.name, Membership.role)
                             .join(Organization, Organization.id == Membership.organization_id).order_by(Organization.name))).all()
    by_user: dict[uuid.UUID, list[dict]] = {}
    for uid, oid, name, role in rows:
        by_user.setdefault(uid, []).append({"organization_id": oid, "organization_name": name, "role": role})
    return [UserAdminOut(**UserOut.model_validate(u).model_dump(), memberships=by_user.get(u.id, [])) for u in users]


async def _manageable_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    """Пользователь для управления. Суперадминистраторы управляются только через CLI и в API «не существуют»."""
    user = await db.get(User, user_id)
    if user is None or user.is_platform_admin:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
    return user


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    user_id: uuid.UUID, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> Response:
    """Удалить пользователя: сессии и членство удаляются, созданные им данные остаются (автор обнуляется).
    Единственного администратора кабинета удалить нельзя — сначала назначьте другого или удалите кабинет."""
    user = await _manageable_user(db, user_id)
    admin_orgs = (await db.execute(select(Membership.organization_id).where(Membership.user_id == user.id, Membership.role == "admin"))).scalars().all()
    for oid in admin_orgs:
        others = await _org_admin_count(db, oid, excluding=user.id)
        has_members = (await db.execute(select(func.count()).select_from(Membership).where(Membership.organization_id == oid, Membership.user_id != user.id))).scalar_one()
        if others == 0 and has_members:
            raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь — единственный администратор кабинета, где есть другие участники. Сначала назначьте другого администратора")
    audit.record(db, "user.deleted", actor=ctx.user.id, ip=client_ip(request), user_id=str(user.id), email=user.email)
    await db.delete(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: uuid.UUID,
    body: UserUpdate,
    request: Request,
    ctx: AuthContext = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_session),
) -> User:
    user = await _manageable_user(db, user_id)
    if body.email is not None and body.email.lower() != user.email:
        other = await get_user_by_email(db, body.email)
        if other is not None and other.id != user.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "Этот email уже используется")
        audit.record(db, "user.email_changed", actor=ctx.user.id, ip=client_ip(request), user_id=str(user.id))
        user.email = body.email.lower()
        await revoke_all_user_sessions(db, user.id)                 # логин изменился — прежние сессии недействительны
    if body.full_name is not None:
        user.full_name = body.full_name.strip() or None
    if body.is_active is not None:
        if user.id == ctx.user.id and not body.is_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Нельзя отключить самого себя")
        user.is_active = body.is_active
        audit.record(db, "user.active_changed", actor=ctx.user.id, ip=client_ip(request),
                     user_id=str(user.id), is_active=body.is_active)
    if body.password is not None:
        user.password_hash = hash_password(body.password)
        audit.record(db, "user.password_reset", actor=ctx.user.id, ip=client_ip(request), user_id=str(user.id))
    if body.password is not None or body.is_active is False:
        await revoke_all_user_sessions(db, user.id)
    return user


@router.post("/organizations/{org_id}/members", status_code=status.HTTP_201_CREATED)
async def add_member(
    org_id: uuid.UUID,
    body: MemberAdd,
    request: Request,
    ctx: AuthContext = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    target = await db.get(User, body.user_id)
    if await db.get(Organization, org_id) is None or target is None or target.is_platform_admin:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Организация или пользователь не найдены")
    db.add(Membership(organization_id=org_id, user_id=body.user_id, role=body.role))
    try:
        await db.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь уже состоит в организации")
    audit.record(db, "membership.added", actor=ctx.user.id, org=org_id, ip=client_ip(request),
                 user_id=str(body.user_id), role=body.role)
    return {"status": "ok"}


async def _org_admin_count(db: AsyncSession, org_id: uuid.UUID, *, excluding: uuid.UUID) -> int:
    return (await db.execute(select(func.count()).select_from(Membership).where(
        Membership.organization_id == org_id, Membership.role == "admin", Membership.user_id != excluding))).scalar_one()


@router.patch("/organizations/{org_id}/members/{user_id}")
async def change_member_role(
    org_id: uuid.UUID, user_id: uuid.UUID, body: MemberRoleUpdate, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> dict[str, str]:
    """Права пользователя в организации: admin (управляет магазинами и участниками) · member (вносит данные) · viewer (только чтение)."""
    m = (await db.execute(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Участник не найден")
    if m.role == "admin" and body.role != "admin" and await _org_admin_count(db, org_id, excluding=user_id) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "В организации должен остаться хотя бы один администратор")
    m.role = body.role
    audit.record(db, "membership.role_changed", actor=ctx.user.id, org=org_id, ip=client_ip(request), user_id=str(user_id), role=body.role)
    return {"status": "ok"}


@router.delete("/organizations/{org_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    org_id: uuid.UUID, user_id: uuid.UUID, request: Request,
    ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session),
) -> Response:
    m = (await db.execute(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Участник не найден")
    if m.role == "admin" and await _org_admin_count(db, org_id, excluding=user_id) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "В организации должен остаться хотя бы один администратор")
    await db.delete(m)
    audit.record(db, "membership.removed", actor=ctx.user.id, org=org_id, ip=client_ip(request), user_id=str(user_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sync-jobs", response_model=list[SyncJobOut])
async def recent_sync_jobs(
    limit: int = 50, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)
) -> list[SyncJob]:
    """Последние задания синхронизации всех организаций (для мониторинга)."""
    q = select(SyncJob).order_by(SyncJob.created_at.desc()).limit(min(max(limit, 1), 200))
    return list((await db.execute(q)).scalars())
