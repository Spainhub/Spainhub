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
from app.calc.compile import ACCRUAL_ROWS_SQL, Ctx, build_query, check_sources, detect_cycle
from app.calc.expr import OUTPUT_TYPES, CalcError, FieldInfo, analyze, dependencies, parse
from app.models import CalculationDraft, CalculationField, CalculationFieldVersion
from app.services import audit

MAX_FIELDS_PER_REPORT = 100
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# коды, на которые опираются дашборд и сводка: если поле с таким кодом активно, оно заменяет встроенный показатель
DASHBOARD_CODES = ("revenue", "logistics", "profit")
_CATALOG_TTL = 60.0
_cache: dict[str, tuple[float, dict[str, FieldInfo]]] = {}


DISPLAY_DEFAULTS = {"row_style": "normal", "level": 0, "decimals": None, "unit": None, "negative_style": "red", "show_total": True,
                    "description": None, "color": None, "on_dashboard": False, "in_chart": False, "in_combo": False, "combo_line": False, "in_pie": False, "in_dynamics": False, "in_analytics": False, "hidden": False}
ROW_STYLES = ("normal", "subtotal", "header", "memo")
NEGATIVE_STYLES = ("red", "parens", "plain")


def clean_display(raw: dict | None) -> dict:
    """Параметры отображения строки: значения по умолчанию + проверка. Не влияют на сам расчёт."""
    d = {**DISPLAY_DEFAULTS, **{k: v for k, v in (raw or {}).items() if k in DISPLAY_DEFAULTS}}
    if d["row_style"] not in ROW_STYLES:
        raise HTTPException(422, f"Стиль строки: {', '.join(ROW_STYLES)}")
    if d["negative_style"] not in NEGATIVE_STYLES:
        raise HTTPException(422, f"Отрицательные значения: {', '.join(NEGATIVE_STYLES)}")
    if not isinstance(d["level"], int) or not 0 <= d["level"] <= 3:
        raise HTTPException(422, "Отступ — целое от 0 до 3")
    if d["decimals"] is not None and (not isinstance(d["decimals"], int) or not 0 <= d["decimals"] <= 6):
        raise HTTPException(422, "Знаков после запятой — от 0 до 6")
    d["unit"] = (d["unit"] or "").strip()[:16] or None
    d["description"] = (d["description"] or "").strip()[:500] or None
    if d["color"] is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", d["color"] or ""):
        raise HTTPException(422, "Цвет — в формате #rrggbb")
    for k in ("show_total", "on_dashboard", "in_chart", "in_combo", "combo_line", "in_pie", "in_dynamics", "in_analytics", "hidden"):
        d[k] = bool(d[k])
    if d["hidden"]:                                                 # служебное поле: считается и доступно по {код}, но не показывается в отчётах и диаграммах
        d.update(on_dashboard=False, in_chart=False, in_combo=False, combo_line=False, in_pie=False, in_dynamics=False, in_analytics=False)
    if d["row_style"] == "header":                                  # заголовок раздела — без значений
        d.update(on_dashboard=False, in_chart=False, in_combo=False, combo_line=False, in_pie=False, in_dynamics=False, in_analytics=False, show_total=False)
    return d


def display_of(f: CalculationField) -> dict:
    return {k: getattr(f, k) for k in DISPLAY_DEFAULTS}


MAX_FILTERS = 10
FILTER_OPS = ("=", "<>", ">", "<", ">=", "<=", "in")


def clean_filters(raw: list | None, catalog: dict[str, FieldInfo]) -> list[dict]:
    """Условия отбора строк данных для всей формулы: [{field, op, value}]. Проверяются поле, оператор и значение."""
    from app.calc.compile import filter_criteria
    from app.calc.expr import parse_criterion
    out: list[dict] = []
    for i, f in enumerate(raw or [], 1):
        field_, op, value = str((f or {}).get("field", "")).strip(), str((f or {}).get("op", "=")).strip(), str((f or {}).get("value", "")).strip()
        where = f"Фильтр {i}"
        if field_ not in catalog:
            raise HTTPException(422, f"{where}: поля «{field_}» нет в данных этого отчёта")
        if op not in FILTER_OPS:
            raise HTTPException(422, f"{where}: оператор — один из {', '.join(FILTER_OPS)}")
        if not value or len(value) > 500:
            raise HTTPException(422, f"{where}: укажите значение (до 500 символов)")
        if op == "in" and len([v for v in value.split(";") if v.strip()]) > 100:
            raise HTTPException(422, f"{where}: не более 100 значений в списке")
        item = {"field": field_, "op": op, "value": value}
        try:
            for c in filter_criteria(item):
                parse_criterion(c, catalog[field_])
        except CalcError as e:
            raise HTTPException(422, f"{where}: {e.message}")
        out.append(item)
    if len(out) > MAX_FILTERS:
        raise HTTPException(422, f"Не более {MAX_FILTERS} фильтров в расчёте")
    return out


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
    res = analyze(expression, catalog, known_calcs=known - ({self_code} if self_code else set()), self_code=self_code)
    check_sources(res.ast, res.mode)                              # строки реализации и начислений Ozon не смешиваются в одном агрегате
    return res


async def validate(db: AsyncSession, report: str, expression: str, *, code: str | None = None, filters: list | None = None) -> dict:
    """Проверка формулы без сохранения. Ошибки формулы возвращаются как данные (ok=false), а не как HTTP-ошибка."""
    check_report(report)
    catalog = await catalog_for(db, report, fresh=True)
    try:
        clean_filters(filters, catalog)
    except HTTPException as e:
        return {"ok": False, "error": {"message": str(e.detail), "pos": None}}
    defs = [d for d in await list_defs(db, report, only_active=True) if d.row_style != "header"]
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


def _snapshot(db: AsyncSession, f: CalculationField, action: str, user_id, comment: str | None = None) -> None:
    db.add(CalculationFieldVersion(
        field_id=f.id, report=f.report, code=f.code, version=f.version, action=action, name=f.name, expression=f.expression,
        output_type=f.output_type, is_active=f.is_active, display={**display_of(f), "filters": f.filters or []}, changed_by=user_id, comment=(comment or None) and comment.strip()[:500]))


async def _validated(db, report, code, expression, is_active) -> None:
    v = await validate(db, report, expression, code=code)
    if not v["ok"]:
        raise HTTPException(422, detail={"message": v["error"]["message"], "pos": v["error"].get("pos")})


async def create(db: AsyncSession, *, report: str, code: str, name: str, expression: str, output_type: str, is_active: bool,
                 user_id, ip, display: dict | None = None, filters: list | None = None) -> CalculationField:
    check_report(report)
    _check_meta(code, name, output_type)
    existing = await list_defs(db, report)
    if len(existing) >= MAX_FIELDS_PER_REPORT:
        raise HTTPException(422, f"Не более {MAX_FIELDS_PER_REPORT} расчётных полей на отчёт")
    if any(d.code == code for d in existing):
        raise HTTPException(409, f"Поле с кодом «{code}» уже есть в этом отчёте")
    disp = clean_display(display)
    flt = clean_filters(filters, await catalog_for(db, report, fresh=True)) if disp["row_style"] != "header" else []
    if disp["row_style"] == "header":
        expression = ""
    else:
        if not expression.strip():
            raise HTTPException(422, "Введите формулу")
        await _validated(db, report, code, expression, is_active)
    f = CalculationField(report=report, code=code, name=name.strip(), expression=expression.strip(), output_type=output_type,
                         is_active=is_active, position=max([d.position for d in existing], default=0) + 10, created_by=user_id, updated_by=user_id, filters=flt, **disp)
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
        if d.code != code and d.is_active and d.row_style != "header" and d.expression:
            try:
                if code in dependencies(parse(d.expression)):
                    out.append(d.code)
            except CalcError:
                pass
    return out


async def update(db: AsyncSession, *, report: str, code: str, name: str, expression: str, output_type: str, is_active: bool,
                 position: int | None, user_id, ip, display: dict | None = None, filters: list | None = None,
                 comment: str | None = None) -> CalculationField:
    check_report(report)
    f = await get(db, report, code)
    _check_meta(None, name, output_type)
    if not is_active and f.is_active:
        deps = await dependents(db, report, code)
        if deps:
            raise HTTPException(409, f"Нельзя отключить: на поле ссылаются {', '.join('{' + d + '}' for d in deps)}")
    disp = clean_display(display if display is not None else display_of(f))
    if disp["row_style"] == "header":
        if await dependents(db, report, code):
            raise HTTPException(409, "Нельзя сделать заголовком: на поле ссылаются другие формулы")
        expression = ""
    elif not expression.strip():
        raise HTTPException(422, "Введите формулу")
    if disp["row_style"] == "header":
        pass
    elif is_active:
        await _validated(db, report, code, expression, is_active)
    else:
        try:
            parse(expression)                                     # отключённое поле можно сохранить черновиком, но синтаксис проверяем
        except CalcError as e:
            raise HTTPException(422, detail={"message": e.message, "pos": e.pos})
    f.name, f.expression, f.output_type, f.is_active = name.strip(), expression.strip(), output_type, is_active
    for k, v in disp.items():
        setattr(f, k, v)
    if disp["row_style"] == "header":
        f.filters = []
    elif filters is not None:
        f.filters = clean_filters(filters, await catalog_for(db, report, fresh=True))
    if position is not None:
        f.position = position
    f.version += 1
    f.updated_by = user_id
    f.updated_at = func.now()
    await db.flush()
    await db.refresh(f)
    _snapshot(db, f, "update", user_id, comment)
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


async def reorder(db: AsyncSession, *, report: str, codes: list[str], user_id, ip) -> None:
    """Порядок строк в таблице: коды в нужной последовательности (неуказанные остаются в конце)."""
    check_report(report)
    defs = {d.code: d for d in await list_defs(db, report)}
    unknown = [c for c in codes if c not in defs]
    if unknown:
        raise HTTPException(404, f"Нет полей: {', '.join(unknown)}")
    rest = [d.code for d in defs.values() if d.code not in codes]
    for i, c in enumerate([*dict.fromkeys(codes), *rest]):
        defs[c].position = (i + 1) * 10
    audit.record(db, "calculation.reordered", actor=user_id, ip=ip, report=report)


async def versions(db: AsyncSession, report: str, code: str) -> list[CalculationFieldVersion]:
    q = select(CalculationFieldVersion).where(CalculationFieldVersion.report == report, CalculationFieldVersion.code == code)
    return list((await db.execute(q.order_by(CalculationFieldVersion.id.desc()).limit(100))).scalars())


# ------------------------------- вычисление -------------------------------
def _fmt(v: Decimal | None, output_type: str, decimals: int | None = None) -> str | None:
    if v is None:
        return None
    n = decimals if decimals is not None else (0 if output_type == "integer" else 2)
    return str(v.quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


async def _run(db: AsyncSession, report: str, items, defs, params: dict, granularity: str, with_account: bool, row_filters: list | None = None, dimension: str | None = None):
    ctx = Ctx(await catalog_for(db, report), defs, accruals=report == "ozon")
    if row_filters:                                               # выбранные в панели фильтры: действуют на все агрегации всех полей
        from app.calc.compile import filter_sql
        ctx.stack.append([filter_sql(ctx, f) for f in row_filters])
    sql = build_query(ctx, items, granularity=granularity, with_account=with_account, dimension=dimension)
    async with db.begin_nested():                                 # ошибка SQL не должна ломать остальную транзакцию
        return (await db.execute(text(sql), {**ctx.params, **params})).all()


async def evaluate(db: AsyncSession, *, org_id: uuid.UUID, report: str, d1: date, d2: date, granularity: str,
                   account_id: uuid.UUID | list[uuid.UUID] | None = None, codes: tuple[str, ...] | None = None,
                   extra: tuple[str, str, str] | None = None, extra_filters: list | None = None, row_filters: list | None = None,
                   override: dict[str, tuple[str, str, list]] | None = None, dimension: str | None = None) -> dict:
    """Значения активных расчётных полей отчёта по периодам. extra=(код, формула, тип) — несохранённое поле для предпросмотра.

    Нет строк данных в периоде → None («нет данных»), а не 0. Ошибка одного поля не мешает остальным."""
    from app.services.pnl import bucket_keys                      # локально: избегаем циклического импорта
    check_report(report)
    catalog = await catalog_for(db, report)
    all_defs = await list_defs(db, report, only_active=True)
    defs = [d for d in all_defs if d.row_style != "header"]
    known = {d.code for d in defs}
    compiled: dict[str, tuple[object, str]] = {}
    meta: list[dict] = []
    errors: dict[str, str] = {}
    ov = override or {}                                           # код → (формула, тип, условия): несохранённая правка существующего поля
    sources = [(d.code, d.name, *(ov[d.code][:2] if d.code in ov else (d.expression, d.output_type)), display_of(d),
                ov[d.code][2] if d.code in ov else d.filters or []) for d in all_defs]
    if extra:
        sources.append((extra[0], extra[0], extra[1], extra[2], clean_display(None), extra_filters or []))
    for code, name, expr, otype, disp, flt in sources:
        if disp["row_style"] != "header":
            try:
                a = analyze_for(expr, catalog, known | ({extra[0]} if extra else set()), code)
                compiled[code] = (a.ast, a.mode, flt)
            except CalcError as e:
                errors[code] = e.message
        meta.append({"code": code, "name": name, "output_type": otype, **disp})
    if extra is None and codes is not None:
        meta = [m for m in meta if m["code"] in codes]
    want = [m["code"] for m in meta if m["code"] in compiled]
    items = [(c, *compiled[c]) for c in want]
    acc_ids = [account_id] if isinstance(account_id, uuid.UUID) else (list(account_id) if account_id is not None else None)   # один магазин, несколько или все
    params = {"org": org_id, "mp": report, "d1": d1, "d2": d2, "acc": acc_ids}
    with_acc = acc_ids is not None
    rf = [f for f in (row_filters or []) if f.get("report") in (None, report)]      # фильтр WB не действует на Ozon и наоборот

    off = 2 if dimension else 1                                   # с измерением строка: период, значение измерения, поля…
    kof = (lambda row: (row[1], row[0])) if dimension else (lambda row: row[0])       # ключ значения: (измерение, период) либо период

    async def compute(gran: str) -> dict[str, dict]:
        if not want:
            return {}
        try:
            rows = await _run(db, report, [(c, *compiled[c]) for c in want], compiled, params, gran, with_acc, rf, dimension)
            return {c: {kof(row): row[off + i] for row in rows} for i, c in enumerate(want)}
        except SQLAlchemyError:
            per: dict[str, dict] = {}
            for c in want:                                        # один сбойный расчёт не должен прятать остальные
                try:
                    r = await _run(db, report, [(c, *compiled[c])], compiled, params, gran, with_acc, rf, dimension)
                    per[c] = {kof(row): row[off] for row in r}
                except SQLAlchemyError:
                    errors[c] = "Не удалось вычислить: проверьте формулу и данные"
            return per

    per = await compute(granularity)
    if dimension:                                                 # разрез: {код: {значение измерения: {период|total: значение}}}; итог — отдельный расчёт по всему периоду
        tot = per if granularity == "total" else await compute("total")
        groups: dict[str, dict[str, dict[str, Decimal | None]]] = {}
        for c, vals in per.items():
            for (dv, b), v in vals.items():
                groups.setdefault(dv, {}).setdefault(c, {})[b] = v
        if granularity != "total":
            for c, vals in tot.items():
                for (dv, b), v in vals.items():
                    groups.setdefault(dv, {}).setdefault(c, {})["total"] = v
        periods = sorted({b for g in groups.values() for vs in g.values() for b in vs if b != "total"}) if granularity != "total" else ["total"]
        cells = {m["code"]: m for m in meta}
        return {"periods": periods, "dimension": dimension, "fields": [{**m, "error": errors.get(m["code"])} for m in meta if m["code"] in compiled or m["code"] in errors],
                "groups": {dv: {c: {k: _fmt(v, cells[c]["output_type"], cells[c]["decimals"]) for k, v in vs.items()} for c, vs in g.items()} for dv, g in groups.items()}}
    if granularity != "total":                                    # итог — отдельный расчёт по всему периоду (отношения не суммируются по месяцам)
        for c, tot in (await compute("total")).items():
            per.setdefault(c, {})["total"] = tot.get("total")
    keys = bucket_keys(d1, d2, granularity)
    extra_keys = sorted({k for v in per.values() for k in v if k not in keys and k != "total"}) if granularity != "total" else []
    periods = [*keys, *extra_keys]
    out = []
    for m in meta:
        vals = per.get(m["code"], {})
        cells = {k: _fmt(vals.get(k), m["output_type"], m["decimals"]) for k in [*periods, "total"]}
        out.append({**m, "error": errors.get(m["code"]), "values": cells})
    return {"periods": periods, "fields": out}


async def field_values(db: AsyncSession, report: str, key: str, q: str = "", limit: int = 50) -> list[str]:
    """Частые значения поля в сохранённых данных отчёта — подсказки для фильтров (SKU, категория, бренд…)."""
    check_report(report)
    catalog = await catalog_for(db, report)
    if key not in catalog:
        raise HTTPException(404, "Поля нет в данных этого отчёта")
    if key.startswith("acc."):                                    # поля начислений Ozon (строки accrual_lines с подставленной статьёй)
        src = f"({ACCRUAL_ROWS_SQL}) ft"
        rows = (await db.execute(text(
            f"SELECT v FROM (SELECT (ft.payload #>> CAST(:path AS text[])) AS v, count(*) AS n FROM {src} GROUP BY 1) t "
            "WHERE v IS NOT NULL AND v <> '' AND (:q = '' OR v ILIKE '%' || :q || '%') ORDER BY n DESC, v LIMIT :lim"),
            {"path": key.split("."), "q": q.strip()[:100], "lim": min(max(limit, 1), 200)})).scalars().all()
        return [str(v) for v in rows]
    rows = (await db.execute(text(
        "SELECT v FROM (SELECT (r.payload #>> CAST(:path AS text[])) AS v, count(*) AS n FROM raw_records r "
        "JOIN financial_transactions ft ON ft.raw_record_id = r.id WHERE ft.marketplace = :mp GROUP BY 1) t "
        "WHERE v IS NOT NULL AND v <> '' AND (:q = '' OR v ILIKE '%' || :q || '%') ORDER BY n DESC, v LIMIT :lim"),
        {"path": key.split("."), "mp": report, "q": q.strip()[:100], "lim": min(max(limit, 1), 200)})).scalars().all()
    return [str(v) for v in rows]


# ------------------------- влияние правки и откат -------------------------
async def impact(db: AsyncSession, *, org_id: uuid.UUID, report: str, code: str, expression: str, output_type: str, filters: list | None,
                 d1: date, d2: date, granularity: str = "month") -> dict:
    """Что изменится в отчёте, если применить правку: значения «было/стало» по периодам для самого поля и всех, кто на него ссылается.
    Ничего не сохраняет. Возвращает только изменившиеся поля."""
    check_report(report)
    f = await get(db, report, code)
    if f.row_style == "header":
        raise HTTPException(422, "У заголовка раздела нет формулы")
    v = await validate(db, report, expression, code=code)
    if not v["ok"]:
        raise HTTPException(422, detail={"message": v["error"]["message"], "pos": v["error"].get("pos")})
    flt = clean_filters(filters, await catalog_for(db, report, fresh=True)) if filters is not None else (f.filters or [])
    base = await evaluate(db, org_id=org_id, report=report, d1=d1, d2=d2, granularity=granularity)
    new = await evaluate(db, org_id=org_id, report=report, d1=d1, d2=d2, granularity=granularity, override={code: (expression.strip(), output_type, flt)})
    new_by = {x["code"]: x for x in new["fields"]}
    changed = []
    for old in base["fields"]:
        nw = new_by.get(old["code"])
        if nw is None or old.get("row_style") == "header":
            continue
        rows = {p: {"old": old["values"].get(p), "new": nw["values"].get(p)} for p in [*base["periods"], "total"]
                if old["values"].get(p) != nw["values"].get(p)}
        if rows or old.get("error") != nw.get("error"):
            changed.append({"code": old["code"], "name": old["name"], "edited": old["code"] == code, "rows": rows,
                            "error": nw.get("error")})
    return {"periods": [*base["periods"], "total"], "changed": changed, "dependents": await dependents(db, report, code)}


async def rollback(db: AsyncSession, *, report: str, code: str, version: int, user_id, ip) -> CalculationField:
    """Вернуть определение к состоянию версии `version`: создаётся НОВАЯ версия с прежним содержимым (журнал не переписывается)."""
    row = (await db.execute(select(CalculationFieldVersion).where(
        CalculationFieldVersion.report == report, CalculationFieldVersion.code == code, CalculationFieldVersion.version == version,
        CalculationFieldVersion.action != "delete").order_by(CalculationFieldVersion.id.desc()).limit(1))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Такой версии нет")
    disp = dict(row.display or {})
    filters = disp.pop("filters", [])
    f = await update(db, report=report, code=code, name=row.name, expression=row.expression, output_type=row.output_type,
                     is_active=row.is_active, position=None, user_id=user_id, ip=ip, display=disp, filters=filters)
    audit.record(db, "calculation.rolled_back", actor=user_id, ip=ip, report=report, code=code, to_version=version, new_version=f.version)
    return f


# ------------------------------ расшифровка ячейки ------------------------------
TRACE_MAX_ROWS = 200


async def trace(db: AsyncSession, *, org_id: uuid.UUID, report: str, code: str, granularity: str, key: str, d1: date, d2: date,
                account_id: list[uuid.UUID] | None, row_filters: list | None, leaf: int | None, limit: int, offset: int) -> dict:
    """Без `leaf` — слагаемые формулы с их значениями за период; с `leaf` — строки данных этого слагаемого (постранично).
    Сумма значений всех строк слагаемого равна его значению в отчёте."""
    from app.calc import trace as tr                              # локально: модуль тянет компилятор формул
    check_report(report)
    f = await get(db, report, code)
    if not f.is_active or f.row_style == "header":
        raise HTTPException(422, "У этого показателя нет значений для расшифровки")
    catalog = await catalog_for(db, report)
    defs_list = [d for d in await list_defs(db, report, only_active=True) if d.row_style != "header"]
    known = {d.code for d in defs_list}
    compiled: dict[str, tuple] = {}
    for d in defs_list:
        try:
            a = analyze_for(d.expression, catalog, known, d.code)
            compiled[d.code] = (a.ast, a.mode, d.filters or [])
        except CalcError:
            continue
    if code not in compiled:
        raise HTTPException(422, "Формула поля содержит ошибку")
    ctx = Ctx(catalog, compiled, accruals=report == "ozon")
    rf = [x for x in (row_filters or []) if x.get("report") in (None, report)]
    if rf:
        from app.calc.compile import filter_sql
        ctx.stack.append([filter_sql(ctx, x) for x in rf])
    try:
        lv = tr.leaves(ctx, *compiled[code])
    except CalcError as e:
        raise HTTPException(422, e.message)
    params = {**ctx.params, "org": org_id, "mp": report, "d1": d1, "d2": d2, "acc": account_id}
    try:
        bc = tr.bucket_cond(granularity, key, params)
    except CalcError as e:
        raise HTTPException(422, e.message)
    acc = " AND ft.seller_account_id = ANY(CAST(:acc AS uuid[]))" if account_id is not None else ""
    base = (f"{tr.source_sql(ctx.accruals)}WHERE ft.organization_id = :org AND ft.marketplace = :mp AND ft.entry_date BETWEEN :d1 AND :d2{acc}{bc}")
    where = lambda l: (" AND " + " AND ".join(l.conds)) if l.conds else ""      # noqa: E731
    head = {"code": code, "name": f.name, "expression": f.expression, "period": key}
    if leaf is None:
        cols = ", ".join(f"COALESCE(SUM({l.value}) FILTER (WHERE {' AND '.join(l.conds) or 'true'}), 0) AS v{i}, "
                         f"COUNT(*) FILTER (WHERE {' AND '.join(l.conds) or 'true'}) AS n{i}" for i, l in enumerate(lv))
        row = (await db.execute(text(f"SELECT {cols} {base}" if lv else "SELECT 1"), params)).one() if lv else None
        return {**head, "leaves": [{"index": i, "label": l.label, "value": str(row[2 * i]) if row else None, "rows": row[2 * i + 1] if row else 0}
                                   for i, l in enumerate(lv)]}
    if not 0 <= leaf < len(lv):
        raise HTTPException(404, "Нет такого слагаемого")
    l = lv[leaf]
    limit = max(1, min(limit, TRACE_MAX_ROWS))
    q = (f"SELECT ft.entry_date, ft.seller_account_id, ft.src, ft.source_id, ft.endpoint, ({l.value}) AS v, ft.payload {base}{where(l)} "
         f"ORDER BY ft.entry_date, ft.source_id LIMIT :lim OFFSET :off")
    total = (await db.execute(text(f"SELECT COUNT(*), COALESCE(SUM({l.value}), 0) {base}{where(l)}"), params)).one()
    rows = (await db.execute(text(q), {**params, "lim": limit, "off": offset})).all()
    shown = sorted({n for n in fields_in_ast(compiled[code][0])})
    return {**head, "leaf": {"index": leaf, "label": l.label}, "total_rows": total[0], "total_value": str(total[1]), "limit": limit, "offset": offset,
            "columns": shown, "rows": [{"date": r[0].isoformat(), "account_id": str(r[1]), "source": r[2], "source_id": r[3], "endpoint": r[4],
                                         "value": None if r[5] is None else str(r[5]), "fields": {k: _dig(r[6], k) for k in shown}} for r in rows]}


def _dig(payload, key: str):
    cur = payload
    for part in key.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return None if cur is None or isinstance(cur, (dict, list)) else str(cur)


def fields_in_ast(ast) -> list[str]:
    from app.calc.compile import fields_in
    return [n for n in fields_in(ast) if n != "_cost"]


# ------------------------------ черновики ------------------------------
async def draft_get(db: AsyncSession, report: str, code: str) -> CalculationDraft | None:
    return (await db.execute(select(CalculationDraft).where(CalculationDraft.report == report, CalculationDraft.code == code))).scalar_one_or_none()


async def draft_save(db: AsyncSession, *, report: str, code: str, name: str, expression: str, output_type: str, is_active: bool,
                     display: dict | None, filters: list | None, comment: str | None, user_id, ip) -> CalculationDraft:
    """Сохраняет правку как черновик: формула проверяется так же, как при публикации, но отчёты не меняются."""
    check_report(report)
    f = await get(db, report, code)
    _check_meta(None, name, output_type)
    disp = clean_display(display if display is not None else display_of(f))
    if disp["row_style"] == "header":
        expression, flt = "", []
    else:
        if not expression.strip():
            raise HTTPException(422, "Введите формулу")
        await _validated(db, report, code, expression, True)
        flt = clean_filters(filters, await catalog_for(db, report, fresh=True)) if filters is not None else (f.filters or [])
    payload = {"name": name.strip(), "expression": expression.strip(), "output_type": output_type, "is_active": is_active, "display": disp, "filters": flt}
    d = await draft_get(db, report, code)
    if d is None:
        d = CalculationDraft(report=report, code=code, base_version=f.version, payload=payload, comment=(comment or None), created_by=user_id)
        db.add(d)
    else:
        d.payload, d.comment, d.base_version, d.created_by, d.updated_at = payload, (comment or None), f.version, user_id, func.now()
    await db.flush()
    await db.refresh(d)
    audit.record(db, "calculation.draft_saved", actor=user_id, ip=ip, report=report, code=code)
    return d


async def draft_discard(db: AsyncSession, *, report: str, code: str, user_id, ip) -> None:
    d = await draft_get(db, report, code)
    if d is None:
        raise HTTPException(404, "Черновика нет")
    await db.delete(d)
    audit.record(db, "calculation.draft_discarded", actor=user_id, ip=ip, report=report, code=code)


async def draft_publish(db: AsyncSession, *, report: str, code: str, comment: str | None, user_id, ip) -> CalculationField:
    """Применяет черновик как новую версию поля. Если поле изменили после снятия черновика — отказ (чтобы не затереть чужую правку)."""
    d = await draft_get(db, report, code)
    if d is None:
        raise HTTPException(404, "Черновика нет")
    f = await get(db, report, code)
    if f.version != d.base_version:
        raise HTTPException(409, f"Поле изменилось после создания черновика (версия {f.version} вместо {d.base_version}): сохраните черновик заново")
    p = d.payload
    out = await update(db, report=report, code=code, name=p["name"], expression=p["expression"], output_type=p["output_type"], is_active=p["is_active"],
                       position=None, user_id=user_id, ip=ip, display=p["display"], filters=p["filters"], comment=comment or d.comment)
    await db.delete(d)
    audit.record(db, "calculation.draft_published", actor=user_id, ip=ip, report=report, code=code, version=out.version)
    return out
