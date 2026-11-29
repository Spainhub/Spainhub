"""Фильтры отчётов (создаёт администратор во вкладке «Расчёты»).

Фильтр = подпись + поле данных. В панели фильтров дашборда и P&L он показывается списком значений этого поля;
выбранное значение (равно) ограничивает строки данных во всех расчётных значениях отчёта, к которому фильтр относится.
Фильтр WB не влияет на Ozon и наоборот."""
import json
import uuid

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.catalog import REPORTS
from app.models import ReportFilter
from app.services import audit
from app.services import calculations as calc

MAX_PER_REPORT = 10
MAX_SELECTED = 20


async def list_filters(db: AsyncSession, report: str | None = None, *, only_active: bool = False) -> list[ReportFilter]:
    q = select(ReportFilter)
    if report:
        q = q.where(ReportFilter.report == report)
    if only_active:
        q = q.where(ReportFilter.is_active.is_(True))
    return list((await db.execute(q.order_by(ReportFilter.report, ReportFilter.position, ReportFilter.created_at))).scalars())


KINDS = ("select", "text")


async def _check(db: AsyncSession, report: str, name: str, field: str) -> tuple[str, str]:
    calc.check_report(report)
    name, field = name.strip(), field.strip()
    if not name or len(name) > 80:
        raise HTTPException(422, "Укажите название фильтра (до 80 символов)")
    if field not in await calc.catalog_for(db, report, fresh=True):
        raise HTTPException(422, f"Поля «{field}» нет в данных этого отчёта")
    return name, field


async def create(db: AsyncSession, *, report: str, name: str, field: str, kind: str = "select", is_active: bool, user_id, ip) -> ReportFilter:
    name, field = await _check(db, report, name, field)
    _kind(kind)
    existing = await list_filters(db, report)
    if len(existing) >= MAX_PER_REPORT:
        raise HTTPException(422, f"Не более {MAX_PER_REPORT} фильтров на отчёт")
    if any(f.name.lower() == name.lower() for f in existing):
        raise HTTPException(409, f"Фильтр «{name}» уже есть в этом отчёте")
    f = ReportFilter(report=report, name=name, field=field, kind=kind, is_active=is_active, position=max([x.position for x in existing], default=0) + 10, created_by=user_id)
    db.add(f)
    await db.flush()
    audit.record(db, "report_filter.created", actor=user_id, ip=ip, report=report, name=name, field=field)
    return f


def _kind(kind: str) -> None:
    if kind not in KINDS:
        raise HTTPException(422, "Тип фильтра: список значений или поле ввода")


async def get(db: AsyncSession, report: str, filter_id: uuid.UUID) -> ReportFilter:
    f = (await db.execute(select(ReportFilter).where(ReportFilter.id == filter_id, ReportFilter.report == report))).scalar_one_or_none()
    if f is None:
        raise HTTPException(404, "Фильтр не найден")
    return f


async def update(db: AsyncSession, *, report: str, filter_id: uuid.UUID, name: str, field: str, kind: str = "select", is_active: bool, position: int | None, user_id, ip) -> ReportFilter:
    f = await get(db, report, filter_id)
    name, field = await _check(db, report, name, field)
    if any(x.id != f.id and x.name.lower() == name.lower() for x in await list_filters(db, report)):
        raise HTTPException(409, f"Фильтр «{name}» уже есть в этом отчёте")
    _kind(kind)
    f.name, f.field, f.kind, f.is_active = name, field, kind, is_active
    if position is not None:
        f.position = position
    audit.record(db, "report_filter.updated", actor=user_id, ip=ip, report=report, name=name, field=field)
    await db.flush()
    return f


async def delete(db: AsyncSession, *, report: str, filter_id: uuid.UUID, user_id, ip) -> None:
    f = await get(db, report, filter_id)
    audit.record(db, "report_filter.deleted", actor=user_id, ip=ip, report=report, name=f.name)
    await db.delete(f)


async def selected(db: AsyncSession, raw: str | None) -> list[dict]:
    """Выбранные в панели значения (JSON [{"id": "...", "value": "..."}]) → условия отбора [{report, field, op, value}].
    Неактивные и несуществующие фильтры игнорируются; пустое значение = «все»."""
    if not raw:
        return []
    try:
        items = json.loads(raw)
        assert isinstance(items, list) and len(items) <= MAX_SELECTED
        pairs = [(uuid.UUID(str(i["id"])), str(i["value"]).strip()) for i in items if str(i.get("value", "")).strip()]
        assert all(len(v) <= 500 for _, v in pairs)
    except Exception:
        raise HTTPException(422, "Некорректные значения фильтров")
    if not pairs:
        return []
    rows = {f.id: f for f in await list_filters(db, only_active=True)}
    out = []
    for fid, value in pairs:
        f = rows.get(fid)
        if f is not None:
            out.append({"report": f.report, "field": f.field, "op": "contains" if f.kind == "text" else "=", "value": value})
    return out


async def values(db: AsyncSession, org_id: uuid.UUID, filter_id: uuid.UUID, q: str = "", limit: int = 100) -> list[str]:
    """Значения поля фильтра из данных ЭТОЙ организации (частые сверху) — содержимое списка в панели фильтров."""
    f = (await db.execute(select(ReportFilter).where(ReportFilter.id == filter_id, ReportFilter.is_active.is_(True)))).scalar_one_or_none()
    if f is None:
        raise HTTPException(404, "Фильтр не найден")
    rows = (await db.execute(text(
        "SELECT v FROM (SELECT (r.payload #>> CAST(:path AS text[])) AS v, count(*) AS n FROM raw_records r "
        "JOIN financial_transactions ft ON ft.raw_record_id = r.id WHERE ft.marketplace = :mp AND ft.organization_id = :org GROUP BY 1) t "
        "WHERE v IS NOT NULL AND v <> '' AND (:q = '' OR v ILIKE '%' || :q || '%') ORDER BY n DESC, v LIMIT :lim"),
        {"path": f.field.split("."), "mp": f.report, "org": org_id, "q": q.strip()[:100], "lim": min(max(limit, 1), 300)})).scalars().all()
    return [str(v) for v in rows]


def titles() -> dict[str, str]:
    return dict(REPORTS)
