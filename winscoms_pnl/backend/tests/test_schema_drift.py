"""Устойчивость к изменению структуры отчётов: переименование полей, новые и пропавшие поля, псевдонимы."""
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path

import pytest
from sqlalchemy import text

from app.integrations import aliases
from app.integrations.wildberries import mapper
from app.services import schema_drift
from tests.conftest import needs_db

ROWS = json.loads((Path(__file__).parent / "fixtures" / "wb_real_sample.json").read_text(encoding="utf-8"))
SALE = next(r for r in ROWS if r["sellerOperName"] == "Продажа")


def test_renamed_case_and_underscore_fields_are_still_read():
    base = mapper.normalize(SALE)
    snake = {("retail_amount" if k == "retailAmount" else "for_pay" if k == "forPay" else k): v for k, v in SALE.items()}
    n = mapper.normalize(snake)
    assert [(e.line_type, e.amount) for e in n.entries] == [(e.line_type, e.amount) for e in base.entries]
    assert n.status == base.status


def test_admin_alias_maps_a_truly_renamed_field():
    renamed = {("vw" if k == "vw" else "ndsOnCommission" if k == "vwNds" else k): v for k, v in SALE.items()}
    broken = mapper.normalize(renamed)
    aliases.set_aliases([("wildberries", "vwNds", "ndsOnCommission")])
    try:
        fixed = mapper.normalize(renamed)
    finally:
        aliases.set_aliases([])
    base = mapper.normalize(SALE)
    assert [(e.line_type, e.amount) for e in fixed.entries] == [(e.line_type, e.amount) for e in base.entries]
    assert [(e.line_type, e.amount) for e in broken.entries] != [(e.line_type, e.amount) for e in base.entries]


def test_unknown_new_field_does_not_break_normalization():
    n = mapper.normalize({**SALE, "brandNewColumn": 5, "nested": {"a": 1}})
    assert n.status == mapper.normalize(SALE).status


def test_fields_of_flattens_one_level():
    assert schema_drift.fields_of({"a": 1, "b": {"c": "x"}}) == {"a": "int", "b.c": "str"}


@needs_db
async def test_new_and_missing_fields_are_reported_with_formula_usage(maker, owner_maker):
    ep = "wb:test-drift"
    async with owner_maker() as db:
        await db.execute(text("DELETE FROM schema_fields"))
        await db.commit()
    async with maker() as db:
        await db.execute(text("SELECT set_config('app.is_platform_admin','on',true)"))
        await schema_drift.observe(db, [(ep, {"retailAmount": 1, "oldField": 2})] * 25)       # базовая загрузка
        await schema_drift.observe(db, [(ep, {"retailAmount": 1, "oldField": 2, "extraField": 3})])   # новое поле
        await db.commit()
    async with owner_maker() as db:                                                           # oldField перестало приходить давно
        await db.execute(text("UPDATE schema_fields SET last_seen = now() - interval '10 days' WHERE field = 'oldField'"))
        await db.execute(text("INSERT INTO calculation_fields(report, code, name, expression) VALUES ('wildberries', 'drift_t', 'T', '[oldField] * 2') ON CONFLICT DO NOTHING"))
        await db.commit()
    try:
        async with maker() as db:
            await db.execute(text("SELECT set_config('app.is_platform_admin','on',true)"))
            rep = await schema_drift.report(db)
            iss = await schema_drift.issues(db)
        assert [n["field"] for n in rep["new"]] == ["extraField"]
        assert [m["field"] for m in rep["missing"]] == ["oldField"] and "wildberries:drift_t" in rep["missing"][0]["used_in"]
        assert any(i["severity"] == "error" and "oldField" in i["message"] for i in iss)
        assert any(i["code"] == "schema:new" for i in iss)
    finally:
        async with owner_maker() as db:
            await db.execute(text("DELETE FROM calculation_fields WHERE code = 'drift_t'"))
            await db.execute(text("DELETE FROM schema_fields"))
            await db.commit()
