"""Несколько магазинов (WB + Ozon) в одной организации: синхронизация Ozon, сводка, себестоимость по маркетплейсам."""
import io
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import httpx
import pytest
from openpyxl import Workbook
from sqlalchemy import select, text

from app.core.crypto import encrypt
from app.db.session import set_rls_context
from app.integrations.ozon.client import OzonClient
from app.jobs.scheduler import enqueue_daily
from app.jobs.sync_runner import process_next
from app.models import FinancialTransaction, RawRecord, SellerAccount, SyncJob
from tests.conftest import needs_db, setup_org
from tests.test_sync_db import STEP, T0, FakeClient

pytestmark = needs_db
FIX = json.loads((Path(__file__).parent / "fixtures" / "wb_real_sample.json").read_text(encoding="utf-8"))
SALES = [r for r in FIX if r["sellerOperName"] == "Продажа"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
J1, J3, J11 = date(2026, 7, 1), date(2026, 7, 3), date(2026, 7, 11)
S1 = SALES[0]["nmId"]          # SKU Ozon намеренно совпадает с nmId WB: идентификаторы разных маркетплейсов не должны смешиваться
S2 = 987654321


class WbFake(FakeClient):
    source_endpoint = "wb:sales-reports/detailed"


def block(**o):
    b = dict(amount=0, bonus=0, commission=0, compensation=0, price_per_instance=0, quantity=0, standard_fee=0,
             bank_coinvestment=0, stars=0, pick_up_point_coinvestment=0, total=0)
    return {**b, **o}


def item(sku, offer):
    return {"barcode": f"46{sku}", "name": f"Товар {offer}", "offer_id": offer, "sku": sku}


def ozon_rows(day: int, version: int = 1) -> list[dict]:
    if day == 1:
        r1 = {"rowNumber": 1, "item": item(S1, "OZ-1"), "commission_ratio": 0.15, "seller_price_per_instance": 1000,
              "delivery_commission": block(amount=3000, commission=450, price_per_instance=1000, quantity=3, total=2550),
              "return_commission": block(amount=1000, commission=150, price_per_instance=1000, quantity=1, total=850)}
        r2 = {"rowNumber": 2, "item": item(S2, "OZ-2"), "commission_ratio": 0.15, "seller_price_per_instance": 300,
              "delivery_commission": block(amount=600, commission=90, price_per_instance=300, quantity=2, total=510),
              "return_commission": block()}
        if version == 2:                                   # Ozon уточнил день: изменилась комиссия, вторая строка исчезла
            r1["delivery_commission"]["commission"] = 480
            return [r1]
        return [r1, r2]
    if day == 3:
        return [{"rowNumber": 1, "item": item(S1, "OZ-1"), "commission_ratio": 0.15, "seller_price_per_instance": 1000,
                 "delivery_commission": block(amount=1000, commission=150, price_per_instance=1000, quantity=1, total=850),
                 "return_commission": block()}]
    return []


def ozon_client(version: int = 1, fail_status: int | None = None) -> OzonClient:
    def handler(req: httpx.Request):
        if fail_status:
            return httpx.Response(fail_status, json={"code": 5, "message": "not found", "details": []})
        body = json.loads(req.content)
        if req.url.path == "/v2/finance/realization":          # помесячный отчёт в этих тестах «ещё не сформирован»
            return httpx.Response(404, json={"message": "report not found"})
        return httpx.Response(200, json={"rows": ozon_rows(body["day"], version)})

    return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), api="legacy")


async def run_jobs(maker, clients, steps=40, start=None):
    now = start or T0
    for _ in range(steps):
        if not await process_next(maker, clients, now=now):
            now += STEP
            if not await process_next(maker, clients, now=now):
                break
        now += STEP


async def add_account(maker, org_id, marketplace, *, period, client_id=None, name=None) -> tuple[uuid.UUID, uuid.UUID]:
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE sync_jobs SET status='cancelled' WHERE status IN ('queued','running')"))
        a = SellerAccount(organization_id=org_id, marketplace=marketplace, name=name or marketplace, client_id=client_id,
                          encrypted_token=encrypt("secret-key-0123456789"), token_hint="6789")
        db.add(a)
        await db.flush()
        # Ozon: задание-обновление = 3 помесячных шага + 3 дня до period_to; WB: обычная загрузка
        j = SyncJob(organization_id=org_id, seller_account_id=a.id, kind="manual" if marketplace == "ozon" else "initial", period_from=period[0], period_to=period[1])
        db.add(j)
        await db.commit()
        return a.id, j.id


@pytest.fixture(autouse=True)
def _long_retention(monkeypatch):
    """Данные тестов — июль 2026; правило хранения (90 дней) проверяется отдельно в test_ozon_sync_rules."""
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "ozon_daily_retention_days", 100_000)


@pytest.fixture
async def world(admin, login_as, maker):
    tag = uuid.uuid4().hex[:6]
    org = await setup_org(admin, f"MM-{tag}", [(f"adm-{tag}@example.com", "admin"), (f"vw-{tag}@example.com", "viewer")])
    other = await setup_org(admin, f"OT-{tag}", [(f"ot-{tag}@example.com", "admin")])
    return {"org": org, "other": other, "adm": await login_as(f"adm-{tag}@example.com"), "vw": await login_as(f"vw-{tag}@example.com"),
            "ot": await login_as(f"ot-{tag}@example.com")}


def u(w, path, org="org"):
    return f"/api/v1/orgs/{w[org]['id']}{path}"


# ------------------------------- синхронизация Ozon -------------------------------
async def test_ozon_sync_walks_days_empty_day_is_not_the_end(maker, world):
    org = world["org"]["id"]
    acc, job = await add_account(maker, org, "ozon", period=(J1, J3), client_id="12345")
    await run_jobs(maker, {"wildberries": WbFake([]), "ozon": ozon_client()})
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        j = await db.get(SyncJob, job)
        n_raw = len((await db.execute(select(RawRecord).where(RawRecord.seller_account_id == acc))).scalars().all())
        n_tx = len((await db.execute(select(FinancialTransaction).where(FinancialTransaction.seller_account_id == acc))).scalars().all())
        marketplaces = set((await db.execute(select(FinancialTransaction.marketplace).where(FinancialTransaction.seller_account_id == acc))).scalars())
    assert j.status == "succeeded" and j.pages_fetched == 6 and j.cursor_rrd_id == 6     # 3 месяца (404) + 3 дня; день 2 пустой, но обход продолжился
    assert (j.records_fetched, j.records_saved, n_raw, n_tx) == (3, 3, 3, 3) and marketplaces == {"ozon"}


async def test_ozon_rate_interval_is_per_marketplace(maker, world):
    org = world["org"]["id"]
    await add_account(maker, org, "ozon", period=(J1, J3), client_id="1")
    clients = {"wildberries": WbFake([]), "ozon": ozon_client()}
    assert await process_next(maker, clients, now=T0) is True
    assert await process_next(maker, clients, now=T0 + timedelta(milliseconds=100)) is False      # пауза Ozon (0,4 с) ещё не прошла
    assert await process_next(maker, clients, now=T0 + timedelta(seconds=1)) is True


async def test_resync_replaces_day_updated_by_ozon_without_duplicates(maker, world):
    org = world["org"]["id"]
    acc, _ = await add_account(maker, org, "ozon", period=(J1, J1), client_id="1")
    await run_jobs(maker, {"ozon": ozon_client(1)})
    async with maker() as db:                                       # второй проход по тому же дню: данные уточнены
        await set_rls_context(db, platform_admin=True)
        db.add(SyncJob(organization_id=org, seller_account_id=acc, kind="daily", period_from=J1, period_to=J1))
        await db.commit()
    await run_jobs(maker, {"ozon": ozon_client(2)}, start=T0 + timedelta(hours=1))
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        raw = (await db.execute(select(RawRecord.payload).where(RawRecord.seller_account_id == acc))).scalars().all()
        commission = (await db.execute(text("SELECT sum(amount) FROM financial_entries WHERE seller_account_id=:a AND line_type='commission_gross'"), {"a": acc})).scalar_one()
    assert len(raw) == 1                                             # исчезнувшая строка удалена, дублей нет
    assert D(commission) == D("330")                                 # 480 − 150: новая комиссия, старая не осталась


async def test_ozon_error_statuses_are_reported(maker, world):
    org = world["org"]["id"]
    acc, job = await add_account(maker, org, "ozon", period=(J1, J1), client_id="1")
    await process_next(maker, {"ozon": ozon_client(fail_status=403)}, now=T0)
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        j, a = await db.get(SyncJob, job), await db.get(SellerAccount, acc)
    assert j.status == "failed" and j.error_code == "auth_error" and "403" in j.error_message
    assert a.status == "auth_error"


# ------------------------------- подключение магазинов (API) -------------------------------
async def test_account_api_for_ozon_requires_client_id_and_hides_secrets(world, maker):
    c, h = world["adm"]
    base = u(world, "/seller-accounts")
    assert (await c.post(base, headers=h, json={"marketplace": "ozon", "name": "OZ", "token": "k" * 30})).status_code == 422
    assert (await c.post(base, headers=h, json={"marketplace": "ozon", "name": "OZ", "token": "k" * 30, "client_id": "bad id!"})).status_code == 422
    r = await c.post(base, headers=h, json={"marketplace": "ozon", "name": "Ozon магазин", "token": "OZON-API-KEY-0123456789", "client_id": "98765"})
    assert r.status_code == 201
    body = r.json()
    assert body["marketplace"] == "ozon" and body["client_id"] == "98765" and body["token_hint"] == "6789"
    assert "OZON-API-KEY" not in r.text
    w = await c.post(base, headers=h, json={"marketplace": "wildberries", "name": "WB", "token": "w" * 30, "client_id": "ignored"})
    assert w.json()["client_id"] is None                               # у WB Client-Id не хранится
    listing = (await c.get(base)).json()
    assert {a["marketplace"] for a in listing} == {"ozon", "wildberries"}      # один пользователь видит магазины обоих маркетплейсов


async def test_ozon_sync_window_is_three_full_months_to_yesterday(world):
    c, h = world["adm"]
    acc = (await c.post(u(world, "/seller-accounts"), headers=h, json={"marketplace": "ozon", "name": "OZ", "token": "k" * 30, "client_id": "1"})).json()
    job = (await c.get(u(world, f"/seller-accounts/{acc['id']}/sync-jobs"))).json()[0]           # создано автоимпортом при добавлении ключа
    d1, d2 = date.fromisoformat(job["period_from"]), date.fromisoformat(job["period_to"])
    today = datetime.now(timezone(timedelta(hours=3))).date()
    assert d1.day == 1 and d2 == today - timedelta(days=1)                                  # months игнорируется, сегодня не берём
    assert (today.year * 12 + today.month) - (d1.year * 12 + d1.month) == 3                  # последние 3 полных месяца


async def test_validate_uses_marketplace_client_and_client_id(world):
    from app.integrations.registry import get_clients
    calls = []

    class Fake:
        async def validate(self, token, *, client_id=None):
            calls.append((token, client_id))

    app = world["adm"][0]._transport.app
    app.dependency_overrides[get_clients] = lambda: {"wildberries": Fake(), "ozon": Fake()}
    try:
        c, h = world["adm"]
        acc = (await c.post(u(world, "/seller-accounts"), headers=h, json={"marketplace": "ozon", "name": "OZ", "token": "ozon-key-0123456789", "client_id": "555"})).json()
        r = await c.post(u(world, f"/seller-accounts/{acc['id']}/validate"), headers=h)
        assert r.json()["valid"] is True and calls == [("ozon-key-0123456789", "555")] * 2      # при сохранении и при ручной проверке
    finally:
        app.dependency_overrides.pop(get_clients, None)


# ------------------------------- сводка по всем магазинам -------------------------------
async def seed_both(maker, world):
    org = world["org"]["id"]
    wb, _ = await add_account(maker, org, "wildberries", period=(J1, J11), name="WB магазин")
    await run_jobs(maker, {"wildberries": WbFake([FIX, []]), "ozon": ozon_client()})
    oz, _ = await add_account(maker, org, "ozon", period=(J1, J3), client_id="777", name="Ozon магазин")
    await run_jobs(maker, {"wildberries": WbFake([]), "ozon": ozon_client()}, start=T0 + timedelta(days=1))
    c, h = world["adm"]
    assert (await c.put(u(world, "/settings"), headers=h, json={"tax_regime": "usn_income"})).status_code == 200
    return wb, oz


def xlsx(rows) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["subjectName", "nmId", "vendorCode", "costPerUnit", "validFrom", "marketplace"])
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def overview(world, **q):
    c, _ = world["adm"]
    return await c.get(u(world, "/reports/overview"), params={"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "month", **q})


def metric(ov, mp, key, where="metrics"):
    block = ov["total"] if mp == "total" else next(m for m in ov["marketplaces"] if m["marketplace"] == mp)
    return block[where][key]


async def test_overview_aggregates_all_stores_and_matches_pnl(maker, world):
    await seed_both(maker, world)
    r = await overview(world)
    assert r.status_code == 200
    ov = r.json()
    assert [m["marketplace"] for m in ov["marketplaces"]] == ["wildberries", "ozon"] and ov["has_any_data"] is True

    # Ozon: выручка = реализация − возвраты = (3000+600+1000) − 1000; комиссия = (450−150)+90+150
    oz = lambda k: metric(ov, "ozon", k)
    assert D(oz("revenue")["value"]) == D("3600.00") and D(oz("commission")["value"]) == D("540.00")
    assert D(oz("units_sold")["value"]) == 6 and D(oz("units_returned")["value"]) == 1
    assert D(oz("return_rate_pct")["value"]) == D("16.67") and D(oz("avg_price")["value"]) == D("720.00")      # 3600 / (6−1)
    assert D(oz("payout")["value"]) == D("2550") - D("850") + D("510") + D("850")                                 # справка: Σ total реализации − возвратов

    # логистики Ozon в методе API нет → «нет данных», а не 0
    assert oz("logistics")["value"] is None and oz("logistics")["status"] == "missing" and "логистик" in oz("logistics")["notes"][0].lower()

    # WB в сводке = WB в P&L (одна и та же логика движка)
    c, _ = world["adm"]
    pnl = (await c.get(u(world, "/reports/pnl"), params={"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total", "marketplace": "wildberries"})).json()
    line = lambda lid: next(l for l in pnl["lines"] if l["id"] == lid)["values"]["total"]["value"]
    assert metric(ov, "wildberries", "revenue")["value"] == line("net_revenue")
    assert metric(ov, "wildberries", "logistics")["value"] == line("logistics")

    # итог = сумма по магазинам; логистика итога — только известная часть, с пометкой
    tot = lambda k: metric(ov, "total", k)
    assert D(tot("revenue")["value"]) == D(metric(ov, "wildberries", "revenue")["value"]) + D("3600.00")
    assert tot("logistics")["value"] == metric(ov, "wildberries", "logistics")["value"]
    assert tot("logistics")["status"] == "incomplete" and any("Ozon" in n for n in tot("logistics")["notes"])


async def test_profit_needs_costs_per_marketplace_and_ids_do_not_collide(maker, world):
    await seed_both(maker, world)
    ov = (await overview(world)).json()
    for mp in ("wildberries", "ozon", "total"):
        assert metric(ov, mp, "profit")["value"] is None and metric(ov, mp, "profit")["status"] == "blocked"      # себестоимости нет
        assert metric(ov, mp, "profit")["preliminary"] is not None
    c, h = world["adm"]
    wb_nm = sorted({r["nmId"] for r in SALES})
    rows = [(None, nm, None, "1000", "2026-01-01", None) for nm in wb_nm]
    rows += [(None, S1, "OZ-1", "200", "2026-01-01", "ozon"), (None, S2, "OZ-2", "100", "2026-01-01", "ozon")]   # S1 совпадает с nmId WB
    up = await c.post(u(world, "/costs/import"), headers=h, files={"file": ("c.xlsx", xlsx(rows), XLSX)})
    assert up.status_code == 200 and up.json()["imported"] == len(wb_nm) + 2
    ov = (await overview(world)).json()
    # Ozon: чистые штуки по S1: (3−1) + 1 = 3 по 200 и S2: 2 по 100 → 800; прибыль = 3600 − 540 − 800
    assert D(metric(ov, "ozon", "cogs")["value"]) == D("800.00")
    assert D(metric(ov, "ozon", "profit")["value"]) == D("2260.00")
    assert metric(ov, "ozon", "profit")["status"] == "incomplete" and any("Ozon" in n for n in metric(ov, "ozon", "profit")["notes"])
    assert metric(ov, "wildberries", "profit")["value"] is not None
    assert D(metric(ov, "total", "profit")["value"]) == D(metric(ov, "wildberries", "profit")["value"]) + D("2260.00")
    assert D(metric(ov, "wildberries", "cogs")["value"]) == D(1000) * sum(r["quantity"] for r in SALES)      # WB по 1000, не по 200


async def test_overview_series_previous_period_and_validation(maker, world):
    await seed_both(maker, world)
    ov = (await overview(world, granularity="day", date_to="2026-07-05")).json()
    assert ov["periods"] == ["2026-07-01", "2026-07-02", "2026-07-03", "2026-07-04", "2026-07-05"]
    oz_series = next(m for m in ov["marketplaces"] if m["marketplace"] == "ozon")["series"]
    assert D(oz_series["2026-07-01"]["revenue"]["value"]) == D("2600.00") and D(oz_series["2026-07-03"]["revenue"]["value"]) == D("1000.00")
    assert oz_series["2026-07-04"]["revenue"]["status"] == "missing"                   # день без импорта — «нет данных», не 0
    assert ov["previous_from"] == "2026-06-26" and ov["previous_to"] == "2026-06-30"
    assert metric(ov, "total", "revenue", "previous")["status"] == "missing"          # в предыдущем периоде данных нет
    assert (await overview(world, date_from="2026-07-31", date_to="2026-07-01")).status_code == 422


async def test_overview_requires_settings_and_accounts_and_is_tenant_isolated(maker, world):
    c, h = world["adm"]
    assert (await overview(world)).status_code == 409                                  # нет политики/магазинов
    await c.put(u(world, "/settings"), headers=h, json={"tax_regime": "usn_income"})
    assert "Нет подключённых" in (await overview(world)).text
    await seed_both(maker, world)
    oc, _ = world["ot"]
    assert (await oc.get(u(world, "/reports/overview"), params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).status_code == 404
    vc, _ = world["vw"]
    assert (await vc.get(u(world, "/reports/overview"), params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).status_code == 200
    # другая организация не видит чужие магазины и данные в своей сводке
    oh = world["ot"][1]
    await oc.put(u(world, "/settings", "other"), headers=oh, json={"tax_regime": "usn_income"})
    assert (await oc.get(u(world, "/reports/overview", "other"), params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).status_code == 409


async def test_pnl_for_all_stores_flags_ozon_gaps_and_supports_marketplace_filter(maker, world):
    await seed_both(maker, world)
    c, _ = world["adm"]
    q = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"}
    allm = (await c.get(u(world, "/reports/pnl"), params=q)).json()
    line = lambda rep, lid: next(l for l in rep["lines"] if l["id"] == lid)["values"]["total"]
    assert line(allm, "logistics")["status"] == "incomplete" and any("Ozon" in n for n in line(allm, "storage")["notes"])
    assert D(line(allm, "returns")["value"]) == D("1000.00")                            # возвраты Ozon попали в строку «Возвраты»
    wb_only = (await c.get(u(world, "/reports/pnl"), params={**q, "marketplace": "wildberries"})).json()
    assert line(wb_only, "storage")["status"] == "ok" and D(line(wb_only, "returns")["value"]) == 0
    assert (await c.get(u(world, "/reports/pnl"), params={**q, "marketplace": "amazon"})).status_code == 422


# ------------------------------- ежедневный планировщик -------------------------------
async def test_daily_scheduler_creates_one_job_per_account_per_day(maker, world):
    org = world["org"]["id"]
    wb, wb_job = await add_account(maker, org, "wildberries", period=(J1, J11))
    oz, oz_job = await add_account(maker, org, "ozon", period=(J1, J3), client_id="1")
    async with maker() as db:                                  # заканчиваем стартовые задания
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE sync_jobs SET status='succeeded', kind='initial' WHERE id = ANY(:ids)"), {"ids": [wb_job, oz_job]})
        await db.commit()
    msk = timezone(timedelta(hours=3))
    early = datetime(2026, 10, 20, 3, 0, tzinfo=msk)           # раньше 06:00 МСК
    assert await enqueue_daily(maker, early) == 0
    now = datetime(2026, 10, 20, 7, 0, tzinfo=msk)
    created = await enqueue_daily(maker, now)
    assert created >= 2
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        jobs = {j.seller_account_id: j for j in (await db.execute(select(SyncJob).where(SyncJob.kind == "daily", SyncJob.seller_account_id.in_([wb, oz])))).scalars()}
    assert jobs[wb].period_to == date(2026, 10, 20) and (jobs[wb].period_to - jobs[wb].period_from).days == 7
    assert jobs[oz].period_to == date(2026, 10, 19) and jobs[oz].period_from == date(2026, 7, 1)      # Ozon: 3 полных месяца, до вчера
    assert await enqueue_daily(maker, now + timedelta(hours=1)) == 0           # в тот же день повторно не создаёт


async def test_pnl_api_returns_separate_structures_per_marketplace(maker, world):
    await seed_both(maker, world)
    c, _ = world["adm"]
    base = {"date_from": "2026-07-01", "date_to": "2026-07-31", "granularity": "total"}
    ids = {}
    for mp in ("wildberries", "ozon"):
        r = await c.get(u(world, "/reports/pnl"), params={**base, "marketplace": mp})
        assert r.status_code == 200
        ids[mp] = {ln["id"] for ln in r.json()["lines"]}
    assert "acquiring" in ids["wildberries"] and "acquiring" not in ids["ozon"]
    assert "ozon_bonus" in ids["ozon"] and "ozon_bonus" not in ids["wildberries"]
    d = await c.get(u(world, "/reports/pnl/drilldown"), params={**base, "line": "ozon_bonus", "marketplace": "ozon"})
    assert d.status_code == 200
