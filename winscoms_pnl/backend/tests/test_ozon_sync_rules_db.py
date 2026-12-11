"""Правила синхронизации Ozon (раздел 4 ТЗ): помесячный + дневной методы, режимы, 404/401, повторы, двойной счёт, хранение."""
from app.core.config import get_settings
import json
import uuid
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select, text

from app.core.crypto import encrypt
from app.db.session import set_rls_context
from app.integrations.errors import RateLimited
from app.integrations.ozon.client import DAY_ENDPOINT, MONTH_ENDPOINT, OzonClient, day_base, month_base
from app.integrations.ozon.mapper import normalize, realization_row
from app.jobs import ozon_policy
from app.jobs.periods import add_months, ozon_period, ozon_steps, today_msk
from app.jobs.sync_runner import process_next
from app.models import OzonLoadedDay, RawRecord, SellerAccount, SyncJob
from tests.conftest import needs_db, setup_org
from tests.test_multi_marketplace_db import block, item
from tests.test_sync_db import STEP, T0

pytestmark = needs_db
TODAY = today_msk(T0)


async def _no_sleep(_):
    return None


def row(n=1, amount=1000, qty=1):
    return {"rowNumber": n, "item": item(111, "ART"), "commission_ratio": 0.15, "seller_price_per_instance": 1000,
            "delivery_commission": block(amount=amount, commission=amount * 0.15, price_per_instance=1000, quantity=qty, total=amount * 0.85),
            "return_commission": block()}


class Server:
    """Имитация Ozon: монтирует ответы по методам; журналирует запросы."""

    def __init__(self, months=None, days=None, month_status=None, day_status=None):
        self.months, self.days = months or {}, days or {}
        self.month_status, self.day_status = month_status or {}, day_status or {}
        self.log: list[tuple[str, str]] = []

    def handler(self, req: httpx.Request):
        b = json.loads(req.content)
        if req.url.path == "/v2/finance/realization":
            key = f"{b['year']}-{b['month']:02d}"
            self.log.append(("month", key))
            st = self.month_status.get(key) or self.month_status.get("*", 200)
            if st != 200:
                return httpx.Response(st, json={"message": "x"})
            return httpx.Response(200, json={"result": {"header": {}, "rows": self.months.get(key, [])}})
        key = date(b["year"], b["month"], b["day"]).isoformat()
        self.log.append(("day", key))
        st = self.day_status.get(key) or self.day_status.get("*", 200)
        if st != 200:
            return httpx.Response(st, json={"message": "x"})
        return httpx.Response(200, json={"rows": self.days.get(key, [])})

    def client(self) -> OzonClient:
        return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), sleep=_no_sleep, api="legacy")


@pytest.fixture
async def org(admin, maker):
    tag = uuid.uuid4().hex[:6]
    o = await setup_org(admin, f"OZ-{tag}", [(f"oz-{tag}@example.com", "admin")])
    return o["id"]


async def new_job(maker, org, kind="initial") -> tuple[uuid.UUID, uuid.UUID]:
    p_from, p_to = ozon_period(TODAY)
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await db.execute(text("UPDATE sync_jobs SET status='cancelled' WHERE status IN ('queued','running')"))
        a = SellerAccount(organization_id=org, marketplace="ozon", name="oz", client_id="1",
                          encrypted_token=encrypt("secret-key-0123456789"), token_hint="6789")
        db.add(a)
        await db.flush()
        j = SyncJob(organization_id=org, seller_account_id=a.id, kind=kind, period_from=p_from, period_to=p_to)
        db.add(j)
        await db.commit()
        return a.id, j.id


async def run(maker, srv, start=T0, steps=80):
    now, clients = start, {"ozon": srv.client()}
    for _ in range(steps):
        if not await process_next(maker, clients, now=now):
            now += STEP
            if not await process_next(maker, clients, now=now):
                break
        now += STEP


async def state(maker, org, acc, job):
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        j, a = await db.get(SyncJob, job), await db.get(SellerAccount, acc)
        raw = (await db.execute(select(RawRecord.source_endpoint, RawRecord.source_id).where(RawRecord.seller_account_id == acc))).all()
        days = {d for d in (await db.execute(select(OzonLoadedDay.day).where(OzonLoadedDay.seller_account_id == acc))).scalars()}
    return j, a, raw, days


# ------------------------------- план шагов -------------------------------
def test_plan_first_load_is_3_months_then_30_days_update_is_3_days():
    p_from, p_to = ozon_period(date(2026, 11, 28))
    assert (p_from, p_to) == (date(2026, 8, 1), date(2026, 11, 27))
    first = ozon_steps(p_from, p_to, "initial")
    assert [s for s in first[:3]] == [("month", date(2026, 8, 1)), ("month", date(2026, 9, 1)), ("month", date(2026, 10, 1))]
    assert len(first) == 33 and first[3] == ("day", date(2026, 10, 29)) and first[-1] == ("day", date(2026, 11, 27))
    upd = ozon_steps(p_from, p_to, "daily")
    assert len(upd) == 6 and [d for _, d in upd[3:]] == [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27)]
    assert ozon_period(date(2026, 1, 15))[0] == date(2025, 10, 1)             # переход через год


# ------------------------------- сценарии синхронизации -------------------------------
async def test_first_load_requests_3_full_months_then_30_days_premium_accumulates_per_day(maker, org):
    acc, job = await new_job(maker, org)
    p_from, p_to = ozon_period(TODAY)
    d = p_to - timedelta(days=2)
    srv = Server(months={add_months(p_from, 0).strftime("%Y-%m"): [row(1)]}, days={d.isoformat(): [row(1, 500)]})
    await run(maker, srv)
    j, a, raw, days = await state(maker, org, acc, job)
    assert [m for m, _ in srv.log[:3]] == ["month"] * 3 and [k for _, k in srv.log[:3]] == [add_months(p_from, i).strftime("%Y-%m") for i in range(3)]
    assert len([1 for m, _ in srv.log if m == "day"]) == 30
    assert j.status == "succeeded" and j.mode == "premium" and a.ozon_mode == "premium" and a.ozon_mode_checked_at is not None
    assert len(days) == 30 and d in days                                      # дни накапливаются, пустые дни тоже отмечены
    assert any(e == DAY_ENDPOINT for e, _ in raw)


async def test_daily_403_switches_to_base_mode_and_keeps_monthly_data(maker, org):
    acc, job = await new_job(maker, org)
    p_from, _ = ozon_period(TODAY)
    srv = Server(months={add_months(p_from, 1).strftime("%Y-%m"): [row(1), row(2)]}, day_status={"*": 403})
    await run(maker, srv)
    j, a, raw, days = await state(maker, org, acc, job)
    assert len([1 for m, _ in srv.log if m == "day"]) == 1                    # одна проба дневного метода — и переключение
    assert j.status == "succeeded" and j.error_code is None and j.mode == "base" and a.ozon_mode == "base" and a.status == "active"
    assert [e for e, _ in raw] == [MONTH_ENDPOINT] * 2 and not days            # данные копятся помесячно


async def test_next_update_reprobes_premium_and_returns_to_premium(maker, org):
    acc, job = await new_job(maker, org)
    await run(maker, Server(day_status={"*": 403}))
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        p_from, p_to = ozon_period(TODAY)
        db.add(SyncJob(organization_id=org, seller_account_id=acc, kind="daily", period_from=p_from, period_to=p_to))
        await db.commit()
    srv = Server()
    await run(maker, srv, start=T0 + timedelta(days=1))
    _, a, _, days = await state(maker, org, acc, job)
    assert a.ozon_mode == "premium" and len(days) == 3                         # на обновлении — 3 дня дневным методом


async def test_404_does_not_overwrite_loaded_data(maker, org):
    acc, job = await new_job(maker, org)
    p_from, p_to = ozon_period(TODAY)
    mk = add_months(p_from, 2).strftime("%Y-%m")
    day = p_to - timedelta(days=1)
    await run(maker, Server(months={mk: [row(1), row(2)]}, days={day.isoformat(): [row(1)]}))
    before = (await state(maker, org, acc, job))[2]
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        db.add(SyncJob(organization_id=org, seller_account_id=acc, kind="daily", period_from=p_from, period_to=p_to))
        await db.commit()
    await run(maker, Server(month_status={"*": 404}, day_status={"*": 404}), start=T0 + timedelta(days=1))
    j, a, after, _ = await state(maker, org, acc, job)
    assert sorted(after) == sorted(before) and a.status == "active"           # 404 — не ошибка, данные на месте


async def test_401_is_fatal_with_clear_message_and_stops_account(maker, org):
    acc, job = await new_job(maker, org)
    srv = Server(month_status={"*": 401})
    await run(maker, srv)
    j, a, raw, _ = await state(maker, org, acc, job)
    assert j.status == "failed" and j.error_code == "auth_error" and "Client-Id" in j.error_message and "401" in j.error_message
    assert a.status == "auth_error" and len(srv.log) == 1 and not raw


async def test_rerun_is_idempotent_no_duplicates(maker, org):
    acc, job = await new_job(maker, org)
    p_from, p_to = ozon_period(TODAY)
    srv = Server(months={add_months(p_from, 0).strftime("%Y-%m"): [row(1), row(2)]}, days={(p_to).isoformat(): [row(1)]})
    await run(maker, srv)
    first = sorted((await state(maker, org, acc, job))[2])
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        db.add(SyncJob(organization_id=org, seller_account_id=acc, kind="daily", period_from=p_from, period_to=p_to))
        await db.commit()
    await run(maker, srv, start=T0 + timedelta(days=1))
    assert sorted((await state(maker, org, acc, job))[2]) == first


# ------------------------------- клиент: повторы -------------------------------
async def test_429_and_5xx_retry_up_to_4_attempts_with_growing_delay():
    delays, calls = [], []

    async def sleep(d):
        delays.append(d)

    def handler(req):
        calls.append(1)
        return httpx.Response(429 if len(calls) < 3 else 200, json={"result": {"rows": []}})

    c = OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=sleep, api="legacy")
    page = await c.fetch_page("k" * 20, date_from=date(2026, 8, 1), date_to=date(2026, 11, 27), cursor=0, limit=0, client_id="1", kind="initial")
    assert len(calls) == 3 and delays == [1.0, 2.0] and page.records == []

    calls.clear(); delays.clear()
    c2 = OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(503))), sleep=sleep, api="legacy")
    with pytest.raises(Exception) as ei:
        await c2.fetch_page("k" * 20, date_from=date(2026, 8, 1), date_to=date(2026, 11, 27), cursor=0, limit=0, client_id="1", kind="initial")
    assert len(calls) == 4 and delays == [1.0, 2.0, 4.0] and "503" in str(ei.value.message)


async def test_429_honours_retry_after():
    delays = []

    async def sleep(d):
        delays.append(d)

    seq = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={"rows": []})]
    c = OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: seq.pop(0))), sleep=sleep, api="legacy")
    await c.validate("k" * 20, client_id="1")
    assert delays == [7.0]


async def test_validate_accepts_monthly_404_and_works_without_premium():
    await OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404))), sleep=_no_sleep, api="legacy").validate("k" * 20, client_id="1")


# ------------------------------- двойной счёт и хранение -------------------------------
async def seed_raw(maker, org, acc, endpoint, source_id):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        db.add(RawRecord(organization_id=org, seller_account_id=acc, source_endpoint=endpoint, source_id=source_id, payload={}))
        await db.commit()


async def mark_days(maker, org, acc, days):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        for d in days:
            db.add(OzonLoadedDay(organization_id=org, seller_account_id=acc, day=d))
        await db.commit()


async def reconcile(maker, org, acc, today):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        await ozon_policy.reconcile(db, org, acc, today)
        await db.commit()


async def raw_of(maker, org, acc):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        return sorted((await db.execute(select(RawRecord.source_endpoint, RawRecord.source_id).where(RawRecord.seller_account_id == acc))).all())


async def test_month_fully_covered_by_daily_drops_monthly_rows(maker, org):
    acc, _ = await new_job(maker, org)
    today = date(2026, 11, 28)
    sep = date(2026, 9, 1)
    await seed_raw(maker, org, acc, MONTH_ENDPOINT, month_base(sep) + 1)
    await mark_days(maker, org, acc, [date(2026, 9, d) for d in range(1, 31)])
    await seed_raw(maker, org, acc, DAY_ENDPOINT, day_base(date(2026, 9, 5)) + 1)
    await reconcile(maker, org, acc, today)
    assert [e for e, _ in await raw_of(maker, org, acc)] == [DAY_ENDPOINT]      # остались дневные строки, месячных нет


async def test_partial_daily_month_keeps_monthly_and_drops_partial_days(maker, org):
    acc, _ = await new_job(maker, org)
    today = date(2026, 11, 28)
    await seed_raw(maker, org, acc, MONTH_ENDPOINT, month_base(date(2026, 10, 1)) + 1)
    await mark_days(maker, org, acc, [date(2026, 10, 29), date(2026, 10, 30), date(2026, 10, 31)])
    await seed_raw(maker, org, acc, DAY_ENDPOINT, day_base(date(2026, 10, 30)) + 1)
    await seed_raw(maker, org, acc, DAY_ENDPOINT, day_base(date(2026, 11, 3)) + 1)   # текущий месяц: месячного отчёта нет — дни остаются
    await reconcile(maker, org, acc, today)
    raw = await raw_of(maker, org, acc)
    assert (MONTH_ENDPOINT, month_base(date(2026, 10, 1)) + 1) in raw and (DAY_ENDPOINT, day_base(date(2026, 11, 3)) + 1) in raw
    assert all(i != day_base(date(2026, 10, 30)) + 1 for _, i in raw)           # одного и того же периода дважды нет


async def test_history_is_kept_by_default(maker, org):
    acc, _ = await new_job(maker, org)
    today = date(2026, 11, 28)
    rows = [(MONTH_ENDPOINT, month_base(date(2026, 7, 1)) + 1), (DAY_ENDPOINT, day_base(today - timedelta(days=91)) + 1)]
    for ep, sid in rows:
        await seed_raw(maker, org, acc, ep, sid)
    await reconcile(maker, org, acc, today)
    assert await raw_of(maker, org, acc) == sorted(rows)                       # старые строки не удаляются: историю нельзя терять


async def test_retention_deletes_old_monthly_and_old_daily_rows(maker, org, monkeypatch):
    monkeypatch.setattr(get_settings(), "ozon_keep_history", False)           # удаление включается явно
    acc, _ = await new_job(maker, org)
    today = date(2026, 11, 28)                                                   # окно: авг, сен, окт (+ ноябрь текущий)
    await seed_raw(maker, org, acc, MONTH_ENDPOINT, month_base(date(2026, 7, 1)) + 1)     # старше 3 полных месяцев
    await seed_raw(maker, org, acc, MONTH_ENDPOINT, month_base(date(2026, 8, 1)) + 1)     # граница — остаётся
    await seed_raw(maker, org, acc, DAY_ENDPOINT, day_base(today - timedelta(days=91)) + 1)   # старше 90 дней
    await seed_raw(maker, org, acc, DAY_ENDPOINT, day_base(today - timedelta(days=10)) + 1)
    await reconcile(maker, org, acc, today)
    assert await raw_of(maker, org, acc) == sorted([(MONTH_ENDPOINT, month_base(date(2026, 8, 1)) + 1), (DAY_ENDPOINT, day_base(today - timedelta(days=10)) + 1)])


# ------------------------------- нормализация -------------------------------
def test_monthly_row_is_dated_by_month_end_and_row_model_formats():
    r = {"_month": "2026-10", "rowNumber": 3, "commission_ratio": 0.155, "seller_price_per_instance": 999.5,
         "item": {"sku": 77, "offer_id": "A-1", "name": "Товар", "barcode": 4600000000011},
         "delivery_commission": block(amount=1000.456, quantity=2, commission=150, total=850), "return_commission": block(quantity=1)}
    n = normalize(r)
    assert n.entry_date == date(2026, 10, 31) and n.status == "ok"
    m = realization_row(r)
    assert (m["period"], m["type"], m["row_number"], m["sku"], m["article"], m["name"]) == ("2026-10", "month", 3, 77, "A-1", "Товар")
    assert m["barcode"] == "4600000000011" and isinstance(m["barcode"], str)
    assert m["seller_price"] == "999.50" and m["commission_share_pct"] == "15.50"
    assert m["delivery"]["amount"] == "1000.46" and m["delivery"]["quantity"] == 2 and m["return"]["quantity"] == 1
    assert realization_row({"_day": "2026-10-02", "rowNumber": 1})["type"] == "day"
