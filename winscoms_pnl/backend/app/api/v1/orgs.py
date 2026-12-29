import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_org_role
from app.db.session import get_session
from app.models import Membership, Organization, Role, User
from app.repositories import memberships as members_repo
from app.schemas.auth import ColleagueCreate, ColleagueUpdate, MemberOut, OrganizationOut, OrganizationRename
from app.services import audit, billing
from app.services.access import SECTIONS
from app.services.auth import create_user, get_user_by_email

router = APIRouter(prefix="/orgs/{org_id}", tags=["organizations"])
_owner = require_org_role(Role.admin)
MAX_MEMBERS = 50


def _uniq(sections: list[str] | None) -> list[str] | None:
    """Список разделов без повторов в порядке меню; None — все разделы."""
    return None if sections is None else [s for s in SECTIONS if s in sections]


@router.patch("", response_model=OrganizationOut)
async def rename_org(body: OrganizationRename, request: Request, oc: OrgContext = Depends(_owner), db: AsyncSession = Depends(get_session)) -> Organization:
    """Название личного кабинета (показывается в шапке). Меняет администратор кабинета."""
    org = await db.get(Organization, oc.org_id)
    org.name = body.name.strip()
    audit.record(db, "organization.renamed", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request))
    return org


@router.get("/members", response_model=list[MemberOut])
async def list_members(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)) -> list[MemberOut]:
    rows = await members_repo.list_members(db, oc.org_id)
    return [MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, position=m.position, sections=m.sections) for m, u in rows]


@router.post("/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
async def add_colleague(body: ColleagueCreate, request: Request, oc: OrgContext = Depends(_owner), db: AsyncSession = Depends(get_session)) -> MemberOut:
    """Владелец организации сам добавляет коллегу в свой аккаунт: логин, пароль и права —
    member (вносит расходы и себестоимость) или viewer (только просмотр). Администратором организации коллега стать не может."""
    await billing.ensure_capacity(db, oc.org_id, "members")
    if len(await members_repo.list_members(db, oc.org_id)) >= MAX_MEMBERS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"В организации не более {MAX_MEMBERS} участников")
    if await get_user_by_email(db, body.email):
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь с таким email уже зарегистрирован. Чтобы добавить его в организацию, обратитесь к администратору платформы")
    user = await create_user(db, email=body.email, password=body.password, full_name=body.full_name, actor=oc.auth.user.id, ip=client_ip(request))
    db.add(Membership(organization_id=oc.org_id, user_id=user.id, role=body.role, position=body.position, sections=_uniq(body.sections)))
    await db.flush()
    audit.record(db, "membership.added", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), user_id=str(user.id), role=body.role, by_owner=True)
    return MemberOut(user_id=user.id, email=user.email, full_name=user.full_name, role=body.role, position=body.position, sections=_uniq(body.sections))


async def _colleague(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID, me: uuid.UUID) -> Membership:
    m = (await db.execute(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Участник не найден")
    if user_id == me or m.role == "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Права администратора организации меняет только администратор платформы")
    return m


@router.patch("/members/{user_id}", response_model=MemberOut)
async def change_colleague_role(user_id: uuid.UUID, body: ColleagueUpdate, request: Request, oc: OrgContext = Depends(_owner), db: AsyncSession = Depends(get_session)) -> MemberOut:
    m = await _colleague(db, oc.org_id, user_id, oc.auth.user.id)
    given = body.model_fields_set
    if body.role is not None:
        m.role = body.role
    if "position" in given:
        m.position = body.position
    if "sections" in given:
        m.sections = _uniq(body.sections)
    audit.record(db, "membership.access_changed", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), user_id=str(user_id), role=m.role, position=m.position, sections=m.sections, by_owner=True)
    u = await db.get(User, user_id)
    return MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, position=m.position, sections=m.sections)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_colleague(user_id: uuid.UUID, request: Request, oc: OrgContext = Depends(_owner), db: AsyncSession = Depends(get_session)) -> Response:
    m = await _colleague(db, oc.org_id, user_id, oc.auth.user.id)
    await db.delete(m)
    audit.record(db, "membership.removed", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), user_id=str(user_id), by_owner=True)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
