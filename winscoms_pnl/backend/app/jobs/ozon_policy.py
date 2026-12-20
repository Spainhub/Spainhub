"""Правила накопления данных Ozon: режим загрузки, покрытие дней, отсутствие двойного счёта, хранение.

Источники одного месяца:
  * дневные строки (Premium) — по одной выгрузке на день;
  * месячные строки (базовый метод) — одна выгрузка на месяц.
Один и тот же период не должен считаться дважды, поэтому на каждый месяц выбирается ОДИН источник:
  1. Все дни месяца загружены дневным методом (ozon_loaded_days) → остаются дневные строки, месячные удаляются.
  2. Иначе, если есть месячные строки → остаются месячные, дневные строки этого месяца и их отметки удаляются
     (частичные дни поверх полного месяца дали бы двойной счёт, а удалить «лишние» дни из месяца нельзя).
  3. Иначе (текущий месяц, месячного отчёта ещё нет) → остаются дневные строки.
Месячный отчёт перезагружается при каждом обновлении, поэтому месяц, потерявший дневные строки по возрасту,
восстанавливается из месячного отчёта.

Хранение (только при ozon_keep_history=False; по умолчанию история хранится без срока): месячные строки старше `ozon_full_months` полных месяцев и дневные старше `ozon_daily_retention_days` дней удаляются.
Удаление raw_records каскадно убирает нормализованные транзакции и суммы.
"""
import logging
import uuid
from calendar import monthrange
from datetime import date, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.integrations.ozon.client import DAY_ENDPOINT, MONTH_ENDPOINT, ROW_SPACE, MONTH_ROW_SPACE, day_base, month_base
from app.jobs.periods import add_months
from app.services import accruals, reconciliation
from app.models import OzonLoadedDay, RawRecord, SellerAccount, SyncJob

log = logging.getLogger("winscoms.ozon.policy")


async def apply_page_meta(db: AsyncSession, job: SyncJob, account: SellerAccount, meta: dict | None, now: datetime) -> None:
    """Режим загрузки и отметки загруженных дней по результату шага."""
    if not meta:
        return
    if meta.get("accrual_types") is not None:
        await accruals.save_types(db, meta["accrual_types"])
    if meta.get("balance"):
        b = meta["balance"]
        await reconciliation.save_ozon(db, account.organization_id, account.id, date.fromisoformat(b["from"]), date.fromisoformat(b["to"]), b["data"])
    mode = meta.get("mode")
    if mode in ("premium", "base"):
        if account.ozon_mode != mode:
            log.info("ozon mode switched", extra={"ctx": {"account": str(account.id), "from": account.ozon_mode, "to": mode}})
        account.ozon_mode, account.ozon_mode_checked_at, job.mode = mode, now, mode
    if meta.get("loaded_day"):
        await db.execute(pg_insert(OzonLoadedDay).values(
            seller_account_id=account.id, organization_id=account.organization_id, day=date.fromisoformat(meta["loaded_day"]),
        ).on_conflict_do_update(index_elements=["seller_account_id", "day"], set_={"loaded_at": func.now()}))


def _month_range(m: date) -> tuple[int, int]:
    b = month_base(m)
    return b, b + MONTH_ROW_SPACE - 1


def _day_range(m: date) -> tuple[int, int]:
    return day_base(m), day_base(date(m.year, m.month, monthrange(m.year, m.month)[1])) + ROW_SPACE - 1


async def _delete_raw(db: AsyncSession, account_id: uuid.UUID, endpoint: str, lo: int, hi: int) -> int:
    res = await db.execute(delete(RawRecord).where(
        RawRecord.seller_account_id == account_id, RawRecord.source_endpoint == endpoint, RawRecord.source_id.between(lo, hi)))
    return res.rowcount or 0


async def _count_raw(db: AsyncSession, account_id: uuid.UUID, endpoint: str, lo: int, hi: int) -> int:
    return (await db.execute(select(func.count()).select_from(RawRecord).where(
        RawRecord.seller_account_id == account_id, RawRecord.source_endpoint == endpoint, RawRecord.source_id.between(lo, hi)))).scalar_one()


async def reconcile(db: AsyncSession, org_id: uuid.UUID, account_id: uuid.UUID, today: date) -> None:
    """Хранение + выбор единственного источника на месяц. Идемпотентно; вызывается по завершении задания."""
    cfg = get_settings()
    first_kept = add_months(today, -cfg.ozon_full_months)                 # старейший сохраняемый полный месяц
    daily_cutoff = today - timedelta(days=cfg.ozon_daily_retention_days)

    # 1. хранение (по умолчанию история хранится без срока; удаление включается ozon_keep_history=False)
    if not cfg.ozon_keep_history:
        await _delete_raw(db, account_id, MONTH_ENDPOINT, 0, month_base(first_kept) - 1)
        await _delete_raw(db, account_id, DAY_ENDPOINT, 0, day_base(daily_cutoff) - 1)
        await db.execute(delete(OzonLoadedDay).where(OzonLoadedDay.seller_account_id == account_id, OzonLoadedDay.day < daily_cutoff))

    # 2. один источник на месяц (от старейшего сохраняемого до текущего)
    m, current = first_kept, add_months(today, 0)
    while m <= current:
        days_in_month = monthrange(m.year, m.month)[1]
        last_day = date(m.year, m.month, days_in_month)
        covered = (await db.execute(select(func.count()).select_from(OzonLoadedDay).where(
            OzonLoadedDay.seller_account_id == account_id, OzonLoadedDay.day.between(m, last_day)))).scalar_one()
        has_month = await _count_raw(db, account_id, MONTH_ENDPOINT, *_month_range(m)) > 0
        if has_month and covered == days_in_month and last_day < today:
            n = await _delete_raw(db, account_id, MONTH_ENDPOINT, *_month_range(m))
            log.info("ozon month replaced by daily data", extra={"ctx": {"month": m.strftime("%Y-%m"), "deleted": n}})
        elif has_month:
            n = await _delete_raw(db, account_id, DAY_ENDPOINT, *_day_range(m))
            await db.execute(delete(OzonLoadedDay).where(OzonLoadedDay.seller_account_id == account_id, OzonLoadedDay.day.between(m, last_day)))
            if n:
                log.info("ozon partial daily rows dropped in favour of month", extra={"ctx": {"month": m.strftime("%Y-%m"), "deleted": n}})
        m = add_months(m, 1)
