"""Оповещения о сбоях загрузки: воркер раз в несколько минут ищет проблемные магазины и шлёт сообщение
в Telegram и/или на webhook. Повтор одного и того же сообщения — не чаще раза в `alert_repeat_hours`.
Секреты (токены магазинов) в сообщения не попадают: только название магазина и причина."""
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.db.session import set_rls_context
from app.models import SellerAccount, SyncJob

log = logging.getLogger("winscoms.alerts")
_sent: dict[str, datetime] = {}


async def find_problems(db: AsyncSession, now: datetime | None = None) -> list[tuple[str, str]]:
    """Список (ключ, текст). Ключ стабилен для одной и той же проблемы — по нему работает защита от повторов."""
    cfg = get_settings()
    now = now or datetime.now(timezone.utc)
    stale = now - timedelta(hours=cfg.alert_stale_hours)
    out: list[tuple[str, str]] = []
    accs = (await db.execute(select(SellerAccount).where(SellerAccount.status.in_(("active", "auth_error"))))).scalars().all()
    for a in accs:
        label = f"{a.name} ({a.marketplace})"
        if a.status == "auth_error":
            out.append((f"auth:{a.id}", f"{label}: ключ недействителен, данные не обновляются"))
            continue
        last = (await db.execute(select(SyncJob.status).where(SyncJob.seller_account_id == a.id)
                                 .order_by(SyncJob.created_at.desc()).limit(cfg.alert_failed_jobs))).scalars().all()
        if len(last) >= cfg.alert_failed_jobs and all(s == "failed" for s in last):
            out.append((f"failed:{a.id}", f"{label}: {cfg.alert_failed_jobs} загрузки подряд завершились ошибкой"))
        elif a.last_sync_at is not None and a.last_sync_at < stale:
            out.append((f"stale:{a.id}", f"{label}: данные не обновлялись более {cfg.alert_stale_hours} ч"))
    return out


async def send(text: str) -> bool:
    cfg = get_settings()
    ok = False
    async with httpx.AsyncClient(timeout=10) as c:
        if cfg.alert_telegram_token and cfg.alert_telegram_chat_id:
            try:
                r = await c.post(f"https://api.telegram.org/bot{cfg.alert_telegram_token}/sendMessage",
                                 json={"chat_id": cfg.alert_telegram_chat_id, "text": f"WINSCOMS: {text}"})
                ok = ok or r.is_success
            except httpx.HTTPError:
                log.warning("alert: telegram недоступен")                 # адрес содержит токен — исключение не логируем
        if cfg.alert_webhook_url:
            try:
                r = await c.post(cfg.alert_webhook_url, json={"text": f"WINSCOMS: {text}"})
                ok = ok or r.is_success
            except httpx.HTTPError as e:
                log.warning("alert: webhook недоступен", extra={"ctx": {"error": type(e).__name__}})
    return ok


async def check_and_notify(maker: async_sessionmaker[AsyncSession], now: datetime | None = None) -> list[str]:
    """Возвращает тексты отправленных сообщений. Без настроенных каналов только пишет в лог."""
    cfg = get_settings()
    now = now or datetime.now(timezone.utc)
    async with maker() as db:
        await set_rls_context(db, platform_admin=True)
        problems = await find_problems(db, now)
    keys = {k for k, _ in problems}
    for k in [k for k in _sent if k not in keys]:
        del _sent[k]                                                      # проблема ушла — при повторе сообщим снова
    sent: list[str] = []
    for key, text in problems:
        prev = _sent.get(key)
        if prev and now - prev < timedelta(hours=cfg.alert_repeat_hours):
            continue
        log.warning("alert", extra={"ctx": {"problem": text}})
        if await send(text) or not (cfg.alert_telegram_token or cfg.alert_webhook_url):
            _sent[key] = now
            sent.append(text)
    return sent
