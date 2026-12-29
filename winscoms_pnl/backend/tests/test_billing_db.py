"""Тарифы: лимиты магазинов и участников, глубина истории, режим чтения при приостановке, управление тарифами."""
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.conftest import needs_db
from tests.test_access_and_logs_db import USER_PASSWORD, world  # noqa: F401
from tests.test_calculations_db import _clean  # noqa: F401

pytestmark = needs_db


@pytest.fixture(autouse=True)
async def _reset(owner_maker):
    yield
    async with owner_maker() as db:
        await db.execute(text("UPDATE organizations SET plan_code = 'pilot', subscription_status = 'active', paid_until = NULL"))
        await db.execute(text("DELETE FROM plans WHERE code NOT IN ('pilot','start','business')"))
        await db.execute(text("UPDATE plans SET max_accounts=3, max_members=3, history_days=365 WHERE code='start'"))
        await db.commit()


async def assign(world, plan, status="active", paid_until=None):
    ac, ah = world["admin"][0], world["admin"][1]
    r = await ac.put(f"/api/v1/admin/organizations/{world['a']['id']}/subscription", headers=ah, json={"plan_code": plan, "status": status, "paid_until": paid_until})
    assert r.status_code == 200, r.text
    return r.json()


async def test_default_plan_is_unlimited_and_visible_to_the_cabinet(world):
    oc, _ = world["owner"]
    j = (await oc.get(f"/api/v1/orgs/{world['a']['id']}/subscription")).json()
    assert j["pay_url"] == "https://winscoms.com" and j["days_left"] is None
    assert j["plan"]["code"] == "pilot" and j["plan"]["max_accounts"] is None and j["effective_status"] == "active" and j["usage"]["members"] >= 1


async def test_member_limit_and_history_depth_and_read_only(world):
    oc, oh = world["owner"]
    org, tag = world["a"]["id"], world["tag"]
    await assign(world, "start")
    ac, ah = world["admin"][0], world["admin"][1]
    n = (await oc.get(f"/api/v1/orgs/{org}/subscription")).json()["usage"]["members"]
    assert (await ac.put(f"/api/v1/admin/plans/start", headers=ah, json={"title": "Старт", "max_accounts": 3, "max_members": n, "history_days": 30})).status_code == 200
    r = await oc.post(f"/api/v1/orgs/{org}/members", headers=oh, json={"email": f"lim-{tag}@example.com", "password": USER_PASSWORD, "role": "viewer"})
    assert r.status_code == 403 and "Лимит тарифа" in r.text                                       # участников уже n
    old = (date.today() - timedelta(days=100)).isoformat()
    recent = (date.today() - timedelta(days=10)).isoformat()
    base = f"/api/v1/orgs/{org}/reports/dashboard"
    r = await oc.get(base, params={"date_from": old, "date_to": recent})
    assert r.status_code == 403 and "истори" in r.text                                              # глубже, чем открывает тариф
    assert (await oc.get(base, params={"date_from": recent, "date_to": recent})).status_code != 403
    # приостановка: чтение работает, запись закрыта
    await assign(world, "pilot", status="suspended")
    assert (await oc.get(f"/api/v1/orgs/{org}/members")).status_code == 200
    r = await oc.post(f"/api/v1/orgs/{org}/manual-entries", headers=oh, json={"entry_date": "2026-07-03", "category": "opex_other", "amount": "1"})
    assert r.status_code == 403 and "Подписка" in r.text
    # истёкшее «оплачено до» — то же самое; продление снимает ограничение
    await assign(world, "pilot", paid_until=(date.today() - timedelta(days=1)).isoformat())
    assert (await oc.get(f"/api/v1/orgs/{org}/subscription")).json()["effective_status"] == "expired"
    assert (await oc.post(f"/api/v1/orgs/{org}/manual-entries", headers=oh, json={"entry_date": "2026-07-03", "category": "opex_other", "amount": "1"})).status_code == 403
    await assign(world, "pilot", paid_until=(date.today() + timedelta(days=30)).isoformat())
    assert (await oc.post(f"/api/v1/orgs/{org}/manual-entries", headers=oh, json={"entry_date": "2026-07-03", "category": "opex_other", "amount": "1"})).status_code in (201, 409)
    assert (await oc.get(f"/api/v1/orgs/{org}/subscription")).json()["days_left"] in (29, 30)


async def test_plan_management(world):
    ac, ah = world["admin"][0], world["admin"][1]
    uc, uh = world["owner"]
    assert (await uc.get("/api/v1/admin/plans", headers=uh)).status_code == 403
    r = await ac.put("/api/v1/admin/plans/promo", headers=ah, json={"title": "Промо", "max_accounts": 1, "max_members": 2, "history_days": 90, "price_month": "990.00"})
    assert r.status_code == 200 and r.json()["price_month"] == "990.00"
    assert (await ac.put("/api/v1/admin/plans/Bad Code", headers=ah, json={"title": "x"})).status_code == 422
    await assign(world, "promo")
    assert (await ac.delete("/api/v1/admin/plans/promo", headers=ah)).status_code == 409           # назначен организации
    await assign(world, "pilot")
    assert (await ac.delete("/api/v1/admin/plans/promo", headers=ah)).status_code == 204
    rows = (await ac.get("/api/v1/admin/subscriptions", headers=ah)).json()
    assert any(x["organization_id"] == str(world["a"]["id"]) and x["plan_code"] == "pilot" for x in rows)
    assert (await ac.put(f"/api/v1/admin/organizations/{world['a']['id']}/subscription", headers=ah, json={"plan_code": "nope"})).status_code == 422
