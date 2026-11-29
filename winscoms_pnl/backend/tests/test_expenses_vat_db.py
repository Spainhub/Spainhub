"""Операционные расходы: запись за день или за месяц, НДС по учётной политике, магазин."""
import uuid

import pytest

from tests.conftest import needs_db, setup_org

pytestmark = needs_db


@pytest.fixture
async def world(admin, login_as):
    tag = uuid.uuid4().hex[:6]
    org = await setup_org(admin, f"EX-{tag}", [(f"a-{tag}@example.com", "admin")])
    c, h = await login_as(f"a-{tag}@example.com")
    acc = (await c.post(f"/api/v1/orgs/{org['id']}/seller-accounts", headers=h, json={"name": "WB-1", "token": "x" * 30})).json()
    return {"org": org["id"], "c": c, "h": h, "acc": acc["id"]}


async def post(w, **over):
    body = {"entry_date": "2026-07-17", "category": "opex_other", "amount": "1220", **over}
    return await w["c"].post(f"/api/v1/orgs/{w['org']}/manual-entries", headers=w["h"], json=body)


async def regime(w, name, **rates):
    r = await w["c"].put(f"/api/v1/orgs/{w['org']}/settings", headers=w["h"], json={"tax_regime": name, **rates})
    assert r.status_code == 200, r.text


async def test_monthly_entry_is_dated_by_first_day_and_daily_keeps_date(world):
    await regime(world, "usn_income")
    m = (await post(world, granularity="month")).json()
    assert m["granularity"] == "month" and m["entry_date"] == "2026-07-01"
    d = (await post(world)).json()
    assert d["granularity"] == "day" and d["entry_date"] == "2026-07-17"
    assert (await post(world, granularity="week")).status_code == 422


async def test_vat_follows_accounting_policy(world):
    await regime(world, "usn_income")
    usn = (await post(world, vat_included=True)).json()
    assert usn["vat_included"] is None and usn["amount_net"] is None and usn["vat_rate"] is None        # при УСН НДС нет

    await regime(world, "osno", vat_services_rate="22")
    inc = (await post(world, vat_included=True)).json()                                                  # 1220 с НДС 22% → 1000 + 220
    assert inc["vat_included"] is True and float(inc["vat_rate"]) == 22 and float(inc["amount_net"]) == pytest.approx(1000, abs=1e-4) and float(inc["amount_vat"]) == pytest.approx(220, abs=1e-4)
    exc = (await post(world, vat_included=False, amount="1000")).json()                                  # 1000 без НДС → НДС 220
    assert exc["vat_included"] is False and float(exc["amount_net"]) == 1000 and float(exc["amount_vat"]) == pytest.approx(220, abs=1e-4)
    default = (await post(world, amount="1000")).json()                                                  # не указано — «без НДС» (прежнее правило ОСНО)
    assert default["vat_included"] is False and float(default["amount_net"]) == 1000
    # изменение пересчитывает НДС
    up = await world["c"].put(f"/api/v1/orgs/{world['org']}/manual-entries/{inc['id']}", headers=world["h"],
                              json={"entry_date": "2026-07-17", "category": "opex_other", "amount": "1220", "vat_included": False})
    assert float(up.json()["amount_net"]) == 1220 and float(up.json()["amount_vat"]) == pytest.approx(268.4, abs=1e-4)


async def test_entry_is_bound_to_a_store_of_the_organization(world):
    await regime(world, "usn_income")
    ok = (await post(world, seller_account_id=world["acc"])).json()
    assert ok["seller_account_id"] == world["acc"] and ok["marketplace"] == "wildberries"
    assert (await post(world, seller_account_id=str(uuid.uuid4()))).status_code == 404                 # чужого/несуществующего магазина нет
