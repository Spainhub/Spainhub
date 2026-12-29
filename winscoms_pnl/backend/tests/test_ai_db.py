"""ИИ-помощник: выключен по умолчанию, только предлагает, в запрос уходят агрегаты, обращения журналируются."""
import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import text

from app.services import ai
from tests.conftest import needs_db
from tests.test_calc_accruals_db import add_lines, classify  # noqa: F401
from tests.test_calc_accruals_db import _clean_accrual_config  # noqa: F401  (автоочистка статей)
from tests.test_calculations_db import _clean, seed, world  # noqa: F401

pytestmark = needs_db
API = "/api/v1/admin/ai"


def cfg(**kw):
    base = dict(ai_enabled=True, deepseek_api_key="sk-test-0123456789", deepseek_base_url="https://api.deepseek.test", deepseek_model="deepseek-chat", ai_timeout_seconds=5.0, ai_max_prompt_chars=12000)
    return lambda: SimpleNamespace(**{**base, **kw})


@pytest.fixture
def llm(monkeypatch):
    sent = []

    def make(reply, status=200):
        def handler(req: httpx.Request):
            sent.append(json.loads(req.content))
            assert req.headers["authorization"] == "Bearer sk-test-0123456789"
            return httpx.Response(status, json={"choices": [{"message": {"content": reply}}]})
        monkeypatch.setattr(ai, "_TRANSPORT", httpx.MockTransport(handler))
        monkeypatch.setattr(ai, "get_settings", cfg())
        return sent
    yield make
    monkeypatch.setattr(ai, "_TRANSPORT", None)


async def test_ai_is_off_by_default_and_for_platform_admin_only(world, monkeypatch):
    c, h, _ = world["admin"]
    st = (await c.get(f"{API}/status", headers=h)).json()
    assert st["enabled"] is False and st["configured"] is False
    r = await c.post(f"{API}/accruals/suggest-mapping", headers=h)
    assert r.status_code == 503 and "выключен" in r.text
    uc, uh = world["ua"]
    assert (await uc.get(f"{API}/status", headers=uh)).status_code == 403
    assert (await uc.post(f"{API}/accruals/suggest-mapping", headers=uh)).status_code == 403


async def test_mapping_suggestions_are_validated_logged_and_never_applied(world, maker, llm):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [], name="Секретный магазин")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None), ("type:51", "non_item", -20, None)])
    await classify(world, [])
    c, h, _ = world["admin"]
    sent = llm(json.dumps({"suggestions": [{"line_code": "type:50", "class_code": "ads", "reason": "реклама"},
                                           {"line_code": "type:999", "class_code": "ads", "reason": "выдумана строка"},
                                           {"line_code": "type:51", "class_code": "nope", "reason": "выдумана статья"}]}))
    r = await c.post(f"{API}/accruals/suggest-mapping", headers=h, params={"org_id": a["id"]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert [s["line_code"] for s in j["suggestions"]] == ["type:50"] and j["suggestions"][0]["class_code"] == "ads" and j["unmapped"] == 2
    # привязка не изменилась
    async with maker() as db:
        from app.db.session import set_rls_context
        await set_rls_context(db, platform_admin=True)
        assert (await db.execute(text("SELECT count(*) FROM accrual_line_map"))).scalar() == 0
    # в запрос ушли статьи, коды и суммы — без названия магазина и без ключа магазина
    prompt = sent[0]["messages"][1]["content"]
    assert "type:50" in prompt and "ads" in prompt and "Секретный магазин" not in prompt and "secret-key" not in prompt
    assert sent[0]["response_format"] == {"type": "json_object"}
    st = (await c.get(f"{API}/status", headers=h)).json()
    assert st["calls_24h"] >= 1 and st["last_error"] is None


async def test_provider_error_is_reported_and_logged(world, maker, llm):
    a = world["a"]
    acc = await seed(maker, a["id"], "ozon", [], name="s")
    await add_lines(maker, a["id"], acc, [("type:50", "non_item", -100, None)])
    await classify(world, [])
    c, h, _ = world["admin"]
    llm("x", status=500)
    r = await c.post(f"{API}/accruals/suggest-mapping", headers=h, params={"org_id": a["id"]})
    assert r.status_code == 502
    assert (await c.get(f"{API}/status", headers=h)).json()["last_error"] == "HTTP 500"
    llm("не json")
    assert (await c.post(f"{API}/accruals/suggest-mapping", headers=h, params={"org_id": a["id"]})).status_code == 502


def test_scrub_removes_emails_and_key_like_strings():
    s = ai.scrub("пишите a.b@example.com токен sk-live-0123456789abcdef0123456789 сумма 100")
    assert "@example.com" not in s and "0123456789abcdef" not in s and "сумма 100" in s


async def test_reconciliation_explain_sends_only_amounts(world, maker, llm):
    from tests.test_reconciliation_db import BODY, FakeMP, url
    from app.integrations.registry import get_clients
    from app.main import app as _app  # noqa: F401
    a = world["a"]
    await seed(maker, a["id"], "wildberries", [{"reportId": 25000000000000123, "retailAmount": 300, "forPay": 200, "deliveryService": 50, "deduction": 10.5}], name="Тайный WB")
    c, h, _ = world["admin"]
    uc, uh = world["ua"]
    fake = FakeMP()
    uc._transport.app.dependency_overrides[get_clients] = lambda: {"wildberries": fake, "ozon": fake}
    try:
        await uc.post(url(world, "/refresh"), headers=uh, json=BODY)
        rep = (await uc.get(url(world), headers=uh, params={"date_from": "2026-07-01", "date_to": "2026-07-31"})).json()["wildberries"][0]
        sent = llm("1. Проверьте даты учёта.")
        r = await c.post(f"{API}/reconciliation/explain", headers=h, json={"org_id": a["id"], "summary_id": rep["summary_id"], "date_from": "2026-07-01", "date_to": "2026-07-31"})
        assert r.status_code == 200 and "даты учёта" in r.json()["text"]
        prompt = sent[0]["messages"][1]["content"]
        assert "Тайный WB" not in prompt and "25000000000000123" not in prompt and "РАСХОЖДЕНИЕ" in prompt or "совпало" in prompt
        assert (await c.post(f"{API}/reconciliation/explain", headers=h, json={"org_id": a["id"], "summary_id": 999999, "date_from": "2026-07-01", "date_to": "2026-07-31"})).status_code == 404
    finally:
        uc._transport.app.dependency_overrides.pop(get_clients, None)


def sequence(monkeypatch, replies):
    """Ответы модели по очереди; возвращает список полученных запросов."""
    sent, it = [], iter(replies)

    def handler(req: httpx.Request):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": next(it)}}]})
    monkeypatch.setattr(ai, "_TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(ai, "get_settings", cfg())
    return sent


async def test_formula_suggestion_is_validated_retried_and_not_saved(world, maker, monkeypatch):
    a = world["a"]
    await seed(maker, a["id"], "wildberries", [{"retailPriceWithDisc": 123456, "quantity": 2, "docTypeName": "Продажа"}], name="s")
    c, h, _ = world["admin"]
    bad = json.dumps({"name": "Выручка", "expression": "[nope_field] * [quantity]", "output_type": "currency", "explanation": "x"})
    good = json.dumps({"name": "Выручка", "expression": "[retailPriceWithDisc] * [quantity]", "output_type": "currency", "explanation": "Цена со скидкой на количество"})
    sent = sequence(monkeypatch, [bad, good])
    r = await c.post(f"{API}/formulas/suggest", headers=h, json={"report": "wildberries", "description": "выручка по продажам"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["valid"] is True and j["expression"] == "[retailPriceWithDisc] * [quantity]" and j["output_type"] == "currency" and j["mode_hint"]
    assert len(sent) == 2 and "не прошла проверку" in sent[1]["messages"][1]["content"]             # одна попытка исправления с текстом ошибки
    prompt = sent[0]["messages"][1]["content"]
    assert "[retailPriceWithDisc]" in prompt and "123456" not in prompt                              # поля есть, значений из данных нет
    # неисправимая формула помечается valid=false, мусорный тип вывода заменяется
    sequence(monkeypatch, [json.dumps({"name": "X", "expression": "[nope]", "output_type": "weird"})] * 2)
    r = await c.post(f"{API}/formulas/suggest", headers=h, json={"report": "wildberries", "description": "что-то невозможное"})
    assert r.json()["valid"] is False and r.json()["error"] and r.json()["output_type"] == "number"
    assert (await c.post(f"{API}/formulas/suggest", headers=h, json={"report": "nope", "description": "выручка по продажам"})).status_code == 404
    assert (await c.post(f"{API}/formulas/suggest", headers=h, json={"report": "wildberries", "description": "ab"})).status_code == 422
    uc, uh = world["ua"]
    assert (await uc.post(f"{API}/formulas/suggest", headers=uh, json={"report": "wildberries", "description": "выручка по продажам"})).status_code == 403
