import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.db.session import set_rls_context
from app.jobs import alerts
from app.models import Organization, SellerAccount, SyncJob
from tests.conftest import needs_db

pytestmark = needs_db
NOW = datetime.now(timezone.utc)


async def mk(maker, *, status="active", last_sync=None, jobs=()):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        org = Organization(name=f"al-{uuid.uuid4().hex[:6]}")
        db.add(org); await db.flush()
        a = SellerAccount(organization_id=org.id, marketplace="wildberries", name=f"магазин-{uuid.uuid4().hex[:5]}", status=status, last_sync_at=last_sync)
        db.add(a); await db.flush()
        for i, st in enumerate(jobs):
            db.add(SyncJob(organization_id=org.id, seller_account_id=a.id, kind="daily", period_from=NOW.date(), period_to=NOW.date(),
                           status=st, created_at=NOW - timedelta(hours=len(jobs) - i)))
        await db.commit()
        return a.id


async def problems(maker):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        return dict(await alerts.find_problems(db, NOW))


async def test_each_problem_kind_is_detected(maker):
    bad_key = await mk(maker, status="auth_error")
    failing = await mk(maker, last_sync=NOW, jobs=("succeeded", "failed", "failed", "failed"))
    stale = await mk(maker, last_sync=NOW - timedelta(hours=72), jobs=("succeeded",))
    fine = await mk(maker, last_sync=NOW, jobs=("failed", "failed", "succeeded"))
    p = await problems(maker)
    assert f"auth:{bad_key}" in p and "недействителен" in p[f"auth:{bad_key}"]
    assert f"failed:{failing}" in p and f"stale:{stale}" in p
    assert not any(str(fine) in k for k in p)                               # две ошибки и успех — не проблема


async def test_repeat_is_suppressed_and_returns_after_recovery(maker, monkeypatch):
    alerts._sent.clear()
    sent = []
    async def fake_send(t): sent.append(t); return True
    monkeypatch.setattr(alerts, "send", fake_send)
    await mk(maker, status="auth_error")
    first = await alerts.check_and_notify(maker, NOW)
    assert first and len(sent) == len(first)
    assert await alerts.check_and_notify(maker, NOW + timedelta(hours=1)) == []         # повтор раньше срока подавлен
    assert await alerts.check_and_notify(maker, NOW + timedelta(hours=25)) != []        # через сутки напоминание
