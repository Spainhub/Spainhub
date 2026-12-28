"""Суперадминистратор: начисления Ozon — сырые данные, справочник типов, статьи и привязка строк к статьям, конструктор отчётов.

Код не решает, что показывать пользователям: он отдаёт суммы строк начислений в разрезах, которые выбрал администратор
(период, магазин, товар, тип, статья…), и хранит его правила (accrual_classes / accrual_line_map). Строка без статьи
не пропадает — попадает в «Не классифицировано», поэтому итоги отчёта всегда равны сумме всех выбранных строк."""
import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_platform_admin
from app.db.session import get_session
from app.integrations.ozon.accruals import DAY_ENDPOINT, POSTINGS_ENDPOINT
from app.integrations.ozon.products import PRODUCTS_ENDPOINT
from app.models import AccrualClass, AccrualLineMap
from app.services import accruals as svc
from app.services.auth import AuthContext

router = APIRouter(prefix="/admin/accruals", tags=["accruals-admin"])
MP = "ozon"
UNCLASSIFIED = "_none"
_CODE = r"^[A-Za-z0-9_\-]+$"
_LINE = r"^[A-Za-z0-9_.:]+$"


# ------------------------------- статьи и привязка -------------------------------
class ClassIn(BaseModel):
    code: str = Field(min_length=1, max_length=40, pattern=_CODE)
    title: str = Field(min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=1000)
    position: int = 0


class MapIn(BaseModel):
    line_code: str = Field(min_length=1, max_length=80, pattern=_LINE)
    class_code: str | None = Field(default=None, max_length=40)       # None — снять привязку


@router.get("/classes")
async def list_classes(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    rows = (await db.execute(select(AccrualClass).order_by(AccrualClass.position, AccrualClass.code))).scalars()
    return [{"code": r.code, "title": r.title, "note": r.note, "position": r.position} for r in rows]


@router.put("/classes")
async def upsert_classes(body: Annotated[list[ClassIn], Body(max_length=500)], _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    if any(c.code == UNCLASSIFIED for c in body):
        raise HTTPException(422, f"Код «{UNCLASSIFIED}» зарезервирован для строк без статьи")
    for c in body:
        stmt = pg_insert(AccrualClass).values(code=c.code, title=c.title, note=c.note, position=c.position)
        await db.execute(stmt.on_conflict_do_update(index_elements=["code"], set_={
            "title": stmt.excluded.title, "note": stmt.excluded.note, "position": stmt.excluded.position, "updated_at": text("now()")}))
    return await list_classes(_, db)


@router.delete("/classes/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_class(code: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Удаляет статью вместе с привязками к ней; строки начислений остаются и вернутся в «Не классифицировано»."""
    await db.execute(delete(AccrualClass).where(AccrualClass.code == code))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/mapping")
async def set_mapping(body: Annotated[list[MapIn], Body(max_length=2000)], _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    known = set((await db.execute(select(AccrualClass.code))).scalars())
    bad = sorted({m.class_code for m in body if m.class_code and m.class_code not in known})
    if bad:
        raise HTTPException(422, f"Нет статьи: {', '.join(bad)}")
    for m in body:
        if m.class_code is None:
            await db.execute(delete(AccrualLineMap).where(AccrualLineMap.marketplace == MP, AccrualLineMap.line_code == m.line_code))
            continue
        stmt = pg_insert(AccrualLineMap).values(marketplace=MP, line_code=m.line_code, class_code=m.class_code)
        await db.execute(stmt.on_conflict_do_update(index_elements=["marketplace", "line_code"],
                                                    set_={"class_code": stmt.excluded.class_code, "updated_at": text("now()")}))
    return {"updated": len(body)}


@router.post("/mapping/preview")
async def preview_mapping(body: Annotated[list[MapIn], Body(max_length=2000)], org_id: uuid.UUID | None = None, limit: int = Query(100, ge=1, le=500),
                          _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Что изменится от привязки, если её применить: суммы по статьям «было/станет», строки, которые переедут, и что останется
    без статьи. Ничего не сохраняет (в отличие от PUT /mapping). org_id — посчитать на данных одной организации."""
    classes = {c.code: c.title for c in (await db.execute(select(AccrualClass))).scalars()}
    bad = sorted({m.class_code for m in body if m.class_code and m.class_code not in classes})
    if bad:
        raise HTTPException(422, f"Нет статьи: {', '.join(bad)}")
    org = "AND l.organization_id = :org" if org_id else ""
    rows = (await db.execute(text(f"""
        SELECT l.line_code, coalesce(m.class_code, :none) AS cur, min(t.name) AS name, coalesce(l.currency, '—') AS cur_code,
               count(*) AS n, coalesce(sum(l.amount), 0) AS amount
        FROM accrual_lines l
        LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code
        LEFT JOIN accrual_types t ON t.marketplace = l.marketplace AND t.type_id = l.type_id
        WHERE l.marketplace = :mp {org} GROUP BY 1, 2, 4"""), {"mp": MP, "none": UNCLASSIFIED, **({"org": org_id} if org_id else {})})).all()
    new = {m.line_code: (m.class_code or UNCLASSIFIED) for m in body}
    before: dict[tuple[str, str], list] = {}
    after: dict[tuple[str, str], list] = {}
    moved, unmapped = [], []
    for code, cur, name, ccy, n, amount in rows:
        nxt = new.get(code, cur)
        for acc, cls in ((before, cur), (after, nxt)):
            e = acc.setdefault((cls, ccy), [0, 0])
            e[0] += n
            e[1] += amount
        if nxt != cur:
            moved.append({"line_code": code, "name": name, "currency": ccy, "lines": n, "amount": str(amount), "from": cur, "to": nxt})
        if nxt == UNCLASSIFIED:
            unmapped.append({"line_code": code, "name": name, "currency": ccy, "lines": n, "amount": str(amount)})
    out = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key, [0, 0]), after.get(key, [0, 0])
        out.append({"class_code": key[0], "title": classes.get(key[0], "Не классифицировано"), "currency": key[1],
                    "before": {"lines": b[0], "amount": str(b[1])}, "after": {"lines": a[0], "amount": str(a[1])}, "delta": str(a[1] - b[1]), "changed": a != b})
    unmapped.sort(key=lambda x: -abs(float(x["amount"])))
    moved.sort(key=lambda x: -abs(float(x["amount"])))
    total_b = sum((v[1] for v in before.values()), 0)
    total_a = sum((v[1] for v in after.values()), 0)
    return {"classes": out, "moved": moved[:limit], "moved_total": len(moved), "unmapped_after": unmapped[:limit], "unmapped_total": len(unmapped),
            "totals_equal": total_b == total_a}                       # перераспределение между статьями не меняет общую сумму


@router.get("/catalog")
async def catalog(org_id: uuid.UUID | None = None, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Какие строки начислений реально встречаются (ключ, тип из справочника, число строк, сумма) и к какой статье привязаны."""
    where, args = "", {"mp": MP}
    if org_id:
        where, args["org"] = "AND l.organization_id = :org", org_id
    rows = (await db.execute(text(f"""
        SELECT l.line_code, min(l.type_id), min(t.name), min(t.description), array_agg(DISTINCT l.scope), array_agg(DISTINCT l.source),
               count(*), sum(l.amount), min(l.currency), min(m.class_code)
        FROM accrual_lines l
        LEFT JOIN accrual_types t ON t.marketplace = l.marketplace AND t.type_id = l.type_id
        LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code
        WHERE l.marketplace = :mp {where}
        GROUP BY l.line_code ORDER BY l.line_code"""), args)).all()
    seen = {r[0] for r in rows}
    unseen = (await db.execute(text("SELECT type_id, name, description FROM accrual_types WHERE marketplace = :mp ORDER BY type_id"), {"mp": MP})).all()
    return {
        "lines": [{"line_code": r[0], "type_id": r[1], "name": r[2], "description": r[3], "scopes": sorted(r[4]), "sources": sorted(r[5]),
                   "count": r[6], "amount": str(r[7]), "currency": r[8], "class_code": r[9]} for r in rows],
        "unclassified": sum(1 for r in rows if r[9] is None),
        "types_without_lines": [{"type_id": t[0], "name": t[1], "description": t[2]} for t in unseen if f"type:{t[0]}" not in seen],
    }


# ------------------------------- конструктор отчётов -------------------------------
_DIMS: dict[str, tuple[str, str]] = {
    # ключ → (выражение, нужные соединения)
    "organization": ("o.name", "org"),
    "account": ("a.name", "acc"),
    "source": ("l.source", ""),
    "scope": ("l.scope", ""),
    "line_code": ("l.line_code", ""),
    "type": ("coalesce(t.name, l.line_code)", "type"),
    "class": ("coalesce(c.title, 'Не классифицировано')", "class"),
    "class_code": (f"coalesce(m.class_code, '{UNCLASSIFIED}')", "map"),
    "category": ("coalesce(l.accrued_category, '—')", ""),
    "sku": ("coalesce(l.sku::text, '—')", ""),
    "product": ("coalesce(p.vendor_code, l.sku::text, '—')", "prod"),
    "posting": ("coalesce(l.unit_number, '—')", ""),
    "currency": ("coalesce(l.currency, '—')", ""),
}
_JOINS = {
    "org": "JOIN organizations o ON o.id = l.organization_id",
    "acc": "JOIN seller_accounts a ON a.id = l.seller_account_id",
    "type": "LEFT JOIN accrual_types t ON t.marketplace = l.marketplace AND t.type_id = l.type_id",
    "map": "LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code",
    "class": "LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code "
             "LEFT JOIN accrual_classes c ON c.code = m.class_code",
    "prod": """LEFT JOIN (SELECT DISTINCT ON (seller_account_id, sku) seller_account_id, sku, vendor_code
                          FROM financial_transactions WHERE sku IS NOT NULL ORDER BY seller_account_id, sku, entry_date DESC) p
                    ON p.seller_account_id = l.seller_account_id AND p.sku = l.sku::text""",
}
_PERIODS = {"day": "day", "week": "week", "month": "month", "year": "year"}


class Filters(BaseModel):
    source: list[str] = Field(default_factory=list, max_length=10)
    scope: list[str] = Field(default_factory=list, max_length=20)
    class_code: list[str] = Field(default_factory=list, max_length=100)     # _none — без статьи
    line_code: list[str] = Field(default_factory=list, max_length=200)
    category: list[str] = Field(default_factory=list, max_length=50)
    currency: list[str] = Field(default_factory=list, max_length=10)
    sku: list[int] = Field(default_factory=list, max_length=500)


class ReportIn(BaseModel):
    date_from: date
    date_to: date
    org_id: uuid.UUID | None = None
    account_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    period: str = Field(default="none", pattern="^(none|day|week|month|year)$")
    dimensions: list[str] = Field(default_factory=list, max_length=6)
    filters: Filters = Field(default_factory=Filters)
    limit: int = Field(default=1000, ge=1, le=5000)
    # колонки отчёта «Товары», в которых лежит SKU из начислений (например «FBO Ozon SKU ID», «FBS Ozon SKU ID»); нужны для разрезов attr:<колонка>
    product_keys: list[str] = Field(default_factory=list, max_length=3)


ATTR = "attr:"


async def product_columns(db: AsyncSession) -> list[str]:
    """Заголовки колонок последнего загруженного отчёта «Товары» (по свежим строкам)."""
    rows = await db.execute(text(r"""SELECT DISTINCT k FROM (SELECT payload FROM raw_records WHERE source_endpoint = :ep ORDER BY id DESC LIMIT 200) r,
                                    LATERAL jsonb_object_keys(r.payload) k WHERE k NOT LIKE '\_%' ORDER BY 1"""), {"ep": PRODUCTS_ENDPOINT})
    return [r[0] for r in rows.all()]


@router.get("/dimensions")
async def dimensions(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return {"dimensions": sorted(_DIMS), "periods": ["none", *_PERIODS], "filters": list(Filters.model_fields), "product_columns": await product_columns(db)}


@router.post("/report")
async def report(body: ReportIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Суммы строк начислений за период в выбранных разрезах. Валюты не смешиваются (валюта — всегда отдельная колонка)."""
    if body.date_to < body.date_from:
        raise HTTPException(422, "Дата «по» раньше даты «с»")
    attrs = [d[len(ATTR):] for d in body.dimensions if d.startswith(ATTR)]
    if attrs or body.product_keys:
        known = set(await product_columns(db))
        bad = [c for c in [*attrs, *body.product_keys] if c not in known]
        if bad:
            raise HTTPException(422, f"Нет такой колонки в отчёте «Товары»: {', '.join(bad)}")
        if attrs and not body.product_keys:
            raise HTTPException(422, "Для свойств товара укажите колонки с SKU (product_keys)")
    unknown = [d for d in body.dimensions if d not in _DIMS and not d.startswith(ATTR)]
    if unknown or len(set(body.dimensions)) != len(body.dimensions):
        raise HTTPException(422, f"Неизвестные или повторяющиеся разрезы: {', '.join(unknown) or 'повтор'}")
    f = body.filters
    need = {"map"} if f.class_code else set()
    where, args = ["l.marketplace = :mp", "l.entry_date BETWEEN :d1 AND :d2"], {"mp": MP, "d1": body.date_from, "d2": body.date_to, "lim": body.limit}
    if body.org_id:
        where.append("l.organization_id = :org")
        args["org"] = body.org_id
    if body.account_ids:
        where.append("l.seller_account_id = ANY(:accs)")
        args["accs"] = body.account_ids
    for col, vals in (("l.source", f.source), ("l.scope", f.scope), ("l.line_code", f.line_code), ("l.accrued_category", f.category),
                      ("l.currency", f.currency), ("l.sku", f.sku)):
        if vals:
            key = f"f_{len(args)}"
            where.append(f"{col} = ANY(:{key})")
            args[key] = vals
    if f.class_code:
        args["cls"] = f.class_code
        where.append(f"coalesce(m.class_code, '{UNCLASSIFIED}') = ANY(:cls)")
    sel, grp = [], []
    for i, d in enumerate(body.dimensions):
        if d.startswith(ATTR):
            args[f"attr{i}"] = d[len(ATTR):]
            need.add("pm")
            sel.append(f"coalesce(pm.p->>:attr{i}, '—') AS d{i}")
            grp.append(f"d{i}")
            continue
        expr, join = _DIMS[d]
        if join:
            need.add(join)
        sel.append(f"{expr} AS d{i}")
        grp.append(f"d{i}")
    if body.period != "none":
        sel.insert(0, f"date_trunc('{_PERIODS[body.period]}', l.entry_date)::date AS period")
        grp.insert(0, "period")
    sel.append("coalesce(l.currency, '—') AS cur")
    grp.append("cur")
    if "class" in need:
        need.discard("map")                       # соединение «class» уже содержит привязку
    joins = " ".join(_JOINS[j] for j in ("org", "acc", "type", "prod", "class", "map") if j in need)
    with_sql, joins_main = "", joins
    if "pm" in need:                                   # свойства товара из отчёта «Товары»: по SKU из любой выбранной колонки
        keys = body.product_keys
        for i, k in enumerate(keys):
            args[f"pk{i}"] = k
        args["pep"] = PRODUCTS_ENDPOINT
        vals = ", ".join(f"(r.payload->>:pk{i})" for i in range(len(keys)))
        with_sql = f"""WITH pm AS (SELECT DISTINCT ON (r.seller_account_id, v.k) r.seller_account_id, v.k, r.payload AS p
                       FROM raw_records r CROSS JOIN LATERAL (VALUES {vals}) v(k)
                       WHERE r.source_endpoint = :pep AND v.k IS NOT NULL AND v.k <> '' ORDER BY r.seller_account_id, v.k, r.id) """
        joins_main = joins + " LEFT JOIN pm ON pm.seller_account_id = l.seller_account_id AND pm.k = l.sku::text"
    sql = f"""{with_sql}SELECT {', '.join(sel)}, sum(l.amount) AS amount, count(*) AS lines
              FROM accrual_lines l {joins_main} WHERE {' AND '.join(where)}
              GROUP BY {', '.join(grp)} ORDER BY {', '.join(grp)} LIMIT :lim"""
    rows = (await db.execute(text(sql), args)).mappings().all()
    totals = (await db.execute(text(f"""SELECT coalesce(l.currency, '—'), sum(l.amount), count(*) FROM accrual_lines l {joins}
                                        WHERE {' AND '.join(where)} GROUP BY 1 ORDER BY 1"""), args)).all()
    out = []
    for r in rows:
        item = {"amount": str(r["amount"]), "lines": r["lines"], "currency": r["cur"], "dims": {d: r[f"d{i}"] for i, d in enumerate(body.dimensions)}}
        if body.period != "none":
            item["period"] = r["period"].isoformat() if r["period"] else None
        out.append(item)
    return {"rows": out, "truncated": len(rows) >= body.limit, "totals": [{"currency": t[0], "amount": str(t[1]), "lines": t[2]} for t in totals]}


# ------------------------------- сырые данные и контроль -------------------------------
@router.get("/raw")
async def raw_list(endpoint: str = Query(pattern="^(by_day|postings|products)$"), org_id: uuid.UUID | None = None, account_id: uuid.UUID | None = None,
                   day: date | None = None, posting: str | None = Query(default=None, max_length=80),
                   limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                   _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Сырые ответы Ozon по начислениям (без изменений) с числом разобранных строк."""
    where, args = ["r.source_endpoint = :ep"], {"ep": {"by_day": DAY_ENDPOINT, "postings": POSTINGS_ENDPOINT, "products": PRODUCTS_ENDPOINT}[endpoint], "lim": limit, "off": offset}
    if org_id:
        where.append("r.organization_id = :org")
        args["org"] = org_id
    if account_id:
        where.append("r.seller_account_id = :acc")
        args["acc"] = account_id
    if day:
        where.append("r.payload->>'_day' = :day")
        args["day"] = day.isoformat()
    if posting:
        where.append("(r.payload->>'_posting' = :pn OR r.payload->>'unit_number' = :pn)")
        args["pn"] = posting
    w = " AND ".join(where)
    total = (await db.execute(text(f"SELECT count(*) FROM raw_records r WHERE {w}"), args)).scalar()
    rows = (await db.execute(text(f"""SELECT r.id, r.source_id, r.payload, r.fetched_at, r.seller_account_id,
               (SELECT count(*) FROM accrual_lines l WHERE l.raw_record_id = r.id)
        FROM raw_records r WHERE {w} ORDER BY r.id DESC LIMIT :lim OFFSET :off"""), args)).all()
    return {"total": total, "items": [{"id": r[0], "source_id": r[1], "payload": r[2], "fetched_at": r[3].isoformat(),
                                      "account_id": str(r[4]), "lines": r[5]} for r in rows]}


@router.get("/accounts")
async def accounts(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Магазины Ozon всех кабинетов и сколько у них строк начислений — чтобы выбрать, что смотреть."""
    rows = (await db.execute(text("""SELECT a.id, a.name, o.id, o.name, a.last_sync_at, a.status,
              (SELECT count(*) FROM accrual_lines l WHERE l.seller_account_id = a.id)
        FROM seller_accounts a JOIN organizations o ON o.id = a.organization_id
        WHERE a.marketplace = 'ozon' ORDER BY o.name, a.name"""))).all()
    return [{"id": str(r[0]), "name": r[1], "org_id": str(r[2]), "org": r[3], "last_sync_at": r[4].isoformat() if r[4] else None,
             "status": r[5], "lines": r[6]} for r in rows]


@router.get("/coverage")
async def coverage(account_id: uuid.UUID, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Что загружено по магазину: дни начислений, отправления, строки с замечаниями и контроль «итог начисления = сумма строк»."""
    a = {"acc": account_id, "d": DAY_ENDPOINT, "p": POSTINGS_ENDPOINT}
    days = (await db.execute(text("""SELECT count(DISTINCT payload->>'_day'), min(payload->>'_day'), max(payload->>'_day'), count(*)
                                     FROM raw_records WHERE seller_account_id = :acc AND source_endpoint = :d"""), a)).one()
    posts = (await db.execute(text("""SELECT count(*), count(*) FILTER (WHERE jsonb_array_length(coalesce(payload->'accruals', '[]'::jsonb)) = 0)
                                      FROM raw_records WHERE seller_account_id = :acc AND source_endpoint = :p"""), a)).one()
    pending = len(await svc.pending_postings(db, account_id=account_id, limit=100000))
    prod = (await db.execute(text("""SELECT count(*), max(payload->>'_loaded') FROM raw_records WHERE seller_account_id = :acc AND source_endpoint = :pe"""),
                             {"acc": account_id, "pe": PRODUCTS_ENDPOINT})).one()
    issues = (await db.execute(text("""SELECT count(*) FROM accrual_lines WHERE seller_account_id = :acc AND issues <> '[]'::jsonb"""), a)).scalar()
    # контроль: итог начисления (total_amount) против суммы его строк по типам (без компонентов блока товара и без самого итога)
    mism = (await db.execute(text("""
        SELECT count(*) FROM (
          SELECT l.raw_record_id,
                 sum(l.amount) FILTER (WHERE l.scope = 'total') AS total,
                 sum(l.amount) FILTER (WHERE l.scope IN ('item', 'container', 'non_item', 'posting_delivery') AND l.type_id IS NOT NULL) AS parts
          FROM accrual_lines l WHERE l.seller_account_id = :acc AND l.source = 'by_day' GROUP BY l.raw_record_id
        ) x WHERE total IS NOT NULL AND abs(total - coalesce(parts, 0)) > 0.01"""), a)).scalar()
    return {"accrual_days": days[0], "first_day": days[1], "last_day": days[2], "accrual_records": days[3],
            "products": prod[0], "products_loaded": prod[1],
            "postings_loaded": posts[0], "postings_empty": posts[1], "postings_pending": pending,
            "lines_with_issues": issues, "records_total_differs_from_parts": mism}


@router.post("/rebuild")
async def rebuild(org_id: uuid.UUID | None = None, account_id: uuid.UUID | None = None,
                  _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Пересобирает строки из сырых данных (после изменения разбора). Сырые записи не меняются."""
    return {"lines": await svc.rebuild_lines(db, org_id=org_id, account_id=account_id)}

