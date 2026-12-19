"""Наблюдение за структурой отчётов маркетплейсов.

Каждая нормализуемая строка «сдаёт» набор своих полей (вложенные — как `блок.поле`). Реестр schema_fields хранит, когда поле
впервые и в последний раз встречалось. Из него видно:
  * новые поля — появились после первой загрузки метода (их можно сразу использовать в формулах как «данные»);
  * пропавшие поля — раньше приходили, а свежие строки их уже не содержат; показываем, в каких формулах они упоминаются.
Переименование решается псевдонимом (field_aliases): нормализатор читает поле и по новому имени."""
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

MAX_FIELDS = 400
MISSING_AFTER = timedelta(days=3)
MIN_SEEN = 20                         # поле, встреченное реже, не считаем «обычным» — его отсутствие не тревожит


def fields_of(payload: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in payload.items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                out[f"{k}.{k2}"] = type(v2).__name__
        else:
            out[str(k)] = type(v).__name__
    return out


async def observe(db: AsyncSession, rows: list[tuple[str, dict]]) -> None:
    """rows: (source_endpoint, payload) пакета нормализации."""
    seen: dict[str, dict[str, list]] = defaultdict(dict)          # endpoint → поле → [тип, сколько строк]
    for endpoint, payload in rows:
        if not isinstance(payload, dict):
            continue
        for f, t in fields_of(payload).items():
            e = seen[endpoint].setdefault(f, [t, 0])
            e[1] += 1
    now = datetime.now(timezone.utc)
    from app.models import SchemaField
    for endpoint, fs in seen.items():
        baseline = (await db.execute(select(SchemaField.id).where(SchemaField.endpoint == endpoint).limit(1))).first() is None
        for f, (t, n) in list(fs.items())[:MAX_FIELDS]:
            ins = insert(SchemaField).values(endpoint=endpoint, field=f, baseline=baseline, value_type=t, first_seen=now, last_seen=now, seen_count=n)
            await db.execute(ins.on_conflict_do_update(constraint="uq_schema_fields", set_={
                "last_seen": now, "seen_count": SchemaField.seen_count + n, "value_type": t}))


def _in_formulas(field: str, formulas: list[tuple[str, str, str]]) -> list[str]:
    leaf = field.split(".")[-1]
    pat = re.compile(rf"(?<![\w.]){re.escape(leaf)}(?![\w])")
    return [f"{rep}:{code}" for rep, code, expr in formulas if field in expr or pat.search(expr)]


async def report(db: AsyncSession) -> dict:
    from app.models import FieldAlias, SchemaField
    rows = (await db.execute(select(SchemaField).order_by(SchemaField.endpoint, SchemaField.field))).scalars().all()
    formulas = [tuple(r) for r in (await db.execute(text("SELECT report, code, expression FROM calculation_fields WHERE is_active"))).all()]
    latest: dict[str, datetime] = {}
    for r in rows:
        latest[r.endpoint] = max(latest.get(r.endpoint, r.last_seen), r.last_seen)
    new, missing = [], []
    for r in rows:
        base = {"id": r.id, "endpoint": r.endpoint, "field": r.field, "type": r.value_type, "first_seen": r.first_seen.isoformat(),
                "last_seen": r.last_seen.isoformat(), "seen_count": r.seen_count, "acknowledged": r.acknowledged_at is not None}
        if not r.baseline:
            new.append(base)
        if r.seen_count >= MIN_SEEN and latest[r.endpoint] - r.last_seen > MISSING_AFTER:
            missing.append({**base, "used_in": _in_formulas(r.field, formulas)})
    aliases = (await db.execute(select(FieldAlias).order_by(FieldAlias.marketplace, FieldAlias.canonical))).scalars().all()
    return {"new": new, "missing": missing, "endpoints": {e: sum(1 for r in rows if r.endpoint == e) for e in latest},
            "aliases": [{"id": a.id, "marketplace": a.marketplace, "canonical": a.canonical, "alias": a.alias} for a in aliases]}


async def issues(db: AsyncSession) -> list[dict]:
    """Замечания для панели «Проверка расчётов»."""
    rep = await report(db)
    out = []
    for m in rep["missing"]:
        if m["used_in"]:
            out.append({"severity": "error", "report": None, "code": m["field"],
                        "message": f"Поле «{m['field']}» ({m['endpoint']}) перестало приходить, а используется в формулах: {', '.join(m['used_in'][:5])}. Добавьте псевдоним, если поле переименовано."})
        else:
            out.append({"severity": "info", "report": None, "code": m["field"], "message": f"Поле «{m['field']}» ({m['endpoint']}) перестало приходить — в формулах не используется."})
    fresh = [n for n in rep["new"] if not n["acknowledged"]]
    if fresh:
        out.append({"severity": "info", "report": None, "code": "schema:new",
                    "message": f"Новые поля в отчётах маркетплейсов: {', '.join(n['field'] for n in fresh[:8])}{'…' if len(fresh) > 8 else ''}. Они уже доступны в формулах как поля данных."})
    return out
