"""Клиент Ozon: «Отчёт о реализации по дням» (подписка Premium Plus / Premium Pro).

ПОДТВЕРЖДЕНО заказчиком: POST /v1/finance/realization/by-day; заголовки Client-Id и Api-Key;
тело {"day": int, "month": int, "year": int}; ответ {"rows": [...]}; ошибки 400/403/404/409/500;
данные доступны не более 32 календарных дней назад; отмены и невыкупы в отчёт не входят.

НЕ ПОДТВЕРЖДЕНО (документация недоступна из среды разработки): адрес API (settings.ozon_api_url),
лимиты запросов, смысл HTTP 404 и 409. Здесь: 404 — ошибка запроса с пояснением (день без продаж должен вернуть 200
и пустой rows), 409 — временная ошибка (повтор).

Один запрос = один день. Курсор — номер дня от начала периода. Пустой день — не конец периода.
Для идемпотентности и уточнений Ozon записи дня заменяются целиком (Page.replace_range).
"""
import logging
from datetime import date, timedelta

import httpx

from app.core.config import get_settings
from app.integrations.base import Page
from app.integrations.errors import (
    AuthError, BadRequest, MarketplaceError, ParseError, RateLimited, TemporaryError,
)

log = logging.getLogger("winscoms.ozon")

ENDPOINT_PATH = "/v1/finance/realization/by-day"
ROW_SPACE = 100_000          # source_id = ГГГГММДД × 100000 + rowNumber (строк в дневном отчёте < 100000)


def day_base(day: date) -> int:
    return int(day.strftime("%Y%m%d")) * ROW_SPACE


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
    source_endpoint = "ozon:realization/by-day"

    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        cfg = get_settings()
        self._base = cfg.ozon_api_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=cfg.ozon_request_timeout_seconds)

    async def _post(self, api_key: str, client_id: str | None, day: date) -> httpx.Response:
        if not client_id:
            raise AuthError("Для Ozon нужен Client-Id. Укажите его в настройках подключения.")
        try:
            # ключ и Client-Id — только в заголовках, в логи не попадают
            return await self._http.post(
                self._base + ENDPOINT_PATH, json={"day": day.day, "month": day.month, "year": day.year},
                headers={"Client-Id": client_id, "Api-Key": api_key},
            )
        except httpx.TimeoutException as e:
            raise TemporaryError("Таймаут запроса к Ozon") from e
        except httpx.HTTPError as e:
            raise TemporaryError("Сетевая ошибка при обращении к Ozon") from e

    @staticmethod
    def _error_for(resp: httpx.Response) -> MarketplaceError:
        s, msg = resp.status_code, _api_message(resp)
        tail = f" ({msg})" if msg else ""
        if s == 400:
            return BadRequest(f"Ozon отклонил параметры запроса (400){tail}. Данные доступны не старше 32 дней.")
        if s in (401, 403):
            return AuthError(
                f"Нет доступа к Ozon ({s}){tail}. Проверьте Client-Id и Api-Key; отчёт реализации по дням доступен "
                "при подписке Premium Plus или Premium Pro."
            )
        if s == 404:
            return BadRequest(f"Ozon вернул 404{tail}: отчёт за день не найден или метод недоступен.")
        if s == 409:
            return TemporaryError(f"Конфликт запроса Ozon (409){tail}. Повтор будет позже.")
        if s == 429:
            return RateLimited("Превышен лимит запросов Ozon (429). Повтор будет позже.", retry_after=_retry_after(resp))
        if s >= 500:
            return TemporaryError(f"Временная ошибка Ozon ({s}). Повтор будет позже.")
        return BadRequest(f"Неожиданный ответ Ozon ({s}).")

    @staticmethod
    def _rows(resp: httpx.Response) -> list[dict]:
        try:
            data = resp.json()
        except ValueError as e:
            raise ParseError("Ответ Ozon не является JSON") from e
        rows = data.get("rows") if isinstance(data, dict) else None
        if rows is None:
            rows = []                                   # пустой день: {} или {"rows": null}
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ParseError("Ответ Ozon имеет неожиданную структуру (ожидался объект с массивом rows)")
        return rows

    def record_id(self, record: dict) -> int:
        day = record.get("_day")
        n = record.get("rowNumber")
        if not isinstance(day, str) or isinstance(n, bool) or not isinstance(n, int) or not (0 <= n < ROW_SPACE):
            raise ParseError("В строке Ozon нет корректных _day/rowNumber — дедупликация невозможна")
        return day_base(date.fromisoformat(day)) + n

    async def fetch_page(self, token: str, *, date_from: date, date_to: date, cursor: int, limit: int, client_id: str | None = None) -> Page:
        day = date_from + timedelta(days=cursor)
        if day > date_to:
            return Page(records=[], next_cursor=cursor, done=True)
        resp = await self._post(token, client_id, day)
        log.info("ozon response", extra={"ctx": {"status": resp.status_code, "day": day.isoformat()}})
        if resp.status_code != 200:
            raise self._error_for(resp)
        records = [{"_day": day.isoformat(), **r} for r in self._rows(resp)]
        base = day_base(day)
        return Page(
            records=records, next_cursor=cursor + 1, done=(date_from + timedelta(days=cursor + 1)) > date_to,
            replace_range=(base, base + ROW_SPACE - 1),
        )

    async def validate(self, token: str, *, client_id: str | None = None) -> None:
        """Проверка ключей запросом за вчерашний день (расходует лимит так же, как обычный запрос)."""
        resp = await self._post(token, client_id, date.today() - timedelta(days=1))
        if resp.status_code == 200:
            self._rows(resp)
            return
        raise self._error_for(resp)

    async def aclose(self) -> None:
        await self._http.aclose()
