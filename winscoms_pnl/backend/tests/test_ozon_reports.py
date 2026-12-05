"""Ozon: новая цепочка отчётов реализации (list → number/create → report/info → XLSX), с Premium и без него.

Ответы Ozon имитируются; раскладка XLSX — синтетическая (образец настоящего файла к задаче не прилагался)."""
import io
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import httpx
import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from app.db.session import set_rls_context
from app.integrations.errors import AuthError, BadRequest, ParseError, TemporaryError
from app.integrations.ozon.client import DAY_ENDPOINT, MONTH_ENDPOINT, OzonClient
from app.integrations.ozon.mapper import normalize
from app.integrations.ozon.xlsx import parse_realization_xlsx
from app.jobs.periods import add_months, ozon_period, today_msk
from app.models import FinancialTransaction, OzonLoadedDay, RawRecord
from tests.conftest import needs_db
from tests.test_ozon_sync_rules_db import TODAY, new_job, org, run, state
from tests.test_sync_db import T0  # noqa: F401  (org — фикстура)

KEY = "secret-key-0123456789"
HEAD = ["№", "SKU", "Артикул", "Название товара", "Штрихкод", "Цена продавца", "Доля комиссии"]
FIELDS = ["Сумма", "Бонус", "Комиссия", "Компенсация", "Цена за единицу", "Количество", "Стандартная комиссия",
          "Соинвестирование банка", "Баллы", "Соинвестирование ПВЗ", "Итого"]


def line(n, sku=111, offer="ART-1", amount=3000, qty=3, comm=450, ret_amount=1000, ret_qty=1, ret_comm=150):
    d = [amount, 0, comm, 0, amount / qty, qty, comm, 0, 0, 0, amount - comm]
    r = [ret_amount, 0, ret_comm, 0, ret_amount / max(ret_qty, 1), ret_qty, 0, 0, 0, 0, ret_amount - ret_comm]
    return [n, sku, offer, f"Товар {offer}", f"46{sku}", 1000, "15%"] + d + r


def xlsx(rows, layout="flat") -> bytes:
    wb = Workbook()
    ws = wb.active
    if layout == "flat":
        ws.append(HEAD + [f"Доставка: {f}" for f in FIELDS] + [f"Возврат: {f}" for f in FIELDS])
    else:                                                             # группа над названием поля
        ws.append(["Отчёт о реализации", None])
        ws.append([None] * len(HEAD) + ["Доставка"] + [None] * (len(FIELDS) - 1) + ["Возврат"] + [None] * (len(FIELDS) - 1))
        ws.append(HEAD + FIELDS + FIELDS)
    for r in rows:
        ws.append(r)
    ws.append([None, None, None, "Итого", None, None, None, 99999])    # подвал файла — строка без товара
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------- разбор XLSX -------------------------------
@pytest.mark.parametrize("layout", ["flat", "grouped"])
def test_xlsx_rows_become_legacy_model_and_normalize_ok(layout):
    rows = parse_realization_xlsx(xlsx([line(1), line(2, 222, "ART-2", amount=500, qty=1, comm=75, ret_amount=0, ret_qty=0, ret_comm=0)], layout))
    assert len(rows) == 2                                                    # подвал «Итого» пропущен
    r = rows[0]
    assert r["rowNumber"] == 1 and r["item"] == {"sku": 111, "offer_id": "ART-1", "name": "Товар ART-1", "barcode": "46111"}
    assert r["commission_ratio"] == 0.15 and r["delivery_commission"]["amount"] == 3000 and r["delivery_commission"]["quantity"] == 3
    assert r["return_commission"]["quantity"] == 1 and r["delivery_commission"]["standard_fee"] == 450
    n = normalize({"_month": "2026-10", **r})
    assert n.status == "ok" and n.entry_date == date(2026, 10, 31) and n.vendor_code == "ART-1" and n.quantity == 2
    assert {e.line_type: e.amount for e in n.entries}["sale_revenue"] == D("3000")


def test_xlsx_tolerates_text_numbers_and_column_order():
    wb = Workbook()
    ws = wb.active
    ws.append(["Возврат Количество", "Доставка Количество", "Доставка Комиссия", "Доставка Сумма", "артикул", "SKU"])
    ws.append([None, 2, "1 234,50", "10 000,00", "A-9", "77"])
    buf = io.BytesIO(); wb.save(buf)
    r = parse_realization_xlsx(buf.getvalue(), start_row=10)[0]
    assert r["rowNumber"] == 11 and r["item"]["sku"] == 77 and r["delivery_commission"] == {"amount": 10000, "commission": 1234.5, "quantity": 2}


def test_xlsx_missing_columns_or_garbage_is_clear_parse_error_not_silent_zeros():
    wb = Workbook(); ws = wb.active
    ws.append(["Артикул", "Новая колонка"]); ws.append(["A", 1])
    buf = io.BytesIO(); wb.save(buf)
    with pytest.raises(ParseError) as e:
        parse_realization_xlsx(buf.getvalue())
    assert "Доставка" in e.value.message and "Новая колонка" in e.value.message          # видно, какие заголовки пришли
    with pytest.raises(ParseError):
        parse_realization_xlsx(b"not an xlsx")


REAL_HEAD = ("report_number report_from report_to row_number commission_ratio seller_price_per_instance item_sku item_barcode item_name item_offer_id item_article "
             "delivery_commission_amount delivery_commission_bank_coinvestment delivery_commission_bonus delivery_commission_commission "
             "delivery_commission_compensation delivery_commission_pick_up_point_coinvestment delivery_commission_price_per_instance delivery_commission_quantity "
             "delivery_commission_standard_fee delivery_commission_stars delivery_commission_total return_commission_amount return_commission_bank_coinvestment "
             "return_commission_bonus return_commission_commission return_commission_compensation return_commission_pick_up_point_coinvestment "
             "return_commission_price_per_instance return_commission_quantity return_commission_standard_fee return_commission_stars return_commission_total").split()
REAL_ROW = dict(report_number="R-1", report_from="2026-11-01", report_to="2026-11-30", row_number=1, commission_ratio=0.15, seller_price_per_instance=1000,
                item_sku=111, item_barcode="4600000000011", item_name="Товар", item_offer_id="A-1", item_article="ART-1",
                delivery_commission_amount=3000, delivery_commission_commission=450, delivery_commission_quantity=3, delivery_commission_standard_fee=450,
                delivery_commission_total=2550, return_commission_amount=1000, return_commission_commission=150, return_commission_quantity=1)


def table(head, row) -> bytes:
    wb = Workbook(); ws = wb.active
    ws.append(head); ws.append([row.get(h) for h in head])
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


def test_real_report_columns_are_recognized_and_normalize_ok():
    r = parse_realization_xlsx(table(REAL_HEAD, REAL_ROW))[0]
    assert r["item"] == {"sku": 111, "offer_id": "A-1", "name": "Товар", "barcode": "4600000000011"} and r["commission_ratio"] == 0.15
    assert r["delivery_commission"] == {"amount": 3000, "commission": 450, "quantity": 3, "standard_fee": 450, "total": 2550}
    assert r["return_commission"] == {"amount": 1000, "commission": 150, "quantity": 1} and "report_number" not in r
    n = normalize({"_month": "2026-11", **r})
    assert n.status == "ok" and n.quantity == 2 and {e.line_type: e.amount for e in n.entries}["sale_revenue"] == D("3000")
    assert parse_realization_xlsx(table(REAL_HEAD, {**REAL_ROW, "item_offer_id": None}))[0]["item"]["offer_id"] == "ART-1"      # артикул из item_article


def test_marketplace_may_add_remove_and_reorder_columns():
    head = list(reversed(REAL_HEAD))                                                              # другой порядок
    head = [h for h in head if h not in ("delivery_commission_stars", "return_commission_total", "item_barcode", "report_number")]   # часть колонок убрана
    head += ["delivery_commission_new_fee", "return_commission_penalty", "brand"]                  # и добавлены новые
    r = parse_realization_xlsx(table(head, {**REAL_ROW, "delivery_commission_new_fee": 12.5, "return_commission_penalty": "3,5", "brand": "Acme"}))[0]
    assert r["delivery_commission"]["amount"] == 3000 and r["delivery_commission"]["new_fee"] == 12.5 and r["return_commission"]["penalty"] == 3.5
    assert r["brand"] == "Acme" and r["item"]["barcode"] is None
    assert normalize({"_month": "2026-11", **r}).status == "ok"                                    # новые колонки загрузке не мешают
    broken = [h for h in REAL_HEAD if h != "delivery_commission_commission"]
    with pytest.raises(ParseError) as e:                                                           # пропала обязательная колонка — громко, не нулями
        parse_realization_xlsx(table(broken, REAL_ROW))
    assert "delivery_commission_amount" in e.value.message


# ------------------------------- имитация Ozon -------------------------------
class Ozon:
    """premium: суточные отчёты есть; basic: 'forbidden' — 403 на суточный список, 'periodic' — вместо суточного приходит месячный, 'empty'."""

    def __init__(self, premium=True, basic="forbidden", months=None, days=None, processing=0, status="success", report_type="FINANCE_REALIZATION_NUMBER",
                 expires=None, file_url=None, list_status=None):
        self.premium, self.basic = premium, basic
        self.months, self.days = months or {}, days or {}
        self.processing, self.status, self.report_type, self.expires = processing, status, report_type, expires
        self.file_url, self.list_status = file_url, list_status
        self.log: list[tuple[str, dict]] = []
        self.file_headers: list[dict] = []
        self.polls: dict[str, int] = {}

    def handler(self, req: httpx.Request):
        p = req.url.path
        if req.url.host != "api-seller.ozon.ru":                                  # скачивание файла
            self.file_headers.append(dict(req.headers))
            self.log.append(("file", {"url": str(req.url)}))
            return httpx.Response(200, content=self.files[req.url.path])
        b = json.loads(req.content)
        self.log.append((p.rsplit("/", 1)[-1], b))
        assert req.headers["Client-Id"] and req.headers["Api-Key"] == KEY
        if p.endswith("/realization/list"):
            if self.list_status:
                return httpx.Response(self.list_status, json={"message": "x"})
            d1, d2 = date.fromisoformat(b["from"]), date.fromisoformat(b["to"])
            assert (d2 - d1).days <= 30                                           # максимум 31 день
            out = []
            if d1 == d2:
                if not self.premium:
                    if self.basic == "forbidden":
                        return httpx.Response(403, json={"message": "premium required"})
                    if self.basic == "periodic":
                        out = [{"number": f"M-{d1:%Y-%m}", "from": d1.replace(day=1).isoformat(), "to": d1.replace(day=28).isoformat()}]
                elif d1.isoformat() in self.days:
                    out = [{"number": f"D-{d1.isoformat()}", "from": b["from"], "to": b["to"]}]
            else:
                key = f"{d1:%Y-%m}"
                if key in self.months:
                    out.append({"number": f"M-{key}", "from": d1.isoformat(), "to": d2.isoformat()})
                if self.premium:
                    out += [{"number": f"D-{k}", "from": k, "to": k} for k in self.days if d1 <= date.fromisoformat(k) <= d2]
            return httpx.Response(200, json={"reports": out})
        if p.endswith("/number/create"):
            return httpx.Response(200, json={"code": "code-" + b["number"]})
        if p.endswith("/report/info"):
            number = b["code"][5:]
            self.polls[number] = self.polls.get(number, 0) + 1
            st = "processing" if self.polls[number] <= self.processing else self.status
            url = self.file_url or f"https://files.ozon-cdn.example/{number}.xlsx"
            res = {"code": b["code"], "report_type": self.report_type, "status": st, "file": url if st == "success" else "",
                   "error": "E42" if st == "failed" else "", "expires_at": self.expires}
            self.files = getattr(self, "files", {})
            key = number[2:]
            rows = self.months.get(key) if number.startswith("M-") else self.days.get(key)
            self.files[f"/{number}.xlsx"] = xlsx(rows or [])
            return httpx.Response(200, json={"result": res})
        raise AssertionError(p)

    def client(self, sleeps=None) -> OzonClient:
        async def sleep(d):
            if sleeps is not None:
                sleeps.append(d)
        return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), sleep=sleep, api="new")

    def calls(self, name):
        return [b for n, b in self.log if n == name]


def fp(c, cursor, kind="initial", today=date(2026, 11, 28)):
    p_from, p_to = ozon_period(today)
    return c.fetch_page(KEY, date_from=p_from, date_to=p_to, cursor=cursor, limit=0, client_id="1", kind=kind)


# ------------------------------- клиент: цепочка и контракты -------------------------------
async def test_month_step_runs_three_method_chain_in_order_and_downloads_without_api_key():
    srv = Ozon(months={"2026-08": [line(1), line(2, 222, "ART-2")]})
    page = await fp(srv.client(), 0)
    assert [n for n, _ in srv.log] == ["list", "create", "info", "file"]
    assert srv.calls("list") == [{"from": "2026-08-01", "to": "2026-08-31"}]
    assert srv.calls("create") == [{"number": "M-2026-08"}] and srv.calls("info") == [{"code": "code-M-2026-08"}]
    h = {k.lower() for k in srv.file_headers[0]}
    assert "api-key" not in h and "client-id" not in h                       # ключи уходят только в Ozon API, не на файловый хост
    assert [r["_month"] for r in page.records] == ["2026-08"] * 2 and page.source_endpoint == MONTH_ENDPOINT and page.replace_range
    assert page.records[0]["delivery_commission"]["amount"] == 3000 and not page.done and page.next_cursor == 1


async def test_polling_waits_until_report_is_ready_and_gives_up_with_retryable_error():
    sleeps: list[float] = []
    srv = Ozon(months={"2026-08": [line(1)]}, processing=3)
    page = await fp(srv.client(sleeps), 0)
    assert len(srv.calls("info")) == 4 and len(page.records) == 1 and sleeps.count(2.0) == 3       # 3 раза «формируется», интервал опроса 2 с
    srv2 = Ozon(months={"2026-08": [line(1)]}, processing=999)
    with pytest.raises(TemporaryError) as e:
        await fp(srv2.client(), 0)
    assert len(srv2.calls("info")) == 15 and "формируется" in e.value.message                      # повторится на следующем шаге воркера


async def test_failed_wrong_type_expired_and_unsafe_links_are_handled():
    with pytest.raises(TemporaryError) as e:
        await fp(Ozon(months={"2026-08": [line(1)]}, status="failed").client(), 0)
    assert "E42" in e.value.message
    with pytest.raises(BadRequest):
        await fp(Ozon(months={"2026-08": [line(1)]}, report_type="SELLER_RETURNS").client(), 0)
    page = await fp(Ozon(months={"2026-08": [line(1)]}, report_type="finance_realization_number").client(), 0)       # регистр типа отчёта не важен
    assert page.records
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with pytest.raises(TemporaryError):
        await fp(Ozon(months={"2026-08": [line(1)]}, expires=past).client(), 0)
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    assert (await fp(Ozon(months={"2026-08": [line(1)]}, expires=future).client(), 0)).records
    for bad in ("http://files.ozon-cdn.example/x.xlsx", "https://10.0.0.5/x.xlsx", "https://localhost/x.xlsx", "file:///etc/passwd"):
        with pytest.raises(ParseError):
            await fp(Ozon(months={"2026-08": [line(1)]}, file_url=bad).client(), 0)


async def test_month_without_report_is_missing_not_error_and_401_is_fatal():
    srv = Ozon(months={})
    page = await fp(srv.client(), 0)
    assert page.records == [] and page.replace_range is None and page.meta == {"missing": "2026-08"}      # данные периода не трогаем
    assert (await fp(Ozon(list_status=404).client(), 0)).meta == {"missing": "2026-08"}
    with pytest.raises(AuthError):
        await fp(Ozon(list_status=401).client(), 0)


async def test_month_with_several_period_reports_takes_longest_non_overlapping():
    srv = Ozon()
    reps = [("a", date(2026, 8, 1), date(2026, 8, 31)), ("b", date(2026, 8, 1), date(2026, 8, 15)), ("c", date(2026, 8, 20), date(2026, 8, 20)),
            ("d", date(2026, 8, 16), date(2026, 8, 31))]
    assert [r[0] for r in srv.client()._pick_period(reps, date(2026, 8, 1), date(2026, 8, 31))] == ["a"]     # весь месяц; суточные не берём
    assert [r[0] for r in srv.client()._pick_period(reps[1:], date(2026, 8, 1), date(2026, 8, 31))] == ["b", "d"]


async def test_validate_uses_list_method_accepts_empty_and_rejects_bad_keys():
    s = Ozon()
    await s.client().validate(KEY, client_id="1")
    assert s.log[0][0] == "list"
    await Ozon(list_status=404).client().validate(KEY, client_id="1")
    with pytest.raises(AuthError):
        await Ozon(list_status=403).client().validate(KEY, client_id="1")


# ------------------------------- Premium и без него (клиент) -------------------------------
async def test_premium_day_step_downloads_daily_report():
    srv = Ozon(days={"2026-11-27": [line(1)]})
    page = await fp(srv.client(), 3 + 29)                                       # последний из 30 дней первичной загрузки — 27.11
    assert srv.calls("list") == [{"from": "2026-11-27", "to": "2026-11-27"}]
    assert page.meta == {"mode": "premium", "loaded_day": "2026-11-27"} and page.records[0]["_day"] == "2026-11-27" and page.done and page.source_endpoint == DAY_ENDPOINT


@pytest.mark.parametrize("basic", ["forbidden", "periodic"])
async def test_basic_subscription_switches_to_base_mode_after_one_probe(basic):
    srv = Ozon(premium=False, basic=basic, months={"2026-10": [line(1)]})
    page = await fp(srv.client(), 3)                                            # первый дневной шаг
    assert page.meta == {"mode": "base"} and page.done and page.records == [] and page.next_cursor == 33
    assert [n for n, _ in srv.log] == ["list"]                                  # ни одного create/info — суточных отчётов нет


async def test_premium_day_not_formed_yet_is_missing_and_keeps_going():
    page = await fp(Ozon(premium=True).client(), 3)
    assert page.meta == {"missing": "2026-10-29"} and not page.done and page.next_cursor == 4


# ------------------------------- сквозная синхронизация -------------------------------
def runner(srv):
    class S:
        def client(self):
            return srv.client()
    return S()


async def counts(maker, org, acc):
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        raw = (await db.execute(select(RawRecord.source_endpoint, func.count()).where(RawRecord.seller_account_id == acc).group_by(RawRecord.source_endpoint))).all()
        tx = (await db.execute(select(func.count()).select_from(FinancialTransaction).where(FinancialTransaction.seller_account_id == acc))).scalar_one()
    return dict(raw), tx


@needs_db
async def test_premium_account_full_cycle_accumulates_daily_and_monthly_and_normalizes(maker, org):
    acc, job = await new_job(maker, org)
    p_from, p_to = ozon_period(TODAY)
    d = p_to - timedelta(days=1)
    srv = Ozon(premium=True, months={add_months(p_from, 0).strftime("%Y-%m"): [line(1), line(2, 222, "ART-2")]}, days={d.isoformat(): [line(1)]})
    await run(maker, runner(srv))
    j, a, raw, days = await state(maker, org, acc, job)
    assert j.status == "succeeded" and j.error_code is None and j.mode == "premium" and a.ozon_mode == "premium"
    assert days == {d}                                                           # отмечаются дни, по которым Ozon выдал отчёт; пустой день — «ещё нет отчёта»
    c, tx = await counts(maker, org, acc)
    assert c[DAY_ENDPOINT] == 1 and c[MONTH_ENDPOINT] == 2 and tx == 3           # всё нормализовано в финансовые транзакции


@needs_db
@pytest.mark.parametrize("basic", ["forbidden", "periodic"])
async def test_basic_account_full_cycle_loads_months_only(maker, org, basic):
    acc, job = await new_job(maker, org)
    p_from, _ = ozon_period(TODAY)
    srv = Ozon(premium=False, basic=basic, months={add_months(p_from, 1).strftime("%Y-%m"): [line(1), line(2, 222, "ART-2")]})
    await run(maker, runner(srv))
    j, a, raw, days = await state(maker, org, acc, job)
    assert j.status == "succeeded" and j.error_code is None and j.mode == "base" and a.ozon_mode == "base" and a.status == "active"
    assert not days and [e for e, _ in raw] == [MONTH_ENDPOINT] * 2
    assert len(srv.calls("list")) == 4                                           # 3 месяца + одна проба суточного списка
    _, tx = await counts(maker, org, acc)
    assert tx == 2


@needs_db
async def test_new_chain_replaces_rows_loaded_by_legacy_method_without_duplicates(maker, org):
    acc, job = await new_job(maker, org)
    p_from, _ = ozon_period(TODAY)
    key = add_months(p_from, 0).strftime("%Y-%m")
    legacy = {"_month": key, "_granularity": "month", "rowNumber": 1, "item": {"sku": 111, "offer_id": "OLD"},
              "delivery_commission": {"amount": 1, "commission": 0, "quantity": 1}, "return_commission": {}}
    from app.integrations.ozon.client import month_base
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        db.add(RawRecord(organization_id=org, seller_account_id=acc, source_endpoint=MONTH_ENDPOINT, source_id=month_base(p_from) + 1, payload=legacy))
        await db.commit()
    await run(maker, runner(Ozon(premium=False, months={key: [line(1), line(2, 222, "ART-2")]})))
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        arts = sorted((await db.execute(select(RawRecord.payload["item"]["offer_id"].astext).where(RawRecord.seller_account_id == acc))).scalars())
    assert arts == ["ART-1", "ART-2"]                                            # прежняя строка заменена, дублей нет


@needs_db
async def test_report_still_forming_is_retried_later_and_succeeds(maker, org):
    acc, job = await new_job(maker, org)
    p_from, _ = ozon_period(TODAY)
    srv = Ozon(premium=False, months={add_months(p_from, 0).strftime("%Y-%m"): [line(1)]}, processing=999)     # дольше одного шага (15 опросов)
    await run(maker, runner(srv), steps=4)
    async with maker() as db:
        await set_rls_context(db, org_id=org)
        from app.models import SyncJob
        j = await db.get(SyncJob, job)
    assert j.status == "queued" and j.attempts >= 1 and j.error_code == "temporary_error" and "формируется" in j.error_message   # не провал, а повтор с паузой
    srv.processing = 0
    await run(maker, runner(srv), start=T0 + timedelta(days=1))
    j2, _, raw, _ = await state(maker, org, acc, job)
    assert j2.status == "succeeded" and any(e == MONTH_ENDPOINT for e, _ in raw)


# ------------------------------- устойчивый разбор списка отчётов -------------------------------
import httpx  # noqa: E402


def _list(body):
    return Ozon().client()._reports(httpx.Response(200, json=body))


@pytest.mark.parametrize("body", [
    {"reports": [{"number": "R-1", "from": "2026-11-01", "to": "2026-11-30"}]},
    {"result": {"reports": [{"number": 5, "from": "2026-11-01T00:00:00Z", "to": "2026-11-30T23:59:59Z"}]}},
    {"reports": [{"report_number": "R-1", "report_from": "2026-11-01", "report_to": "2026-11-30"}]},
    {"reports": [{"number": "R-1", "period": {"from": "01.11.2026", "to": "30.11.2026"}}]},
    {"reports": [{"Number": "R-1", "DateFrom": "2026-11-01", "DateTo": "2026-11-30"}]},
])
def test_report_list_accepts_key_and_date_variants(body):
    (n, d1, d2), = _list(body)
    assert n in ("R-1", "5") and d1 == date(2026, 11, 1) and d2 == date(2026, 11, 30)


def test_report_list_skips_broken_entries_and_reports_keys_when_none_valid():
    ok = {"number": "R-1", "from": "2026-11-01", "to": "2026-11-30"}
    assert [r[0] for r in _list({"reports": [{"foo": 1}, ok, "x", {"number": "R-2", "from": "bad", "to": "2026-11-02"}]})] == ["R-1"]   # битые пропущены
    assert _list({"reports": []}) == [] and _list({}) == [] and _list({"reports": None}) == []
    with pytest.raises(Exception, match="пришли поля: foo"):
        _list({"reports": [{"foo": 1}]})


@pytest.mark.parametrize("frm,to", [
    ("20261101", "20261130"), ("2026-11-01 00:00:00", "2026-11-30 23:59:59"), ("2026-11-01T00:00:00+03:00", "2026-11-30T00:00:00+03:00"),
    ("01.11.26", "30.11.26"), ("2026-11", "2026-11"), ("2026-11-1", "2026-11-30"), (1793491200, 1796083200), ("2026/11/01", "2026/11/30"),
    ("2026-11-30", "2026-11-01"),
])
def test_report_list_accepts_more_date_shapes(frm, to):
    (n, d1, d2), = _list({"reports": [{"number": 12345, "from": frm, "to": to}]})
    assert n == "12345" and d1 == date(2026, 11, 1) and d2 in (date(2026, 11, 30), date(2026, 12, 1))     # Unix-время даёт границу по UTC


def test_report_list_without_parsable_period_falls_back_to_requested_window_and_error_shows_sample():
    body = {"reports": [{"number": "R-9", "from": "0001-01-01T00:00:00Z", "to": ""}]}
    w = (date(2026, 11, 1), date(2026, 11, 30))
    assert Ozon().client()._reports(httpx.Response(200, json=body), w) == [("R-9", *w)]                     # запрашивали месяц — отчёт относится к нему
    with pytest.raises(Exception, match=r"пример записи: .*R-9"):
        _list(body)                                                                                         # без окна — понятная ошибка с примером значений


# ------------------------------- файл отчёта может быть CSV -------------------------------
def csv_bytes(head, row, delim=",", enc="utf-8-sig") -> bytes:
    return ("\r\n".join(delim.join("" if v is None else str(v) for v in line) for line in (head, [row.get(h) for h in head]))).encode(enc)


@pytest.mark.parametrize("delim,enc", [(",", "utf-8-sig"), (";", "utf-8"), (";", "cp1251"), ("\t", "utf-8")])
def test_csv_report_is_parsed_like_xlsx(delim, enc):
    r = parse_realization_xlsx(csv_bytes(REAL_HEAD, REAL_ROW, delim, enc))[0]
    assert r["item"] == {"sku": 111, "offer_id": "A-1", "name": "Товар", "barcode": "4600000000011"}
    assert r["delivery_commission"]["amount"] == 3000 and r["delivery_commission"]["quantity"] == 3 and r["commission_ratio"] == 0.15
    assert r == parse_realization_xlsx(table(REAL_HEAD, REAL_ROW))[0]                             # тот же результат, что и из XLSX


def test_csv_with_comma_decimals_and_non_table_files_give_clear_errors():
    r = parse_realization_xlsx(csv_bytes(REAL_HEAD, {**REAL_ROW, "delivery_commission_amount": "3 000,50", "commission_ratio": "15%"}, ";"))[0]
    assert r["delivery_commission"]["amount"] == 3000.5 and r["commission_ratio"] == 0.15
    for junk in (b"<html><body>Access denied</body></html>", b'{"error": "x"}', b"", b"\xd0\xcf\x11\xe0 old xls"):
        with pytest.raises(ParseError):
            parse_realization_xlsx(junk)
