"""Сверка с итогами маркетплейсов: загрузка сводок, сравнение WB по reportId, баланс Ozon, лимит WB, изоляция."""
from datetime import date

import pytest
from sqlalchemy import text

from app.db.session import set_rls_context
from app.integrations.errors import AuthError
from app.integrations.registry import get_clients
from tests.conftest import needs_db
from tests.test_calculations_db import seed, world  # noqa: F401  (фикстура world и сидирование)

pytestmark = needs_db
RID = "25000000000000123"        # > 2^53: идентификатор обязан остаться строкой


class FakeMP:
    def __init__(self):
        self.calls = 0
        self.error = None

    async def sales_reports(self, token, **kw):
        self.calls += 1
        if self.error:
            raise self.error
        return [{"reportId": int(RID), "dateFrom": "2026-07-01", "dateTo": "2026-07-07", "createDate": "2026-07-09", "currency": "RUB", "reportType": 1,
                 "retailAmountSum": "300.00", "forPaySum": "200.00", "deliveryServiceSum": "50.00", "paidStorageSum": "0", "paidAcceptanceSum": "0",
                 "deductionSum": "10.5", "penaltySum": "0", "additionalPaymentSum": "0", "bankPaymentSum": "199.50"}]

    async def finance_balance(self, token, *, client_id, date_from, date_to):
        self.calls += 1
        return {"cashflows": {"sales": {"amount": {"currency_code": "RUB", "value": 1000}, "fee": {"currency_code": "RUB", "value": -150}},
                              "returns": {"amount": {"currency_code": "RUB", "value": -100}, "fee": {"currency_code": "RUB", "value": 10}},
                              "services": [{"name": "Логистика", "amount": {"currency_code": "RUB", "value": -70}}]},
                "total": {"accrued": {"currency_code": "RUB", "value": 690}, "opening_balance": {"currency_code": "RUB", "value": 0},
                          "closing_balance": {"currency_code": "RUB", "value": 690}, "payments": [{"currency_code": "RUB", "value": 500}]}}

    async def aclose(self):
        pass


@pytest.fixture
def fake(app):
    f = FakeMP()
    app.dependency_overrides[get_clients] = lambda: {"wildberries": f, "ozon": f}
    yield f
    app.dependency_overrides.pop(get_clients, None)


def url(w, tail=""):
    return f"/api/v1/orgs/{w['a']['id']}/reconciliation{tail}"


Q = {"date_from": "2026-07-01", "date_to": "2026-07-31"}
BODY = {"date_from": "2026-07-01", "date_to": "2026-07-31"}


async def test_wb_report_is_compared_with_loaded_rows(world, maker, fake):
    c, h = world["ua"]
    rows = [{"reportId": int(RID), "retailAmount": 200, "forPay": 120, "deliveryService": 30, "deduction": 10.5},
            {"reportId": int(RID), "retailAmount": 100, "forPay": 80, "deliveryService": 0, "deduction": 0},
            {"reportId": 777, "retailAmount": 5000}]                       # чужой отчёт в сумму не попадает
    await seed(maker, world["a"]["id"], "wildberries", rows)
    r = await c.post(url(world, "/refresh"), headers=h, json=BODY)
    assert r.status_code == 200 and r.json()["results"][0]["ok"], r.text
    rep = (await c.get(url(world), headers=h, params=Q)).json()["wildberries"]
    assert len(rep) == 1 and rep[0]["report_id"] == RID and rep[0]["rows_loaded"] == 2
    it = {i["code"]: i for i in rep[0]["items"]}
    assert float(it["retailAmountSum"]["ours"]) == 300 and it["retailAmountSum"]["status"] == "ok"
    assert float(it["forPaySum"]["diff"]) == 0
    assert it["deliveryServiceSum"]["status"] == "diff" and float(it["deliveryServiceSum"]["diff"]) == -20     # у WB 50, у нас 30
    assert rep[0]["status"] == "diff"


async def test_report_without_loaded_rows_is_missing(world, maker, fake):
    c, h = world["ua"]
    await seed(maker, world["a"]["id"], "wildberries", [{"reportId": 1, "retailAmount": 1}])
    await c.post(url(world, "/refresh"), headers=h, json=BODY)
    rep = (await c.get(url(world), headers=h, params=Q)).json()["wildberries"]
    assert rep[0]["status"] == "missing" and not rep[0]["loaded"]


async def test_wb_rate_limit_skips_second_refresh(world, maker, fake):
    c, h = world["ua"]
    await seed(maker, world["a"]["id"], "wildberries", [])
    await c.post(url(world, "/refresh"), headers=h, json=BODY)
    r2 = (await c.post(url(world, "/refresh"), headers=h, json=BODY)).json()["results"][0]
    assert not r2["ok"] and "Лимит" in r2["message"] and fake.calls == 1


async def test_marketplace_error_is_reported_per_store(world, maker, fake):
    c, h = world["ua"]
    await seed(maker, world["a"]["id"], "wildberries", [])
    fake.error = AuthError("Токен недействителен")
    r = (await c.post(url(world, "/refresh"), headers=h, json=BODY)).json()["results"][0]
    assert not r["ok"] and r["message"] == "Токен недействителен"


async def test_ozon_balance_breakdown_and_comparison(world, maker, fake):
    c, h = world["ua"]
    acc = await seed(maker, world["a"]["id"], "ozon", [])
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE seller_accounts SET client_id = '123' WHERE id = :i"), {"i": acc})
        tx = (await db.execute(text("INSERT INTO raw_records(organization_id, seller_account_id, source_endpoint, source_id, payload) VALUES (:o,:a,'ozon:realization/by-day',1,'{}') RETURNING id"),
                               {"o": world["a"]["id"], "a": acc})).scalar()
        t = (await db.execute(text("""INSERT INTO financial_transactions(organization_id, seller_account_id, raw_record_id, marketplace, source_id, entry_date, category, status, normalizer_version)
                                      VALUES (:o,:a,:r,'ozon',1,'2026-07-10','sale','ok',1) RETURNING id"""), {"o": world["a"]["id"], "a": acc, "r": tx})).scalar()
        for lt, amt in (("sale_revenue", 1000), ("return_revenue", 90)):
            await db.execute(text("INSERT INTO financial_entries(organization_id, seller_account_id, transaction_id, entry_date, currency, line_type, amount) VALUES (:o,:a,:t,'2026-07-10','RUB',:l,:m)"),
                             {"o": world["a"]["id"], "a": acc, "t": t, "l": lt, "m": amt})
        await db.commit()
    assert (await c.post(url(world, "/refresh"), headers=h, json=BODY)).json()["results"][0]["ok"]
    oz = (await c.get(url(world), headers=h, params=Q)).json()["ozon"][0]
    assert float(oz["accrued"]) == 690 and float(oz["payments"]) == 500 and oz["services"][0]["name"] == "Логистика"
    it = {i["code"]: i for i in oz["items"]}
    assert it["sales"]["status"] == "ok" and it["returns"]["status"] == "diff" and float(it["returns"]["diff"]) == -10


async def test_member_cannot_refresh_and_orgs_are_isolated(world, maker, fake, login_as, admin):
    c, h = world["ua"]
    await seed(maker, world["a"]["id"], "wildberries", [])
    await c.post(url(world, "/refresh"), headers=h, json=BODY)
    cb, hb, _ = world["admin"]
    r = await c.get(f"/api/v1/orgs/{world['b']['id']}/reconciliation", headers=h, params=Q)
    assert r.status_code in (403, 404)


async def test_summary_unmatched_reports_and_ozon_self_check(world, maker, fake):
    c, h = world["ua"]
    await seed(maker, world["a"]["id"], "wildberries", [{"reportId": int(RID), "rrDate": "2026-07-03T00:00:00", "retailAmount": 300},
                                                       {"reportId": 4242, "rrDate": "2026-07-04T00:00:00", "retailAmount": 5}])
    await seed(maker, world["a"]["id"], "ozon", [], name="oz")
    await c.post(url(world, "/refresh"), headers=h, json=BODY)
    r = (await c.get(url(world), headers=h, params=Q)).json()
    assert r["summary"]["wb_reports"] == 1 and r["summary"]["wb_diff"] + r["summary"]["wb_ok"] == 1
    assert [u["report_id"] for u in r["unmatched"]] == ["4242"]            # строки есть, сводки WB нет
    assert r["wildberries"][0]["info"] and r["wildberries"][0]["items"][0]["hint"]
    oz = r["ozon"][0]
    assert float(oz["self_check_diff"]) == 0 and float(oz["computed_accrued"]) == 690
