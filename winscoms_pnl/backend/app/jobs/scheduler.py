"""Ежедневное создание заданий синхронизации (запускается воркером). Первичная загрузка (3 месяца) ставится сразу
при подключении ключа (см. services.seller_accounts.ensure_initial); если она не завершилась успешно — повторяется здесь.

Идемпотентно: одно daily-задание на аккаунт в сутки (по МСК); пропускается, если у аккаунта уже есть активное
задание (уникальный индекс в БД). Ozon: каждое ежедневное задание грузит 3 последних полных месяца помесячным методом
и 3 дня дневным — месяц, не сформированный раньше, закрывается при следующем обновлении (см. jobs/ozon_policy.py).
"""
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.session import set_rls_context
from app.jobs.periods import MSK
from app.models import SellerAccount, SyncJob
from app.services.seller_accounts import ensure_initial, start_sync

log = logging.getLogger("winscoms.scheduler")


async def enqueue_daily(maker: async_sessionmaker[AsyncSession], now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    msk = now.astimezone(MSK)
    if msk.hour < get_settings().daily_sync_hour_msk:
        return 0
    day_start = msk.replace(hour=0, minute=0, second=0, microsecond=0)
    created = 0
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        account_ids = (await db.execute(select(SellerAccount.id).where(
            SellerAccount.status == "active", SellerAccount.encrypted_token.is_not(None)))).scalars().all()
        for acc_id in account_ids:
            done_today = (await db.execute(select(SyncJob.id).where(
                SyncJob.seller_account_id == acc_id, SyncJob.kind == "daily", SyncJob.created_at >= day_start).limit(1))).first()
            if done_today:
                continue
            try:
                acc = await db.get(SellerAccount, acc_id)
                # магазин без успешной первичной загрузки получает её (3 месяца), остальные — ежедневное обновление
                job = await ensure_initial(db, acc, user_id=None, ip=None, today=msk.date())
                if job is None:
                    await start_sync(db, acc, kind="daily", months=None, user_id=None, ip=None, today=msk.date())
                await db.commit()
                created += 1
            except HTTPException:                              # у аккаунта уже есть активное задание — пропускаем
                await db.rollback()
            except Exception:
                log.exception("daily sync enqueue failed", extra={"ctx": {"account": str(acc_id)}})
                await db.rollback()
            await set_rls_context(db, platform_admin=True)     # новая транзакция после commit/rollback
    if created:
        log.info("daily sync jobs created", extra={"ctx": {"count": created}})
    return created
