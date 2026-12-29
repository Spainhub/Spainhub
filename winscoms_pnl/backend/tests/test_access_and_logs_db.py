"""Доступ: администратор платформы, владелец организации, коллеги (member / viewer), логи."""
import uuid

import pytest
from sqlalchemy import text

from app.db.session import set_rls_context
from tests.conftest import USER_PASSWORD, login, needs_db, setup_org

pytestmark = needs_db
NEW_PW = "another-strong-pass-1"


@pytest.fixture
async def world(admin, login_as, client):
    tag = uuid.uuid4().hex[:6]
    a = await setup_org(admin, f"AC-{tag}", [(f"own-{tag}@example.com", "admin"), (f"mem-{tag}@example.com", "member"), (f"vw-{tag}@example.com", "viewer")])
    b = await setup_org(admin, f"BD-{tag}", [(f"ob-{tag}@example.com", "admin")])
    return {"admin": admin, "a": a, "b": b, "tag": tag, "owner": await login_as(f"own-{tag}@example.com"), "mem": await login_as(f"mem-{tag}@example.com"),
            "vw": await login_as(f"vw-{tag}@example.com"), "ob": await login_as(f"ob-{tag}@example.com"), "login_as": login_as}


async def users_of(w):
    c, _, _ = w["admin"]
    return {u["email"]: u for u in (await c.get("/api/v1/admin/users")).json()}


async def test_regular_users_cannot_reach_administration_calculations_or_logs(world):
    paths = ["/admin/users", "/admin/organizations", "/admin/sync-jobs", "/admin/calculations/reports", "/admin/logs/uploads", "/admin/logs/stores", "/admin/logs/users", "/admin/logs/events"]
    for who in ("owner", "mem", "vw"):
        c, h = world[who]
        for p in paths:
            assert (await c.get(f"/api/v1/{p.lstrip('/')}")).status_code == 403, (who, p)
        assert (await c.post("/api/v1/admin/users", headers=h, json={"email": "x@example.com", "password": USER_PASSWORD})).status_code == 403
    ac, _, _ = world["admin"]
    for p in paths:
        assert (await ac.get(f"/api/v1/{p.lstrip('/')}")).status_code == 200, p
    # без входа — 401
    from httpx import ASGITransport, AsyncClient
    async with AsyncClient(transport=ASGITransport(app=world["admin"][0]._transport.app), base_url="http://test") as anon:
        assert (await anon.get("/api/v1/admin/logs/users")).status_code == 401


async def test_manage_credentials_hide_super_admin_and_delete_users(world):
    ac, ah, adm = world["admin"]
    tag = world["tag"]
    # суперадминистратор не создаётся через API и не виден в списках
    r = await ac.post("/api/v1/admin/users", headers=ah, json={"email": f"boss-{tag}@example.com", "password": USER_PASSWORD, "is_platform_admin": True})
    assert r.status_code == 201 and r.json()["is_platform_admin"] is False
    users = await users_of(world)
    assert adm.email not in users
    assert adm.email not in {u["email"] for u in (await ac.get("/api/v1/admin/logs/users", headers=ah)).json()}
    # суперадминистратором нельзя управлять через API
    for call in (ac.patch(f"/api/v1/admin/users/{adm.id}", headers=ah, json={"is_active": False}), ac.delete(f"/api/v1/admin/users/{adm.id}", headers=ah)):
        assert (await call).status_code == 404
    u = users[f"boss-{tag}@example.com"]
    assert (await ac.patch(f"/api/v1/admin/users/{u['id']}", headers=ah, json={"email": f"own-{tag}@example.com"})).status_code == 409
    ch = await ac.patch(f"/api/v1/admin/users/{u['id']}", headers=ah, json={"email": f"Boss2-{tag}@Example.com", "full_name": "Босс 2"})
    assert ch.status_code == 200 and ch.json()["email"] == f"boss2-{tag}@example.com" and ch.json()["full_name"] == "Босс 2"
    boss2 = await world["login_as"](f"boss2-{tag}@example.com")
    assert (await ac.patch(f"/api/v1/admin/users/{u['id']}", headers=ah, json={"password": NEW_PW})).status_code == 200
    assert (await boss2[0].get("/api/v1/orgs/" + str(world["a"]["id"]) + "/members")).status_code == 401
    # удаление: пользователь исчезает, повторное удаление — 404
    assert (await ac.delete(f"/api/v1/admin/users/{u['id']}", headers=ah)).status_code == 204
    assert f"boss2-{tag}@example.com" not in await users_of(world)
    assert (await ac.delete(f"/api/v1/admin/users/{u['id']}", headers=ah)).status_code == 404
    # единственный администратор кабинета с коллегами не удаляется
    owner = (await users_of(world))[f"own-{tag}@example.com"]
    assert (await ac.delete(f"/api/v1/admin/users/{owner['id']}", headers=ah)).status_code == 409
    # обычному пользователю удаление недоступно
    oc, oh = world["owner"]
    assert (await oc.delete(f"/api/v1/admin/users/{owner['id']}", headers=oh)).status_code == 403


async def test_super_admin_views_any_org_read_only_and_org_rename(world):
    ac, ah, _ = world["admin"]
    oc, oh = world["owner"]
    org = world["a"]["id"]
    # просмотр чужого кабинета: чтение можно, запись нельзя
    assert (await ac.get(f"/api/v1/orgs/{org}/members")).status_code == 200
    assert (await ac.post(f"/api/v1/orgs/{org}/manual-entries", headers=ah, json={"entry_date": "2026-07-03", "category": "opex_other", "amount": "1"})).status_code == 403
    assert (await ac.patch(f"/api/v1/orgs/{org}", headers=ah, json={"name": "X"})).status_code == 403
    assert (await ac.get(f"/api/v1/orgs/{uuid.uuid4()}/members")).status_code == 404
    assert (await ac.post(f"/api/v1/admin/organizations/{org}/view", headers=ah)).status_code == 204
    ev = (await ac.get("/api/v1/admin/logs/events?action=organization.viewed", headers=ah)).json()
    assert ev["total"] >= 1
    # владелец меняет название своего кабинета; чужой кабинет и viewer — нет
    ok = await oc.patch(f"/api/v1/orgs/{org}", headers=oh, json={"name": "Мой магазин"})
    assert ok.status_code == 200 and ok.json()["name"] == "Мой магазин"
    assert (await oc.patch(f"/api/v1/orgs/{world['b']['id']}", headers=oh, json={"name": "Чужой"})).status_code == 404
    assert (await oc.patch(f"/api/v1/orgs/{org}", headers=oh, json={"name": ""})).status_code == 422
    # суперадминистратор переименовывает любой кабинет
    assert (await ac.patch(f"/api/v1/admin/organizations/{org}", headers=ah, json={"name": "Кабинет А"})).json()["name"] == "Кабинет А"


async def test_admin_manages_memberships_with_last_admin_protection(world):
    ac, ah, _ = world["admin"]
    tag, org = world["tag"], world["a"]["id"]
    us = await users_of(world)
    owner, mem = us[f"own-{tag}@example.com"], us[f"mem-{tag}@example.com"]
    assert {m["role"] for m in owner["memberships"]} == {"admin"} and owner["memberships"][0]["organization_name"] == world["a"]["name"]
    base = f"/api/v1/admin/organizations/{org}/members"
    assert (await ac.patch(f"{base}/{mem['id']}", headers=ah, json={"role": "viewer"})).status_code == 200
    assert (await users_of(world))[f"mem-{tag}@example.com"]["memberships"][0]["role"] == "viewer"
    assert (await ac.patch(f"{base}/{owner['id']}", headers=ah, json={"role": "viewer"})).status_code == 409     # единственный администратор организации
    assert (await ac.delete(f"{base}/{owner['id']}", headers=ah)).status_code == 409
    assert (await ac.patch(f"{base}/{mem['id']}", headers=ah, json={"role": "owner"})).status_code == 422
    assert (await ac.delete(f"{base}/{mem['id']}", headers=ah)).status_code == 204
    assert (await ac.delete(f"{base}/{mem['id']}", headers=ah)).status_code == 404
    assert (await users_of(world))[f"mem-{tag}@example.com"]["memberships"] == []
    # второго администратора назначить можно, после этого первого можно понизить
    assert (await ac.post(base, headers=ah, json={"user_id": mem["id"], "role": "admin"})).status_code == 201
    assert (await ac.patch(f"{base}/{owner['id']}", headers=ah, json={"role": "member"})).status_code == 200


async def test_owner_adds_colleagues_with_limited_rights(world):
    oc, oh = world["owner"]
    tag, org = world["tag"], world["a"]["id"]
    url = f"/api/v1/orgs/{org}/members"
    ok = await oc.post(url, headers=oh, json={"email": f"col-{tag}@example.com", "password": USER_PASSWORD, "full_name": "Коллега", "role": "member"})
    assert ok.status_code == 201 and ok.json()["role"] == "member" and ok.json()["email"] == f"col-{tag}@example.com"
    view = await oc.post(url, headers=oh, json={"email": f"look-{tag}@example.com", "password": USER_PASSWORD, "role": "viewer"})
    assert view.status_code == 201
    assert (await oc.post(url, headers=oh, json={"email": f"adm-{tag}@example.com", "password": USER_PASSWORD, "role": "admin"})).status_code == 422     # администратора организации назначает только админ платформы
    assert (await oc.post(url, headers=oh, json={"email": f"col-{tag}@example.com", "password": USER_PASSWORD, "role": "viewer"})).status_code == 409     # уже есть
    assert (await oc.post(url, headers=oh, json={"email": f"short-{tag}@example.com", "password": "short", "role": "viewer"})).status_code == 422
    # коллега входит сам и видит свою организацию, но не администрирование и не чужие данные
    col, look = await world["login_as"](f"col-{tag}@example.com"), await world["login_as"](f"look-{tag}@example.com")
    for c, _ in (col, look):
        assert (await c.get(url)).status_code == 200
        assert (await c.get("/api/v1/admin/users")).status_code == 403 and (await c.get("/api/v1/admin/logs/users")).status_code == 403
        assert (await c.get(f"/api/v1/orgs/{world['b']['id']}/members")).status_code == 404
    entry = {"entry_date": "2026-07-03", "category": "opex_other", "amount": "1"}
    assert (await col[0].post(f"/api/v1/orgs/{org}/manual-entries", headers=col[1], json=entry)).status_code in (201, 409)    # member вносит расходы
    assert (await look[0].post(f"/api/v1/orgs/{org}/manual-entries", headers=look[1], json=entry)).status_code == 403          # viewer — только просмотр
    # коллеги не управляют составом организации
    for c, h in (col, look, world["mem"], world["vw"]):
        assert (await c.post(url, headers=h, json={"email": f"x-{tag}@example.com", "password": USER_PASSWORD, "role": "viewer"})).status_code == 403
    # владелец меняет права и удаляет; трогать администраторов и себя нельзя
    uid = ok.json()["user_id"]
    assert (await oc.patch(f"{url}/{uid}", headers=oh, json={"role": "viewer"})).json()["role"] == "viewer"
    assert (await oc.patch(f"{url}/{uid}", headers=oh, json={"role": "admin"})).status_code == 422
    owner_id = next(m["user_id"] for m in (await oc.get(url)).json() if m["email"] == f"own-{tag}@example.com")
    assert (await oc.patch(f"{url}/{owner_id}", headers=oh, json={"role": "viewer"})).status_code == 403
    assert (await oc.delete(f"{url}/{owner_id}", headers=oh)).status_code == 403
    assert (await oc.delete(f"{url}/{uid}", headers=oh)).status_code == 204
    assert uid not in [m["user_id"] for m in (await oc.get(url)).json()]
    assert (await col[0].get(url)).status_code == 404                                           # удалённый больше не видит организацию


async def test_owner_cannot_touch_other_organizations(world):
    oc, oh = world["owner"]
    tag = world["tag"]
    other = f"/api/v1/orgs/{world['b']['id']}/members"
    assert (await oc.post(other, headers=oh, json={"email": f"z-{tag}@example.com", "password": USER_PASSWORD, "role": "viewer"})).status_code == 404
    bid = next(m["user_id"] for m in (await world["ob"][0].get(other)).json())
    assert (await oc.delete(f"{other}/{bid}", headers=oh)).status_code == 404


async def test_logs_uploads_users_and_events(world, maker):
    ac, ah, _ = world["admin"]
    tag = world["tag"]
    oc, oh = world["owner"]
    # владелец подключает магазин: автоимпорт создаёт задание загрузки
    acc = (await oc.post(f"/api/v1/orgs/{world['a']['id']}/seller-accounts", headers=oh, json={"name": "Магазин", "token": "x" * 30})).json()
    up = (await ac.get("/api/v1/admin/logs/uploads")).json()
    mine = [j for j in up["items"] if j["account_id"] == acc["id"]]
    assert len(mine) == 1 and mine[0]["status"] == "queued" and mine[0]["kind"] == "initial"
    assert mine[0]["organization_name"] == world["a"]["name"] and mine[0]["account_name"] == "Магазин" and mine[0]["marketplace"] == "wildberries"
    assert up["total"] >= 1 and up["summary"].get("queued", 0) >= 1
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE sync_jobs SET status='failed', error_code='auth_error', error_message='Ключ отклонён' WHERE seller_account_id=:a"), {"a": acc["id"]})
        await db.commit()
    f = (await ac.get("/api/v1/admin/logs/uploads", params={"status": "failed", "organization_id": world["a"]["id"]})).json()
    assert [j["error_message"] for j in f["items"]] == ["Ключ отклонён"] and f["total"] == 1
    # диагностика по магазинам: последняя загрузка с ошибкой и отсутствие данных — проблема, причины названы
    st = (await ac.get("/api/v1/admin/logs/stores", params={"organization_id": world["a"]["id"]})).json()
    one = next(x for x in st["items"] if x["account_id"] == acc["id"])
    assert one["problem"] and "последняя загрузка с ошибкой" in one["reasons"] and "данных нет" in one["reasons"]
    assert one["last_job"]["error_message"] == "Ключ отклонён" and one["jobs_failed_7d"] == 1 and one["last_success_at"] is None and one["last_data_date"] is None
    assert st["problems"] >= 1 and (await ac.get("/api/v1/admin/logs/stores", params={"organization_id": world["b"]["id"]})).json()["items"] == []
    assert (await ac.get("/api/v1/admin/logs/uploads", params={"status": "bogus"})).status_code == 422
    assert (await ac.get("/api/v1/admin/logs/uploads", params={"organization_id": world["b"]["id"]})).json()["items"] == []
    # активность пользователей
    us = {u["email"]: u for u in (await ac.get("/api/v1/admin/logs/users")).json()}
    own = us[f"own-{tag}@example.com"]
    assert own["status"] == "online" and own["active_sessions"] >= 1 and own["last_login_at"] and own["memberships"][0]["role"] == "admin"
    never = f"never-{tag}@example.com"
    await ac.post("/api/v1/admin/users", headers=ah, json={"email": never, "password": USER_PASSWORD})
    assert {u["email"]: u for u in (await ac.get("/api/v1/admin/logs/users")).json()}[never]["status"] == "never"
    nid = (await users_of(world))[never]["id"]
    await ac.patch(f"/api/v1/admin/users/{nid}", headers=ah, json={"is_active": False})
    assert {u["email"]: u for u in (await ac.get("/api/v1/admin/logs/users")).json()}[never]["status"] == "disabled"
    # неудачные входы считаются
    from httpx import ASGITransport, AsyncClient
    async with AsyncClient(transport=ASGITransport(app=ac._transport.app), base_url="http://test") as anon:
        assert (await anon.post("/api/v1/auth/login", json={"email": f"vw-{tag}@example.com", "password": "wrong-password-123"})).status_code == 401
    # журнал действий
    ev = (await ac.get("/api/v1/admin/logs/events", params={"limit": 100})).json()
    acts = {e["action"] for e in ev["items"]}
    assert {"auth.login", "seller_account.created", "user.created"} <= acts
    created = next(e for e in ev["items"] if e["action"] == "seller_account.created")
    assert created["actor_email"] == f"own-{tag}@example.com" and created["organization_name"] == world["a"]["name"]
    only = (await ac.get("/api/v1/admin/logs/events", params={"action": "seller_account", "user_id": own["id"]})).json()
    assert only["total"] >= 1 and all(e["action"].startswith("seller_account") for e in only["items"])
    assert "x" * 30 not in str(ev)                                                              # ключи в журнал не попадают
    page = (await ac.get("/api/v1/admin/logs/events", params={"limit": 2, "offset": 0})).json()
    assert len(page["items"]) == 2 and page["total"] > 2


async def test_super_admin_deletes_organization_with_data(world):
    ac, ah, _ = world["admin"]
    org = world["a"]["id"]
    oc, oh = world["owner"]
    assert (await oc.delete(f"/api/v1/admin/organizations/{org}", headers=oh)).status_code == 403
    assert (await ac.delete(f"/api/v1/admin/organizations/{org}", headers=ah)).status_code == 204
    assert (await ac.delete(f"/api/v1/admin/organizations/{org}", headers=ah)).status_code == 404
    assert org not in {o["id"] for o in (await ac.get("/api/v1/admin/organizations", headers=ah)).json()}
    assert (await ac.get(f"/api/v1/orgs/{org}/members")).status_code == 404
    assert f"own-{world['tag']}@example.com" in await users_of(world)          # пользователи остаются


async def test_owner_gives_colleague_access_to_chosen_reports_only(world):
    oc, oh = world["owner"]
    tag, org = world["tag"], world["a"]["id"]
    url = f"/api/v1/orgs/{org}/members"
    new = await oc.post(url, headers=oh, json={"email": f"acc-{tag}@example.com", "password": USER_PASSWORD, "full_name": "Бухгалтер", "role": "viewer",
                                               "position": "accountant", "sections": ["pnl", "reconciliation", "costs", "pnl"]})
    assert new.status_code == 201, new.text
    assert new.json()["position"] == "accountant" and new.json()["sections"] == ["pnl", "reconciliation", "costs"]        # без повторов, в порядке меню
    assert (await oc.post(url, headers=oh, json={"email": f"b1-{tag}@example.com", "password": USER_PASSWORD, "position": "ceo"})).status_code == 422
    assert (await oc.post(url, headers=oh, json={"email": f"b2-{tag}@example.com", "password": USER_PASSWORD, "sections": ["admin"]})).status_code == 422
    acc, _ = await world["login_as"](f"acc-{tag}@example.com")
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31"}
    base = f"/api/v1/orgs/{org}"
    assert (await acc.get(f"{base}/reports/dashboard", params=q)).status_code == 403            # дашборд не выдан
    assert (await acc.get(f"{base}/reconciliation", params=q)).status_code != 403               # сверка выдана
    assert (await acc.get(f"{base}/costs/items")).status_code != 403
    assert (await acc.get(f"{base}/manual-entries")).status_code == 403                          # расходы не выданы
    assert (await acc.get(f"{base}/seller-accounts")).status_code == 200                         # вспомогательное — открыто
    me = (await acc.get("/api/v1/auth/me")).json()["memberships"][0]
    assert me["position"] == "accountant" and me["sections"] == ["pnl", "reconciliation", "costs"]
    # владелец выдаёт дашборд (аналитика читает тот же отчёт) и снимает ограничения
    uid = new.json()["user_id"]
    assert (await oc.patch(f"{url}/{uid}", headers=oh, json={"sections": ["analytics"]})).json()["sections"] == ["analytics"]
    assert (await acc.get(f"{base}/reports/dashboard", params=q)).status_code != 403
    assert (await acc.get(f"{base}/reconciliation", params=q)).status_code == 403
    r = await oc.patch(f"{url}/{uid}", headers=oh, json={"sections": None})
    assert r.json()["sections"] is None and r.json()["position"] == "accountant" and r.json()["role"] == "viewer"          # меняется только переданное
    assert (await acc.get(f"{base}/manual-entries")).status_code == 200
    # владелец (admin) разделами не ограничен, чужой не может менять
    assert (await oc.get(f"{base}/manual-entries")).status_code == 200
    assert (await acc.patch(f"{url}/{uid}", headers=world["owner"][1], json={"sections": []})).status_code == 403
