"""Единая метрика «Себестоимость (COGS)» для всех маркетплейсов.

Источник цен один (раздел «Себестоимость»), поэтому COGS — общая метрика: код `cogs`, одно название и одно отображение для всех отчётов.
Различается только то, откуда берётся количество проданных единиц (у каждого маркетплейса свои поля данных), поэтому формула хранится
по одной на маркетплейс — как определения `cogs` в отчётах wildberries и ozon. Редактируется на отдельной вкладке «COGS»; обычными
эндпоинтами определений поле `cogs` не меняется, чтобы настройки не расходились."""
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.services import calculations as svc

COGS_CODE = "cogs"
DEFAULT_NAME = "Себестоимость (COGS)"
DEFAULT_EXPR = {
    "wildberries": 'SUMIFS([_cost] * [quantity], [docTypeName], "Продажа")',
    "ozon": "SUM([_cost] * [delivery_commission.quantity])",
}
LOCKED = f"Поле «{COGS_CODE}» общее для всех маркетплейсов: редактируется на вкладке «COGS»"


def guard(code: str | None) -> None:
    if code == COGS_CODE:
        raise HTTPException(409, LOCKED)


async def read(db: AsyncSession) -> dict:
    defs = {}
    for r in REPORTS:
        try:
            defs[r] = await svc.get(db, r, COGS_CODE)
        except HTTPException:
            defs[r] = None
    first = next((d for d in defs.values() if d is not None), None)
    disp = svc.display_of(first) if first else {**svc.DISPLAY_DEFAULTS, "unit": "₽", "negative_style": "plain"}
    return {"name": first.name if first else DEFAULT_NAME, "output_type": first.output_type if first else "currency",
            "is_active": first.is_active if first else True, "display": disp,
            "expressions": {r: (defs[r].expression if defs[r] else DEFAULT_EXPR[r]) for r in REPORTS},
            "versions": {r: (defs[r].version if defs[r] else None) for r in REPORTS}}


async def write(db: AsyncSession, *, name: str, output_type: str, is_active: bool, display: dict, expressions: dict[str, str], user_id, ip) -> dict:
    if set(expressions) != set(REPORTS) or any(not (expressions[r] or "").strip() for r in REPORTS):
        raise HTTPException(422, "Укажите формулу количества проданных единиц для каждого маркетплейса")
    display = {**display, "row_style": "normal" if display.get("row_style") == "header" else display.get("row_style", "normal")}
    for r in REPORTS:
        try:
            await svc.get(db, r, COGS_CODE)
        except HTTPException:
            await svc.create(db, report=r, code=COGS_CODE, name=name, expression=expressions[r], output_type=output_type, is_active=is_active,
                             user_id=user_id, ip=ip, display=display, filters=[])
        else:
            await svc.update(db, report=r, code=COGS_CODE, name=name, expression=expressions[r], output_type=output_type, is_active=is_active,
                             position=None, user_id=user_id, ip=ip, display=display)
    return await read(db)
