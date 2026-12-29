"""Суперадминистратор: внешнее хранилище резервных копий (заглушка).

Сейчас настройки только сохраняются (ключи — зашифрованно, наружу не отдаются). Саму отправку копий выполняет серверный скрипт
deploy/scripts/backup.sh по переменным OFFSITE_*; подключение приложения к этим настройкам — следующий шаг."""
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import client_ip, require_platform_admin
from app.core.crypto import encrypt
from app.db.session import get_session
from app.models import BackupSettings
from app.services import audit
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/backup", tags=["backup-admin"])
Text = Annotated[str, StringConstraints(strip_whitespace=True)]


class BackupIn(BaseModel):
    kind: str = Field(pattern="^(s3|sftp|rsync)$")
    endpoint: Text = Field(min_length=3, max_length=300)
    bucket: Text | None = Field(default=None, max_length=200)
    path: Text | None = Field(default=None, max_length=300)
    access_key: str | None = Field(default=None, max_length=300)        # None — оставить прежний
    secret_key: str | None = Field(default=None, max_length=500)
    encrypt_backups: bool = True
    enabled: bool = False


def _out(b: BackupSettings | None) -> dict:
    if b is None:
        return {"configured": False}
    return {"configured": True, "kind": b.kind, "endpoint": b.endpoint, "bucket": b.bucket, "path": b.path, "key_hint": b.key_hint,
            "has_keys": bool(b.access_key_enc and b.secret_key_enc), "encrypt_backups": b.encrypt_backups, "enabled": b.enabled,
            "updated_at": b.updated_at.isoformat() if b.updated_at else None,
            "note": "Настройки сохранены. Отправку копий пока выполняет серверный скрипт (OFFSITE_*); автоматическая отправка из приложения — в разработке."}


@router.get("")
async def get_settings(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return _out(await db.get(BackupSettings, 1))


@router.put("")
async def save(body: BackupIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    if body.kind == "s3" and not body.bucket:
        raise HTTPException(422, "Для S3 укажите бакет")
    b = await db.get(BackupSettings, 1)
    if b is None:
        if not (body.access_key and body.secret_key):
            raise HTTPException(422, "Укажите ключ доступа и секретный ключ")
        b = BackupSettings(id=1, kind=body.kind, endpoint=body.endpoint)
        db.add(b)
    b.kind, b.endpoint, b.bucket, b.path = body.kind, body.endpoint, body.bucket or None, body.path or None
    b.encrypt_backups, b.enabled, b.updated_by = body.encrypt_backups, body.enabled, ctx.user.id
    if body.access_key:
        b.access_key_enc, b.key_hint = encrypt(body.access_key), body.access_key[-4:]
    if body.secret_key:
        b.secret_key_enc = encrypt(body.secret_key)
    await db.flush()
    await db.refresh(b)
    audit.record(db, "backup.settings_saved", actor=ctx.user.id, ip=client_ip(request), kind=b.kind, enabled=b.enabled)       # ключи в журнал не попадают
    return _out(b)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def remove(request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)) -> Response:
    b = await db.get(BackupSettings, 1)
    if b is not None:
        await db.delete(b)
        audit.record(db, "backup.settings_removed", actor=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
