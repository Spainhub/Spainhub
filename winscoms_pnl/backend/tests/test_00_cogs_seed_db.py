"""Миграции 0014–0015: системное поле «Себестоимость (COGS)» есть у обоих отчётов, общее (is_general) и проходит проверку формул."""
import pytest
from sqlalchemy import text

from tests.conftest import needs_db

pytestmark = needs_db


async def test_cogs_field_is_seeded_for_both_reports_and_valid(owner_maker, maker):
    async with owner_maker() as db:
        rows = (await db.execute(text("SELECT report, expression, is_active, is_general FROM calculation_fields WHERE code = 'cogs' ORDER BY report"))).all()
        vers = (await db.execute(text("SELECT count(*) FROM calculation_field_versions WHERE code = 'cogs' AND action = 'create'"))).scalar()
    if not rows:
        pytest.skip("поле удалено другим тестом этого прогона")
    assert [r[0] for r in rows] == ["ozon", "wildberries"] and all(r[2] and r[3] for r in rows) and vers >= 2
    from app.services import calculations as svc
    async with maker() as db:
        for report, expr, *_ in rows:
            v = await svc.validate(db, report, expr, code="cogs")
            assert v["ok"], (report, v)
