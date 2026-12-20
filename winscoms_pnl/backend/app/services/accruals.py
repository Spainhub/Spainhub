"""Начисления Ozon: разбор сырых записей в строки (accrual_lines), справочник типов, выбор отправлений для догрузки.

Код только раскладывает данные; статьи и формулы задаёт суперадминистратор (accrual_classes / accrual_line_map)."""
import uuid

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.integrations.ozon import accruals as acc
from app.models import AccrualLine, AccrualType, RawRecord

CHUNK = 4000


def build_rows(org_id: uuid.UUID, account_id: uuid.UUID, raw_id: int, endpoint: str, payload: dict) -> list[dict]:
    parsed = acc.parse_day(payload) if endpoint == acc.DAY_ENDPOINT else acc.parse_posting(payload)
    return [
        {
            "organization_id": org_id, "seller_account_id": account_id, "raw_record_id": raw_id, "marketplace": "ozon",
            "source": ln.source, "scope": ln.scope, "line_code": ln.line_code, "type_id": ln.type_id, "component": ln.component,
            "accrual_id": parsed.accrual_id, "accrued_category": parsed.accrued_category, "unit_number": parsed.unit_number,
            "entry_date": ln.entry_date, "sku": ln.sku, "quantity": ln.quantity, "amount": ln.amount, "currency": ln.currency,
            "seller_price": ln.seller_price, "issues": ln.issues, "version": acc.LINES_VERSION,
        }
        for ln in parsed.lines
    ]


async def _insert(db: AsyncSession, rows: list[dict]) -> None:
    for i in range(0, len(rows), CHUNK):
        await db.execute(pg_insert(AccrualLine).values(rows[i : i + CHUNK]))


async def build_lines(db: AsyncSession, *, org_id: uuid.UUID, account_id: uuid.UUID, raw_ids: list[int]) -> int:
    """Строки для только что сохранённых сырых записей. Старые строки этих записей (если есть) заменяются."""
    if not raw_ids:
        return 0
    total = 0
    for i in range(0, len(raw_ids), 2000):
        part = raw_ids[i : i + 2000]
        recs = (await db.execute(select(RawRecord.id, RawRecord.source_endpoint, RawRecord.payload).where(
            RawRecord.id.in_(part), RawRecord.seller_account_id == account_id))).all()
        await db.execute(delete(AccrualLine).where(AccrualLine.raw_record_id.in_(part)))
        rows = [r for rid, ep, pl in recs if ep in acc.ACCRUAL_ENDPOINTS for r in build_rows(org_id, account_id, rid, ep, pl)]
        await _insert(db, rows)
        total += len(rows)
    return total


async def rebuild_lines(db: AsyncSession, *, org_id: uuid.UUID | None = None, account_id: uuid.UUID | None = None) -> int:
    """Пересобирает строки из сырых данных (изменился разбор или нужно восстановить). Сырьё не меняется."""
    q = select(RawRecord.id, RawRecord.organization_id, RawRecord.seller_account_id, RawRecord.source_endpoint, RawRecord.payload).where(
        RawRecord.source_endpoint.in_(acc.ACCRUAL_ENDPOINTS))
    d = delete(AccrualLine)
    if org_id is not None:
        q, d = q.where(RawRecord.organization_id == org_id), d.where(AccrualLine.organization_id == org_id)
    if account_id is not None:
        q, d = q.where(RawRecord.seller_account_id == account_id), d.where(AccrualLine.seller_account_id == account_id)
    await db.execute(d)
    total, last = 0, 0
    while True:                                   # порциями по id: курсор не держится открытым во время вставки
        batch = (await db.execute(q.where(RawRecord.id > last).order_by(RawRecord.id).limit(2000))).all()
        if not batch:
            return total
        rows = [r for rid, oid, aid, ep, pl in batch for r in build_rows(oid, aid, rid, ep, pl)]
        await _insert(db, rows)
        total += len(rows)
        last = batch[-1][0]


async def save_types(db: AsyncSession, types: list[dict]) -> int:
    """Справочник типов: добавляем новые и обновляем изменившиеся; тип, пропавший из ответа, остаётся (на него ссылаются старые строки)."""
    n = 0
    for t in types:
        tid = t.get("id")
        if isinstance(tid, bool) or not isinstance(tid, int):
            continue
        vals = {"marketplace": "ozon", "type_id": tid, "name": t.get("name"), "description": t.get("description"), "payload": t}
        stmt = pg_insert(AccrualType).values(**vals)
        await db.execute(stmt.on_conflict_do_update(
            index_elements=["marketplace", "type_id"],
            set_={"name": stmt.excluded.name, "description": stmt.excluded.description, "payload": stmt.excluded.payload, "updated_at": text("now()")}))
        n += 1
    return n


_PENDING = text("""
WITH d AS (
    SELECT payload->>'unit_number' AS pn, max(fetched_at) AS f
    FROM raw_records
    WHERE seller_account_id = :acc AND source_endpoint = :day_ep
      AND payload->>'unit_number' IS NOT NULL AND payload->>'unit_number' <> ''
      AND jsonb_typeof(payload->'posting') = 'object' AND payload->'posting' <> '{}'::jsonb
    GROUP BY 1
)
SELECT pn FROM d
WHERE f > coalesce((SELECT max(p.fetched_at) FROM raw_records p
                    WHERE p.seller_account_id = :acc AND p.source_endpoint = :post_ep AND p.payload->>'_posting' = d.pn), '-infinity')
ORDER BY pn
LIMIT :n
""")


async def pending_postings(db: AsyncSession, *, account_id: uuid.UUID, limit: int) -> list[str]:
    """Отправления из начислений дня, по которым начисления ещё не загружались или появились новее загруженных."""
    res = await db.execute(_PENDING, {"acc": account_id, "day_ep": acc.DAY_ENDPOINT, "post_ep": acc.POSTINGS_ENDPOINT, "n": limit})
    return [r[0] for r in res.all()]
