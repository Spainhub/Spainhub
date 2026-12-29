"""Заглушка внешнего бэкапа: настройки сохраняются, ключи шифруются и наружу не отдаются, доступ только суперадмину."""
import pytest
from sqlalchemy import text

from tests.conftest import needs_db
from tests.test_calculations_db import _clean, world  # noqa: F401

pytestmark = needs_db
API = "/api/v1/admin/backup"
BODY = {"kind": "s3", "endpoint": "https://s3.example.com", "bucket": "winscoms", "path": "daily", "access_key": "AKIA-ACCESS-1234", "secret_key": "super-secret-value-xyz"}


@pytest.fixture(autouse=True)
async def _reset(owner_maker):
    yield
    async with owner_maker() as db:
        await db.execute(text("DELETE FROM backup_settings"))
        await db.commit()


async def test_backup_settings_roundtrip_hides_keys(world, owner_maker):
    c, h, _ = world["admin"]
    assert (await c.get(API, headers=h)).json() == {"configured": False}
    assert (await c.put(API, headers=h, json={**BODY, "access_key": None, "secret_key": None})).status_code == 422          # ключи обязательны при первом сохранении
    assert (await c.put(API, headers=h, json={**BODY, "bucket": None})).status_code == 422                                  # S3 без бакета
    r = await c.put(API, headers=h, json=BODY)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["configured"] and j["key_hint"] == "1234" and j["has_keys"] and j["enabled"] is False
    assert "super-secret-value-xyz" not in r.text and "AKIA-ACCESS" not in r.text
    async with owner_maker() as db:                                                                                         # в базе — шифртекст
        row = (await db.execute(text("SELECT access_key_enc, secret_key_enc FROM backup_settings"))).one()
        assert b"super-secret-value-xyz" not in bytes(row[1]) and b"AKIA-ACCESS" not in bytes(row[0])
    r = await c.put(API, headers=h, json={**BODY, "access_key": None, "secret_key": None, "enabled": True, "path": "new"})      # без ключей — прежние остаются
    assert r.json()["enabled"] is True and r.json()["path"] == "new" and r.json()["has_keys"] and r.json()["key_hint"] == "1234"
    assert (await c.delete(API, headers=h)).status_code == 204
    assert (await c.get(API, headers=h)).json() == {"configured": False}


async def test_only_platform_admin(world):
    uc, uh = world["ua"]
    assert (await uc.get(API, headers=uh)).status_code == 403
    assert (await uc.put(API, headers=uh, json=BODY)).status_code == 403
    assert (await uc.delete(API, headers=uh)).status_code == 403
