"""Определения расчётов: проверка, сохранение с версиями, вычисление по сохранённым данным.

Слои независимы: загрузка данных из API (jobs/*) не обращается к этому модулю, а расчёты только читают raw_records."""
import re
import time
import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc import catalog as cat
from app.calc.compile import Ctx, build_query, detect_cycle
from app.calc.expr import OUTPUT_TYPES, CalcError, FieldInfo, analyze, dependencies, parse
from app.models import CalculationField, CalculationFieldVersion
from app.services import audit

MAX_FIELDS_PER_REPORT = 100
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# коды, на которые опираются дашборд и сводка: если поле с таким кодом активно, оно заменяет встроенный показатель
DASHBOARD_CODES = ("revenue", "logistics", "profit")
_CATALOG_TTL = 60.0
_cache: dict[str, tuple[float, dict[str, FieldInfo]]] = {}


def check_report(report: str) -> str:
    if report not in cat.REPORTS:
        raise HTTPException(404, "Отчёт не найден")
    return report


async def catalog_for(db: AsyncSession, report: str, *, fresh: bool = False) -> dict[str, FieldInfo]:
    """Каталог полей отчёта (справочник ∪ ключи сохранённых данных); для вычислений кэшируется на минуту."""
    hit = _cache.get(report)
    if hit and not fresh and time.monotonic() - hit[0] < _CATALOG_TTL:
        return hit[1]
    c = cat.catalog_of(await cat.discover(db, report))
    _cache[report] = (time.monotonic(), c)
    return c


async def list_defs(db: AsyncSession, report: str, *, only_active: bool = False) -> list[CalculationField]:
    q = select(CalculationField).where(CalculationField.report == report)
    if only_active:
        q = q.where(CalculationField.is_active.is_(True))
    return list((await db.execute(q.order_by(CalculationField.position, CalculationField.created_at))).scalars())


def _check_meta(code: str | None, name: str, output_type: str) -> None:
    if code is not None and not CODE_RE.match(code):
        raise HTTPException(422, "Код: латинские строчные буквы, цифры и _, начинается с буквы (до 64 символов)")
    if not name.strip():
        raise HTTPException(422, "Укажите название")
    if output_type not in OUTPUT_TYPES:
        raise HTTPException(422, f"Тип вывода: {', '.join(OUTPUT_TYPES)}")


def analyze_for(expression: str, catalog: dict[str, FieldInfo], known: set[str], self_code: str | None):
    return analyze(expression, catalog, known_calcs=known - ({self_code} if self_code else set()), self_code=self_code)


async def validate(db: AsyncSession, report: str, expression: str, *, code: str | None = None) -> dict:
    """Проверка формулы без сохранения. Ошибки формулы возвращаются как данные (ok=false), а не как HTTP-ошибка."""
    check_report(report)
    catalog = await catalog_for(db, report, fresh=True)
    defs = await list_defs(db, report, only_active=True)
    known = {d.code for d in defs}
    try:
        res = analyze_for(expression, catalog, known, code)
        deps = {d.code: dependencies(parse(d.expression)) for d in defs if d.code != code}
        deps[code or "_new"] = set(res.calcs)
        cycle = detect_cycle(code or "_new", deps)
        if cycle:
            raise CalcError("Циклическая ссылка: " + " → ".join("{" + c + "}" for c in cycle if c != "_new"))
    except CalcError as e:
        return {"ok": False, "error": e.as_dict()}
    return {"ok": True, "mode": res.mode, "fields": sorted(res.fields), "calcs": sorted(res.calcs),
            "mode_hint": "Построчно: выражение считается для каждой строки и суммируется" if res.mode == "row"
            else "По итогам: столбцы заменяются суммами за период, затем считается формула"}


def _snapshot(db: AsyncSession, f: CalculationField, action: str, user_id) -> None:
    db.add(CalculationFieldVersion(
        field_id=f.id, report=f.report, code=f.code, version=f.version, action=action, name=f.name, expression=f.expression,
        output_type=f.output_type, is_active=f.is_active, changed_by=user_id))


async def _validated(db, report, code, expression, is_active) -> None:
    v = await validate(db, report, expression, code=code)
    if not v["ok"]:
        raise HTTPException(422, detail={"message": v["error"]["message"], "pos": v["error"].get("pos")})


async def create(db: AsyncSession, *, report: str, code: str, name: str, expression: str, output_type: str, is_active: bool,
                 user_id, ip) -> CalculationField:
    check_report(report)
    _check_meta(code, name, output_type)
    existing = await list_defs(db, report)
    if len(existing) >= MAX_FIELDS_PER_REPORT:
        raise HTTPException(422, f"Не более {MAX_FIELDS_PER_REPORT} расчётных полей на отчёт")
    if any(d.code == code for d in existing):
        raise HTTPException(409, f"Поле с кодом «{code}» уже есть в этом отчёте")
    await _validated(db, report, code, expression, is_active)
    f = CalculationField(report=report, code=code, name=name.strip(), expression=expression.strip(), output_type=output_type,
                         is_active=is_active, position=max([d.position for d in existing], default=0) + 10, created_by=user_id, updated_by=user_id)
    db.add(f)
    await db.flush()
    _snapshot(db, f, "create", user_id)
    audit.record(db, "calculation.created", actor=user_id, ip=ip, report=report, code=code)
    return f


async def get(db: AsyncSession, report: str, code: str) -> CalculationField:
    f = (await db.execute(select(CalculationField).where(CalculationField.report == report, CalculationField.code == code))).scalar_one_or_none()
    if f is None:
        raise HTTPException(404, "Расчётное поле не найдено")
    return f


async def dependents(db: AsyncSession, report: str, code: str) -> list[str]:
    out = []
    for d in await list_defs(db, report):
        if d.code != code and d.is_active:
            try:
                if code in dependencies(parse(d.expression)):
                    out.append(d.code)
            except CalcError:
                pass
    return out


async def update(db: AsyncSession, *, report: str, code: str, name: str, expression: str, output_type: str, is_active: bool,
                 position: int | None, user_id, ip) -> CalculationField:
    check_report(report)
    f = await get(db, report, code)
    _check_meta(None, name, output_type)
    if not is_active and f.is_active:
        deps = await dependents(db, report, code)
        if deps:
            raise HTTPException(409, f"Нельзя отключить: на поле ссылаются {', '.join('{' + d + '}' for d in deps)}")
    if is_active:
        await _validated(db, report, code, expression, is_active)
    else:
        try:
            parse(expression)                                     # отключённое поле можно сохранить черновиком, но синтаксис проверяем
        except CalcError as e:
            raise HTTPException(422, detail={"message": e.message, "pos": e.pos})
    f.name, f.expression, f.output_type, f.is_active = name.strip(), expression.strip(), output_type, is_active
    if position is not None:
        f.position = position
    f.version += 1
    f.updated_by = user_id
    f.updated_at = func.now()
    await db.flush()
    await db.refresh(f)
    _snapshot(db, f, "update", user_id)
    audit.record(db, "calculation.updated", actor=user_id, ip=ip, report=report, code=code, version=f.version)
    return f


async def delete(db: AsyncSession, *, report: str, code: str, user_id, ip) -> None:
    check_report(report)
    f = await get(db, report, code)
    deps = await dependents(db, report, code)
    if deps:
        raise HTTPException(409, f"Нельзя удалить: на поле ссылаются {', '.join('{' + d + '}' for d in deps)}")
    f.version += 1
    _snapshot(db, f, "delete", user_id)
    audit.record(db, "calculation.deleted", actor=user_id, ip=ip, report=report, code=code)
    await db.delete(f)


async def versions(db: AsyncSession, report: str, code: str) -> list[CalculationFieldVersion]:
    q = select(CalculationFieldVersion).where(CalculationFieldVersion.report == report, CalculationFieldVersion.code == code)
    return list((await db.execute(q.order_by(CalculationFieldVersion.id.desc()).limit(100))).scalars())


# ------------------------------- вычисление -------------------------------
def _fmt(v: Decimal | None, output_type: str) -> str | None:
    if v is None:
        return None
    q = Decimal(1) if output_type == "integer" else Decimal("0.01")
    return str(v.quantize(q, rounding=ROUND_HALF_UP))


async def _run(db: AsyncSession, report: str, items, defs, params: dict, granularity: str, with_account: bool):
    ctx = Ctx(await catalog_for(db, report), defs)
    sql = build_query(ctx, items, granularity=granularity, with_account=with_account)
    async with db.begin_nested():                                 # ошибка SQL не должна ломать остальную транзакцию
        return (await db.execute(text(sql), {**ctx.params, **params})).all()


async def evaluate(db: AsyncSession, *, org_id: uuid.UUID, report: str, d1: date, d2: date, granularity: str,
                   account_id: uuid.UUID | None = None, codes: tuple[str, ...] | None = None,
                   extra: tuple[str, str, str] | None = None) -> dict:
    """Значения активных расчётных полей отчёта по периодам. extra=(код, формула, тип) — несохранённое поле для предпросмотра.

    Нет строк данных в периоде → None («нет данных»), а не 0. Ошибка одного поля не мешает остальным."""
    from app.services.pnl import bucket_keys                      # локально: избегаем циклического импорта
    check_report(report)
    catalog = await catalog_for(db, report)
    defs = await list_defs(db, report, only_active=True)
    known = {d.code for d in defs}
    compiled: dict[str, tuple[object, str]] = {}
    meta: list[dict] = []
    errors: dict[str, str] = {}
    sources = [(d.code, d.name, d.expression, d.output_type) for d in defs]
    if extra:
        sources.append((extra[0], extra[0], extra[1], extra[2]))
    for code, name, expr, otype in sources:
        try:
            a = analyze_for(expr, catalog, known | ({extra[0]} if extra else set()), code)
            compiled[code] = (a.ast, a.mode)
        except CalcError as e:
            errors[code] = e.message
        meta.append({"code": code, "name": name, "output_type": otype})
    if extra is None and codes is not None:
        meta = [m for m in meta if m["code"] in codes]
    want = [m["code"] for m in meta if m["code"] in compiled]
    items = [(c, *compiled[c]) for c in want]
    params = {"org": org_id, "mp": report, "d1": d1, "d2": d2, "acc": account_id}
    with_acc = account_id is not None

    async def compute(gran: str) -> dict[str, dict]:
        if not want:
            return {}
        try:
            rows = await _run(db, report, [(c, *compiled[c]) for c in want], compiled, params, gran, with_acc)
            return {c: {row[0]: row[1 + i] for row in rows} for i, c in enumerate(want)}
        except SQLAlchemyError:
            per: dict[str, dict] = {}
            for c in want:                                        # один сбойный расчёт не должен прятать остальные
                try:
                    r = await _run(db, report, [(c, *compiled[c])], compiled, params, gran, with_acc)
                    per[c] = {row[0]: row[1] for row in r}
                except SQLAlchemyError:
                    errors[c] = "Не удалось вычислить: проверьте формулу и данные"
            return per

    per = await compute(granularity)
    if granularity != "total":                                    # итог — отдельный расчёт по всему периоду (отношения не суммируются по месяцам)
        for c, tot in (await compute("total")).items():
            per.setdefault(c, {})["total"] = tot.get("total")
    keys = bucket_keys(d1, d2, granularity)
    extra_keys = sorted({k for v in per.values() for k in v if k not in keys and k != "total"}) if granularity != "total" else []
    periods = [*keys, *extra_keys]
    out = []
    for m in meta:
        vals = per.get(m["code"], {})
        cells = {k: _fmt(vals.get(k), m["output_type"]) for k in [*periods, "total"]}
        out.append({**m, "error": errors.get(m["code"]), "values": cells})
    return {"periods": periods, "fields": out}
