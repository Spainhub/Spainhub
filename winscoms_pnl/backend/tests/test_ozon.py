"""Ozon: клиент (HTTP-контракт) и нормализация строк «Реализации по дням» на синтетических данных."""
import copy
import json
from datetime import date
from decimal import Decimal as D

import httpx
import pytest

from app.financial.model import INCONSISTENT, OK, nature_of
from app.integrations.errors import AuthError, BadRequest, ParseError, RateLimited, TemporaryError
from app.integrations.ozon.client import ENDPOINT_PATH, OzonClient, day_base, month_base
from app.integrations.ozon.mapper import normalize

KEY = "OZON-SECRET-API-KEY-0123456789"


def block(**over):
    base = dict(amount=0, bonus=0, commission=0, compensation=0, price_per_instance=0, quantity=0, standard_fee=0,
                bank_coinvestment=0, stars=0, pick_up_point_coinvestment=0, total=0)
    return {**base, **over}


ROW = {
    "_day": "2026-10-20", "rowNumber": 1, "commission_ratio": 0.15, "seller_price_per_instance": 1000.0,
    "item": {"barcode": "4600000000011", "name": "Товар Ozon", "offer_id": "ART-OZ-1", "sku": 123456789},
    "delivery_commission": block(amount=3000, commission=450, price_per_instance=1000, quantity=3, total=2550, standard_fee=450, bonus=20),
    "return_commission": block(amount=1000, commission=150, price_per_instance=1000, quantity=1, total=850),
}


def amounts(n):
    return {e.line_type: e.amount for e in n.entries}


async def _no_sleep(_):                       # повторы без реального ожидания
    return None


def make_client(handler):
    return OzonClient(httpx.AsyncClient(transport=httpx.MockTransport(handler)), sleep=_no_sleep, api="legacy")


# ------------------------------- клиент -------------------------------
async def test_request_contract_headers_and_body():
    seen = {}

    def handler(req: httpx.Request):
        seen["req"] = req
        return httpx.Response(200, json={"rows": [{"rowNumber": 1, "item": {"sku": 1}}]})

    page = await make_client(handler).fetch_page(KEY, date_from=date(2026, 7, 1), date_to=date(2026, 10, 3), cursor=5, limit=0, client_id="12345", kind="daily")
    req = seen["req"]
    assert req.method == "POST" and req.url.path == ENDPOINT_PATH
    assert req.headers["Client-Id"] == "12345" and req.headers["Api-Key"] == KEY
    assert json.loads(req.content) == {"day": 3, "month": 10, "year": 2026}          # курсор 2 → 3 октября
    assert KEY not in req.content.decode() and KEY not in str(req.url)
    assert page.next_cursor == 6 and page.done is True                               # 3 октября — последний шаг плана (3 месяца + 3 дня)
    assert page.replace_range == (day_base(date(2026, 10, 3)), day_base(date(2026, 10, 3)) + 99_999)
    assert page.records[0]["_day"] == "2026-10-03"


async def test_empty_day_is_not_end_of_period_and_none_rows_ok():
    for body in ({"rows": []}, {"rows": None}, {}):
        page = await make_client(lambda r, b=body: httpx.Response(200, json=b)).fetch_page(
            KEY, date_from=date(2026, 7, 1), date_to=date(2026, 10, 5), cursor=3, limit=0, client_id="1", kind="daily")
        assert page.records == [] and page.done is False and page.next_cursor == 4


async def test_cursor_beyond_period_finishes_without_request():
    called = []
    page = await make_client(lambda r: called.append(r) or httpx.Response(200, json={})).fetch_page(
        KEY, date_from=date(2026, 7, 1), date_to=date(2026, 10, 2), cursor=6, limit=0, client_id="1", kind="daily")
    assert page.done is True and not called


@pytest.mark.parametrize("status,exc", [(400, BadRequest), (401, AuthError), (403, AuthError), (409, TemporaryError),
                                        (429, RateLimited), (500, TemporaryError), (503, TemporaryError)])
async def test_status_mapping_without_secret_leak(status, exc):
    with pytest.raises(exc) as ei:
        await make_client(lambda r: httpx.Response(status, json={"code": 1, "message": "oops", "details": []})).fetch_page(
            KEY, date_from=date(2026, 10, 1), date_to=date(2026, 10, 1), cursor=0, limit=0, client_id="1")
    assert KEY not in ei.value.message


async def test_monthly_403_is_fatal_access_error():
    with pytest.raises(AuthError) as ei:
        await make_client(lambda r: httpx.Response(403, json={"message": "Access denied"})).fetch_page(
            KEY, date_from=date(2026, 7, 1), date_to=date(2026, 10, 1), cursor=0, limit=0, client_id="1", kind="daily")
    assert "Client-Id" in ei.value.message


async def test_missing_client_id_and_bad_payloads_and_network():
    c = make_client(lambda r: httpx.Response(200, json={"rows": []}))
    with pytest.raises(AuthError):
        await c.fetch_page(KEY, date_from=date(2026, 10, 1), date_to=date(2026, 10, 1), cursor=0, limit=0, client_id=None)
    for resp in (httpx.Response(200, text="<html>"), httpx.Response(200, json={"rows": "x"}), httpx.Response(200, json={"rows": [1]})):
        with pytest.raises(ParseError):
            await make_client(lambda r, resp=resp: resp).fetch_page(KEY, date_from=date(2026, 10, 1), date_to=date(2026, 10, 1), cursor=0, limit=0, client_id="1")

    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(TemporaryError):
        await make_client(boom).fetch_page(KEY, date_from=date(2026, 10, 1), date_to=date(2026, 10, 1), cursor=0, limit=0, client_id="1")


async def test_validate_accepts_200_rejects_403():
    await make_client(lambda r: httpx.Response(200, json={"rows": []})).validate(KEY, client_id="1")
    with pytest.raises(AuthError):
        await make_client(lambda r: httpx.Response(403, json={})).validate(KEY, client_id="1")


def test_record_id_is_stable_and_day_scoped():
    c = make_client(lambda r: httpx.Response(204))
    assert c.record_id({"_day": "2026-10-20", "rowNumber": 7}) == 20261020 * 100_000 + 7
    assert c.record_id({"_day": "2026-10-21", "rowNumber": 7}) != c.record_id({"_day": "2026-10-20", "rowNumber": 7})
    for bad in ({}, {"_day": "2026-10-20"}, {"_day": "2026-10-20", "rowNumber": "1"}, {"_day": "2026-10-20", "rowNumber": 10**6}):
        with pytest.raises(ParseError):
            c.record_id(bad)


# ------------------------------- нормализация -------------------------------
def test_sale_and_return_row_amounts():
    n = normalize(ROW)
    a = amounts(n)
    assert n.status == OK and n.category == "sale" and n.entry_date == date(2026, 10, 20) and n.currency == "RUB"
    assert (n.nm_id, n.vendor_code, n.sku, n.product_name) == (123456789, "ART-OZ-1", "4600000000011", "Товар Ozon")
    assert n.quantity == 2                                    # нетто-штуки 3 − 1: по ним считается себестоимость
    assert a["sale_revenue"] == D("3000") and a["return_revenue"] == D("1000")
    assert a["commission_gross"] == D("300")                  # 450 − 150: комиссия возвратов уменьшает комиссию
    assert a["for_pay"] == D("1700") and a["units_sold"] == D(3) and a["units_returned"] == D(1)
    assert a["ozon_standard_fee"] == D("450") and a["ozon_bonus"] == D("20")


def test_info_components_do_not_enter_pnl():
    n = normalize(ROW)
    pnl_like = {e.line_type for e in n.entries if nature_of(e.line_type) in ("revenue", "expense")}
    assert pnl_like == {"sale_revenue", "commission_gross", "return_revenue"}


def test_signed_negative_values_give_the_same_net_result():
    neg = copy.deepcopy(ROW)
    for blk in ("delivery_commission", "return_commission"):
        for f in ("amount", "commission", "total"):
            neg[blk][f] = -neg[blk][f]
    assert amounts(normalize(neg)) == amounts(normalize(ROW))


def test_no_returns_block_means_no_returns_not_an_error():
    row = {k: v for k, v in ROW.items() if k != "return_commission"}
    n = normalize(row)
    assert n.status == OK and n.quantity == 3
    assert amounts(n)["commission_gross"] == D("450") and amounts(n)["units_returned"] == D(0)
    assert "return_revenue" not in amounts(n)


def test_missing_critical_field_is_inconsistent_not_zero():
    row = copy.deepcopy(ROW)
    del row["delivery_commission"]["commission"]
    n = normalize(row)
    assert n.status == INCONSISTENT and "missing_field:delivery_commission.commission" in n.issues
    assert "commission_gross" not in amounts(n) and "sale_revenue" in amounts(n)


def test_bad_values_never_raise():
    for patch in ({"amount": "abc"}, {"quantity": -1}, {"quantity": 1.5}, {"amount": True}):
        row = copy.deepcopy(ROW)
        row["delivery_commission"].update(patch)
        assert normalize(row).status == INCONSISTENT
    for garbage in ({}, {"_day": "nope"}, {"_day": "2026-10-20", "item": 5, "delivery_commission": 7}):
        assert normalize(garbage).status in (INCONSISTENT, "unclassified")


def test_missing_day_drops_entries_and_string_numbers_work():
    row = {k: v for k, v in ROW.items() if k != "_day"}
    n = normalize(row)
    assert n.status == INCONSISTENT and n.entries == []
    s = copy.deepcopy(ROW)
    s["delivery_commission"]["amount"] = "3000.00"
    assert amounts(normalize(s)) == amounts(normalize(ROW))


def test_amount_vs_price_times_qty_is_only_a_hint():
    row = copy.deepcopy(ROW)
    row["delivery_commission"]["amount"] = 3100                      # не равно 1000 × 3
    n = normalize(row)
    assert n.status == OK and "info:amount_differs_from_price_x_qty" in n.issues


def test_zero_row_is_fine_and_deterministic():
    z = {"_day": "2026-10-20", "rowNumber": 2, "item": {"sku": 5}, "delivery_commission": block(), "return_commission": block()}
    n = normalize(z)
    assert n.status == OK and n.quantity == 0 and amounts(n)["sale_revenue"] == D(0)
    assert normalize(ROW).entries == normalize(ROW).entries
