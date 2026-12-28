"""Процесс-воркер:  python -m app.jobs.worker   (отдельный сервис в docker-compose)."""
import asyncio
import logging
import signal

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.db.session import dispose_engine, get_engine
from app.integrations.registry import build_clients
from app.jobs.alerts import check_and_notify
from app.jobs.scheduler import enqueue_daily
from app.jobs.sync_runner import process_next

log = logging.getLogger("winscoms.worker")
POLL_SECONDS = 1     # короткий опрос: пауза между запросами Ozon — 0,4 с, WB — ~1 мин (регулируется next_request_at)


async def main() -> None:
    cfg = get_settings()
    setup_logging(cfg.log_level)
    maker = async_sessionmaker(get_engine(), expire_on_commit=False)
    clients = build_clients()
    last_schedule = 0.0
    last_alert = 0.0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    log.info("worker started")
    while not stop.is_set():
        try:
            if loop.time() - last_schedule >= 60:             # планировщик: проверка раз в минуту
                last_schedule = loop.time()
                await enqueue_daily(maker)
            if loop.time() - last_alert >= cfg.alert_check_minutes * 60:
                last_alert = loop.time()
                await check_and_notify(maker)
            worked = await process_next(maker, clients)
        except Exception:
            log.exception("worker iteration failed")
            worked = False
        if not worked:
            try:
                await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
            except asyncio.TimeoutError:
                pass
    for c in clients.values():
        await c.aclose()
    await dispose_engine()
    log.info("worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
