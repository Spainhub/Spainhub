"""Клиент Ozon: «Отчёт о реализации» двумя методами.

  Дневной  POST /v1/finance/realization/by-day  — подписка Premium Plus / Pro; по одному дню, не глубже 90 дней.
  Месячный POST /v2/finance/realization         — базовый; по одному месяцу, отчёт формируется до 5-го числа следующего месяца.

Задание Ozon — детерминированный план шагов (jobs.periods.ozon_steps): сначала помесячный метод по последним полным
месяцам, затем дневной за последние N дней. Курсор задания — индекс шага; один шаг = один запрос.

Семантика ответов:
  200  данные (в т.ч. пустой отчёт) — период заменяется целиком (Page.replace_range);
  404  отчёт ещё не сформирован — НЕ ошибка и НЕ перезаписывает ранее загруженное (страница без replace_range);
  401  неверный Client-Id / Api-Key — фатально: AuthError, задание останавливается;
  403  на дневном методе — нет Premium: режим переключается на «base» и задание завершается (Page.meta["mode"]);
       на месячном — нет доступа у ключа: AuthError;
  429 / 5xx / сеть — до `ozon_retry_attempts` попыток внутри запроса с растущей задержкой (Retry-After учитывается).
Ключ и Client-Id передаются только в заголовках и не попадают в логи и сообщения об ошибках.
"""
import asyncio
import logging
from calendar import monthrange
from collections.abc import Awaitable, Callable
from datetime import date, timedelta

import httpx

from app.core.config import get_settings
from app.integrations.base import Page
from app.integrations.errors import (
    AuthError, BadRequest, MarketplaceError, ParseError, RateLimited, TemporaryError,
)
from app.jobs.periods import add_months, ozon_steps, today_msk

log = logging.getLogger("winscoms.ozon")

DAY_PATH = ENDPOINT_PATH = "/v1/finance/realization/by-day"
MONTH_PATH = "/v2/finance/realization"
DAY_ENDPOINT = "ozon:realization/by-day"
MONTH_ENDPOINT = "ozon:realization/month"
ROW_SPACE = 100_000              # день: source_id = ГГГГММДД × 100000 + rowNumber
MONTH_ROW_SPACE = 10_000_000     # месяц: source_id = ГГГГММ × 10^7 + rowNumber


def day_base(day: date) -> int:
    return int(day.strftime("%Y%m%d")) * ROW_SPACE


def month_base(month: date) -> int:
    return (month.year * 100 + month.month) * MONTH_ROW_SPACE


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("Retry-After")
    try:
        return max(0.0, float(v)) if v else None
    except ValueError:
        return None


def _api_message(resp: httpx.Response) -> str:
    """Текст ошибки из ответа Ozon (поле message) — укороченный, без разбора произвольных структур."""
    try:
        m = resp.json().get("message")
        return str(m)[:200] if m else ""
    except Exception:
        return ""


class OzonClient:
    source_endpoint = DAY_ENDPOINT

    def __init__(self, http: httpx.AsyncClient | None = None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        cfg = get_settings()
        self._base = cfg.ozon_api_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=cfg.ozon_request_timeout_seconds)
        self._sleep = sleep

    # ------------------------------- HTTP -------------------------------
    async def _post_once(self, path: str, api_key: str, client_id: str | None, body: dict) -> httpx.Response:
        if not client_id:
            raise AuthError("Для Ozon нужен Client-Id. Укажите его в настройках подключения.")
        try:
            return await self._http.post(self._base + path, json=body, headers={"Client-Id": client_id, "Api-Key": api_key})
        except httpx.TimeoutException as e:
            raise TemporaryError("Таймаут запроса к Ozon") from e
        except httpx.HTTPError as e:
            raise TemporaryError("Сетевая ошибка при обращении к Ozon") from e

    async def _post(self, path: str, api_key: str, client_id: str | None, body: dict) -> httpx.Response:
        """Запрос с повторами при 429 / 5xx / сетевых сбоях: до N попыток, задержка растёт ×2 (Retry-After приоритетнее)."""
        cfg = get_settings()
        attempts = max(1, cfg.ozon_retry_attempts)
        for n in range(1, attempts + 1):
            try:
                resp = await self._post_once(path, api_key, client_id, body)
            except TemporaryError:
                if n == attempts:
                    raise
                delay = cfg.ozon_retry_base_seconds * 2 ** (n - 1)
            else:
                if resp.status_code != 429 and resp.status_code < 500:
                    return resp
                if n == attempts:
                    return resp                                   # исчерпаны попытки — статус превратится в ошибку ниже
                delay = max(_retry_after(resp) or 0.0, cfg.ozon_retry_base_seconds * 2 ** (n - 1))
            log.warning("ozon retry", extra={"ctx": {"path": path, "attempt": n, "delay": delay}})
            await self._sleep(delay)
        raise TemporaryError("Ozon недоступен")                   # недостижимо

    @staticmethod
    def _error_for(resp: httpx.Response, *, daily: bool) -> MarketplaceError:
        s, msg = resp.status_code, _api_message(resp)
        tail = f" ({msg})" if msg else ""
        if s == 400:
            return BadRequest(f"Ozon отклонил параметры запроса (400){tail}.")
        if s == 401:
            return AuthError(f"Ozon не принял Client-Id или Api-Key (401){tail}. Проверьте ключи и замените их в настройках подключения.")
        if s == 403:
            return AuthError(f"Нет доступа к отчёту реализации Ozon (403){tail}. Проверьте права ключа и Client-Id.")
        if s == 404:
            return BadRequest(f"Ozon вернул 404{tail}: отчёт не найден или метод недоступен.")
        if s == 409:
            return TemporaryError(f"Конфликт запроса Ozon (409){tail}. Повтор будет позже.")
        if s == 429:
            return RateLimited("Превышен лимит запросов Ozon (429). Повтор будет позже.", retry_after=_retry_after(resp))
        if s >= 500:
            return TemporaryError(f"Временная ошибка Ozon ({s}). Повтор будет позже.")
        return BadRequest(f"Неожиданный ответ Ozon ({s}).")

    @staticmethod
    def _rows(resp: httpx.Response) -> list[dict]:
        """Дневной ответ: {"rows": [...]}; месячный: {"result": {"header": {...}, "rows": [...]}}."""
        try:
            data = resp.json()
        except ValueError as e:
            raise ParseError("Ответ Ozon не является JSON") from e
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        rows = data.get("rows") if isinstance(data, dict) else None
        if rows is None:
            rows = []                                   # пустой отчёт: {} или {"rows": null}
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ParseError("Ответ Ozon имеет неожиданную структуру (ожидался объект с массивом rows)")
        return rows

    # ------------------------------- идентификаторы -------------------------------
    def record_id(self, record: dict) -> int:
        n = record.get("rowNumber")
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise ParseError("В строке Ozon нет корректного rowNumber — дедупликация невозможна")
        try:
            if isinstance(record.get("_month"), str):
                if n >= MONTH_ROW_SPACE:
                    raise ValueError
                y, m = record["_month"].split("-")
                return month_base(date(int(y), int(m), 1)) + n
            if isinstance(record.get("_day"), str) and n < ROW_SPACE:
                return day_base(date.fromisoformat(record["_day"])) + n
        except ValueError:
            pass
        raise ParseError("В строке Ozon нет корректных _day/_month/rowNumber — дедупликация невозможна")

    # ------------------------------- шаги -------------------------------
    async def fetch_page(self, token: str, *, date_from: date, date_to: date, cursor: int, limit: int,
                         client_id: str | None = None, kind: str | None = None) -> Page:
        cfg = get_settings()
        steps = ozon_steps(date_from, date_to, kind or "daily", full_months=cfg.ozon_full_months,
                           initial_days=cfg.ozon_initial_daily_days, update_days=cfg.ozon_update_daily_days)
        if cursor >= len(steps):
            return Page(records=[], next_cursor=cursor, done=True)
        what, d = steps[cursor]
        last = cursor + 1 >= len(steps)
        return await (self._month_step if what == "month" else self._day_step)(token, client_id, d, cursor, last, steps)

    async def _month_step(self, token, client_id, month: date, cursor: int, last: bool, steps) -> Page:
        resp = await self._post(MONTH_PATH, token, client_id, {"month": month.month, "year": month.year})
        log.info("ozon response", extra={"ctx": {"method": "month", "status": resp.status_code, "period": month.strftime("%Y-%m")}})
        if resp.status_code == 404:                     # отчёт за месяц ещё не сформирован — не ошибка, данные не трогаем
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=MONTH_ENDPOINT,
                        meta={"missing": month.strftime("%Y-%m")})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        records = [{"_month": month.strftime("%Y-%m"), "_granularity": "month", **r} for r in self._rows(resp)]
        base = month_base(month)
        return Page(records=records, next_cursor=cursor + 1, done=last, replace_range=(base, base + MONTH_ROW_SPACE - 1),
                    source_endpoint=MONTH_ENDPOINT)

    async def _day_step(self, token, client_id, day: date, cursor: int, last: bool, steps) -> Page:
        resp = await self._post(DAY_PATH, token, client_id, {"day": day.day, "month": day.month, "year": day.year})
        log.info("ozon response", extra={"ctx": {"method": "day", "status": resp.status_code, "period": day.isoformat()}})
        if resp.status_code == 403:                     # нет Premium: переходим на базовый (помесячный) режим, дни пропускаем
            return Page(records=[], next_cursor=len(steps), done=True, source_endpoint=DAY_ENDPOINT, meta={"mode": "base"})
        if resp.status_code == 404:                     # день ещё не сформирован — не ошибка, ранее загруженное не затираем
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=DAY_ENDPOINT,
                        meta={"mode": "premium", "missing": day.isoformat()})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=True)
        records = [{"_day": day.isoformat(), "_granularity": "day", **r} for r in self._rows(resp)]
        base = day_base(day)
        return Page(records=records, next_cursor=cursor + 1, done=last, replace_range=(base, base + ROW_SPACE - 1),
                    source_endpoint=DAY_ENDPOINT, meta={"mode": "premium", "loaded_day": day.isoformat()})

    async def validate(self, token: str, *, client_id: str | None = None) -> None:
        """Проверка ключей базовым методом за последний полный месяц (доступен без Premium).
        200 и 404 (отчёт ещё не сформирован) означают, что ключи приняты; 401/403 — нет."""
        m = add_months(today_msk(), -1)
        resp = await self._post(MONTH_PATH, token, client_id, {"month": m.month, "year": m.year})
        if resp.status_code == 200:
            self._rows(resp)
            return
        if resp.status_code == 404:
            return
        raise self._error_for(resp, daily=False)

    async def aclose(self) -> None:
        await self._http.aclose()
