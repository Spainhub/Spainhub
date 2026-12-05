"""Фильтры отчётов: создание в настройках расчётов, показ в панели, применение ко всем значениям дашборда и P&L."""
import json
import uuid

import pytest
from sqlalchemy import text

from tests.conftest import needs_db, setup_org
from tests.test_calculations_db import A, PS, define2, general, seed

pytestmark = needs_db


@pytest.fixture(autouse=True)
async def _clean(owner_maker):
    async def wipe():
        async with owner_maker() as db:
            await db.execute(text("DELETE FROM report_filters"))
            await db.execute(text("DELETE FROM calculation_fields"))
            await db.commit()
    await wipe()
    from app.services import calculations
    calculations._cache.clear()
    yield
    await wipe()


@pytest.fixture
async def world(admin, login_as):
    tag = uuid.uuid4().hex[:6]
    a = await setup_org(admin, f"RF-{tag}", [(f"a-{tag}@example.com", "admin")])
    b = await setup_org(admin, f"RG-{tag}", [(f"b-{tag}@example.com", "admin")])
    return {"admin": admin, "a": a, "b": b, "ua": await login_as(f"a-{tag}@example.com"), "ub": await login_as(f"b-{tag}@example.com")}


async def mk(w, report, name, field, **extra):
    c, h, _ = w["admin"]
    return await c.post(f"{A}/{report}/filters", headers=h, json={"name": name, "field": field, **extra})


async def test_admin_crud_validation_and_access(world):
    ac, ah, _ = world["admin"]
    r = await mk(world, "wildberries", "Категория", "subjectName")
    assert r.status_code == 201 and r.json()["report"] == "wildberries" and r.json()["is_active"] is True
    fid = r.json()["id"]
    assert (await mk(world, "wildberries", "категория", "brandName")).status_code == 409            # имя занято (без учёта регистра)
    assert (await mk(world, "wildberries", "Бренд", "ghost")).status_code == 422                    # поля нет в данных
    assert (await mk(world, "wildberries", " ", "brandName")).status_code == 422
    assert (await mk(world, "nope", "X", "subjectName")).status_code == 404
    assert (await mk(world, "ozon", "Категория", "item.offer_id")).status_code == 201                # то же имя в другом отчёте — можно
    up = await ac.put(f"{A}/wildberries/filters/{fid}", headers=ah, json={"name": "Категория товара", "field": "subjectName", "is_active": False})
    assert up.status_code == 200 and up.json()["name"] == "Категория товара" and up.json()["is_active"] is False
    assert [f["name"] for f in (await ac.get(f"{A}/wildberries/filters")).json()] == ["Категория товара"]
    # права: только администратор платформы
    c, h = world["ua"]
    assert (await c.get(f"{A}/wildberries/filters")).status_code == 403
    assert (await c.post(f"{A}/wildberries/filters", headers=h, json={"name": "x", "field": "nmId"})).status_code == 403
    assert (await ac.delete(f"{A}/wildberries/filters/{fid}", headers=ah)).status_code == 204
    assert (await ac.delete(f"{A}/wildberries/filters/{fid}", headers=ah)).status_code == 404


async def test_org_sees_only_active_filters_with_own_values(world, maker):
    await seed(maker, world["a"]["id"], "wildberries", [PS(10, 1, 111, "Обувь"), PS(10, 1, 111, "Обувь"), PS(10, 1, 222, "Одежда")])
    await seed(maker, world["b"]["id"], "wildberries", [PS(10, 1, 999, "Чужая категория")])
    f1 = (await mk(world, "wildberries", "Категория", "subjectName")).json()
    await mk(world, "wildberries", "Скрытый", "brandName", is_active=False)
    c, _ = world["ua"]
    lst = (await c.get(f"/api/v1/orgs/{world['a']['id']}/report-filters")).json()
    assert [(x["name"], x["report"], x["field"]) for x in lst] == [("Категория", "wildberries", "subjectName")]     # неактивные не показываются
    vals = (await c.get(f"/api/v1/orgs/{world['a']['id']}/report-filters/{f1['id']}/values")).json()
    assert vals == ["Обувь", "Одежда"]                                                                               # частые сверху; чужих данных нет
    assert (await c.get(f"/api/v1/orgs/{world['a']['id']}/report-filters/{f1['id']}/values", params={"q": "одеж"})).json() == ["Одежда"]
    assert (await c.get(f"/api/v1/orgs/{world['b']['id']}/report-filters")).status_code == 404                      # чужая организация


async def test_selected_filters_apply_to_all_values_of_dashboard_and_pnl(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [PS(100, 2, 111, "Обувь"), PS(50, 1, 222, "Одежда"), PS(10, 3, 111, "Обувь")])
    await seed(maker, org, "ozon", [{"_day": "2026-07-05", "rowNumber": 1, "item": {"offer_id": "A-1"}, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 0}}])
    await general(world, "rev", {"wildberries": "[retailPriceWithDisc] * [quantity]"}, name="Выручка", on_dashboard=True, in_pie=True)
    await general(world, "cnt", {"wildberries": "COUNT()"}, name="Строк", on_dashboard=True)
    await general(world, "oz", {"ozon": "[delivery_commission.amount]"}, name="Выручка Ozon", on_dashboard=True)
    wb = (await mk(world, "wildberries", "Категория", "subjectName")).json()
    oz = (await mk(world, "ozon", "Артикул", "item.offer_id")).json()
    c, _ = world["ua"]
    base = f"/api/v1/orgs/{org}"
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    sel = lambda *pairs: json.dumps([{"id": i, "value": v} for i, v in pairs], ensure_ascii=False)
    plain = (await c.get(f"{base}/reports/dashboard", params=q)).json()
    k = {x["code"]: x for x in plain["kpis"]}
    assert k["rev"]["total"] == "280.00" and k["cnt"]["total"] == "3.00"
    d = (await c.get(f"{base}/reports/dashboard", params={**q, "filters": sel((wb["id"], "Обувь"))})).json()
    k = {x["code"]: x for x in d["kpis"]}
    assert k["rev"]["total"] == "230.00" and k["cnt"]["total"] == "2.00"                               # только «Обувь»
    assert {s["code"]: s["value"] for s in d["pie"]["slices"]} == {"rev": "230.00"}                      # диаграммы тоже
    assert k["oz"]["total"] == "1000.00"                                                                 # фильтр WB не затрагивает Ozon
    both = (await c.get(f"{base}/reports/dashboard", params={**q, "filters": sel((wb["id"], "Одежда"), (oz["id"], "НЕТ-ТАКОГО"))})).json()
    k = {x["code"]: x for x in both["kpis"]}
    assert k["rev"]["total"] == "50.00" and k["oz"]["total"] == "0.00"                                   # фильтр Ozon без совпадений: строки есть, сумма 0
    # P&L (значения расчётных полей отчёта) — тот же фильтр
    pnl = (await c.get(f"{base}/reports/calculations", params={**q, "marketplace": "wildberries", "granularity": "total", "filters": sel((wb["id"], "Обувь"))})).json()
    assert {f["code"]: f["values"]["total"] for f in pnl["fields"]} == {"rev": "230.00", "cnt": "2.00"}
    # пустое значение = «все»; неизвестный и неактивный фильтры игнорируются; мусор — 422
    assert (await c.get(f"{base}/reports/dashboard", params={**q, "filters": sel((wb["id"], ""))})).json()["kpis"][0]["total"] == "280.00"
    assert (await c.get(f"{base}/reports/dashboard", params={**q, "filters": sel((str(uuid.uuid4()), "x"))})).json()["kpis"][0]["total"] == "280.00"
    assert (await c.get(f"{base}/reports/dashboard", params={**q, "filters": "not json"})).status_code == 422
    assert (await c.get(f"{base}/reports/dashboard", params={**q, "filters": '[{"id": "bad", "value": "x"}]'})).status_code == 422
    ac, ah, _ = world["admin"]
    await ac.put(f"{A}/wildberries/filters/{wb['id']}", headers=ah, json={"name": "Категория", "field": "subjectName", "is_active": False})
    off = (await c.get(f"{base}/reports/dashboard", params={**q, "filters": sel((wb["id"], "Обувь"))})).json()
    assert {x["code"]: x for x in off["kpis"]}["rev"]["total"] == "280.00"                              # выключенный фильтр не действует


async def test_numeric_field_filter_and_composition_with_own_filters(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [PS(100, 1, 111, "Обувь"), PS(50, 1, 222, "Одежда")])
    await define2(world, "all", "[retailPriceWithDisc] * [quantity]")
    await define2(world, "shoes", "{all}", filters=[{"field": "subjectName", "op": "=", "value": "Обувь"}])      # собственный фильтр поля + выбранный в панели
    f = (await mk(world, "wildberries", "SKU", "nmId")).json()
    c, _ = world["ua"]
    r = await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total",
                                                                       "filters": json.dumps([{"id": f["id"], "value": "111"}])})
    vals = {x["code"]: x["values"]["total"] for x in r.json()["fields"]}
    assert vals == {"all": "100.00", "shoes": "100.00"}                                                    # числовое поле: nmId = 111
    r2 = await c.get(f"/api/v1/orgs/{org}/reports/calculations", params={"marketplace": "wildberries", "date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total",
                                                                        "filters": json.dumps([{"id": f["id"], "value": "222"}])})
    assert {x["code"]: x["values"]["total"] for x in r2.json()["fields"]} == {"all": "50.00", "shoes": "0.00"}   # строка 222 — «Одежда», собственный фильтр её отсекает


async def test_text_filter_searches_by_substring_case_insensitive(world, maker):
    org = world["a"]["id"]
    await seed(maker, org, "wildberries", [PS(100, 1, 111, "Обувь летняя"), PS(50, 1, 222, "Одежда"), PS(10, 1, 333, "50%_off")])
    await define2(world, "rev", "[retailPriceWithDisc] * [quantity]", name="Выручка", on_dashboard=True)
    r = await mk(world, "wildberries", "Поиск по категории", "subjectName", kind="text")
    assert r.status_code == 201 and r.json()["kind"] == "text"
    assert (await mk(world, "wildberries", "Плохой", "subjectName", kind="slider")).status_code == 422
    fid = r.json()["id"]
    c, _ = world["ua"]
    assert [x["kind"] for x in (await c.get(f"/api/v1/orgs/{org}/report-filters")).json()] == ["text"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month"}
    async def total(text_):
        d = (await c.get(f"/api/v1/orgs/{org}/reports/dashboard", params={**q, "filters": json.dumps([{"id": fid, "value": text_}], ensure_ascii=False)})).json()
        return {k["code"]: k["total"] for k in d["kpis"]}["rev"]
    assert await total("ОБУВ") == "100.00"                  # часть слова, без учёта регистра
    assert await total("одежд") == "50.00"
    assert await total("%") == "10.00"                      # % и _ — обычные символы, не шаблон
    assert await total("_") == "10.00"
    assert await total("нет такого") == "0.00"
    assert await total("") == "160.00"                      # пустой ввод = без фильтра
