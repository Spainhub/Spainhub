"""Один шаг синхронизации = один HTTP-запрос к маркетплейсу.

Между шагами состояние (курсор rrdId, счётчики, время следующего запроса) лежит в БД, поэтому
перезапуск воркера в любой момент безопасен: задание продолжится с последнего чекпоинта.
Лимит API соблюдается через seller_accounts.next_request_at: слот резервируется ДО запроса,
так что падение посреди запроса не приводит к немедленному повтору.
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.crypto import DecryptionError, decrypt
from app.db.session import set_rls_context
from app.integrations.base import Page, SalesReportClient
from app.integrations.errors import AuthError, MarketplaceError, RateLimited, TemporaryError
from app.integrations.registry import interval_seconds
from app.jobs import ozon_policy
from app.jobs.periods import today_msk
from app.models import RawRecord, SellerAccount, SyncJob
from app.integrations.ozon.accruals import ACCRUAL_ENDPOINTS
from app.services import accruals
from app.services.normalization import normalize_pending

log = logging.getLogger("winscoms.sync")

STALE_AFTER = timedelta(minutes=10)     # running без heartbeat дольше — считаем брошенным
MAX_TEMP_ATTEMPTS = 5
MAX_RATE_ATTEMPTS = 10
INSERT_CHUNK = 4000
ACCRUAL_WARNING = "accrual_unavailable"      # предупреждение (не ошибка): метод начислений/баланса недоступен ключу


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fail(job: SyncJob, now: datetime, code: str, message: str) -> None:
    job.status = "partial" if job.records_saved > 0 else "failed"
    job.error_code, job.error_message, job.finished_at = code, message, now


async def _claim(maker: async_sessionmaker[AsyncSession], now: datetime):
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)   # воркер видит задания всех организаций
        q = (
            select(SyncJob)
            .join(SellerAccount, SellerAccount.id == SyncJob.seller_account_id)
            .where(
                SellerAccount.status == "active",
                or_(
                    and_(
                        SyncJob.status == "queued",
                        SyncJob.scheduled_at <= now,
                        or_(SellerAccount.next_request_at.is_(None), SellerAccount.next_request_at <= now),
                    ),
                    and_(SyncJob.status == "running", SyncJob.heartbeat_at < now - STALE_AFTER),
                ),
            )
            .order_by(SyncJob.scheduled_at)
            .limit(1)
            .with_for_update(skip_locked=True, of=SyncJob)
        )
        job = (await db.execute(q)).scalar_one_or_none()
        if job is None:
            return None
        account = await db.get(SellerAccount, job.seller_account_id)
        job.status, job.heartbeat_at = "running", now
        job.started_at = job.started_at or now
        account.next_request_at = now + timedelta(seconds=interval_seconds(account.marketplace))
        claimed = {
            "job_id": job.id, "org_id": job.organization_id, "account_id": account.id,
            "ciphertext": account.encrypted_token, "date_from": job.period_from, "date_to": job.period_to,
            "cursor": job.cursor_rrd_id, "marketplace": account.marketplace, "client_id": account.client_id, "kind": job.kind,
        }
        await db.commit()
        return claimed


async def _finish_error(maker, c: dict, now: datetime, exc: MarketplaceError | None, *, code=None, message=None) -> None:
    interval = timedelta(seconds=interval_seconds(c["marketplace"]))
    async with maker() as db:
        await set_rls_context(db, org_id=c["org_id"], platform_admin=False)
        job = await db.get(SyncJob, c["job_id"])
        account = await db.get(SellerAccount, c["account_id"])
        if exc is None:
            _fail(job, now, code or "internal_error", message or "Внутренняя ошибка синхронизации")
        elif isinstance(exc, AuthError):
            account.status = "auth_error"
            _fail(job, now, exc.code, exc.message)
        elif isinstance(exc, (RateLimited, TemporaryError)):
            job.attempts += 1
            limit = MAX_RATE_ATTEMPTS if isinstance(exc, RateLimited) else MAX_TEMP_ATTEMPTS
            if job.attempts >= limit:
                _fail(job, now, exc.code, f"{exc.message} Исчерпано число повторов ({limit}).")
            else:
                base = max(exc.retry_after or 0.0, interval.total_seconds())
                delay = timedelta(seconds=min(base * (2 ** (job.attempts - 1)), 3600))
                job.status, job.scheduled_at, job.heartbeat_at = "queued", now + delay, now
                job.error_code, job.error_message = exc.code, exc.message
                account.next_request_at = max(account.next_request_at or now, now + delay)
        else:
            _fail(job, now, exc.code, exc.message)
        await db.commit()
    log.warning("sync step failed", extra={"ctx": {"job": str(c["job_id"]), "code": getattr(exc, "code", code)}})


async def _insert_raw(db: AsyncSession, job: SyncJob, endpoint: str, records: list[dict], ids: list[int]) -> list[int]:
    """Вставляет сырые записи; возвращает id новых (дубликаты по (аккаунт, endpoint, source_id) пропускаются)."""
    saved: list[int] = []
    for i in range(0, len(records), INSERT_CHUNK):
        rows = [
            {
                "organization_id": job.organization_id, "seller_account_id": job.seller_account_id,
                "source_endpoint": endpoint, "source_id": ids[i + k],
                "sync_job_id": job.id, "payload": rec,
            }
            for k, rec in enumerate(records[i : i + INSERT_CHUNK])
        ]
        res = await db.execute(
            pg_insert(RawRecord).values(rows).on_conflict_do_nothing(constraint="uq_raw_records_source").returning(RawRecord.id)
        )
        saved += [r[0] for r in res.fetchall()]
    return saved


async def _finish_ok(maker, client: SalesReportClient, c: dict, now: datetime, page: Page) -> None:
    interval = timedelta(seconds=interval_seconds(c["marketplace"]))
    records = page.records
    async with maker() as db:
        await set_rls_context(db, org_id=c["org_id"], platform_admin=False)
        job = await db.get(SyncJob, c["job_id"])
        account = await db.get(SellerAccount, c["account_id"])

        if page.done is None:
            # --- курсорная пагинация (WB): конец данных — пустая страница (HTTP 204) ---
            if not records:
                await normalize_pending(db, org_id=job.organization_id, account_id=job.seller_account_id)  # добор при смене версии
                job.status, job.finished_at, job.attempts = "succeeded", now, 0
                job.error_code = job.error_message = None
                account.last_sync_at = now
                await db.commit()
                log.info("sync finished", extra={"ctx": {"job": str(job.id), "saved": job.records_saved}})
                return
            ids = [client.record_id(r) for r in records]      # ParseError обрабатывает вызывающий код
            new_cursor = ids[-1]
            if new_cursor <= job.cursor_rrd_id:
                _fail(job, now, "pagination_stuck", "Курсор rrdId не продвигается — остановлено, чтобы не зациклиться.")
                await db.commit()
                return
        else:
            # --- постраничный обход по дням (Ozon): страница = день, пустой день — не конец ---
            ids = [client.record_id(r) for r in records]
            new_cursor = page.next_cursor if page.next_cursor is not None else job.cursor_rrd_id + 1

        endpoint = page.source_endpoint or client.source_endpoint
        if page.replace_range is not None:
            # данные периода могут быть уточнены маркетплейсом: заменяем период целиком (каскадом уйдут транзакции и суммы)
            lo, hi = page.replace_range
            await db.execute(delete(RawRecord).where(
                RawRecord.seller_account_id == job.seller_account_id, RawRecord.source_endpoint == endpoint,
                RawRecord.source_id.between(lo, hi)))
        if page.replace_where is not None:
            # начисления дня: состав дня меняется (новые начисления) — день заменяется целиком, строки уходят каскадом
            key, value = page.replace_where
            await db.execute(delete(RawRecord).where(
                RawRecord.seller_account_id == job.seller_account_id, RawRecord.source_endpoint == endpoint,
                RawRecord.payload[key].astext == value))
        if page.replace_ids:
            await db.execute(delete(RawRecord).where(
                RawRecord.seller_account_id == job.seller_account_id, RawRecord.source_endpoint == endpoint,
                RawRecord.source_id.in_(page.replace_ids)))
        new_ids = await _insert_raw(db, job, endpoint, records, ids) if records else []
        saved = len(new_ids)
        if new_ids and endpoint in ACCRUAL_ENDPOINTS:
            await accruals.build_lines(db, org_id=job.organization_id, account_id=job.seller_account_id, raw_ids=new_ids)
        if account.marketplace == "ozon":
            await ozon_policy.apply_page_meta(db, job, account, page.meta, now)
        await normalize_pending(db, org_id=job.organization_id, account_id=job.seller_account_id)
        job.cursor_rrd_id = new_cursor
        job.pages_fetched += 1
        job.records_fetched += len(records)
        job.records_saved += saved
        job.attempts = 0
        warning = (page.meta or {}).get("warning")
        if warning:                                          # метод Ozon недоступен ключу: задание идёт дальше, но причина видна в логах
            job.error_code, job.error_message = ACCRUAL_WARNING, warning
        elif job.error_code != ACCRUAL_WARNING:
            job.error_code = job.error_message = None
        if page.done:
            if account.marketplace == "ozon":
                await ozon_policy.reconcile(db, job.organization_id, job.seller_account_id, today_msk(now))
            job.status, job.finished_at = "succeeded", now
            account.last_sync_at = now
        else:
            job.status, job.scheduled_at, job.heartbeat_at = "queued", now + interval, now
        await db.commit()
        log.info("sync page saved", extra={"ctx": {"job": str(job.id), "fetched": len(records), "saved": saved, "done": bool(page.done)}})


async def process_next(
    maker: async_sessionmaker[AsyncSession], clients: dict[str, SalesReportClient] | SalesReportClient, *, now: datetime | None = None
) -> bool:
    """Выполняет не более одного запроса. Возвращает True, если задание было взято в работу.

    Все маркетплейсы идут через один шаг: клиент выбирается по account.marketplace, а ограничение частоты —
    seller_accounts.next_request_at с интервалом маркетплейса (registry.interval_seconds)."""
    now = now or _now()
    c = await _claim(maker, now)
    if c is None:
        return False
    try:
        token = decrypt(c["ciphertext"]) if c["ciphertext"] else None
        if token is None:
            await _finish_error(maker, c, now, None, code="no_token", message="У аккаунта нет токена. Подключите его заново.")
            return True
        client = clients[c["marketplace"]] if isinstance(clients, dict) else clients   # один клиент — для тестов
        extra = {}
        if c["marketplace"] == "ozon":
            async def pending(limit: int) -> list[str]:     # отправления для /v1/finance/accrual/postings
                async with maker() as db:
                    await set_rls_context(db, org_id=c["org_id"], platform_admin=False)
                    return await accruals.pending_postings(db, account_id=c["account_id"], limit=limit)
            extra = {"kind": c["kind"], "pending_postings": pending}
        page = await client.fetch_page(
            token, date_from=c["date_from"], date_to=c["date_to"], cursor=c["cursor"],
            limit=get_settings().wb_page_limit, client_id=c["client_id"], **extra,
        )
        await _finish_ok(maker, client, c, now, page)
    except DecryptionError:
        await _finish_error(maker, c, now, None, code="token_decrypt", message="Не удалось расшифровать токен. Подключите аккаунт заново.")
    except MarketplaceError as e:
        await _finish_error(maker, c, now, e)
    except Exception:                                      # ошибка в коде: логируем без данных запроса
        log.exception("sync step crashed")
        await _finish_error(maker, c, now, None)
    return True
