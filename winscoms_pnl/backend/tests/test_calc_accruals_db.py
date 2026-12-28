"""Начисления Ozon в «Расчётах»: поля acc.* рядом с полями реализации в одном отчёте Ozon, без смешения источников и без влияния на прежние формулы."""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.db.session import set_rls_context
from app.models import AccrualLine, RawRecord
from tests.conftest import needs_db
from tests.test_calculations_db import A, _clean, define, seed, values, world  # noqa: F401  (autouse-фикстура очистки и мир с двумя кабинетами)

pytestmark = needs_db
OZ = {"_day": "2026-07-05", "rowNumber": 1, "delivery_commission": {"amount": 1000}, "return_commission": {"amount": 100}}


@pytest.fixture(autouse=True)
async def _clean_accrual_config(owner_maker):
    yield
    async with owner_maker() as db:
        await db.execute(text("DELETE FROM accrual_classes"))        # каскадом уходит и привязка
        await db.commit()


async def add_lines(maker, org, acc, lines, day=date(2026, 7, 5)):
    """lines: (line_code, scope, amount, sku). Одна сырая запись на строку — как после загрузки."""
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        for i, (code, scope, amount, sku) in enumerate(lines):
            r = RawRecord(organization_id=org, seller_account_id=acc, source_endpoint="ozon:accrual/by-day", source_id=hash((str(acc), i, code)) % 10**12, payload={"_day": day.isoformat()})
            db.add(r)
            await db.flush()
            db.add(AccrualLine(organization_id=org, seller_account_id=acc, raw_record_id=r.id, marketplace="ozon", source="by_day", scope=scope, line_code=code,
                               type_id=int(code.split(":")[1]) if code.startswith("type:") else None, entry_date=day, sku=sku, amount=Decimal(str(amount)), currency="RUB",
                               issues=[], version=1))
        await db.commit()


async def classify(world, mapping):
    c, h, _ = world["admin"]
    await c.put("/api/v1/admin/accruals/classes", headers=h, json=[{"code": "ads", "title": "Реклама"}, {"code": "comm", "title": "Комиссия"}])
    assert (await c.put("/api/v1/admin/accruals/mapping", headers=h, json=mapping)).status_code == 200


async def test_accruals_and_realization_are_computed_side_by_side_without_changing_old_formulas(world, maker):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [OZ], name="oz")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None), ("type:33", "item", -3, 555), ("type:33", "item", -4, 777), ("total", "total", -107, None)])
    await classify(world, [{"line_code": "type:50", "class_code": "ads"}, {"line_code": "type:33", "class_code": "comm"}])
    for code, expr in (("net", "[delivery_commission.amount] - [return_commission.amount]"),
                       ("rows", "COUNT()"),                                                                 # раньше считало строки реализации — не должно измениться
                       ("not_x", 'COUNTIFS([item.offer_id], "<>X")'),                                       # «не равно» на строках начислений дало бы лишние +4
                       ("ads", 'SUMIFS([acc.amount], [acc.class_code], "ads")'),
                       ("comm", 'SUMIF([acc.amount], [acc.class_title], "Комиссия")'),
                       ("acc_rows", 'COUNTIFS([acc.scope], "item")'),
                       ("free", 'SUMIF([acc.amount], [acc.class_code], "_none")'),
                       ("sku", 'SUMIFS([acc.amount], [acc.sku], "555")'),
                       ("after_acc", "{net} + {ads} + {comm}")):
        r = await define(world, code, expr, report="ozon")
        assert r.status_code == 201, (code, r.text)
    f, _ = await values(world, a, report="ozon")
    v = {k: x["values"]["total"] for k, x in f.items()}
    assert v["net"] == "900.00" and v["rows"] == "1.00" and v["not_x"] == "1.00"
    assert v["ads"] == "-100.00" and v["comm"] == "-7.00" and v["acc_rows"] == "2.00" and v["free"] == "-107.00" and v["sku"] == "-3.00"
    assert v["after_acc"] == "793.00"                                                                       # 900 − 100 − 7: ссылки между расчётами работают


async def test_mixing_sources_in_one_aggregate_is_rejected_with_a_hint(world, maker):
    for expr in ("[acc.amount] * [delivery_commission.amount]", "SUM([acc.amount] - [delivery_commission.amount])", 'SUMIFS([acc.amount], [item.offer_id], "A")',
                 'COUNTIFS([acc.scope], "item", [item.offer_id], "A")'):
        r = await define(world, "mix", expr, report="ozon")
        assert r.status_code == 422 and "нельзя смешивать" in r.text, (expr, r.text)
    assert (await define(world, "ok", "SUM([acc.amount]) - SUM([delivery_commission.amount])", report="ozon")).status_code == 201     # раздельные агрегаты — можно


async def test_changing_mapping_changes_values_at_once(world, maker):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [OZ], name="oz")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None)])
    await classify(world, [{"line_code": "type:50", "class_code": "ads"}])
    assert (await define(world, "ads", 'SUMIFS([acc.amount], [acc.class_code], "ads")', report="ozon")).status_code == 201
    assert (await values(world, a, report="ozon"))[0]["ads"]["values"]["total"] == "-100.00"
    c, h, _ = world["admin"]
    await c.put("/api/v1/admin/accruals/mapping", headers=h, json=[{"line_code": "type:50", "class_code": "comm"}])
    assert (await values(world, a, report="ozon"))[0]["ads"]["values"]["total"] == "0.00"


async def test_accrual_fields_are_listed_with_data_and_values_are_hinted(world, maker):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [OZ], name="oz")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None)])
    await classify(world, [{"line_code": "type:50", "class_code": "ads"}])
    c, h, _ = world["admin"]
    fields = {f["key"]: f for f in (await c.get(f"{A}/ozon/fields")).json()}
    assert fields["acc.amount"]["type"] == "number" and fields["acc.amount"]["in_data"] is True and fields["acc.class_title"]["in_data"] is True
    assert "acc.amount" not in {f["key"] for f in (await c.get(f"{A}/wildberries/fields")).json()}
    vals = (await c.get(f"{A}/ozon/values", params={"field": "acc.class_code"}))
    assert vals.status_code == 200 and "ads" in vals.json()


async def test_other_organisations_accruals_are_not_counted(world, maker):
    a, b = world["a"], world["b"]
    acc_a = await seed(maker, a["id"], "ozon", [OZ], name="oz-a")
    acc_b = await seed(maker, b["id"], "ozon", [OZ], name="oz-b")
    await add_lines(maker, a["id"], acc_a, [("type:50", "non_item", -100, None)])
    await add_lines(maker, b["id"], acc_b, [("type:50", "non_item", -999, None)])
    assert (await define(world, "all_acc", "SUM([acc.amount])", report="ozon")).status_code == 201
    assert (await values(world, a, report="ozon"))[0]["all_acc"]["values"]["total"] == "-100.00"


async def test_no_accruals_means_no_data_not_zero_and_realization_is_untouched(world, maker):
    a = world["a"]
    await seed(maker, a["id"], "ozon", [OZ], name="oz")
    assert (await define(world, "net", "[delivery_commission.amount] - [return_commission.amount]", report="ozon")).status_code == 201
    assert (await define(world, "all_acc", "SUM([acc.amount])", report="ozon")).status_code == 201
    v, _ = await values(world, a, report="ozon")
    assert v["net"]["values"]["total"] == "900.00" and v["all_acc"]["values"]["total"] == "0.00"


async def test_trace_covers_accrual_rows_for_ozon(world, maker):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [OZ], name="oz")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None), ("type:51", "non_item", -20, None)])
    await classify(world, [{"line_code": "type:50", "class_code": "ads"}, {"line_code": "type:51", "class_code": "ads"}])
    assert (await define(world, "ads", 'SUMIFS([acc.amount], [acc.class_code], "ads")', report="ozon")).status_code == 201
    c, _h = world["ua"]
    q = {"marketplace": "ozon", "code": "ads", "period": "2026-07", "granularity": "month", "date_from": "2026-07-01", "date_to": "2026-07-31"}
    url = f"/api/v1/orgs/{a['id']}/reports/calculations/trace"
    lv = (await c.get(url, params=q)).json()["leaves"]
    assert lv[0]["value"].startswith("-120") and lv[0]["rows"] == 2
    rows = (await c.get(url, params={**q, "leaf": 0})).json()
    assert rows["total_rows"] == 2 and {r["source"] for r in rows["rows"]} == {"accrual"} and "acc.amount" in rows["columns"]


async def test_mapping_preview_shows_effect_without_saving(world, maker):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [OZ], name="oz")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None), ("type:51", "non_item", -20, None), ("type:52", "non_item", 5, None)])
    await classify(world, [{"line_code": "type:50", "class_code": "ads"}])
    c, h, _ = world["admin"]
    P = f"/api/v1/admin/accruals/mapping/preview"
    r = await c.post(P, headers=h, params={"org_id": a["id"]}, json=[{"line_code": "type:51", "class_code": "ads"}, {"line_code": "type:50", "class_code": None}])
    assert r.status_code == 200, r.text
    j = r.json()
    by = {x["class_code"]: x for x in j["classes"]}
    assert float(by["ads"]["before"]["amount"]) == -100 and float(by["ads"]["after"]["amount"]) == -20 and by["ads"]["changed"]
    assert float(by["_none"]["after"]["amount"]) == -95 and j["totals_equal"] is True                    # type:50 (−100) и type:52 (+5) без статьи
    assert {m["line_code"] for m in j["moved"]} == {"type:50", "type:51"} and j["moved_total"] == 2
    assert [u["line_code"] for u in j["unmapped_after"]] == ["type:50", "type:52"]                       # по убыванию |суммы|
    # ничего не сохранено: привязка прежняя
    after = await values(world, a, report="ozon")
    assert (await c.post(P, headers=h, json=[{"line_code": "type:50", "class_code": "nope"}])).status_code == 422
    uc, uh = world["ua"]
    assert (await uc.post(P, headers=uh, json=[])).status_code == 403
    cur = {x["class_code"]: x for x in (await c.post(P, headers=h, params={"org_id": a["id"]}, json=[])).json()["classes"]}
    assert float(cur["ads"]["after"]["amount"]) == -100 and not cur["ads"]["changed"]
