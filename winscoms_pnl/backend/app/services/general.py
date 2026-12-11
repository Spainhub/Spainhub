"""Общие формулы: показатели, которые считаются по всем маркетплейсам и суммируются в итоги по магазинам.

Общее поле хранится как обычные определения с одним кодом в отчётах каждого маркетплейса (признак is_general). Название, тип, отображение
и участие в виджетах и диаграммах — общие; формула у каждого маркетплейса своя, потому что поля данных разные. В формуле можно ссылаться
на столбцы данных и на расчётные поля этого же маркетплейса ({код}), в том числе специфичные только для него — так общие значения «связываются»
с расчётами конкретного маркетплейса. Маркетплейс без формулы в итог не входит. Редактируется только здесь; во вкладках маркетплейсов поле
показывается, но не меняется (409), чтобы настройки не расходились."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import CalculationField
from app.services import calculations as svc

LOCKED = "Это общее поле: оно редактируется на вкладке «Общие формулы»"


async def guard(db: AsyncSession, report: str, code: str | None) -> None:
    """Общие поля нельзя менять через вкладки маркетплейсов."""
    if code and (await db.execute(select(CalculationField.id).where(CalculationField.report == report, CalculationField.code == code, CalculationField.is_general.is_(True)))).first():
        raise HTTPException(409, LOCKED)


async def _rows(db: AsyncSession) -> list[CalculationField]:
    q = select(CalculationField).where(CalculationField.is_general.is_(True)).order_by(CalculationField.position, CalculationField.created_at)
    return list((await db.execute(q)).scalars())


def _out(code: str, rows: list[CalculationField]) -> dict:
    first = min(rows, key=lambda r: list(REPORTS).index(r.report))             # название и отображение берутся у первого маркетплейса — при сохранении они одинаковы
    return {"code": code, "name": first.name, "output_type": first.output_type, "is_active": first.is_active, "position": min(r.position for r in rows),
            "display": svc.display_of(first), "expressions": {r.report: r.expression for r in rows}, "versions": {r.report: r.version for r in rows}}


async def list_all(db: AsyncSession) -> list[dict]:
    by: dict[str, list[CalculationField]] = {}
    for r in await _rows(db):
        by.setdefault(r.code, []).append(r)
    return sorted((_out(c, rows) for c, rows in by.items()), key=lambda x: x["position"])


async def get(db: AsyncSession, code: str) -> dict:
    rows = [r for r in await _rows(db) if r.code == code]
    if not rows:
        raise HTTPException(404, "Общее поле не найдено")
    return _out(code, rows)


async def save(db: AsyncSession, *, code: str, name: str, output_type: str, is_active: bool, display: dict, expressions: dict[str, str], create: bool, user_id, ip) -> dict:
    """Создаёт или обновляет общее поле во всех отчётах за одну операцию (при ошибке в любой формуле не меняется ничего)."""
    unknown = set(expressions) - set(REPORTS)
    if unknown:
        raise HTTPException(422, f"Неизвестный маркетплейс: {', '.join(sorted(unknown))}")
    header = display.get("row_style") == "header"
    exprs = {r: (expressions.get(r) or "").strip() for r in REPORTS}
    if not header and not any(exprs.values()):
        raise HTTPException(422, "Задайте формулу хотя бы для одного маркетплейса")
    exists = {}
    for r in REPORTS:
        try:
            exists[r] = await svc.get(db, r, code)
        except HTTPException:
            exists[r] = None
    if create and any(exists.values()):
        raise HTTPException(409, f"Поле с кодом «{code}» уже есть в одном из отчётов")
    if not create and not any(f is not None and f.is_general for f in exists.values()):
        raise HTTPException(404, "Общее поле не найдено")
    for r in REPORTS:
        f = exists[r]
        if f is not None and not f.is_general:
            raise HTTPException(409, f"Код «{code}» занят обычным полем отчёта {REPORTS[r]}")
    for r in REPORTS:
        f, expr = exists[r], exprs[r]
        try:
            if f is not None and not header and not expr:              # у маркетплейса формулу убрали — поле в его отчёте удаляется
                await svc.delete(db, report=r, code=code, user_id=user_id, ip=ip)
            elif f is None and (header or expr):
                f = await svc.create(db, report=r, code=code, name=name, expression=expr, output_type=output_type, is_active=is_active, user_id=user_id, ip=ip, display=display, filters=[])
                f.is_general = True
            elif f is not None:
                await svc.update(db, report=r, code=code, name=name, expression=expr, output_type=output_type, is_active=is_active, position=None, user_id=user_id, ip=ip, display=display)
        except HTTPException as e:                                     # ошибка формулы — с указанием маркетплейса; ничего не сохраняется
            d = e.detail if isinstance(e.detail, dict) else {"message": str(e.detail), "pos": None}
            raise HTTPException(e.status_code, detail={**d, "message": f"{REPORTS[r]}: {d.get('message')}. Изменения не сохранены."}) from e
    return await get(db, code)


async def remove(db: AsyncSession, code: str, *, user_id, ip) -> None:
    rows = [r for r in await _rows(db) if r.code == code]
    if not rows:
        raise HTTPException(404, "Общее поле не найдено")
    for r in rows:
        await svc.delete(db, report=r.report, code=code, user_id=user_id, ip=ip)


async def reorder(db: AsyncSession, codes: list[str]) -> None:
    """Порядок общих строк: позиции, которые они занимали, перераспределяются между ними (специфичные строки маркетплейсов остаются на местах)."""
    rows = await _rows(db)
    if set(codes) != {r.code for r in rows} or len(set(codes)) != len(codes):
        raise HTTPException(422, "Нужен полный список кодов общих полей")
    for rep in REPORTS:
        mine = {r.code: r for r in rows if r.report == rep}
        slots = sorted(r.position for r in mine.values())
        for pos, c in zip(slots, [c for c in codes if c in mine]):
            mine[c].position = pos


async def health(db: AsyncSession) -> list[dict]:
    """Проверка целостности расчётов для администратора: ошибки формул, дубли, общие поля без формулы у маркетплейса, неиспользуемые служебные поля.
    severity: error — отчёт считается неверно или не считается; warn — вероятная ошибка настройки; info — можно убрать."""
    from app.calc.catalog import REPORTS
    from app.calc.expr import CalcError, dependencies, parse
    out: list[dict] = []
    defs = {r: [d for d in await svc.list_defs(db, r) if d.row_style != "header"] for r in REPORTS}

    def add(sev: str, report: str | None, code: str, msg: str):
        out.append({"severity": sev, "report": report, "code": code, "message": msg})

    for r, ds in defs.items():
        active = [d for d in ds if d.is_active]
        known = {d.code for d in active}
        catalog = await svc.catalog_for(db, r)
        refs: set[str] = set()
        seen: dict[str, str] = {}
        for d in active:
            try:
                svc.analyze_for(d.expression, catalog, known, d.code)
                refs |= dependencies(parse(d.expression))
            except CalcError as e:
                add("error", r, d.code, f"«{d.name}»: формула не вычисляется — {e.message}")
                continue
            norm = " ".join(d.expression.split())
            if norm in seen and not d.is_general and norm:
                add("warn", r, d.code, f"«{d.name}» — та же формула, что у «{seen[norm]}»: значение может дублироваться в отчёте")
            seen.setdefault(norm, d.name)
        for d in active:
            if d.hidden and d.code not in refs:
                add("info", r, d.code, f"Служебное поле «{d.name}» нигде не используется")
    codes = {r: {d.code for d in ds if d.is_general and d.is_active} for r, ds in defs.items()}
    names = {d.code: d.name for ds in defs.values() for d in ds if d.is_general}
    for c in sorted(set().union(*codes.values())):
        for r in REPORTS:
            if c not in codes[r]:
                add("warn", r, c, f"Общее поле «{names.get(c, c)}» не задано для {REPORTS[r]} — оно не войдёт в итог по этому маркетплейсу")
    return out
