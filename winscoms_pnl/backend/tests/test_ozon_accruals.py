"""Начисления Ozon без БД: разбор ответов в строки и клиент (пагинация last_id, недоступные методы, пропуск дневных отчётов)."""
import json
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.integrations.errors import BadRequest, ParseError
from app.integrations.ozon.products import parse_products_file
from app.integrations.ozon import accruals as acc
from app.integrations.ozon.client import OzonClient
from app.jobs.periods import balance_windows, ozon_accrual_steps, ozon_steps

KEY = "k" * 20


def m(amount, cur="RUB"):
    return {"amount": amount, "currency": cur}


BY_DAY = {
    "accrual_id": 777, "accrued_category": "SALE", "date": "2026-11-20", "unit_number": "0123-4567-1",
    "total_amount": m("-10.50"),
    "non_item_fee": {"accrued": m("-3.00"), "type_id": 31},
    "container_fees": {"fees": [{"accrued": m("-2.00"), "type_id": 32}]},
    "item_fees": {"fees": [{"sku": 555, "quantity": 2, "fees": [{"accrued": m("-4.50"), "type_id": 33}, {"accrued": m("-1.00"), "type_id": 34}]}]},
    "posting": {"delivery_schema": "FBO", "delivery_speed": 1, "products": [{
        "sku": 555, "quantity": 2,
        "commission": {"commission": m("-15"), "sale_price": m("100"), "seller_price": m("90"), "commission_ratio": "0.15"},
        "delivery": {"services": [{"accrued": m("-7"), "type_id": 35}, {"accrued": {}, "type_id": 36}], "total_accrued": m("-7")}}]},
}


def test_parse_day_splits_every_money_value_into_a_line():
    p = acc.parse_day({**BY_DAY, "_day": "2026-11-20"})
    assert (p.unit_number, p.accrual_id, p.accrued_category) == ("0123-4567-1", 777, "SALE")
    by = {(ln.scope, ln.line_code, ln.sku): ln for ln in p.lines}
    assert by[("non_item", "type:31", None)].amount == Decimal("-3.00")
    assert by[("container", "type:32", None)].amount == Decimal("-2.00")
    assert by[("item", "type:33", 555)].amount == Decimal("-4.50") and by[("item", "type:33", 555)].quantity == 2
    assert by[("posting_delivery", "type:35", 555)].amount == Decimal("-7")
    assert by[("posting_commission", "commission.commission", 555)].component == "commission"
    assert by[("posting_commission", "commission.sale_price", 555)].amount == Decimal("100")
    assert by[("total", "total", None)].amount == Decimal("-10.50")
    assert all(ln.entry_date == date(2026, 11, 20) and ln.currency == "RUB" for ln in p.lines if ln.amount != 0)
    empty = by[("posting_delivery", "type:36", 555)]                     # accrued: {} — строка есть, но с замечанием, а не молчаливый ноль
    assert empty.amount == 0 and "no_amount" in empty.issues
    assert ("posting_commission", "commission.bonus", 555) not in by       # отсутствующий блок не превращается в ноль


@pytest.mark.parametrize("rec", [{}, {"item_fees": None}, {"item_fees": {"fees": "x"}}, {"posting": {"products": [1, None]}}, {"non_item_fee": []}, {"total_amount": "oops"}])
def test_parse_day_survives_unexpected_structure(rec):
    assert acc.parse_day(rec).lines == []


def test_parse_day_bad_amount_is_flagged_not_lost():
    p = acc.parse_day({"date": "2026-11-20", "non_item_fee": {"accrued": m("abc"), "type_id": 5}})
    assert len(p.lines) == 1 and p.lines[0].amount == 0 and p.lines[0].issues == ["no_amount"]


def test_parse_posting_uses_each_accrual_date():
    p = acc.parse_posting({"_posting": "P-1", "posting_number": "P-1", "accruals": [
        {"accrual_date": "2026-11-21", "accrued": m("-5.5"), "quantity": 1, "seller_price": m("100"), "sku": 9, "type_id": 40},
        {"accrual_date": "2026-11-22", "accrued": m("12"), "type_id": 41}]})
    assert p.unit_number == "P-1" and [ln.entry_date for ln in p.lines] == [date(2026, 11, 21), date(2026, 11, 22)]
    assert p.lines[0].seller_price == Decimal("100") and p.lines[0].source == "posting" and p.lines[0].sku == 9
    assert acc.parse_posting({"_posting": "P-2", "accruals": []}).lines == []


def test_source_ids_are_stable_and_never_collapse_rows_without_id():
    a = {"_day": "2026-11-20", "date": "2026-11-20", "total_amount": m("1")}
    assert acc.day_source_id({**a, "accrual_id": 5}) == 5
    assert acc.day_source_id(a) == acc.day_source_id(dict(a)) and acc.day_source_id(a) != acc.day_source_id({**a, "total_amount": m("2")})
    assert acc.day_source_id({**a, "accrual_id": 2**70}) < 2**63                      # не помещается в bigint — хэш
    assert 0 <= acc.posting_source_id("0123-4567-1") < 2**63 and acc.posting_source_id("a") != acc.posting_source_id("b")


def test_steps_plan_appends_accruals_after_realization_and_balance_windows_are_30_days():
    assert ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "daily", update_days=3)[:1] == [("accr_types", date(2026, 11, 27))]
    upd = ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "daily", update_days=3)
    assert [s[1] for s in upd if s[0] == "accr_day"] == [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27)]
    assert [s[0] for s in upd[-3:]] == ["balance", "products_report", "accr_postings"]
    init = ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "initial")
    assert sum(1 for s in init if s[0] == "accr_day") == 119 and init[1][1] == date(2026, 8, 1)
    capped = ozon_accrual_steps(date(2025, 1, 1), date(2026, 11, 27), "initial", max_days=30)
    assert sum(1 for s in capped if s[0] == "accr_day") == 30
    for a, b in balance_windows(date(2026, 8, 1), date(2026, 11, 27)):
        assert (b - a).days <= 29 and a.month == b.month
    assert balance_windows(date(2026, 8, 1), date(2026, 11, 27))[0] == (date(2026, 8, 1), date(2026, 8, 30))
    # старые шаги не сдвинулись: курсор уже поставленных в очередь заданий остаётся верным
    assert ozon_steps(date(2026, 8, 1), date(2026, 11, 27), "daily")[:3] == [("month", date(2026, 8, 1)), ("month", date(2026, 9, 1)), ("month", date(2026, 10, 1))]


# ------------------------------- клиент -------------------------------
async def _nosleep(_):
    return None


class Srv:
    PRODUCTS = "Ozon Product ID;FBO Ozon SKU ID;FBS Ozon SKU ID;Артикул;Название;Категория\n10;555;556;ART-1;Чехол;Аксессуары\n11;777;;ART-2;Кабель;Электроника\n".encode("utf-8")

    def __init__(self, days=None, status=None, types=None, postings=None, balance=None, products=None):
        self.days, self.status, self.log = days or {}, status or {}, []
        self.products = self.PRODUCTS if products is None else products
        self.types, self.postings, self.balance = types, postings or {}, balance

    def handler(self, req: httpx.Request):
        b = json.loads(req.content) if req.content else {}
        path = req.url.path
        self.log.append((path, b))
        st = self.status.get(path, 200)
        if st != 200:
            return httpx.Response(st, json={"message": "x"})
        if path == "/v1/finance/accrual/types":
            return httpx.Response(200, json={"accrual_types": self.types if self.types is not None else [{"id": 31, "name": "Комиссия", "description": "d"}]})
        if path == "/v1/finance/accrual/by-day":
            pages = self.days.get(b["date"], [[]])
            i = 0 if b["last_id"] == "" else int(b["last_id"])
            return httpx.Response(200, json={"accruals": pages[i], "last_id": str(i + 1) if i + 1 < len(pages) else ""})
        if path == "/v1/finance/accrual/postings":
            return httpx.Response(200, json={"posting_accruals": [self.postings[n] for n in b["posting_numbers"] if n in self.postings]})
        if path == "/v1/report/products/create":
            return httpx.Response(200, json={"result": {"code": "REPORT_seller_products_1"}})
        if path == "/v1/report/info":
            return httpx.Response(200, json={"result": {"code": b["code"], "status": "success", "report_type": "seller_products", "file": "https://files.example.com/p.csv"}})
        if path == "/p.csv":
            return httpx.Response(200, content=self.products)
        if path == "/v1/finance/balance":
            return httpx.Response(200, json=self.balance or {"total": {"accrued": {"value": 1}}})
        return httpx.Response(404, json={"message": "not formed"})            # отчёты реализации не сформированы

    def client(self) -> OzonClient:
        return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(self.handler)), sleep=_nosleep, api="legacy", accruals=True)


async def step(c: OzonClient, cursor: int, kind="daily", pending=None):
    return await c.fetch_page(KEY, date_from=date(2026, 8, 1), date_to=date(2026, 11, 27), cursor=cursor, limit=0, client_id="1", kind=kind, pending_postings=pending)


def first_accr_cursor() -> int:
    return len(ozon_steps(date(2026, 8, 1), date(2026, 11, 27), "daily"))      # после 3 месяцев и 3 дней реализации


async def test_types_step_returns_directory_without_records():
    page = await step(Srv().client(), first_accr_cursor())
    assert page.records == [] and page.meta["accrual_types"][0]["id"] == 31 and page.next_cursor == first_accr_cursor() + 1


async def test_by_day_follows_last_id_with_same_date_and_replaces_the_day():
    srv = Srv(days={"2026-11-21": [[{"accrual_id": 1}, {"accrual_id": 2}], [{"accrual_id": 3}]]})
    c = srv.client()
    page = await step(c, first_accr_cursor() + 1)                                       # первый из 7 дней окна обновления: 21 ноября
    day_calls = [b for p, b in srv.log if p.endswith("by-day")]
    assert day_calls == [{"date": "2026-11-21", "last_id": ""}, {"date": "2026-11-21", "last_id": "1"}]
    assert [r["accrual_id"] for r in page.records] == [1, 2, 3] and all(r["_day"] == "2026-11-21" and r["_kind"] == "accr_day" for r in page.records)
    assert page.replace_where == ("_day", "2026-11-21") and [c.record_id(r) for r in page.records] == [1, 2, 3]


async def test_by_day_empty_day_still_replaces_the_day():
    page = await step(Srv().client(), first_accr_cursor() + 1)
    assert page.records == [] and page.replace_where is not None


async def test_by_day_repeating_last_id_is_stopped():
    def h(req):
        return httpx.Response(200, json={"accruals": [{"accrual_id": 1}], "last_id": "same"})
    c = OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(h)), sleep=_nosleep, api="legacy", accruals=True)
    with pytest.raises(ParseError):
        await step(c, first_accr_cursor() + 1)


@pytest.mark.parametrize("status_", [403, 404])
async def test_inaccessible_accrual_methods_warn_and_continue_instead_of_failing_the_job(status_):
    for path, cursor in (("/v1/finance/accrual/types", first_accr_cursor()), ("/v1/finance/accrual/by-day", first_accr_cursor() + 1)):
        page = await step(Srv(status={path: status_}).client(), cursor)
        assert page.records == [] and "HTTP" in page.meta["warning"] and page.next_cursor == cursor + 1


async def test_bad_request_on_accruals_is_an_error():
    with pytest.raises(BadRequest):
        await step(Srv(status={"/v1/finance/accrual/by-day": 400}).client(), first_accr_cursor() + 1)


async def test_balance_step_carries_window_and_payload():
    steps = ozon_steps(date(2026, 8, 1), date(2026, 11, 27), "daily") + ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "daily", update_days=7)
    i = next(k for k, s in enumerate(steps) if s[0] == "balance")
    srv = Srv(balance={"total": {"accrued": {"currency_code": "RUB", "value": 5}}})
    page = await step(srv.client(), i)
    b = page.meta["balance"]
    assert (b["from"], b["to"]) == (steps[i][1].isoformat(), steps[i][2].isoformat()) and b["data"]["total"]["accrued"]["value"] == 5
    assert [body for p, body in srv.log if p.endswith("balance")] == [{"date_from": b["from"], "date_to": b["to"]}]


async def test_postings_batch_keeps_cursor_until_nothing_is_pending_and_stores_unmatched_as_empty():
    steps = ozon_steps(date(2026, 8, 1), date(2026, 11, 27), "daily") + ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "daily", update_days=7)
    cur = len(steps) - 1
    srv = Srv(postings={"P-1": {"posting_number": "P-1", "accruals": [{"accrual_date": "2026-11-21", "accrued": m("-1"), "type_id": 40}]}})

    async def pend(limit):
        assert limit == 200
        return ["P-1", "P-404"]

    c = srv.client()
    page = await step(c, cur, pending=pend)
    assert page.next_cursor == cur and page.done is False                              # шаг повторится
    by = {r["_posting"]: r for r in page.records}
    assert len(by["P-1"]["accruals"]) == 1 and by["P-404"]["accruals"] == []
    assert page.meta == {"postings_requested": 2, "postings_unmatched": 1}
    assert len(page.replace_ids) == 2 and sorted(c.record_id(r) for r in page.records) == sorted(page.replace_ids)

    async def none(limit):
        return []

    done = await step(c, cur, pending=none)
    assert done.done is True and done.records == [] and len([1 for p, _ in srv.log if p.endswith("postings")]) == 1


async def test_403_on_daily_realization_skips_days_but_keeps_accrual_steps():
    class S(Srv):
        def handler(self, req):
            if req.url.path == "/v1/finance/realization/by-day":
                return httpx.Response(403, json={"message": "no premium"})
            return super().handler(req)

    srv = S()
    # шаг 3 — первый дневной отчёт реализации (после 3 месяцев)
    page = await step(srv.client(), 3)
    assert page.meta == {"mode": "base"} and page.next_cursor == first_accr_cursor() and page.done is False


# ------------------------------- отчёт «Товары» -------------------------------
def test_products_file_csv_semicolon_cp1251_and_duplicates():
    data = "Ozon Product ID;FBO Ozon SKU ID;Артикул;Артикул;_row;\n1;222;A-1;B;x;y\n;;;;;\n2;333;A-2;;z;\n".encode("cp1251")
    rows = parse_products_file(data)
    assert len(rows) == 2 and rows[0]["_row"] == 1 and rows[1]["_row"] == 2                 # пустая строка пропущена
    assert rows[0]["FBO Ozon SKU ID"] == "222" and rows[0]["Артикул"] == "A-1" and rows[0]["Артикул (2)"] == "B"
    assert rows[0]["колонка _row"] == "x" and rows[0]["колонка 6"] == "y"                 # служебные ключи записи не затираются


def test_products_file_xlsx_and_errors():
    import io
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append([None, None])
    ws.append(["Ozon Product ID", "Цена"])
    ws.append([1.0, 99.5])
    buf = io.BytesIO()
    wb.save(buf)
    assert parse_products_file(buf.getvalue()) == [{"_row": 1, "Ozon Product ID": "1", "Цена": "99.5"}]    # 1.0 → «1», заголовок не в первой строке
    for bad in (b"", b"PK\x03\x04broken", b"\n\n"):
        with pytest.raises(ParseError):
            parse_products_file(bad)


async def _products_cursor():
    steps = ozon_steps(date(2026, 8, 1), date(2026, 11, 27), "daily") + ozon_accrual_steps(date(2026, 8, 1), date(2026, 11, 27), "daily", update_days=7)
    return next(i for i, st in enumerate(steps) if st[0] == "products_report")


async def test_products_step_runs_create_info_download_and_replaces_snapshot():
    srv = Srv()
    c = srv.client()
    cur = await _products_cursor()
    page = await step(c, cur)
    assert [p for p, _ in srv.log] == ["/v1/report/products/create", "/v1/report/info", "/p.csv"]
    assert srv.log[0][1] == {"language": "DEFAULT", "visibility": "ALL"} and srv.log[1][1] == {"code": "REPORT_seller_products_1"}
    assert [r["FBO Ozon SKU ID"] for r in page.records] == ["555", "777"] and page.records[0]["_kind"] == "product" and page.records[0]["Категория"] == "Аксессуары"
    assert page.replace_range is not None and [c.record_id(r) for r in page.records] == [1, 2] and page.next_cursor == cur + 1


async def test_products_empty_file_does_not_wipe_snapshot_and_inaccessible_warns():
    cur = await _products_cursor()
    page = await step(Srv(products=b"Ozon Product ID;SKU\n").client(), cur)
    assert page.records == [] and page.replace_range is None
    page = await step(Srv(status={"/v1/report/products/create": 403}).client(), cur)
    assert "HTTP 403" in page.meta["warning"] and page.next_cursor == cur + 1


async def test_products_wrong_report_type_is_rejected():
    class S(Srv):
        def handler(self, req):
            if req.url.path == "/v1/report/info":
                return httpx.Response(200, json={"result": {"status": "success", "report_type": "seller_stock", "file": "https://files.example.com/p.csv"}})
            return super().handler(req)
    with pytest.raises(BadRequest):
        await step(S().client(), await _products_cursor())
