"""«Расчёты»: API определений, права, версии, вычисление по сохранённым данным и изоляция организаций."""
import uuid
from datetime import date

import pytest
from sqlalchemy import text

from app.db.session import set_rls_context
from app.models import FinancialTransaction, RawRecord, SellerAccount
from app.core.crypto import encrypt
from tests.conftest import needs_db, setup_org

pytestmark = needs_db
A = "/api/v1/admin/calculations"


@pytest.fixture(autouse=True)
async def _clean(owner_maker):
    async with owner_maker() as db:
        await db.execute(text("DELETE FROM calculation_fields"))
        await db.commit()
    from app.services import calculations
    calculations._cache.clear()
    yield
    async with owner_maker() as db:                       # определения глобальные — не оставляем их другим тестам
        await db.execute(text("DELETE FROM calculation_fields"))
        await db.commit()


@pytest.fixture
async def world(admin, login_as, maker):
    tag = uuid.uuid4().hex[:6]
    a = await setup_org(admin, f"CA-{tag}", [(f"a-{tag}@example.com", "admin")])
    b = await setup_org(admin, f"CB-{tag}", [(f"b-{tag}@example.com", "admin")])
    return {"admin": admin, "a": a, "b": b, "ua": await login_as(f"a-{tag}@example.com")}


async def seed(maker, org, marketplace, rows, day=date(2026, 7, 5)):
    """rows: payload'ы; каждый получает транзакцию (как после нормализации)."""
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        acc = SellerAccount(organization_id=org, marketplace=marketplace, name="s", encrypted_token=encrypt("secret-key-0123456789"), token_hint="6789")
        db.add(acc)
        await db.flush()
        for i, p in enumerate(rows):
            r = RawRecord(organization_id=org, seller_account_id=acc.id, source_endpoint="wb:sales-reports/detailed" if marketplace == "wildberries" else "ozon:realization/by-day",
                          source_id=int(uuid.uuid4().int % 10**12), payload=p)
            db.add(r)
            await db.flush()
            db.add(FinancialTransaction(organization_id=org, seller_account_id=acc.id, raw_record_id=r.id, marketplace=marketplace, source_id=r.source_id,
                                        entry_date=p.get("_d", day), category="sale", status="ok", normalizer_version=1))
        await db.commit()
        return acc.id


def P(price, qty, doc="Продажа", pay="0", d=None):
    p = {"retailPriceWithDisc": price, "quantity": qty, "docTypeName": doc, "forPay": pay}
    return p


async def define(w, code, expression, name=None, report="wildberries", otype="number", active=True):
    c, h, _ = w["admin"]
    return await c.post(f"{A}/{report}/definitions", headers=h, json={"code": code, "name": name or code, "expression": expression, "output_type": otype, "is_active": active})


async def values(w, org, report="wildberries", gran="total", client=None, **q):
    c, h = client or (w["ua"])
    r = await c.get(f"/api/v1/orgs/{org['id']}/reports/calculations", params={"marketplace": report, "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": gran, **q})
    assert r.status_code == 200, r.text
    return {f["code"]: f for f in r.json()["fields"]}, r.json()


async def test_only_platform_admin_manages_definitions(world):
    c, h = world["ua"]
    assert (await c.get(f"{A}/reports")).status_code == 403
    assert (await c.post(f"{A}/wildberries/definitions", headers=h, json={"code": "x", "name": "x", "expression": "[quantity]"})).status_code == 403
    ac, ah, _ = world["admin"]
    assert (await ac.get(f"{A}/reports")).status_code == 200


async def test_fields_come_from_stored_data_plus_reference(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [{**P(100, 1), "brandNewField": "12.5", "note": "abc"}])
    ac, _, _ = world["admin"]
    fields = {f["key"]: f for f in (await ac.get(f"{A}/wildberries/fields")).json()}
    assert fields["retailPriceWithDisc"]["type"] == "number" and fields["retailPriceWithDisc"]["in_data"] is True
    assert fields["brandNewField"]["type"] == "number" and fields["brandNewField"]["in_data"]          # новое поле из данных (числовая строка)
    assert fields["note"]["type"] == "string"
    assert fields["acquiringFee"]["in_data"] is False                                                  # из справочника, в данных пока нет
    oz = {f["key"] for f in (await ac.get(f"{A}/ozon/fields")).json()}
    assert {"delivery_commission.amount", "return_commission.total", "item.offer_id", "commission_ratio"} <= oz
    assert (await ac.get(f"{A}/unknown/fields")).status_code == 404


async def test_validation_messages_and_nothing_saved_on_error(world):
    ac, ah, _ = world["admin"]
    v = (await ac.post(f"{A}/wildberries/validate", headers=ah, json={"expression": "[nope] * 2"})).json()
    assert v["ok"] is False and "нет в данных" in v["error"]["message"]
    ok = (await ac.post(f"{A}/wildberries/validate", headers=ah, json={"expression": "[retailPriceWithDisc] * [quantity]"})).json()
    assert ok["ok"] and ok["mode"] == "row"
    r = await define(world, "bad", "[title] * 2")
    assert r.status_code == 422 and "не числовое" in r.text
    assert (await define(world, "Bad Code", "[quantity]")).status_code == 422
    assert (await define(world, "x", "[quantity]", otype="weird")).status_code == 422
    assert (await ac.get(f"{A}/wildberries/definitions")).json() == []


async def test_wb_revenue_and_sumifs_profit_are_evaluated_from_saved_definitions(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [P(100, 2, pay="150"), P(50, 1, pay="40,5"), P(40, 1, doc="Возврат", pay="-30")])
    assert (await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", "Выручка", otype="currency")).status_code == 201
    assert (await define(world, "sales", 'SUMIFS([retailPriceWithDisc] * [quantity], [docTypeName], "Продажа")', "Продажи")).status_code == 201
    assert (await define(world, "returns", 'SUMIF([retailPriceWithDisc] * [quantity], [docTypeName], "Возврат")', "Возвраты")).status_code == 201
    assert (await define(world, "net", "{sales} - {returns}", "Чистые")).status_code == 201
    assert (await define(world, "pay", 'SUMIFS([forPay], [docTypeName], "<>Возврат", [quantity], ">0")', "К выплате")).status_code == 201
    assert (await define(world, "avg", "{sales} / SUMIF([quantity], [docTypeName], \"Продажа\")", "Средняя цена")).status_code == 201
    assert (await define(world, "bad_ratio", "{sales} / ([quantity] - [quantity])")).status_code == 201
    f, body = await values(world, world["a"])
    t = lambda c: f[c]["values"]["total"]
    assert t("revenue") == "290.00"                    # 100*2 + 50*1 + 40*1  (построчно)
    assert t("sales") == "250.00" and t("returns") == "40.00" and t("net") == "210.00"
    assert t("pay") == "190.50"                        # "40,5" — числовая строка с запятой
    assert t("avg") == "83.33"                         # 250 / 3 шт.
    assert t("bad_ratio") is None                      # деление на ноль — «нет данных», а не 0
    assert f["revenue"]["output_type"] == "currency" and all(x["error"] is None for x in f.values())
    m, _ = await values(world, world["a"], gran="month")
    assert m["revenue"]["values"]["2026-07"] == "290.00" and m["revenue"]["values"]["total"] == "290.00"


async def test_no_data_is_null_and_organizations_are_isolated(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [P(100, 1)])
    await define(world, "revenue", "[retailPriceWithDisc] * [quantity]")
    f, _ = await values(world, world["a"], date_from="2026-08-01", date_to="2026-08-31")
    assert f["revenue"]["values"]["total"] is None                                       # в периоде нет строк
    ub = world["ua"]                                                                      # пользователь A не видит организацию B
    r = await ub[0].get(f"/api/v1/orgs/{world['b']['id']}/reports/calculations", params={"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-07-31"})
    assert r.status_code == 404
    await seed(maker, world["b"]["id"], "wildberries", [P(7, 7)])
    f, _ = await values(world, world["a"])
    assert f["revenue"]["values"]["total"] == "100.00"                                    # данные B в расчёт A не попали


async def test_ozon_definition_uses_nested_fields(world, maker):
    org = world["a"]["id"]
    row = {"_day": "2026-07-05", "rowNumber": 1, "item": {"sku": 1, "offer_id": "A"}, "delivery_commission": {"amount": 3000, "commission": "450.5"}, "return_commission": {"amount": 1000, "commission": 150}}
    await seed(maker, org, "ozon", [row])
    assert (await define(world, "net_sales", "[delivery_commission.amount] - [return_commission.amount]", report="ozon")).status_code == 201
    assert (await define(world, "comm", "[Доставка: Комиссия] - [Возврат: Комиссия]", report="ozon")).status_code == 201
    f, _ = await values(world, world["a"], report="ozon")
    assert f["net_sales"]["values"]["total"] == "2000.00" and f["comm"]["values"]["total"] == "300.50"
    wb, _ = await values(world, world["a"], report="wildberries")
    assert wb == {}                                                                       # определения WB и Ozon не смешиваются


async def test_composition_cycles_dependents_and_versions(world):
    ac, ah, _ = world["admin"]
    assert (await define(world, "a", "[quantity]")).status_code == 201
    assert (await define(world, "b", "{a} * 2")).status_code == 201
    r = await ac.put(f"{A}/wildberries/definitions/a", headers=ah, json={"name": "a", "expression": "{b} + 1"})
    assert r.status_code == 422 and "Циклическая" in r.text
    assert (await ac.delete(f"{A}/wildberries/definitions/a", headers=ah)).status_code == 409           # на a ссылается b
    assert (await ac.put(f"{A}/wildberries/definitions/a", headers=ah, json={"name": "a", "expression": "[quantity]", "is_active": False})).status_code == 409
    up = await ac.put(f"{A}/wildberries/definitions/a", headers=ah, json={"name": "Кол-во", "expression": "[quantity] + 1"})
    assert up.status_code == 200 and up.json()["version"] == 2
    assert (await define(world, "a", "[quantity]")).status_code == 409                                    # код занят
    v = (await ac.get(f"{A}/wildberries/definitions/a/versions")).json()
    assert [(x["version"], x["action"]) for x in v] == [(2, "update"), (1, "create")]
    assert v[0]["expression"] == "[quantity] + 1" and v[1]["expression"] == "[quantity]" and v[0]["changed_by"]
    assert (await ac.delete(f"{A}/wildberries/definitions/b", headers=ah)).status_code == 204
    assert (await ac.delete(f"{A}/wildberries/definitions/a", headers=ah)).status_code == 204
    assert [x["action"] for x in (await ac.get(f"{A}/wildberries/definitions/a/versions")).json()] == ["delete", "update", "create"]


async def test_injection_text_in_criterion_is_just_a_value(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [P(100, 1)])
    await define(world, "evil", "SUMIF([quantity], [docTypeName], \"x'); DROP TABLE users; --\")")
    f, _ = await values(world, world["a"])
    assert f["evil"]["values"]["total"] == "0.00" and f["evil"]["error"] is None


async def test_preview_on_organization_data_and_ingestion_independent(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [P(10, 3)])
    ac, ah, _ = world["admin"]
    r = await ac.post(f"{A}/wildberries/validate", headers=ah, json={"expression": "[retailPriceWithDisc] * [quantity]", "org_id": world["a"]["id"], "date_from": "2026-07-01", "date_to": "2026-07-31"})
    assert r.json()["preview"] == {"value": "30.00", "error": None}
    # сломанное определение, попавшее в БД напрямую, не ломает отчёт: ошибка показана у поля, остальные считаются
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("INSERT INTO calculation_fields (report, code, name, expression) VALUES ('wildberries','broken','Сломано','[ghost] + 1')"))
        await db.commit()
    await define(world, "ok", "[quantity]")
    f, _ = await values(world, world["a"])
    assert f["broken"]["error"] and f["broken"]["values"]["total"] is None and f["ok"]["values"]["total"] == "3.00"


async def test_dashboard_uses_admin_defined_revenue_and_profit(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [P(100, 2, pay="150"), P(50, 1, pay="40")])
    c, h = world["ua"]
    base = f"/api/v1/orgs/{org}"
    assert (await c.put(f"{base}/settings", headers=h, json={"tax_regime": "usn_income"})).status_code == 200
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    before = (await c.get(f"{base}/reports/overview", params=q)).json()
    wb = next(m for m in before["marketplaces"] if m["marketplace"] == "wildberries")
    assert wb["calculated"] == [] and "администратора" not in " ".join(wb["metrics"]["revenue"]["notes"])
    await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", "Выручка (формула)")
    await define(world, "profit", 'SUMIFS([forPay], [docTypeName], "Продажа") - 10', "Прибыль (формула)")
    after = (await c.get(f"{base}/reports/overview", params=q)).json()
    wb = next(m for m in after["marketplaces"] if m["marketplace"] == "wildberries")
    assert wb["calculated"] == ["profit", "revenue"]
    assert wb["metrics"]["revenue"]["value"] == "250.00" and wb["metrics"]["profit"]["value"] == "180.00"
    assert "Выручка (формула)" in wb["metrics"]["revenue"]["notes"][0]
    assert wb["series"]["2026-07"]["revenue"]["value"] == "250.00"                 # динамика тоже по формуле
    assert after["total"]["metrics"]["revenue"]["value"] == "250.00"               # итог по организации строится из значений формул
    assert wb["metrics"]["profit_margin_pct"]["value"] == "72.00"                  # 180 / 250
    assert wb["previous"]["revenue"]["value"] is None                              # в прошлом периоде данных нет — не 0
    # ошибка формулы не ломает дашборд: остаётся встроенный расчёт
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE calculation_fields SET expression='[ghost]' WHERE code='revenue'"))
        await db.commit()
    from app.services import calculations
    calculations._cache.clear()
    broken = (await c.get(f"{base}/reports/overview", params=q)).json()
    wb = next(m for m in broken["marketplaces"] if m["marketplace"] == "wildberries")
    assert wb["calculated"] == ["profit"] and "администратора" not in " ".join(wb["metrics"]["revenue"]["notes"])
