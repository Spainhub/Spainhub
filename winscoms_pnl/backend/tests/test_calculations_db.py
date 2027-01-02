"""«Расчёты»: API определений, права, версии, вычисление по сохранённым данным и изоляция организаций."""
import uuid
from decimal import Decimal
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


async def seed(maker, org, marketplace, rows, day=date(2026, 7, 5), name="s"):
    """rows: payload'ы; каждый получает транзакцию (как после нормализации)."""
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        acc = SellerAccount(organization_id=org, marketplace=marketplace, name=name, encrypted_token=encrypt("secret-key-0123456789"), token_hint="6789")
        db.add(acc)
        await db.flush()
        for i, p in enumerate(rows):
            r = RawRecord(organization_id=org, seller_account_id=acc.id, source_endpoint="wb:sales-reports/detailed" if marketplace == "wildberries" else "ozon:realization/by-day",
                          source_id=int(uuid.uuid4().int % 10**12), payload={k: v for k, v in p.items() if k not in ("_d", "_vc")})
            db.add(r)
            await db.flush()
            db.add(FinancialTransaction(organization_id=org, seller_account_id=acc.id, raw_record_id=r.id, marketplace=marketplace, source_id=r.source_id,
                                        entry_date=p.get("_d", day), vendor_code=p.get("_vc"), category="sale", status="ok", normalizer_version=1))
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


async def define2(w, code, expression, report="wildberries", **extra):
    c, h, _ = w["admin"]
    return await c.post(f"{A}/{report}/definitions", headers=h, json={"code": code, "name": extra.pop("name", code), "expression": expression, **extra})


async def general(w, code, expressions, **extra):
    """Общее поле (вкладка «Общие формулы»): одно название и отображение, формула у каждого маркетплейса своя."""
    c, h, _ = w["admin"]
    return await c.post(f"{A}/general", headers=h, json={"code": code, "name": extra.pop("name", code), "expressions": expressions, **extra})


async def test_extended_functions_are_evaluated(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [P(100, 2, pay="-30"), P(50, 1, pay="40"), P(40, 1, doc="Возврат", pay="10")])
    for code, expr in {
        "abs_pay": 'SUMIFS(ABS([forPay]), [docTypeName], "Продажа")',          # 30 + 40
        "pos_pay": "SUM(IF([forPay] > 0, [forPay], 0))",                          # 40 + 10
        "rows": "COUNT()", "sales_rows": 'COUNTIF([docTypeName], "Продажа")',
        "avg_pay": "ROUND(SUM([forPay]) / COUNT(), 1)",                           # 20 / 3
        "floor0": "MAX(SUM([forPay]) - 100, 0)",
        "flag": "IF(SUM([forPay]) >= 10, 1, 0)",
    }.items():
        assert (await define2(world, code, expr)).status_code == 201, code
    f, _ = await values(world, world["a"])
    t = lambda c: f[c]["values"]["total"]
    assert (t("abs_pay"), t("pos_pay"), t("rows"), t("sales_rows")) == ("70.00", "50.00", "3.00", "2.00")
    assert t("avg_pay") == "6.70" and t("floor0") == "0.00" and t("flag") == "1.00"


async def test_display_options_headers_and_order(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [P(100, 2)])
    ac, ah, _ = world["admin"]
    r = await define2(world, "sec", "", name="Выручка", row_style="header")
    assert r.status_code == 201 and r.json()["expression"] == "" and r.json()["on_dashboard"] is False
    r = await define2(world, "rev", "[retailPriceWithDisc] * [quantity]", name="Продажи", level=1, decimals=0, unit="₽", negative_style="parens",
                      show_total=False, description="Сумма продаж", color="#112233", on_dashboard=True, in_chart=True)
    assert r.status_code == 201 and r.json()["decimals"] == 0 and r.json()["color"] == "#112233" and r.json()["level"] == 1
    assert (await define2(world, "bad1", "[quantity]", row_style="weird")).status_code == 422
    assert (await define2(world, "bad2", "[quantity]", level=9)).status_code == 422
    assert (await define2(world, "bad3", "[quantity]", color="red")).status_code == 422
    assert (await define2(world, "bad4", "[quantity]", decimals=12)).status_code == 422
    assert (await define2(world, "empty", "")).status_code == 422                       # у обычной строки формула обязательна
    assert (await define2(world, "refhdr", "{sec} + 1")).status_code == 422             # на заголовок ссылаться нельзя
    f, body = await values(world, world["a"])
    assert [x["code"] for x in body["fields"]] == ["sec", "rev"]
    sec, rev = f["sec"], f["rev"]
    assert sec["row_style"] == "header" and sec["values"]["total"] is None and sec["error"] is None
    assert rev["decimals"] == 0 and rev["unit"] == "₽" and rev["values"]["total"] == "200" and rev["negative_style"] == "parens"
    assert rev["show_total"] is False and rev["description"] == "Сумма продаж" and rev["on_dashboard"] and rev["in_chart"]
    # порядок
    assert (await define2(world, "last", "[quantity]")).status_code == 201
    r = await ac.put(f"{A}/wildberries/order", headers=ah, json={"codes": ["last", "rev", "sec"]})
    assert r.status_code == 204
    _, body = await values(world, world["a"])
    assert [x["code"] for x in body["fields"]] == ["last", "rev", "sec"]
    assert (await ac.put(f"{A}/wildberries/order", headers=ah, json={"codes": ["nope"]})).status_code == 404
    # изменение отображения сохраняется и попадает в журнал версий
    up = await ac.put(f"{A}/wildberries/definitions/rev", headers=ah, json={"name": "Продажи", "expression": "[retailPriceWithDisc] * [quantity]", "display": {"row_style": "subtotal", "decimals": 2, "on_dashboard": True}})
    assert up.status_code == 200 and up.json()["row_style"] == "subtotal" and up.json()["decimals"] == 2 and up.json()["in_chart"] is False
    v = (await ac.get(f"{A}/wildberries/definitions/rev/versions")).json()
    assert v[0]["display"]["row_style"] == "subtotal" and v[1]["display"]["color"] == "#112233"


async def test_dashboard_is_built_only_from_formulas(world, maker):
    org = world["a"]["id"]
    c, h = world["ua"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    url = f"/api/v1/orgs/{org}/reports/dashboard"
    assert (await c.get(url, params=q)).status_code == 409                                # нет магазинов
    await seed(maker, org, "wildberries", [P(100, 2, pay="150"), P(50, 1, pay="40")])
    await seed(maker, org, "wildberries", [P(10, 1, pay="5")], name="s2")                # второй магазин WB
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}])
    d = (await c.get(url, params=q)).json()
    assert d["has_formulas"] is False and d["kpis"] == [] and d["stores"] == [] and d["has_data"] is False     # формул нет — встроенных цифр нет
    assert (await general(world, "revenue", {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount] - [return_commission.amount]"},
                          name="Выручка", on_dashboard=True, in_chart=True, color="#336699", unit="₽")).status_code == 201
    await define2(world, "comm", "SUM([forPay]) * 0.1", name="Комиссия", in_chart=True)                      # собственное поле Wildberries (не общее)
    assert (await general(world, "margin", {"wildberries": "SUM([forPay]) / ([retailPriceWithDisc] * [quantity]) * 100"}, name="Маржа", output_type="percent", on_dashboard=True)).status_code == 201
    d = (await c.get(url, params=q)).json()
    assert d["has_formulas"] and d["has_data"]
    k = {x["code"]: x for x in d["kpis"]}
    assert k["revenue"]["total"] == "1160.00"                                              # WB 250 + 10 + Ozon 900
    assert {m["marketplace"]: m["value"] for m in k["revenue"]["by_marketplace"]} == {"wildberries": "260.00", "ozon": "900.00"}
    assert k["revenue"]["series"]["2026-07"] == "1160.00" and k["revenue"]["color"] == "#336699" and k["revenue"]["unit"] == "₽"
    assert k["margin"]["output_type"] == "percent" and k["margin"]["total"] is None       # проценты не суммируются между маркетплейсами
    assert "comm" not in k                                                                 # не помечено «на дашборде»
    assert [f["code"] for f in d["chart_fields"]] == ["revenue"]                            # в сводке по всем маркетплейсам — только общие поля
    wb_only = (await c.get(url, params={**q, "marketplace": "wildberries"})).json()
    assert [f["code"] for f in wb_only["chart_fields"]] == ["revenue"]                       # «По магазинам» — всегда только общие формулы
    by = {(s["marketplace"], s["name"]): s["values"] for s in d["stores"]}
    assert len(d["stores"]) == 3                                                           # каждый магазин — отдельный столбец
    assert sorted(v["revenue"] for s, v in by.items() if s[0] == "wildberries") == ["10.00", "250.00"]
    assert [v["revenue"] for s, v in by.items() if s[0] == "ozon"] == ["900.00"]
    assert all("comm" not in v for v in by.values())                                       # собственное поле WB в общую сводку не попадает
    assert all("comm" in s["values"] for s in wb_only["stores"])


# ------------------------------- v3: фильтры, недели/кварталы, диаграммы, магазин -------------------------------
def PS(price, qty, nm, subject="Обувь", doc="Продажа", d=None):
    return {"retailPriceWithDisc": price, "quantity": qty, "docTypeName": doc, "forPay": "0", "nmId": nm, "subjectName": subject, **({"_d": d} if d else {})}


async def test_filters_restrict_rows_inherit_into_references_and_are_validated(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [PS(100, 2, 111, "Обувь"), PS(50, 1, 222, "Одежда"), PS(10, 3, 111, "Обувь"), PS(40, 1, 333, "Одежда", doc="Возврат")])
    ac, ah, _ = world["admin"]
    rev = "[retailPriceWithDisc] * [quantity]"
    assert (await define2(world, "all", rev)).status_code == 201
    assert (await define2(world, "shoes", rev, filters=[{"field": "subjectName", "op": "=", "value": "Обувь"}])).status_code == 201
    assert (await define2(world, "sku", rev, filters=[{"field": "nmId", "op": "in", "value": "111; 222"}])).status_code == 201
    assert (await define2(world, "big", rev, filters=[{"field": "retailPriceWithDisc", "op": ">=", "value": "50"}, {"field": "docTypeName", "op": "<>", "value": "Возврат"}])).status_code == 201
    assert (await define2(world, "shoe_share", "{shoes} / {all} * 100", output_type="percent")).status_code == 201
    assert (await define2(world, "shoes_sales", 'SUMIF([retailPriceWithDisc] * [quantity], [docTypeName], "Продажа")', filters=[{"field": "subjectName", "op": "=", "value": "Обувь"}])).status_code == 201
    assert (await define2(world, "inherit", "{all} + 0", filters=[{"field": "subjectName", "op": "=", "value": "Одежда"}])).status_code == 201
    f, _ = await values(world, world["a"])
    t = lambda c: f[c]["values"]["total"]
    assert t("all") == "320.00" and t("shoes") == "230.00"                    # 100*2 + 10*3 против всех строк: 200+50+30+40
    assert t("sku") == "280.00"                                               # nmId из списка (111, 222): 230 + 50
    assert t("big") == "250.00"                                               # цена ≥ 50 и не «Возврат»: 200 + 50
    assert t("shoe_share") == "71.88"                                         # {shoes}/{all}: каждая ссылка со своим фильтром
    assert t("shoes_sales") == "230.00"
    assert t("inherit") == "90.00"                                            # фильтр внешнего поля действует и во вложенном {all}: 50 + 40
    # проверка: неизвестное поле, оператор, пустое значение, нечисловое сравнение
    for bad in ({"field": "ghost", "op": "=", "value": "x"}, {"field": "nmId", "op": "like", "value": "x"}, {"field": "nmId", "op": "=", "value": ""},
                {"field": "subjectName", "op": ">", "value": "1"}, {"field": "nmId", "op": ">", "value": "abc"}):
        r = await define2(world, "bad", rev, filters=[bad])
        assert r.status_code == 422 and "Фильтр 1" in r.text, bad
    v = (await ac.post(f"{A}/wildberries/validate", headers=ah, json={"expression": rev, "filters": [{"field": "ghost", "op": "=", "value": "x"}]})).json()
    assert v["ok"] is False and "Фильтр 1" in v["error"]["message"]
    # фильтры хранятся и попадают в журнал версий
    d = {x["code"]: x for x in (await ac.get(f"{A}/wildberries/definitions")).json()}
    assert d["shoes"]["filters"] == [{"field": "subjectName", "op": "=", "value": "Обувь"}]
    up = await ac.put(f"{A}/wildberries/definitions/shoes", headers=ah, json={"name": "shoes", "expression": rev, "filters": []})
    assert up.status_code == 200 and up.json()["filters"] == []
    hist = (await ac.get(f"{A}/wildberries/definitions/shoes/versions")).json()
    assert hist[1]["display"]["filters"] and hist[0]["display"]["filters"] == []
    # подсказки значений для фильтров
    sv = (await ac.get(f"{A}/wildberries/values", params={"field": "subjectName"})).json()
    assert sv[0] == "Обувь" and set(sv) == {"Обувь", "Одежда"}
    assert (await ac.get(f"{A}/wildberries/values", params={"field": "subjectName", "q": "одеж"})).json() == ["Одежда"]
    assert (await ac.get(f"{A}/wildberries/values", params={"field": "nope"})).status_code == 404


async def test_week_and_quarter_granularity(world, maker):
    org = world["a"]["id"]
    for day in (date(2026, 7, 6), date(2026, 7, 8), date(2026, 7, 14), date(2026, 10, 2)):
        await seed(maker, org, "wildberries", [{**P(100, 1), "_d": day}])
    await define(world, "rev", "[retailPriceWithDisc] * [quantity]")
    c, _ = world["ua"]
    url = f"/api/v1/orgs/{org}/reports/calculations"
    base = {"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-10-31"}
    w = (await c.get(url, params={**base, "granularity": "week"})).json()
    assert w["periods"][0] == "2026-W27" and "2026-W28" in w["periods"] and "2026-W41" in w["periods"]
    vals = w["fields"][0]["values"]
    assert vals["2026-W28"] == "200.00" and vals["2026-W29"] == "100.00" and vals["2026-W27"] is None and vals["total"] == "400.00"   # 6 и 8 июля — одна неделя
    q = (await c.get(url, params={**base, "granularity": "quarter"})).json()
    assert q["periods"] == ["2026-Q3", "2026-Q4"] and q["fields"][0]["values"]["2026-Q3"] == "300.00" and q["fields"][0]["values"]["2026-Q4"] == "100.00"
    assert (await c.get(url, params={**base, "granularity": "decade"})).status_code == 422


async def test_dashboard_store_filter_combo_and_pie(world, maker):
    org = world["a"]["id"]
    c, h = world["ua"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    url = f"/api/v1/orgs/{org}/reports/dashboard"
    s1 = await seed(maker, org, "wildberries", [P(100, 2, pay="150"), P(50, 1, pay="40")], name="WB-1")
    s2 = await seed(maker, org, "wildberries", [P(10, 1, pay="5")], name="WB-2")
    await general(world, "revenue", {"wildberries": "[retailPriceWithDisc] * [quantity]"}, name="Выручка", on_dashboard=True, in_chart=True, in_combo=True, in_pie=True, color="#336699")
    await general(world, "payout", {"wildberries": "SUM([forPay])"}, name="К выплате", in_combo=True, in_pie=True)
    await define2(world, "margin", "SUM([forPay]) / ([retailPriceWithDisc] * [quantity]) * 100", name="Маржа", output_type="percent", in_combo=True)
    await general(world, "neg", {"wildberries": "0 - SUM([forPay])"}, name="Минус", in_pie=True)
    d = (await c.get(url, params=q)).json()
    assert d["account_ids"] == [] and len(d["stores"]) == 2                                   # по умолчанию — все магазины
    assert {x["code"]: x["total"] for x in d["kpis"]} == {"revenue": "260.00"}
    combo = {f["code"]: f for f in d["combo"]["fields"]}
    assert set(combo) == {"revenue", "payout", "margin"} and combo["revenue"]["series"]["2026-07"] == "260.00"
    assert combo["margin"]["series"]["2026-07"] is not None                                      # процент — один маркетплейс, ряд есть
    assert {s["code"]: s["value"] for s in d["pie"]["slices"]} == {"revenue": "260.00", "payout": "195.00"}   # отрицательное в круговую не попадает
    # один магазин
    d1 = (await c.get(url, params={**q, "account_id": str(s2)})).json()
    assert d1["account_ids"] == [str(s2)] and [s["name"] for s in d1["stores"]] == ["WB-2"]
    assert d1["kpis"][0]["total"] == "10.00" and {s["code"]: s["value"] for s in d1["pie"]["slices"]} == {"revenue": "10.00", "payout": "5.00"}
    assert (await c.get(url, params={**q, "account_id": str(uuid.uuid4())})).status_code == 404
    # другая организация не видит чужой магазин
    other = await seed(maker, world["b"]["id"], "wildberries", [P(1, 1)])
    assert (await c.get(url, params={**q, "account_id": str(other)})).status_code == 404
    # диаграммы без значений не отдаются
    d0 = (await c.get(url, params={"date_from": "2026-01-01", "date_to": "2026-01-31", "granularity": "month"})).json()
    assert d0["combo"] is None and d0["pie"] is None
    dt = (await c.get(url, params={**q, "granularity": "total"})).json()
    assert dt["combo"] is None                                                                   # при «Итого» динамики нет — комбо не строится


async def test_export_xlsx_has_numbers_not_text_and_respects_org(world, maker):
    import io
    from openpyxl import load_workbook
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [P(100, 2), P(50, 1)])
    assert (await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", "=Выручка", otype="currency")).status_code == 201
    c, _ = world["ua"]
    q = {"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    r = await c.get(f"/api/v1/orgs/{org}/reports/calculations/export", params=q)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert ".xlsx" in r.headers["content-disposition"]
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = [[c.value for c in row] for row in ws.iter_rows()]
    assert rows[0] == ["Показатель", "июл 2026", "Итого"]
    assert rows[1][0] == "'=Выручка"                         # название не выполняется как формула
    assert rows[1][1] == 250 and rows[1][2] == 250 and not isinstance(rows[1][1], str)
    other = world["b"]["id"]                                 # чужая организация недоступна
    assert (await c.get(f"/api/v1/orgs/{other}/reports/calculations/export", params=q)).status_code in (403, 404)
    assert (await c.get(f"/api/v1/orgs/{org}/reports/calculations/export", params={**q, "marketplace": "nope"})).status_code in (404, 422)


async def test_dashboard_multi_store_marketplace_filter_and_combo_line(world, maker):
    org = world["a"]["id"]
    c, h = world["ua"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    url = f"/api/v1/orgs/{org}/reports/dashboard"
    s1 = await seed(maker, org, "wildberries", [P(100, 1)], name="WB-1")
    s2 = await seed(maker, org, "wildberries", [P(10, 1)], name="WB-2")
    s3 = await seed(maker, org, "wildberries", [P(1, 1)], name="WB-3")
    await seed(maker, org, "ozon", [{"_d": date(2026, 7, 5), "x": 1}], name="OZ-1")
    await define2(world, "revenue", "[retailPriceWithDisc] * [quantity]", name="Выручка", on_dashboard=True, in_chart=True, in_combo=True)
    await define2(world, "cnt", "COUNT([quantity])", name="Строк", in_combo=True, combo_line=True)
    r = (await c.get(url, params={**q, "marketplace": "wildberries"})).json()
    assert [x["name"] for x in r["stores"]] == ["WB-1", "WB-2", "WB-3"] and r["kpis"][0]["total"] == "111.00"      # фильтр маркетплейса
    two = (await c.get(url, params={**q, "account_ids": f"{s1},{s3}"})).json()
    assert [x["name"] for x in two["stores"]] == ["WB-1", "WB-3"]                                                   # столбцов — по числу выбранных
    assert two["kpis"][0]["total"] == "101.00" and two["kpis"][0]["series"]["2026-07"] == "101.00"                  # динамика — агрегат выбранных
    fields = {f["code"]: f for f in two["combo"]["fields"]}
    assert fields["cnt"]["line"] is True and fields["revenue"]["line"] is False                                     # сравниваемый показатель — линией
    assert (await c.get(url, params={**q, "marketplace": "nope"})).status_code == 422
    assert (await c.get(url, params={**q, "account_ids": "not-a-uuid"})).status_code == 422
    ex = await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={**q, "marketplace": "wildberries", "account_ids": f"{s2},{s3}"})
    assert ex.json()["fields"][0]["values"]["total"] == "11.00"


async def test_cogs_by_seller_article_in_formulas_and_costs_api(world, maker):
    org = world["a"]["id"]
    c, h = world["ua"]
    q = {"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"}
    await seed(maker, org, "wildberries", [P(100, 2), P(50, 3), P(70, 1)], name="WB")
    async with maker() as db:                                          # артикулы и количество у нормализованных строк
        await set_rls_context(db, platform_admin=True)
        ids = (await db.execute(text("SELECT id FROM financial_transactions WHERE organization_id = :o ORDER BY id"), {"o": org})).scalars().all()
        for i, (code, qty) in zip(ids, [("ART-1", 2), ("ART-1", 3), ("ART-2", 1)]):
            await db.execute(text("UPDATE financial_transactions SET vendor_code = :c, quantity = :q WHERE id = :i"), {"c": code, "q": qty, "i": i})
        await db.commit()
    await define2(world, "cogs_t", "SUM([_cost] * [quantity])", name="Себестоимость", output_type="currency")
    url = f"/api/v1/orgs/{org}/costs"
    items = (await c.get(f"{url}/items")).json()
    assert {(i["vendor_code"], i["sold_qty"], i["covered"]) for i in items} == {("ART-1", 5, False), ("ART-2", 1, False)}    # не покрытые — первыми
    f, _ = await values(world, world["a"], **{})
    assert f["cogs_t"]["values"]["total"] in (None, "0.00")                                                                  # цен нет — вклад нулевой
    r = await c.put(f"{url}/items", headers=h, json={"marketplace": "wildberries", "vendor_code": "ART-1", "cost_per_unit": "10.50"})
    assert r.status_code == 200
    assert (await c.put(f"{url}/items", headers=h, json={"marketplace": "wildberries", "vendor_code": "ART-1", "cost_per_unit": "11"})).json()["id"] == r.json()["id"]   # та же запись обновляется
    f, _ = await values(world, world["a"])
    assert f["cogs_t"]["values"]["total"] == "55.00"                                                                       # 5 шт. × 11
    await c.put(f"{url}/items", headers=h, json={"marketplace": "wildberries", "vendor_code": "ART-2", "cost_per_unit": "4", "valid_from": "2026-08-01"})
    f, _ = await values(world, world["a"])
    assert f["cogs_t"]["values"]["total"] == "55.00"                                                                       # цена ART-2 действует с августа — на июль не влияет
    await c.put(f"{url}/items", headers=h, json={"marketplace": "wildberries", "vendor_code": "ART-2", "cost_per_unit": "4"})
    f, _ = await values(world, world["a"])
    assert f["cogs_t"]["values"]["total"] == "59.00"
    items = (await c.get(f"{url}/items", params={"only_missing": "true"})).json()
    assert items == []
    assert (await c.put(f"{url}/items", headers=h, json={"marketplace": "wildberries", "vendor_code": "X", "cost_per_unit": "-1"})).status_code == 422
    # чужая организация не видит и не меняет
    other = world["b"]["id"]
    assert (await c.get(f"/api/v1/orgs/{other}/costs/items")).status_code in (403, 404)
    assert (await c.delete(f"{url}/{r.json()['id']}", headers=h)).status_code == 204


async def test_cogs_system_expression_counts_only_sold_items(world, maker):
    from importlib import import_module
    mig = import_module("migrations.versions.0014_cogs_field")
    wb_expr = dict(mig._FIELDS)["wildberries"]
    org = world["a"]["id"]
    c, h = world["ua"]
    await seed(maker, org, "wildberries", [P(100, 2), P(40, 1, doc="Возврат"), P(0, 0, doc="Логистика"), P(70, 4)], name="WB")
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        ids = (await db.execute(text("SELECT id FROM financial_transactions WHERE organization_id = :o ORDER BY id"), {"o": org})).scalars().all()
        for i, code in zip(ids, ["A", "A", "B", "C"]):
            await db.execute(text("UPDATE financial_transactions SET vendor_code = :c WHERE id = :i"), {"c": code, "i": i})
        await db.commit()
    assert (await define2(world, "cogs_t", wb_expr, name="Себестоимость (COGS)", output_type="currency")).status_code == 201
    for code, cost in (("A", "10"), ("B", "99"), ("C", "5")):                                                        # B — только логистика (без продаж), C — продан
        await c.put(f"/api/v1/orgs/{org}/costs/items", headers=h, json={"marketplace": "wildberries", "vendor_code": code, "cost_per_unit": cost})
    f, _ = await values(world, world["a"])
    assert f["cogs_t"]["values"]["total"] == "40.00"         # A: 2 шт. × 10 (возврат не считается) + C: 4 шт. × 5; логистика B не даёт ничего
    assert (await define2(world, "net_after", "{cogs_t} * 2", name="Двойная")).status_code == 201
    f, _ = await values(world, world["a"])
    assert f["net_after"]["values"]["total"] == "80.00"


async def test_general_fields_crud_lock_and_combined_report(world, maker):
    org = world["a"]["id"]
    c, h = world["ua"]
    ac, ah, _ = world["admin"]
    A_ = "/api/v1/admin/calculations"
    await seed(maker, org, "wildberries", [P(100, 2, pay="150")])
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}])
    await define2(world, "wb_rev", "[retailPriceWithDisc] * [quantity]", name="Выручка WB")                  # собственные поля маркетплейсов
    await define2(world, "oz_rev", "[delivery_commission.amount] - [return_commission.amount]", report="ozon", name="Выручка Ozon")
    r = await general(world, "revenue", {"wildberries": "{wb_rev}", "ozon": "{oz_rev}"}, name="Выручка", unit="₽", on_dashboard=True)   # связь с расчётами маркетплейса
    assert r.status_code == 201, r.text
    assert r.json()["expressions"] == {"wildberries": "{wb_rev}", "ozon": "{oz_rev}"} and r.json()["versions"] == {"wildberries": 1, "ozon": 1}
    assert (await general(world, "revenue", {"ozon": "x"})).status_code == 409                               # код занят
    assert (await general(world, "bad", {"wildberries": "[нет_поля] *"})).status_code == 422
    bad = await ac.put(f"{A_}/general/revenue", headers=ah, json={"name": "Выручка", "expressions": {"wildberries": "{wb_rev}", "ozon": "{wb_only_code}"}})
    assert bad.status_code == 422 and bad.json()["detail"]["message"].startswith("Ozon:") and "не сохранены" in bad.json()["detail"]["message"]     # какой маркетплейс не принял формулу
    assert (await ac.get(f"{A_}/general")).json()[0]["expressions"] == {"wildberries": "{wb_rev}", "ozon": "{oz_rev}"}                                   # ничего не изменилось
    assert (await general(world, "empty", {})).status_code == 422                                           # нужна хотя бы одна формула
    assert [x["code"] for x in (await ac.get(f"{A_}/general")).json()] == ["revenue"]                       # неудачные ничего не оставили
    assert (await general(world, "wb_rev", {"wildberries": "1"})).status_code == 409                       # код занят обычным полем
    # в вкладках маркетплейсов общее поле видно, но не меняется
    assert (await ac.put(f"{A_}/wildberries/definitions/revenue", headers=ah, json={"name": "x", "expression": "[quantity]"})).status_code == 409
    assert (await ac.delete(f"{A_}/ozon/definitions/revenue", headers=ah)).status_code == 409
    d = {x["code"]: x for x in (await ac.get(f"{A_}/ozon/definitions")).json()}
    assert d["revenue"]["is_general"] is True and d["oz_rev"]["is_general"] is False
    # сводка: общие поля, сумма по маркетплейсам; собственные поля маркетплейсов в неё не входят
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"}
    base = f"/api/v1/orgs/{org}/reports/calculations"
    tot = (await c.get(base, params={**q, "marketplace": "all"})).json()
    assert [f["code"] for f in tot["fields"]] == ["revenue"] and tot["fields"][0]["values"]["total"] == "1100.00"      # WB 200 + Ozon 900
    wb = (await c.get(base, params={**q, "marketplace": "wildberries"})).json()
    assert {f["code"]: f["values"]["total"] for f in wb["fields"]} == {"wb_rev": "200.00", "revenue": "200.00"}      # в отчёте маркетплейса — всё
    # обновление: убрали формулу Ozon — Ozon в итог не входит; название общее
    r2 = await ac.put(f"{A_}/general/revenue", headers=ah, json={"name": "Выручка всего", "expressions": {"wildberries": "{wb_rev}"}, "unit": "руб."})
    assert r2.status_code == 200 and r2.json()["expressions"] == {"wildberries": "{wb_rev}"} and r2.json()["name"] == "Выручка всего"
    assert "revenue" not in {x["code"] for x in (await ac.get(f"{A_}/ozon/definitions")).json()}
    tot = (await c.get(base, params={**q, "marketplace": "all"})).json()
    assert tot["fields"][0]["values"]["total"] == "200.00" and tot["fields"][0]["name"] == "Выручка всего"
    assert (await c.get(f"{base}/export", params={**q, "marketplace": "all"})).status_code == 200
    assert (await c.get(base, params={**q, "marketplace": "nope"})).status_code == 404
    # порядок и удаление; права
    await general(world, "second", {"wildberries": "{wb_rev}", "ozon": "{oz_rev}"})
    assert (await ac.put(f"{A_}/general-order", headers=ah, json={"codes": ["second", "revenue"]})).status_code == 204
    assert [x["code"] for x in (await ac.get(f"{A_}/general")).json()] == ["second", "revenue"]
    assert (await ac.put(f"{A_}/general-order", headers=ah, json={"codes": ["second"]})).status_code == 422
    assert (await ac.delete(f"{A_}/general/second", headers=ah)).status_code == 204
    assert [x["code"] for x in (await ac.get(f"{A_}/general")).json()] == ["revenue"]
    assert (await c.get(f"{A_}/general")).status_code == 403 and (await c.post(f"{A_}/general", headers=h, json={"code": "z", "name": "z", "expressions": {"ozon": "1"}})).status_code == 403


async def test_available_granularities_follow_loaded_data(world, maker, owner_maker):
    org = world["a"]["id"]
    c, _ = world["ua"]
    url = f"/api/v1/orgs/{org}/reports/granularities"
    wb = await seed(maker, org, "wildberries", [P(100, 1)], name="wb")
    oz = await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1}], name="oz")                 # дневные строки Ozon (by-day)
    get = lambda **q: c.get(url, params=q)
    assert (await get(account_ids=str(wb))).json()["granularities"] == ["day", "week", "month", "quarter", "total"]        # WB — по датам операций
    assert (await get(account_ids=str(oz))).json()["granularities"] == ["day", "week", "month", "quarter", "total"]        # у Ozon дневные отчёты загружены
    async with owner_maker() as db:                                                                                         # у Ozon только месячный отчёт
        await db.execute(text("UPDATE raw_records SET source_endpoint = 'ozon:realization/month' WHERE seller_account_id = :a"), {"a": oz})
        await db.commit()
    r = (await get(account_ids=str(oz))).json()
    assert r["granularities"] == ["month", "total"] and r["default"] == "month"
    assert (await get(account_ids=str(wb))).json()["granularities"] == ["day", "week", "month", "quarter", "total"]
    assert (await get()).json()["granularities"] == ["month", "total"]                                                     # все магазины: пересечение
    assert (await get(marketplace="wildberries")).json()["granularities"][0] == "day"
    assert (await get(marketplace="nope")).status_code == 422


async def test_percent_is_recomputed_over_totals_and_dynamics_has_three_slices(world, maker):
    """«Маржа %» по всем маркетплейсам = итог прибыли / итог выручки (а не «—» и не среднее); динамика и сравнение — итог, по маркетплейсам, по магазинам."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    ac, ah, _ = world["admin"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    url = f"/api/v1/orgs/{org}/reports/dashboard"
    s1 = await seed(maker, org, "wildberries", [P(100, 2, pay="150"), P(50, 1, pay="40")], name="WB-1")      # выручка 250
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}], name="OZ-1")   # 900
    ex = {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount] - [return_commission.amount]"}
    assert (await general(world, "rev", ex, name="Выручка", on_dashboard=True, in_chart=True, in_pie=True, in_dynamics=True, in_combo=True, in_analytics=True)).status_code == 201
    pr = {"wildberries": "{rev} / 5", "ozon": "{rev} / 5"}                                                 # прибыль = 20 % выручки в обоих (для простоты проверки)
    assert (await general(world, "profit", pr, name="Прибыль", on_dashboard=True, in_dynamics=True, in_combo=True, in_pie=True)).status_code == 201
    same = {"wildberries": "{profit} / {rev} * 100", "ozon": "{profit} / {rev} * 100"}
    assert (await general(world, "margin", same, name="Маржа %", output_type="percent", on_dashboard=True, in_dynamics=True, in_combo=True, in_analytics=True)).status_code == 201
    d = (await c.get(url, params=q)).json()
    k = {x["code"]: x for x in d["kpis"]}
    assert k["margin"]["total"] == "20.00"                                                                # пересчёт над итогами, не «—»
    assert {m["marketplace"]: m["value"] for m in k["margin"]["by_marketplace"]} == {"wildberries": "20.00", "ozon": "20.00"}
    assert k["margin"]["series"]["2026-07"] == "20.00" and k["margin"]["previous"] is None
    assert [(f["code"], f["total"]) for f in d["structure"]] == [("rev", "1150.00"), ("margin", "20.00")]       # только отмеченные, в порядке администратора; процент пересчитан
    dyn = {f["code"]: f for f in d["dynamics"]["fields"]}
    assert set(dyn) == {"rev", "profit", "margin"} and dyn["rev"]["series"]["2026-07"] == "1150.00"
    assert dyn["rev"]["by_marketplace"] == {"wildberries": {"2026-07": "250.00"}, "ozon": {"2026-07": "900.00"}}
    assert sorted(v["2026-07"] for v in dyn["rev"]["by_store"].values()) == ["250.00", "900.00"]
    assert {f["code"] for f in d["combo"]["fields"]} == {"rev", "profit", "margin"} and all("by_store" in f for f in d["combo"]["fields"])
    assert [f["code"] for f in d["pie"]["fields"]] == ["rev", "profit"]                                    # столбцы круговой — общие неотрицательные суммы
    # разные формулы у маркетплейсов: процент всё равно считается, если ссылается только на общие поля
    assert (await ac.put(f"{A}/general/margin", headers=ah, json={"name": "Маржа %", "output_type": "percent", "on_dashboard": True, "in_dynamics": True,
                                                                 "expressions": {"wildberries": "{profit} / {rev} * 100", "ozon": "{profit} / {rev} * 100 + 0"}})).status_code == 200
    d = (await c.get(url, params=q)).json()
    assert {x["code"]: x for x in d["kpis"]}["margin"]["total"] is None                                    # формулы различаются — честно «—»
    # P&L «Все»: тот же пересчёт
    allv = (await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={**q, "marketplace": "all"})).json()
    assert {f["code"]: f["values"]["total"] for f in allv["fields"]}["profit"] == "230.00"
    # фильтр по маркетплейсу: показывает собственное значение, фильтр по магазину — только его
    wb = (await c.get(url, params={**q, "marketplace": "wildberries"})).json()
    assert {x["code"]: x for x in wb["kpis"]}["margin"]["total"] == "20.00"
    assert [f["code"] for f in wb["dynamics"]["fields"]] == ["rev", "profit", "margin"]
    one = (await c.get(url, params={**q, "account_ids": str(s1)})).json()
    assert {f["code"]: f for f in one["dynamics"]["fields"]}["rev"]["series"]["2026-07"] == "250.00"


async def test_analytics_widgets_built_by_super_admin(world, maker):
    """Суперадмин собирает блоки «Аналитики»: вид диаграммы + поля (даже без отметок в формулах); значения те же, что в дашборде."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    ac, ah, _ = world["admin"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    await seed(maker, org, "wildberries", [P(100, 2, pay="150")], name="WB-1")
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}], name="OZ-1")
    ex = {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount] - [return_commission.amount]"}
    assert (await general(world, "rev", ex, name="Выручка", on_dashboard=True)).status_code == 201
    assert (await general(world, "tax", {"wildberries": "{rev} / 10", "ozon": "{rev} / 10"}, name="Налог")).status_code == 201      # без единой отметки
    url = f"/api/v1/orgs/{org}/reports/dashboard"
    assert (await c.get(url, params=q)).json()["widgets"] == []
    W = "/api/v1/admin/analytics-widgets"
    assert (await c.get(W)).status_code == 403
    assert (await ac.post(W, headers=ah, json={"title": "x", "kind": "radar", "fields": ["rev"]})).status_code == 422
    assert (await ac.post(W, headers=ah, json={"title": "x", "kind": "pie", "fields": []})).status_code == 422
    w1 = (await ac.post(W, headers=ah, json={"title": "Выручка и налог", "kind": "combo", "fields": ["rev", "tax"], "position": 2})).json()
    w2 = (await ac.post(W, headers=ah, json={"title": "Доли", "kind": "pie", "fields": ["rev", "tax"], "position": 1, "wide": False})).json()
    w3 = (await ac.post(W, headers=ah, json={"title": "Скрытый", "kind": "stores", "fields": ["rev"], "is_active": False})).json()
    d = (await c.get(url, params=q)).json()
    assert [w["title"] for w in d["widgets"]] == ["Доли", "Выручка и налог"]                         # порядок суперадмина, неактивные не показываются
    combo = d["widgets"][1]
    assert combo["kind"] == "combo" and {f["code"]: f["series"]["2026-07"] for f in combo["data"]["fields"]} == {"rev": "1100.00", "tax": "110.00"}
    assert d["widgets"][0]["wide"] is False and {s["code"]: s["value"] for s in d["widgets"][0]["data"]["slices"]} == {"rev": "1100.00", "tax": "110.00"}
    assert [k["code"] for k in d["kpis"]] == ["rev"] and d["combo"] is None                          # дашборд не изменился
    assert (await ac.put(f"{W}/{w3['id']}", headers=ah, json={"title": "По магазинам", "kind": "stores", "fields": ["rev"], "is_active": True})).status_code == 200
    st = (await c.get(url, params=q)).json()["widgets"]
    assert [w["kind"] for w in st] == ["stores", "pie", "combo"] and len(st[0]["fields"]) == 1
    assert (await ac.delete(f"{W}/{w1['id']}", headers=ah)).status_code == 204
    assert (await ac.delete(f"{W}/{w1['id']}", headers=ah)).status_code == 404
    assert len((await ac.get(W)).json()) == 2


async def test_hidden_fields_are_computed_and_referenced_but_not_shown(world, maker):
    """Служебное поле маркетплейса: не в отчёте и не в диаграммах, но на него можно ссылаться из общей формулы."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    await seed(maker, org, "wildberries", [P(100, 2, pay="150")])
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}])
    assert (await define2(world, "wb_rev", "[retailPriceWithDisc] * [quantity]", name="Выручка WB", hidden=True, on_dashboard=True)).status_code == 201
    assert (await define2(world, "oz_rev", "[delivery_commission.amount] - [return_commission.amount]", name="Выручка Ozon", hidden=True, report="ozon")).status_code == 201
    assert (await general(world, "total_rev", {"wildberries": "{wb_rev}", "ozon": "{oz_rev}"}, name="Общая выручка", on_dashboard=True)).status_code == 201
    f, _ = await values(world, world["a"])
    assert set(f) == {"total_rev"}                                                                      # служебное поле в P&L маркетплейса не показано
    allv = (await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={"marketplace": "all", "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"})).json()
    assert {x["code"]: x["values"]["total"] for x in allv["fields"]} == {"total_rev": "1100.00"}      # 200 + 900, без дублей
    defs = {x["code"]: x for x in (await world["admin"][0].get(f"{A}/wildberries/definitions")).json()}
    assert defs["wb_rev"]["hidden"] is True and defs["wb_rev"]["on_dashboard"] is False                  # флаги диаграмм у служебного сняты
    d = (await c.get(f"/api/v1/orgs/{org}/reports/dashboard", params={"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"})).json()
    assert [k["code"] for k in d["kpis"]] == ["total_rev"] and d["kpis"][0]["total"] == "1100.00"


async def test_incomplete_totals_are_flagged(world, maker):
    """Общее поле без формулы у одного из маркетплейсов в выборке: итог «по всем» не молчит о том, что маркетплейс не вошёл."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    await seed(maker, org, "wildberries", [P(100, 2, pay="150")])
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}}])
    assert (await general(world, "rev", {"wildberries": "[retailPriceWithDisc] * [quantity]"}, name="Выручка", on_dashboard=True)).status_code == 201
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"}
    allv = (await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={**q, "marketplace": "all"})).json()
    assert allv["fields"][0]["values"]["total"] == "200.00" and "Ozon: нет формулы" in allv["fields"][0]["warning"]
    d = (await c.get(f"/api/v1/orgs/{org}/reports/dashboard", params={**q, "granularity": "month"})).json()
    assert any("Ozon: нет формулы" in e for e in d["kpis"][0]["errors"])
    assert (await general(world, "rev", {"ozon": "[delivery_commission.amount]"})).status_code == 409           # код занят — правим через PUT
    ac, ah, _ = world["admin"]
    assert (await ac.put(f"{A}/general/rev", headers=ah, json={"name": "Выручка", "on_dashboard": True, "expressions": {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount]"}})).status_code == 200
    allv = (await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={**q, "marketplace": "all"})).json()
    assert allv["fields"][0]["values"]["total"] == "1200.00" and allv["fields"][0]["warning"] is None


async def test_data_coverage_reports_last_date_per_store(world, maker):
    org = world["a"]["id"]
    c, _ = world["ua"]
    acc = await seed(maker, org, "wildberries", [P(100, 1)], day=date(2026, 7, 5))
    r = (await c.get(f"/api/v1/orgs/{org}/reports/data-coverage", params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).json()
    assert r["days_in_period"] == 31 and r["accounts"][str(acc)] == {"first_date": "2026-07-05", "last_date": "2026-07-05", "days_with_data": 1}
    assert (await c.get(f"/api/v1/orgs/{org}/reports/data-coverage", params={"date_from": "2026-08-01", "date_to": "2026-07-01"})).status_code == 422


async def test_cogs_coverage_counts_units_without_cost(world, maker):
    from decimal import Decimal

    from app.models import ProductCost
    org = world["a"]["id"]
    c, _ = world["ua"]
    acc = await seed(maker, org, "wildberries", [P(100, 1)])
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        for i, (vc, qty) in enumerate([("A-1", 3), ("B-2", 1)]):
            raw = RawRecord(organization_id=org, seller_account_id=acc, source_endpoint="wb:sales-reports/detailed", source_id=900_000 + i, payload={})
            db.add(raw)
            await db.flush()
            db.add(FinancialTransaction(organization_id=org, seller_account_id=acc, raw_record_id=raw.id, marketplace="wildberries", source_id=raw.source_id,
                                        entry_date=date(2026, 7, 6), category="sale", status="ok", normalizer_version=1, vendor_code=vc, quantity=qty, currency="RUB"))
        db.add(ProductCost(organization_id=org, marketplace="wildberries", vendor_code="A-1", nm_id=None, currency="RUB", valid_from=date(1970, 1, 1), cost_per_unit=Decimal("10")))
        await db.commit()
    r = (await c.get(f"/api/v1/orgs/{org}/reports/cogs-coverage", params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).json()
    assert r["units_total"] == 4 and r["units_costed"] == 3 and abs(r["share"] - 0.75) < 1e-9
    assert r["missing_products"] == 1 and r["missing"][0]["vendor_code"] == "B-2" and r["missing"][0]["units"] == 1


async def test_calc_health_reports_duplicates_missing_formulas_and_unused_hidden(world):
    ac, ah, _ = world["admin"]
    assert (await define2(world, "rev_a", "[retailPriceWithDisc] * [quantity]", name="Выручка A")).status_code == 201
    assert (await define2(world, "rev_b", "[retailPriceWithDisc] * [quantity]", name="Выручка B")).status_code == 201
    assert (await define2(world, "tmp", "[quantity]", name="Служебное", hidden=True)).status_code == 201
    assert (await general(world, "total", {"wildberries": "{rev_a}"}, name="Итого")).status_code == 201
    h = (await ac.get(f"{A}/health")).json()
    msgs = {(i["severity"], i["code"]): i["message"] for i in h["issues"]}
    assert h["ok"] is False
    assert "та же формула, что у «Выручка A»" in msgs[("warn", "rev_b")]
    assert "не задано для Ozon" in msgs[("warn", "total")]
    assert "нигде не используется" in msgs[("info", "tmp")]
    # исправили: Ozon-формула и ссылка на служебное поле — замечаний по ним нет
    assert (await ac.put(f"{A}/wildberries/definitions/rev_b", headers=ah, json={"name": "Выручка B", "expression": "[quantity] * 2"})).status_code == 200
    assert (await ac.put(f"{A}/general/total", headers=ah, json={"name": "Итого", "expressions": {"wildberries": "{rev_a} + {tmp}", "ozon": "[delivery_commission.amount]"}})).status_code == 200
    h = (await ac.get(f"{A}/health")).json()
    assert h["ok"] is True and h["issues"] == []
    c, _ = world["ua"]
    assert (await c.get(f"{A}/health")).status_code == 403                                            # только администратор платформы


async def test_impact_preview_shows_changes_without_saving_and_rollback_restores(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [P(100, 2), P(50, 1)])
    ac, ah, _ = world["admin"]
    assert (await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", otype="currency")).status_code == 201
    assert (await define(world, "half", "{revenue} / 2", otype="currency")).status_code == 201
    body = {"org_id": org, "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total", "expression": "[retailPriceWithDisc]", "output_type": "currency"}
    r = await ac.post(f"{A}/wildberries/definitions/revenue/impact", headers=ah, json=body)
    assert r.status_code == 200, r.text
    ch = {c["code"]: c for c in r.json()["changed"]}
    assert ch["revenue"]["edited"] is True and ch["revenue"]["rows"]["total"] == {"old": "250.00", "new": "150.00"}
    assert ch["half"]["rows"]["total"] == {"old": "125.00", "new": "75.00"}          # зависимое поле пересчитано автоматически
    assert r.json()["dependents"] == ["half"]
    saved = (await ac.get(f"{A}/wildberries/definitions")).json()
    assert {d["code"]: d["expression"] for d in saved}["revenue"] == "[retailPriceWithDisc] * [quantity]"   # предпросмотр ничего не сохранил
    bad = await ac.post(f"{A}/wildberries/definitions/revenue/impact", headers=ah, json={**body, "expression": "[nope]"})
    assert bad.status_code == 422

    up = await ac.put(f"{A}/wildberries/definitions/revenue", headers=ah, json={"name": "revenue", "expression": "[retailPriceWithDisc]", "output_type": "currency"})
    assert up.status_code == 200 and up.json()["version"] == 2
    rb = await ac.post(f"{A}/wildberries/definitions/revenue/rollback", headers=ah, json={"version": 1})
    assert rb.status_code == 200 and rb.json()["expression"] == "[retailPriceWithDisc] * [quantity]" and rb.json()["version"] == 3
    vers = (await ac.get(f"{A}/wildberries/definitions/revenue/versions")).json()
    assert [v["version"] for v in vers][:3] == [3, 2, 1]                                  # журнал не переписан, откат — новая версия
    assert (await ac.post(f"{A}/wildberries/definitions/revenue/rollback", headers=ah, json={"version": 99})).status_code == 404
    c, h = world["ua"]
    assert (await c.post(f"{A}/wildberries/definitions/revenue/rollback", headers=h, json={"version": 1})).status_code == 403


async def test_trace_rows_sum_to_cell_value_and_respect_tenancy(world, maker):
    a, b = world["a"]["id"], world["b"]["id"]
    await seed(maker, a, "wildberries", [{**P(100, 2, pay="150"), "rrdId": 1}, {**P(50, 1, pay="40"), "rrdId": 2}, {**P(40, 1, doc="Возврат", pay="-30"), "rrdId": 3}])
    await seed(maker, b, "wildberries", [P(999, 1, pay="999")])                                  # чужие данные
    assert (await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", otype="currency")).status_code == 201
    assert (await define(world, "net", 'SUMIFS([forPay], [docTypeName], "Продажа")', otype="currency")).status_code == 201
    assert (await define(world, "mix", "{revenue} - {net}", otype="currency")).status_code == 201
    vals, _ = await values(world, world["a"])
    c, _h = world["ua"]
    url = f"/api/v1/orgs/{a}/reports/calculations/trace"
    q = {"marketplace": "wildberries", "period": "total", "granularity": "total", "date_from": "2026-07-01", "date_to": "2026-07-31"}

    r = await c.get(url, params={**q, "code": "revenue"})
    assert r.status_code == 200, r.text
    lv = r.json()["leaves"]
    assert len(lv) == 1 and Decimal(lv[0]["value"]) == Decimal(vals["revenue"]["values"]["total"]) and lv[0]["rows"] == 3
    rows = (await c.get(url, params={**q, "code": "revenue", "leaf": 0})).json()
    assert rows["total_rows"] == 3 and sum(Decimal(x["value"]) for x in rows["rows"]) == Decimal(vals["revenue"]["values"]["total"])
    assert all(x["source_id"] for x in rows["rows"]) and rows["columns"] == ["quantity", "retailPriceWithDisc"]

    # слагаемое с условием SUMIFS: только строки «Продажа»
    n = (await c.get(url, params={**q, "code": "net", "leaf": 0})).json()
    assert n["total_rows"] == 2 and Decimal(n["total_value"]) == Decimal(vals["net"]["values"]["total"])
    # составное поле раскладывается на слагаемые вложенных полей
    m = (await c.get(url, params={**q, "code": "mix"})).json()["leaves"]
    assert [x["label"].split(":")[0] for x in m] == ["{revenue}", "{net}"]
    # пагинация
    p = (await c.get(url, params={**q, "code": "revenue", "leaf": 0, "limit": 2, "offset": 2})).json()
    assert len(p["rows"]) == 1 and p["total_rows"] == 3
    # проверки входа и изоляция
    assert (await c.get(url, params={**q, "code": "revenue", "period": "bad'; drop"})).status_code == 422
    assert (await c.get(url, params={**q, "code": "revenue", "leaf": 5})).status_code == 404
    assert (await c.get(url, params={**q, "code": "nope"})).status_code == 404
    assert (await c.get(url, params={**q, "marketplace": "all", "code": "revenue"})).status_code == 422
    other = await c.get(f"/api/v1/orgs/{b}/reports/calculations/trace", params={**q, "code": "revenue"})
    assert other.status_code in (403, 404)


async def test_draft_does_not_change_reports_until_published(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [P(100, 2), P(50, 1)])
    ac, ah, _ = world["admin"]
    assert (await define(world, "revenue", "[retailPriceWithDisc] * [quantity]", otype="currency")).status_code == 201
    D = f"{A}/wildberries/definitions/revenue/draft"
    body = {"name": "Выручка", "expression": "[retailPriceWithDisc]", "output_type": "currency", "comment": "без количества"}
    assert (await ac.get(D)).json() is None
    r = await ac.put(D, headers=ah, json=body)
    assert r.status_code == 200 and r.json()["base_version"] == 1 and r.json()["payload"]["expression"] == "[retailPriceWithDisc]"
    assert (await ac.get(f"{A}/wildberries/drafts")).json() == ["revenue"]
    assert (await values(world, world["a"]))[0]["revenue"]["values"]["total"] == "250.00"          # отчёт не изменился
    bad = await ac.put(D, headers=ah, json={**body, "expression": "[nope]"})
    assert bad.status_code == 422                                                               # черновик проверяется так же, как публикация
    assert (await ac.get(D)).json()["payload"]["expression"] == "[retailPriceWithDisc]"          # плохая правка черновик не затёрла

    pub = await ac.post(f"{D}/publish", headers=ah, json={"comment": "согласовано с финансистом"})
    assert pub.status_code == 200 and pub.json()["version"] == 2 and pub.json()["expression"] == "[retailPriceWithDisc]"
    assert (await values(world, world["a"]))[0]["revenue"]["values"]["total"] == "150.00"
    assert (await ac.get(D)).json() is None
    v = (await ac.get(f"{A}/wildberries/definitions/revenue/versions")).json()[0]
    assert v["version"] == 2 and v["comment"] == "согласовано с финансистом"
    assert (await ac.post(f"{D}/publish", headers=ah, json={})).status_code == 404                # публиковать нечего

    # конфликт: поле изменили после снятия черновика
    await ac.put(D, headers=ah, json={**body, "expression": "[quantity]"})
    await ac.put(f"{A}/wildberries/definitions/revenue", headers=ah, json={"name": "Выручка", "expression": "[forPay]", "output_type": "currency"})
    assert (await ac.post(f"{D}/publish", headers=ah, json={})).status_code == 409
    assert (await ac.delete(D, headers=ah)).status_code == 204 and (await ac.delete(D, headers=ah)).status_code == 404
    c, h = world["ua"]
    assert (await c.put(D, headers=h, json=body)).status_code == 403


async def test_bi_reports_group_by_dimension_and_match_totals(world, maker):
    """Конструктор: разрез по артикулу/магазину/периоду; сумма по строкам = итог дашборда; проценты пересчитываются; топ-N + «Прочее»; права."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    ac, ah, _ = world["admin"]
    def R(price, qty, vc, d=None):
        return {"retailPriceWithDisc": price, "quantity": qty, "docTypeName": "Продажа", "forPay": "0", "_vc": vc, **({"_d": d} if d else {})}
    await seed(maker, org, "wildberries", [R(100, 2, "A"), R(50, 1, "B"), R(10, 3, "A"), R(5, 1, "C"), R(20, 1, "B", d=date(2026, 8, 3))], name="WB-1")          # A 230, B 50 (+20 в августе), C 5
    await seed(maker, org, "ozon", [{"_vc": "A", "_d": date(2026, 7, 6), "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 0}}], name="OZ-1")
    ex = {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount] - [return_commission.amount]"}
    assert (await general(world, "rev", ex, name="Выручка", on_dashboard=True)).status_code == 201
    half = {"wildberries": "{rev} / 2", "ozon": "{rev} / 2"}
    assert (await general(world, "half", half, name="Половина")).status_code == 201
    pct = {"wildberries": "{half} / {rev} * 100", "ozon": "{half} / {rev} * 100"}
    assert (await general(world, "share", pct, name="Доля %", output_type="percent")).status_code == 201
    B = "/api/v1/admin/bi"
    cat = (await ac.get(f"{B}/catalog")).json()
    assert {"store", "vendor_code", "brand"} <= {d["key"] for d in cat["dimensions"]} and (await c.get(f"{B}/catalog")).status_code == 403
    bad = {"rows": "color", "measures": ["rev"]}
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "x", "kind": "bar", "config": bad})).status_code == 422
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "x", "kind": "pivot", "config": {"rows": "vendor_code", "columns": "period", "measures": ["rev", "half"]}})).status_code == 422
    top = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Артикулы", "kind": "bar", "position": 1, "config": {"rows": "vendor_code", "measures": ["rev", "share"], "top_n": 2}})).json()
    piv = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Сводная", "kind": "pivot", "position": 2, "config": {"rows": "vendor_code", "columns": "period", "measures": ["rev"], "top_n": 0, "granularity": "month"}})).json()
    per = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Динамика", "kind": "line", "position": 3, "config": {"rows": "period", "measures": ["rev"]}})).json()
    col = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Рядом", "kind": "columns", "position": 6, "config": {"rows": "period", "measures": ["rev", "half"]}}))
    assert col.status_code == 201 and col.json()["kind"] == "columns"
    sto = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Магазины", "kind": "bar", "position": 4, "config": {"rows": "store", "measures": ["rev"]}})).json()
    brd = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Бренды", "kind": "table", "position": 5, "config": {"rows": "brand", "measures": ["rev"]}})).json()
    url = lambda r: f"/api/v1/orgs/{org}/bi/reports/{r['id']}/data"
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31"}
    d = (await c.get(url(top), params=q)).json()
    rows = {r["key"]: r["cells"]["total"] for r in d["table"]}
    assert [r["key"] for r in d["table"]] == ["A", "B", "__other__"] and d["hidden_rows"] == 1                       # A: 230 (WB) + 1000 (Ozon) = 1230; топ-2 и «Прочее»
    assert rows["A"]["rev"] == "1230.00" and rows["B"]["rev"] == "50.00" and rows["__other__"]["rev"] == "5.00"
    assert rows["A"]["share"] == "50.00" and rows["__other__"]["share"] is None                                       # процент пересчитан над итогами; «Прочее» без процента
    dash = (await c.get(f"/api/v1/orgs/{org}/reports/dashboard", params={**q, "granularity": "total"})).json()
    assert d["totals"]["rev"] == {k["code"]: k["total"] for k in dash["kpis"]}["rev"] == "1285.00"                   # итог = дашборд
    full = (await c.get(url(piv), params={**q, "date_to": "2026-08-31"})).json()                                   # сводная: артикул × месяц
    assert [x["key"] for x in full["columns"]] == ["2026-07", "2026-08", "total"]
    cell = {r["key"]: r["cells"] for r in full["table"]}
    assert cell["B"]["2026-07"]["rev"] == "50.00" and cell["B"]["2026-08"]["rev"] == "20.00" and cell["B"]["total"]["rev"] == "70.00"
    assert sum(Decimal(r["cells"]["total"]["rev"]) for r in full["table"]) == Decimal(full["totals"]["rev"])            # сумма по строкам = итог
    p = (await c.get(url(per), params={**q, "date_to": "2026-08-31"})).json()
    assert [r["key"] for r in p["table"]] == ["2026-07", "2026-08"] and p["table"][1]["cells"]["total"]["rev"] == "20.00"
    s = (await c.get(url(sto), params=q)).json()
    assert {r["label"]: r["cells"]["total"]["rev"] for r in s["table"]} == {"WB-1": "285.00", "OZ-1": "1000.00"}        # подписи — названия магазинов
    assert (await c.get(url(brd), params=q)).status_code == 200                                                        # измерение только WB: Ozon не входит
    # ABC-анализ: класс по накопленной доле; настройки подгоняются (без «Прочее»), период в строках нельзя
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "ABC", "kind": "abc", "config": {"rows": "period", "measures": ["rev"]}})).status_code == 422
    abc = (await ac.post(f"{B}/reports", headers=ah, json={"title": "ABC", "kind": "abc", "position": 7, "config": {"rows": "vendor_code", "measures": ["rev"], "top_n": 1}})).json()
    assert abc["config"]["top_n"] == 0
    a = (await c.get(url(abc), params=q)).json()
    assert [r["key"] for r in a["table"]] == ["A", "B", "C"] and a["abc"]["rows"]["A"]["cls"] == "A" and a["abc"]["rows"]["C"]["cls"] == "C"        # A = 95,7 % выручки; до B накоплено 95,7 ≥ 95 — поэтому B и C попадают в класс C
    assert sum(Decimal(v["share"]) for v in a["abc"]["rows"].values()) in (Decimal("100.00"), Decimal("99.99"), Decimal("100.01")) and a["abc"]["rows"]["C"]["cum"] == "100.00"
    x = await c.get(f"/api/v1/orgs/{org}/bi/reports/{piv['id']}/export", params={**q, "date_to": "2026-08-31"})
    assert x.status_code == 200 and x.headers["content-type"].startswith("application/vnd.openxml") and x.content[:2] == b"PK"
    from openpyxl import load_workbook
    import io
    ws = load_workbook(io.BytesIO(x.content)).active
    rows_x = [[cc.value for cc in r] for r in ws.iter_rows()]
    assert rows_x[3][0] == "Артикул" and any(r[0] == "B" and r[-1] == 70.0 for r in rows_x) and rows_x[-1][0] == "Итого"
    # водопад: нужны начальный показатель и шаги; итоги без разреза; проценты не допускаются
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "W", "kind": "waterfall", "config": {"rows": "period", "measures": ["rev"]}})).status_code == 422
    wf = (await ac.post(f"{B}/reports", headers=ah, json={"title": "Водопад", "kind": "waterfall", "position": 8, "config": {"rows": "store", "measures": ["rev", "half"], "negate": ["half", "rev"]}})).json()
    assert wf["config"]["negate"] == ["half"] and wf["config"]["rows"] == "period"                                    # вычитаться может только шаг; разрез не нужен
    w = (await c.get(url(wf), params=q)).json()
    assert w["totals"]["rev"] == "1285.00" and w["totals"]["half"] == "642.50" and w["table"] == []
    badw = (await ac.post(f"{B}/reports", headers=ah, json={"title": "P", "kind": "waterfall", "position": 9, "config": {"rows": "period", "measures": ["rev", "share"]}})).json()
    assert (await c.get(url(badw), params=q)).status_code == 422
    # предпросмотр — только суперадмин; права и неактивные отчёты
    body = {"kind": "bar", "config": {"rows": "vendor_code", "measures": ["rev"], "top_n": 0}}
    assert (await c.post(f"/api/v1/orgs/{org}/bi/preview", params=q, json=body)).status_code == 403
    assert (await ac.post(f"/api/v1/orgs/{org}/bi/preview", headers=ah, params=q, json=body)).status_code == 200
    assert (await ac.put(f"{B}/reports/{top['id']}", headers=ah, json={"title": "Артикулы", "kind": "bar", "is_active": False, "config": {"rows": "vendor_code", "measures": ["rev"]}})).status_code == 200
    assert (await c.get(url(top), params=q)).status_code == 404
    assert top["id"] not in [r["id"] for r in (await c.get(f"/api/v1/orgs/{org}/bi/reports")).json()]
    unknown = {"rows": "vendor_code", "measures": ["nope"]}
    assert (await ac.post(f"/api/v1/orgs/{org}/bi/preview", headers=ah, params=q, json={"kind": "bar", "config": unknown})).status_code == 409
    assert (await ac.delete(f"{B}/reports/{piv['id']}", headers=ah)).status_code == 204


async def test_bi_every_dimension_and_layout_keeps_totals(world, maker):
    """Матрица: каждое измерение × раскладка (показатели / периоды) × детализация. Инвариант: сумма строк по суммируемой мере = итог отчёта."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    ac, ah, _ = world["admin"]
    def R(price, qty, vc, d):
        return {"retailPriceWithDisc": price, "quantity": qty, "docTypeName": "Продажа", "forPay": "0", "_vc": vc, "_d": d}
    await seed(maker, org, "wildberries", [R(100, 2, "A", date(2026, 7, 1)), R(50, 1, "B", date(2026, 7, 9)), R(10, 3, "A", date(2026, 8, 20)), R(7, 1, None, date(2026, 9, 2))], name="WB")
    await seed(maker, org, "ozon", [{"_vc": "A", "_d": date(2026, 7, 6), "rowNumber": 1, "delivery_commission": {"amount": 500}, "return_commission": {"amount": 0}},
                                    {"_vc": "C", "_d": date(2026, 9, 6), "rowNumber": 2, "delivery_commission": {"amount": 300}, "return_commission": {"amount": 50}}], name="OZ")
    ex = {"wildberries": "[retailPriceWithDisc] * [quantity]", "ozon": "[delivery_commission.amount] - [return_commission.amount]"}
    assert (await general(world, "rev", ex, name="Выручка")).status_code == 201
    assert (await general(world, "share", {"wildberries": "{rev} / {rev} * 100", "ozon": "{rev} / {rev} * 100"}, name="Доля", output_type="percent")).status_code == 201
    url = f"/api/v1/orgs/{org}/bi/preview"
    q = {"date_from": "2026-07-01", "date_to": "2026-09-30"}
    only = {"brand": Decimal("287"), "operation": Decimal("287"), "doc_type": Decimal("287"), "category": Decimal("287"), "accrual_class": Decimal("750")}   # разрез одной площадки — итог этой площадки
    checked = 0
    for dim in ("period", "store", "vendor_code", *only):
        expected = only.get(dim, Decimal("1037"))
        for cols in ("measures", "period"):
            for gran in ("day", "week", "month", "quarter"):
                if dim == "period" and cols == "period":
                    continue
                cfg = {"rows": dim, "columns": cols, "measures": ["rev"] if cols == "period" else ["rev", "share"], "granularity": gran, "top_n": 0}
                r = await ac.post(url, headers=ah, params=q, json={"kind": "pivot", "config": cfg})
                assert r.status_code == 200, (dim, cols, gran, r.text)
                d = r.json()
                assert Decimal(d["totals"]["rev"]) == expected, (dim, cols, gran)
                assert sum(Decimal(x["cells"]["total"]["rev"]) for x in d["table"] if x["cells"]["total"]["rev"] is not None) == expected, (dim, cols, gran)
                checked += 1
    assert checked == 8 * 2 * 4 - 4
    # разрез только WB: итог разреза = итог WB, а не обеих площадок (Ozon в разрез не входит)
    wb = (await ac.post(url, headers=ah, params=q, json={"kind": "table", "config": {"rows": "doc_type", "measures": ["rev"], "top_n": 0}})).json()
    assert wb["marketplaces"] == ["Wildberries"] and Decimal(wb["totals"]["rev"]) == Decimal("287")
    assert sum(Decimal(x["cells"]["total"]["rev"]) for x in wb["table"]) == Decimal("287")


# Библиотека готовых показателей (каждый — общее поле с формулой под каждый маркетплейс): проверяем, что формулы принимаются и считаются вместе
MEASURE_LIBRARY = {
    "sales_qty": ("Продано, шт.", "number", 'SUMIFS([quantity],[docTypeName],"Продажа")', "SUM([delivery_commission.quantity])"),
    "ret_qty": ("Возвраты, шт.", "number", 'SUMIFS([quantity],[docTypeName],"Возврат")', "SUM([return_commission.quantity])"),
    "rev": ("Выручка", "currency", 'SUMIFS([retailPriceWithDisc]*[quantity],[docTypeName],"Продажа")', "SUM([delivery_commission.amount]) - SUM([return_commission.amount])"),
    "return_rate": ("Доля возвратов, %", "percent", "{ret_qty} / {sales_qty} * 100", "{ret_qty} / {sales_qty} * 100"),
    "avg_check": ("Средний чек", "currency", "{rev} / {sales_qty}", "{rev} / {sales_qty}"),
    "commission": ("Комиссия", "currency", "SUM([ppvzSalesCommission])", "SUM([delivery_commission.commission]) - SUM([return_commission.commission])"),
    "commission_pct": ("Комиссия, % выручки", "percent", "{commission} / {rev} * 100", "{commission} / {rev} * 100"),
    "cogs": ("Себестоимость", "currency", "SUM([_cost] * [quantity])", "SUM([_cost] * [delivery_commission.quantity])"),
    "gross_profit": ("Валовая прибыль", "currency", "{rev} - {cogs}", "{rev} - {cogs}"),
    "markup": ("Наценка, %", "percent", "({rev} - {cogs}) / {cogs} * 100", "({rev} - {cogs}) / {cogs} * 100"),
}


async def test_measure_library_formulas_work_in_builder(world, maker):
    org = world["a"]["id"]
    ac, ah, _ = world["admin"]
    await seed(maker, org, "wildberries", [{"retailPriceWithDisc": 100, "quantity": 2, "docTypeName": "Продажа", "ppvzSalesCommission": 20, "forPay": 150, "_vc": "A"},
                                           {"retailPriceWithDisc": 50, "quantity": 1, "docTypeName": "Возврат", "ppvzSalesCommission": -5, "forPay": -40, "_vc": "A"}], name="WB")
    await seed(maker, org, "ozon", [{"delivery_commission": {"amount": 400, "quantity": 4, "commission": 60}, "return_commission": {"amount": 100, "quantity": 1, "commission": 15}, "_vc": "A"}], name="OZ")
    for code, (name, otype, wb, oz) in MEASURE_LIBRARY.items():
        r = await general(world, code, {"wildberries": wb, "ozon": oz}, name=name, output_type=otype)
        assert r.status_code == 201, (code, r.text)
    codes = list(MEASURE_LIBRARY)
    t = {}
    for part in (codes[:5], codes[5:]):                                                                     # до 8 показателей на отчёт
        r = await ac.post(f"/api/v1/orgs/{org}/bi/preview", headers=ah, params={"date_from": "2026-07-01", "date_to": "2026-07-31"}, json={"kind": "table", "config": {"rows": "vendor_code", "measures": part, "top_n": 0}})
        assert r.status_code == 200, r.text
        t.update(r.json()["totals"])
    assert t["sales_qty"] == "6.00" and t["ret_qty"] == "2.00" and t["rev"] == "500.00"                      # WB 200 + Ozon 300
    assert t["return_rate"] == "33.33" and t["avg_check"] == "83.33" and t["commission"] == "60.00"          # (20 − 5) + (60 − 15) = 60; проценты пересчитаны над итогами


async def test_bi_xyz_and_abc_xyz_matrix(world, maker):
    """XYZ: коэффициент вариации по месяцам (нулевые месяцы считаются), границы 10/25 %; ABC-XYZ: матрица 3×3 и экспорт."""
    org = world["a"]["id"]
    c, _ = world["ua"]
    ac, ah, _ = world["admin"]
    def R(price, qty, vc, d):
        return {"retailPriceWithDisc": price, "quantity": qty, "docTypeName": "Продажа", "forPay": "0", "_vc": vc, "_d": d}
    J, A_, S = date(2026, 7, 5), date(2026, 8, 5), date(2026, 9, 5)
    await seed(maker, org, "wildberries", [R(10, 10, "A", J), R(10, 10, "A", A_), R(10, 10, "A", S),          # ровный спрос → X
                                           R(5, 10, "B", J), R(5, 5, "B", A_), R(5, 15, "B", S),              # вариация ≈ 40,8 % → Z
                                           R(1, 10, "C", J), R(1, 8, "C", A_), R(1, 12, "C", S),              # ≈ 16,3 % → Y
                                           R(1, 30, "D", J)], name="WB")                                       # один месяц из трёх → 141 % → Z
    assert (await general(world, "rev", {"wildberries": "[retailPriceWithDisc] * [quantity]"}, name="Выручка")).status_code == 201
    assert (await general(world, "qty", {"wildberries": "[quantity]"}, name="Продано, шт.")).status_code == 201
    B = "/api/v1/admin/bi"
    q = {"date_from": "2026-07-01", "date_to": "2026-09-30"}
    cfg = {"rows": "vendor_code", "measures": ["qty"], "granularity": "month"}
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "X", "kind": "xyz", "config": {**cfg, "granularity": "total"}})).status_code == 422
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "X", "kind": "xyz", "config": {**cfg, "xyz_x": 30, "xyz_y": 20}})).status_code == 422
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "X", "kind": "xyz", "config": {**cfg, "measures": ["qty", "rev"]}})).status_code == 422
    x = (await ac.post(f"{B}/reports", headers=ah, json={"title": "XYZ", "kind": "xyz", "position": 1, "config": cfg})).json()
    z = (await c.get(f"/api/v1/orgs/{org}/bi/reports/{x['id']}/data", params=q)).json()["xyz"]
    assert {k: v["cls"] for k, v in z["rows"].items()} == {"A": "X", "B": "Z", "C": "Y", "D": "Z"}
    assert z["rows"]["A"]["cv"] == "0.0" and z["rows"]["B"]["cv"] == "40.8" and z["rows"]["D"]["cv"] == "141.4" and z["counts"] == {"X": 1, "Y": 1, "Z": 2, "-": 0}
    assert z["periods"] == ["2026-07", "2026-08", "2026-09"] and z["rows"]["D"]["series"] == ["30.00", "0.00", "0.00"]
    # слишком мало периодов — классов нет
    short = (await c.get(f"/api/v1/orgs/{org}/bi/reports/{x['id']}/data", params={"date_from": "2026-07-01", "date_to": "2026-08-31"})).json()["xyz"]
    assert short["enough"] is False and set(v["cls"] for v in short["rows"].values()) == {"-"}
    # ABC-XYZ: первый показатель — для ABC, второй — для XYZ
    assert (await ac.post(f"{B}/reports", headers=ah, json={"title": "M", "kind": "abcxyz", "config": {**cfg, "measures": ["rev"]}})).status_code == 422
    m = (await ac.post(f"{B}/reports", headers=ah, json={"title": "ABC-XYZ", "kind": "abcxyz", "position": 2, "config": {**cfg, "measures": ["rev", "qty"]}})).json()
    d = (await c.get(f"/api/v1/orgs/{org}/bi/reports/{m['id']}/data", params=q)).json()
    assert {k: (v["abc"], v["cls"]) for k, v in d["xyz"]["rows"].items()} == {"A": ("A", "X"), "B": ("A", "Z"), "C": ("B", "Y"), "D": ("B", "Z")}
    assert d["matrix"]["AX"] == {"count": 1, "amount": "300.00"} and d["matrix"]["AZ"]["count"] == 1 and d["matrix"]["BY"]["count"] == 1 and d["matrix"]["CZ"]["count"] == 0
    assert sum(v["count"] for v in d["matrix"].values()) == 4
    xl = await c.get(f"/api/v1/orgs/{org}/bi/reports/{m['id']}/export", params=q)
    assert xl.status_code == 200 and xl.content[:2] == b"PK"
