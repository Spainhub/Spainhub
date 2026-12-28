import uuid
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from app.core.security import MIN_PASSWORD_LENGTH

Password = Annotated[str, StringConstraints(min_length=MIN_PASSWORD_LENGTH, max_length=200)]
RoleName = Annotated[str, StringConstraints(pattern="^(admin|member|viewer)$")]


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class MembershipOut(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    role: str
    position: str | None = None
    sections: list[str] | None = None            # доступные разделы; None — все


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    full_name: str | None
    is_active: bool
    is_platform_admin: bool


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    csrf_token: str


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class OrganizationRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    is_active: bool


class UserCreate(BaseModel):
    email: EmailStr
    password: Password
    full_name: str | None = Field(default=None, max_length=200)
    organization_id: uuid.UUID | None = None
    role: RoleName = "member"


class UserUpdate(BaseModel):
    is_active: bool | None = None
    password: Password | None = None
    email: EmailStr | None = None              # смена логина
    full_name: str | None = Field(default=None, max_length=200)


class UserAdminOut(UserOut):
    """Пользователь в списке администратора: с составом организаций и ролями."""
    memberships: list[MembershipOut] = []


class MemberRoleUpdate(BaseModel):
    role: RoleName


class ColleagueCreate(BaseModel):
    """Владелец организации добавляет коллегу в свой аккаунт: логин, пароль и права (внесение расходов или только просмотр)."""
    email: EmailStr
    password: Password
    full_name: str | None = Field(default=None, max_length=200)
    role: Annotated[str, StringConstraints(pattern="^(member|viewer)$")] = "viewer"
    position: Annotated[str, StringConstraints(pattern="^(accountant|director|financier|manager)$")] | None = None
    sections: list[Annotated[str, StringConstraints(pattern="^(dashboard|analytics|pnl|reconciliation|costs|expenses)$")]] | None = Field(default=None, max_length=6)


class ColleagueUpdate(BaseModel):
    """Все поля необязательные: меняется только то, что передано (sections: null — вернуть доступ ко всем разделам)."""
    role: Annotated[str, StringConstraints(pattern="^(member|viewer)$")] | None = None
    position: Annotated[str, StringConstraints(pattern="^(accountant|director|financier|manager)$")] | None = None
    sections: list[Annotated[str, StringConstraints(pattern="^(dashboard|analytics|pnl|reconciliation|costs|expenses)$")]] | None = Field(default=None, max_length=6)


class MemberAdd(BaseModel):
    user_id: uuid.UUID
    role: RoleName


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str | None
    role: str
    position: str | None = None
    sections: list[str] | None = None
