"""Начисления Ozon с PostgreSQL: задание воркера → сырые данные → строки; замена дня, догрузка отправлений, баланс, админ-API, изоляция."""
import uuid
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, text

from app.db.session import set_rls_context
from app.integrations.ozon.accruals import DAY_ENDPOINT, POSTINGS_ENDPOINT
from app.integrations.ozon.client import OzonClient
from app.jobs.periods import ozon_period
from app.jobs.sync_runner import process_next
from app.models import AccrualLine, AccrualType, FinanceSummary, FinancialTransaction, RawRecord, SyncJob
from tests.conftest import needs_db, setup_org
from tests.test_ozon_accruals import Srv, _nosleep, m
from tests.test_ozon_sync_rules_db import TODAY, new_job
from tests.test_sync_db import STEP, T0

pytestmark = needs_db
API = "/api/v1/admin/accruals"
DAY1 = TODAY - timedelta(days=1)         # последний день окна задания (ozon_period: по вчера)
DAY2 = TODAY - timedelta(days=2)


def accrual(aid, unit, day, *, fee=-3, total=None, sku=555):
    return {"accrual_id": aid, "accrued_category": "SALE", "date": day.isoformat(), "unit_number": unit,
            "total_amount": m(str(total if total is not None else fee - 15)),
            "item_fees": {"fees": [{"sku": sku, "quantity": 1, "fees": [{"accrued": m(str(fee)), "type_id": 33}]}]},
            "posting": {"products": [{"sku": sku, "quantity": 1, "commission": {"commission": m("-15")}, "delivery": {"services": [], "total_accrued": m("0")}}]}}


def non_item(aid, day, fee=-100):
    return {"accrual_id": aid, "accrued_category": "SERVICE", "date": day.isoformat(), "total_amount": m(str(fee)),
            "non_item_fee": {"accrued": m(str(fee)), "type_id": 50}}


class AccrSrv(Srv):
    def client(self) -> OzonClient:
        return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), sleep=_nosleep, api="legacy", accruals=True)


async def run(maker, srv, steps=120, start=T0):
    now, clients = start, {"ozon": srv.client()}
    for _ in range(steps):
        if not await process_next(maker, clients, now=now):
            now += STEP
            if not await process_next(maker, clients, now=now):
                break
        now += STEP


async def requeue(maker, org, acc):
    p_from, p_to = ozon_period(TODAY)
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        j = SyncJob(organization_id=org, seller_account_id=acc, kind="daily", period_from=p_from, period_to=p_to)
        db.add(j)
        await db.commit()
        return j.id


async def snapshot(maker, org, acc):
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        raw = (await db.execute(select(RawRecord.source_endpoint, func.count()).where(RawRecord.seller_account_id == acc).group_by(RawRecord.source_endpoint))).all()
        lines = (await db.execute(select(func.count()).select_from(AccrualLine).where(AccrualLine.seller_account_id == acc))).scalar_one()
        tx = (await db.execute(select(func.count()).select_from(FinancialTransaction).where(FinancialTransaction.seller_account_id == acc))).scalar_one()
        bal = (await db.execute(select(func.count()).select_from(FinanceSummary).where(FinanceSummary.seller_account_id == acc, FinanceSummary.kind == "ozon_balance"))).scalar_one()
    return dict(raw), lines, tx, bal


@pytest.fixture
async def org(admin):
    tag = uuid.uuid4().hex[:6]
    return (await setup_org(admin, f"AC-{tag}", [(f"ac-{tag}@example.com", "admin")]))["id"]


POST = {"P-1": {"posting_number": "P-1", "accruals": [{"accrual_date": DAY1.isoformat(), "accrued": m("-3"), "quantity": 1, "seller_price": m("100"), "sku": 555, "type_id": 33}]}}


async def test_job_loads_types_days_balance_and_postings_and_builds_lines(maker, org):
    acc, job = await new_job(maker, org, kind="daily")
    srv = AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1), non_item(2, DAY1)], [accrual(3, "P-2", DAY1, fee=-5)]]},
                  postings=POST, balance={"total": {"accrued": {"currency_code": "RUB", "value": 7}}})
    await run(maker, srv)
    raw, lines, tx, bal = await snapshot(maker, org, acc)
    assert raw[DAY_ENDPOINT] == 3                                         # 3 начисления дня со 2 страницами
    assert raw["ozon:products/report"] == 2                               # каталог товаров сохранён строками «заголовок → значение»
    assert raw[POSTINGS_ENDPOINT] == 2                                    # P-1 с данными и P-2 (Ozon ничего не вернул) — пустая запись, не вечная очередь
    assert tx == 0                                                        # начисления не попадают в P&L-транзакции: двойного счёта нет
    assert bal >= 1
    assert lines == 4 + 2 + 4 + 1                                         # 3 начисления дня (по 4/2/4 строки) + 1 строка отправления P-1
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        j = await db.get(SyncJob, job)
        assert j.status == "succeeded" and j.error_code is None
        types = (await db.execute(select(AccrualType.type_id))).scalars().all()
        assert 31 in types
        got = {(r.source, r.scope, r.line_code, r.unit_number): r.amount for r in (await db.execute(select(AccrualLine).where(AccrualLine.seller_account_id == acc))).scalars()}
    assert got[("by_day", "item", "type:33", "P-1")] == -3 and got[("posting", "posting_detail", "type:33", "P-1")] == -3
    assert got[("by_day", "non_item", "type:50", None)] == -100
    # все отправления обработаны: догружать больше нечего
    paths = [p for p, _ in srv.log]
    assert paths.count("/v1/finance/accrual/postings") == 1


async def test_refetched_day_is_replaced_not_duplicated_and_changed_postings_are_requested_again(maker, org):
    acc, _ = await new_job(maker, org, kind="daily")
    srv = AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1), accrual(2, "P-2", DAY1)]]}, postings=POST)
    await run(maker, srv)
    before = await snapshot(maker, org, acc)
    # Ozon пересчитал день: начисление 2 исчезло, 1 изменилось, появилось 9
    srv.days = {DAY1.isoformat(): [[accrual(1, "P-1", DAY1, fee=-8), accrual(9, "P-1", DAY1, fee=-1)]]}
    srv.log.clear()
    await requeue(maker, org, acc)
    await run(maker, srv, start=T0 + 300 * STEP)                          # позже next_request_at первого запуска
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        ids = sorted((await db.execute(select(RawRecord.payload["accrual_id"].astext).where(
            RawRecord.seller_account_id == acc, RawRecord.source_endpoint == DAY_ENDPOINT))).scalars())
        amounts = sorted((await db.execute(select(AccrualLine.amount).where(
            AccrualLine.seller_account_id == acc, AccrualLine.source == "by_day", AccrualLine.line_code == "type:33"))).scalars())
    assert ids == ["1", "9"] and [int(a) for a in amounts] == [-8, -1]    # старое ушло вместе со строками, дублей нет
    assert [b for p, b in srv.log if p.endswith("postings")][0]["posting_numbers"] == ["P-1"]   # P-2 больше не встречается в начислениях дня
    assert before[1] > 0


async def test_forbidden_methods_do_not_fail_the_job_and_leave_a_warning(maker, org):
    acc, job = await new_job(maker, org, kind="daily")
    srv = AccrSrv(status={"/v1/finance/accrual/by-day": 403, "/v1/finance/accrual/types": 403, "/v1/finance/balance": 403})
    await run(maker, srv)
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        j = await db.get(SyncJob, job)
    assert j.status == "succeeded" and j.error_code == "accrual_unavailable" and "HTTP 403" in j.error_message


async def test_disabled_flag_keeps_old_behaviour(maker, org):
    acc, job = await new_job(maker, org, kind="daily")
    srv = AccrSrv()
    clients = {"ozon": OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(srv.handler)), sleep=_nosleep, api="legacy", accruals=False)}
    now = T0
    for _ in range(40):
        if not await process_next(maker, clients, now=now):
            break
        now += STEP
    assert not any(p.startswith("/v1/finance/accrual") or p.endswith("balance") for p, _ in srv.log)


# ------------------------------- админ-API -------------------------------
async def test_admin_classifies_lines_and_builds_reports_with_no_row_lost(admin, maker, org):
    c, h, _ = admin
    acc, _ = await new_job(maker, org, kind="daily")
    srv = AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1, fee=-3), non_item(2, DAY1, fee=-100)]],
                        DAY2.isoformat(): [[accrual(4, "P-3", DAY2, fee=-7, sku=777)]]}, postings=POST)
    await run(maker, srv)
    sec = {"date_from": DAY2.isoformat(), "date_to": DAY1.isoformat(), "org_id": org}

    cat = (await c.get(f"{API}/catalog", params={"org_id": org})).json()
    codes = {r["line_code"]: r for r in cat["lines"]}
    assert codes["type:50"]["class_code"] is None and codes["type:33"]["name"] is None and cat["unclassified"] == len(codes)

    r = await c.put(f"{API}/classes", headers=h, json=[{"code": "commission", "title": "Комиссия", "position": 1}, {"code": "ads", "title": "Реклама"}])
    assert r.status_code == 200 and len(r.json()) >= 2
    assert (await c.put(f"{API}/classes", headers=h, json=[{"code": "_none", "title": "x"}])).status_code == 422
    assert (await c.put(f"{API}/mapping", headers=h, json=[{"line_code": "type:33", "class_code": "nope"}])).status_code == 422
    assert (await c.put(f"{API}/mapping", headers=h, json=[{"line_code": "type:33", "class_code": "commission"}, {"line_code": "type:50", "class_code": "ads"}])).status_code == 200

    everything = (await c.post(f"{API}/report", headers=h, json=sec)).json()
    by_class = (await c.post(f"{API}/report", headers=h, json={**sec, "dimensions": ["class"]})).json()
    assert sum(float(x["amount"]) for x in by_class["rows"]) == pytest.approx(float(everything["totals"][0]["amount"]))   # строка не теряется
    labels = {x["dims"]["class"]: float(x["amount"]) for x in by_class["rows"]}
    assert labels["Реклама"] == -100 and labels["Комиссия"] == pytest.approx(-3 - 3 - 7)       # by_day + postings(P-1)
    assert "Не классифицировано" in labels                                                      # commission.*, total — без статьи

    only = (await c.post(f"{API}/report", headers=h, json={**sec, "filters": {"source": ["by_day"], "class_code": ["commission"]}, "dimensions": ["sku"], "period": "day"})).json()
    assert {(x["period"], x["dims"]["sku"]): float(x["amount"]) for x in only["rows"]} == {(DAY1.isoformat(), "555"): -3.0, (DAY2.isoformat(), "777"): -7.0}
    unclass = (await c.post(f"{API}/report", headers=h, json={**sec, "filters": {"class_code": ["_none"]}, "dimensions": ["line_code"]})).json()
    assert "type:50" not in {x["dims"]["line_code"] for x in unclass["rows"]}

    monthly = (await c.post(f"{API}/report", headers=h, json={**sec, "period": "month", "dimensions": ["account", "organization"]})).json()
    assert monthly["rows"] and all(x["currency"] == "RUB" for x in monthly["rows"])

    assert (await c.post(f"{API}/report", headers=h, json={**sec, "dimensions": ["drop table"]})).status_code == 422
    assert (await c.post(f"{API}/report", headers=h, json={**sec, "date_from": DAY1.isoformat(), "date_to": DAY2.isoformat()})).status_code == 422

    # удаление статьи не удаляет строки
    assert (await c.delete(f"{API}/classes/ads", headers=h)).status_code == 204
    after = (await c.post(f"{API}/report", headers=h, json=sec)).json()
    assert after["totals"] == everything["totals"]


async def test_raw_coverage_and_rebuild(admin, maker, org):
    c, h, _ = admin
    acc, _ = await new_job(maker, org, kind="daily")
    srv = AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1, fee=-3, total=-18)]]}, postings=POST)
    await run(maker, srv)
    raw = (await c.get(f"{API}/raw", params={"endpoint": "by_day", "account_id": str(acc), "day": DAY1.isoformat()})).json()
    assert raw["total"] == 1 and raw["items"][0]["payload"]["accrual_id"] == 1 and raw["items"][0]["lines"] > 0
    assert (await c.get(f"{API}/raw", params={"endpoint": "postings", "posting": "P-1"})).json()["total"] >= 1
    cov = (await c.get(f"{API}/coverage", params={"account_id": str(acc)})).json()
    assert cov["accrual_days"] == 1 and cov["postings_loaded"] == 1 and cov["postings_pending"] == 0 and cov["lines_with_issues"] == 0
    snap = await snapshot(maker, org, acc)
    r = await c.post(f"{API}/rebuild", headers=h, params={"account_id": str(acc)})
    assert r.status_code == 200 and r.json()["lines"] == snap[1]            # пересборка из сырья даёт то же число строк
    assert (await snapshot(maker, org, acc))[1] == snap[1]


async def test_only_platform_admin_and_org_isolation(admin, maker, org, login_as):
    acc, _ = await new_job(maker, org, kind="daily")
    await run(maker, AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1)]]}, postings=POST))
    email = (await admin[0].get("/api/v1/admin/users")).json()
    mail = next(u["email"] for u in (email if isinstance(email, list) else email.get("items", [])) if u["email"].startswith("ac-"))
    uc, uh = await login_as(mail)
    for method, path in (("get", "/catalog"), ("get", "/classes"), ("get", "/dimensions")):
        assert (await getattr(uc, method)(API + path)).status_code == 403
    assert (await uc.post(f"{API}/report", headers=uh, json={"date_from": DAY2.isoformat(), "date_to": DAY1.isoformat()})).status_code == 403
    assert (await uc.post(f"{API}/rebuild", headers=uh)).status_code == 403
    # строки видны только своей организации (RLS)
    async with maker() as db:
        await set_rls_context(db, org_id=uuid.uuid4())
        assert (await db.execute(select(func.count()).select_from(AccrualLine))).scalar_one() == 0
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        assert (await db.execute(select(func.count()).select_from(AccrualLine))).scalar_one() > 0


async def test_accounts_list_for_admin(admin, maker, org):
    c, _, _ = admin
    acc, _ = await new_job(maker, org, kind="daily")
    r = (await c.get(f"{API}/accounts")).json()
    mine = next(x for x in r if x["id"] == str(acc))
    assert mine["org_id"] == str(org) and mine["lines"] == 0 and mine["status"] == "active"


async def test_report_by_product_properties_from_products_report(admin, maker, org):
    c, h, _ = admin
    acc, _ = await new_job(maker, org, kind="daily")
    srv = AccrSrv(days={DAY1.isoformat(): [[accrual(1, "P-1", DAY1, fee=-3, sku=555), accrual(2, "P-2", DAY1, fee=-4, sku=777), accrual(3, "P-3", DAY1, fee=-5, sku=999)]]}, postings=POST)
    await run(maker, srv)
    cols = (await c.get(f"{API}/dimensions")).json()["product_columns"]
    assert "Категория" in cols and "FBO Ozon SKU ID" in cols and not any(x.startswith("_") for x in cols)
    body = {"date_from": DAY2.isoformat(), "date_to": DAY1.isoformat(), "org_id": org, "dimensions": ["attr:Категория"], "product_keys": ["FBO Ozon SKU ID", "FBS Ozon SKU ID"],
            "filters": {"source": ["by_day"], "line_code": ["type:33"]}}
    r = (await c.post(f"{API}/report", headers=h, json=body)).json()
    got = {x["dims"]["attr:Категория"]: float(x["amount"]) for x in r["rows"]}
    assert got == {"Аксессуары": -3.0, "Электроника": -4.0, "—": -5.0}          # SKU без товара в каталоге не теряется
    assert float(r["totals"][0]["amount"]) == -12.0
    # по FBS-колонке находится тот же товар
    srv2 = {**body, "product_keys": ["FBS Ozon SKU ID"], "filters": {"source": ["by_day"], "line_code": ["type:33"], "sku": [556]}}
    assert (await c.post(f"{API}/report", headers=h, json=srv2)).json()["rows"] == []        # sku 556 в начислениях нет — фильтр работает
    for bad in ({"product_keys": []}, {"product_keys": ["Нет такой"]}, {"dimensions": ["attr:Нет такой"]}):
        assert (await c.post(f"{API}/report", headers=h, json={**body, **bad})).status_code == 422
    raw = (await c.get(f"{API}/raw", params={"endpoint": "products", "account_id": str(acc)})).json()
    assert raw["total"] == 2 and raw["items"][0]["payload"]["Категория"] in ("Аксессуары", "Электроника")
    cov = (await c.get(f"{API}/coverage", params={"account_id": str(acc)})).json()
    assert cov["products"] == 2 and cov["products_loaded"]


async def test_products_snapshot_is_replaced_on_next_load(maker, org):
    acc, _ = await new_job(maker, org, kind="daily")
    srv = AccrSrv()
    await run(maker, srv)
    srv.products = "Ozon Product ID;FBO Ozon SKU ID\n12;888\n".encode()
    await requeue(maker, org, acc)
    await run(maker, srv, start=T0 + 300 * STEP)
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        rows = (await db.execute(select(RawRecord.payload).where(RawRecord.seller_account_id == acc, RawRecord.source_endpoint == "ozon:products/report"))).scalars().all()
    assert [r["FBO Ozon SKU ID"] for r in rows] == ["888"]
