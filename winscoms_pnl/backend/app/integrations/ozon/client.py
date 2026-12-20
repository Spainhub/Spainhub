"""Клиент Ozon: «Отчёт о реализации» двумя методами.

  НОВЫЙ способ (OZON_REALIZATION_API=new, по умолчанию; прежние методы Ozon отключает 2027-01-17) — цепочка из трёх методов:
    [1] POST /v1/report/finance/realization/list          {from, to ≤ 31 дня} → reports[{number, from, to}]
    [2] POST /v1/report/finance/realization/number/create {number} → code
    [3] POST /v1/report/info                              {code} → status waiting|processing|success|failed, file (XLSX), report_type,
                                                          expires_at; опрашиваем, пока не success, затем скачиваем XLSX по ссылке
  Premium — отчёты по дням (from == to); базовый тариф — один отчёт за месяц, не позднее 10-го числа следующего месяца.
  Ключи Client-Id / Api-Key уходят ТОЛЬКО в методы Ozon API; ссылка на файл скачивается без них.
ПРЕЖНИЙ способ (OZON_REALIZATION_API=legacy):
  Дневной  POST /v1/finance/realization/by-day  — подписка Premium Plus / Pro; по одному дню, не глубже 90 дней.
  Месячный POST /v2/finance/realization         — базовый; по одному месяцу, отчёт формируется до 10-го числа следующего месяца.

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
import ipaddress
import logging
import re
from calendar import monthrange
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx

from app.core.config import get_settings
from app.integrations.base import Page
from app.integrations.errors import (
    AuthError, BadRequest, MarketplaceError, ParseError, RateLimited, TemporaryError,
)
from app.integrations.ozon.xlsx import MAX_FILE_BYTES, parse_realization_xlsx
from app.integrations.ozon.accruals import DAY_ENDPOINT as ACCR_DAY_ENDPOINT, MAX_SOURCE_ID, POSTINGS_ENDPOINT, day_source_id, posting_source_id
from app.integrations.ozon.products import PRODUCTS_ENDPOINT, parse_products_file
from app.jobs.periods import add_months, ozon_accrual_steps, ozon_steps, today_msk

log = logging.getLogger("winscoms.ozon")

DAY_PATH = ENDPOINT_PATH = "/v1/finance/realization/by-day"
MONTH_PATH = "/v2/finance/realization"
LIST_PATH = "/v1/report/finance/realization/list"
CREATE_PATH = "/v1/report/finance/realization/number/create"
INFO_PATH = "/v1/report/info"
PRODUCTS_CREATE_PATH = "/v1/report/products/create"
PRODUCTS_REPORT_TYPE = "SELLER_PRODUCTS"
REPORT_TYPE = "FINANCE_REALIZATION_NUMBER"
DAY_ENDPOINT = "ozon:realization/by-day"
MONTH_ENDPOINT = "ozon:realization/month"
ROW_SPACE = 100_000              # день: source_id = ГГГГММДД × 100000 + rowNumber
POSTINGS_BATCH = 200            # /v1/finance/accrual/postings: до 200 номеров отправлений за запрос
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

    def __init__(self, http: httpx.AsyncClient | None = None, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 api: str | None = None, accruals: bool | None = None) -> None:
        cfg = get_settings()
        self._api = api or cfg.ozon_realization_api          # "new" | "legacy"
        self._base = cfg.ozon_api_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=cfg.ozon_request_timeout_seconds)
        self._sleep = sleep
        self._accruals = cfg.ozon_accruals_enabled if accruals is None else accruals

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
        if record.get("_kind") == "product":
            n = record.get("_row")
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                raise ParseError("В строке отчёта по товарам нет номера строки")
            return n
        if record.get("_kind") == "accr_day":
            return day_source_id(record)
        if record.get("_kind") == "accr_posting":
            if not record.get("_posting"):
                raise ParseError("В записи начислений отправления нет номера отправления")
            return posting_source_id(str(record["_posting"]))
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
    @staticmethod
    def _skip_days(steps) -> Page:
        """Нет Premium: пропускаем дневные отчёты реализации, но не шаги начислений и баланса, которые идут за ними."""
        nxt = next((i for i, st in enumerate(steps) if st[0] not in ("month", "day")), len(steps))
        return Page(records=[], next_cursor=nxt, done=nxt >= len(steps), source_endpoint=DAY_ENDPOINT, meta={"mode": "base"})

    async def fetch_page(self, token: str, *, date_from: date, date_to: date, cursor: int, limit: int,
                         client_id: str | None = None, kind: str | None = None, pending_postings=None) -> Page:
        cfg = get_settings()
        steps: list[tuple] = ozon_steps(date_from, date_to, kind or "daily", full_months=cfg.ozon_full_months,
                                        initial_days=cfg.ozon_initial_daily_days, update_days=cfg.ozon_update_daily_days)
        if self._accruals:
            steps += ozon_accrual_steps(date_from, date_to, kind or "daily", update_days=cfg.ozon_accrual_update_days,
                                        max_days=cfg.ozon_accrual_max_days)
        if cursor >= len(steps):
            return Page(records=[], next_cursor=cursor, done=True)
        what, d = steps[cursor][0], steps[cursor][1]
        last = cursor + 1 >= len(steps)
        if what in ("accr_types", "accr_day", "balance", "accr_postings", "products_report"):
            return await self._accrual_step(token, client_id, steps[cursor], cursor, last, pending_postings)
        if self._api == "legacy":
            return await (self._month_step if what == "month" else self._day_step)(token, client_id, d, cursor, last, steps)
        return await (self._month_report if what == "month" else self._day_report)(token, client_id, d, cursor, last, steps)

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
            return self._skip_days(steps)
        if resp.status_code == 404:                     # день ещё не сформирован — не ошибка, ранее загруженное не затираем
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=DAY_ENDPOINT,
                        meta={"mode": "premium", "missing": day.isoformat()})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=True)
        records = [{"_day": day.isoformat(), "_granularity": "day", **r} for r in self._rows(resp)]
        base = day_base(day)
        return Page(records=records, next_cursor=cursor + 1, done=last, replace_range=(base, base + ROW_SPACE - 1),
                    source_endpoint=DAY_ENDPOINT, meta={"mode": "premium", "loaded_day": day.isoformat()})

    # ------------------------------- новая цепочка отчётов (XLSX) -------------------------------
    async def _list_resp(self, token: str, client_id: str | None, d1: date, d2: date) -> httpx.Response:
        return await self._post(LIST_PATH, token, client_id, {"from": d1.isoformat(), "to": d2.isoformat()})

    @staticmethod
    def _json(resp: httpx.Response, what: str) -> dict:
        try:
            data = resp.json()
        except ValueError as e:
            raise ParseError(f"Ответ Ozon ({what}) не является JSON") from e
        if isinstance(data, dict) and isinstance(data.get("result"), dict):
            data = data["result"]
        if not isinstance(data, dict):
            raise ParseError(f"Ответ Ozon ({what}) имеет неожиданную структуру")
        return data

    _NUM_KEYS = ("number", "report_number", "reportnumber", "num", "id", "report_id")
    _FROM_KEYS = ("from", "report_from", "date_from", "datefrom", "period_from", "start", "start_date", "period_start", "begin", "since")
    _TO_KEYS = ("to", "report_to", "date_to", "dateto", "period_to", "end", "end_date", "period_end", "until")
    _LISTS = ("reports", "report_list", "items", "list", "result", "data")

    @staticmethod
    def _find(r: dict, names: tuple[str, ...]):
        """Значение по любому из имён ключа (без учёта регистра, на верхнем уровне и во вложенных объектах period/report)."""
        flat: dict[str, object] = {}
        for k, v in r.items():
            if isinstance(v, dict):
                for k2, v2 in v.items():
                    flat.setdefault(str(k2).lower(), v2)
        flat.update({str(k).lower(): v for k, v in r.items() if not isinstance(v, dict)})
        for n in names:
            if flat.get(n) not in (None, ""):
                return flat[n]
        return None

    @staticmethod
    def _to_date(v, *, end: bool = False) -> date | None:
        """Дата из любого разумного представления: ISO (в т. ч. с временем и поясом), ДД.ММ.ГГГГ, ГГГГММДД, ГГГГ-ММ (месяц целиком), Unix-время, {year, month, day}.
        Нулевая дата (0001-01-01) — «даты нет»."""
        if v is None or isinstance(v, bool):
            return None
        if isinstance(v, dict):
            try:
                return date(int(v["year"]), int(v["month"]), int(v.get("day", 1)))
            except (KeyError, TypeError, ValueError):
                return None
        if isinstance(v, (int, float)):
            try:
                return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc).date() if v > 1e8 else None
            except (OverflowError, OSError, ValueError):
                return None
        s = str(v).strip()
        d = None
        m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", s) or re.match(r"^(\d{4})[./](\d{1,2})[./](\d{1,2})(?!\d)", s)
        m2 = re.match(r"^(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})\b", s)
        try:
            if m:
                d = date(int(m[1]), int(m[2]), int(m[3]))
            elif m2:
                d = date(int(m2[3]) + (2000 if len(m2[3]) == 2 else 0), int(m2[2]), int(m2[1]))
            elif re.fullmatch(r"\d{8}", s):
                d = date(int(s[:4]), int(s[4:6]), int(s[6:]))
            elif re.fullmatch(r"\d{4}-\d{1,2}", s):                                       # «2026-10» — месяц целиком: начало или конец
                y, mo = int(s[:4]), int(s[5:])
                d = date(y, mo, monthrange(y, mo)[1] if end else 1)
            elif re.fullmatch(r"\d{10}|\d{13}", s):                                      # Unix-время строкой
                return OzonClient._to_date(int(s))
        except ValueError:
            return None
        return d if d is not None and d.year > 1970 else None

    def _reports(self, resp: httpx.Response, window: tuple[date, date] | None = None) -> list[tuple[str, date, date]]:
        """200 от /list → [(номер, с, по)]. Устойчиво к вариантам имён ключей и вложенности; запись без номера или периода пропускается
        (не роняет загрузку остальных). Если ни одна запись не разобрана — ошибка с перечнем реально пришедших ключей."""
        data = self._json(resp, "список отчётов")
        raw = None
        for key in self._LISTS:
            if isinstance(data.get(key), list):
                raw = data[key]
                break
            if isinstance(data.get(key), dict) and isinstance(data[key].get("reports"), list):
                raw = data[key]["reports"]
                break
        if raw is None:
            if any(k in data for k in self._LISTS) and all(data.get(k) in (None, [], {}) for k in self._LISTS if k in data):
                return []
            if not data:
                return []
            raise ParseError(f"Ответ Ozon (список отчётов) имеет неожиданную структуру: ключи {sorted(map(str, data))[:10]}")
        out, bad, keys = [], 0, set()
        for r in raw:
            if not isinstance(r, dict):
                bad += 1
                continue
            keys.update(map(str, r))
            number = self._find(r, self._NUM_KEYS)
            if isinstance(number, (dict, list, bool)) or number is None or not str(number).strip():
                bad += 1
                continue
            d1, d2 = self._to_date(self._find(r, self._FROM_KEYS)), self._to_date(self._find(r, self._TO_KEYS), end=True)
            if d1 is not None and d2 is not None and d2 < d1:
                d1, d2 = d2, d1                                                      # перепутанный порядок — не повод терять отчёт
            if (d1 is None or d2 is None) and window:                               # период в ответе не разобран, но запрашивали окно — отчёт относится к нему
                d1, d2 = d1 or window[0], d2 or window[1]
                log.warning("ozon report list: period not parsed, using requested window", extra={"ctx": {"sample": {k: str(v)[:40] for k, v in list(r.items())[:6]}}})
            if d1 is None or d2 is None:
                bad += 1
                continue
            out.append((str(number).strip(), d1, d2))
        if bad:
            log.warning("ozon report list: skipped entries", extra={"ctx": {"skipped": bad, "total": len(raw), "keys": sorted(keys)[:20]}})
        if raw and not out:
            sample = "; ".join(str({k: str(v)[:30] for k, v in list(r.items())[:5]}) for r in raw[:2] if isinstance(r, dict))
            raise ParseError(f"В списке отчётов Ozon нет корректных number / from / to (пришли поля: {', '.join(sorted(keys)[:12]) or 'нет'}; пример записи: {sample[:240] or 'нет'})")
        return out

    @staticmethod
    def _pick_period(reports: list[tuple[str, date, date]], first: date, last: date) -> list[tuple[str, date, date]]:
        """Отчёты за период длиннее суток внутри месяца: самые длинные первыми, пересекающиеся с уже выбранными отбрасываются
        (обычно это один отчёт на весь месяц)."""
        cand = sorted((r for r in reports if r[1] < r[2] and r[1] >= first and r[2] <= last), key=lambda r: (r[1] - r[2], r[1], r[0]))
        picked: list[tuple[str, date, date]] = []
        for r in cand:
            if all(r[2] < p[1] or r[1] > p[2] for p in picked):
                picked.append(r)
        return sorted(picked, key=lambda r: r[1])

    async def _download(self, token: str, client_id: str | None, number: str) -> bytes:
        """number → code → ожидание готовности отчёта → XLSX. Каждый шаг — отдельный метод Ozon."""
        cfg = get_settings()
        await self._sleep(cfg.ozon_min_interval_seconds)
        resp = await self._post(CREATE_PATH, token, client_id, {"number": number})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        code = self._json(resp, "код отчёта").get("code")
        if not isinstance(code, str) or not code:
            raise ParseError("Ozon не вернул код отчёта (code)")
        return await self._wait_file(token, client_id, code, REPORT_TYPE)

    async def _wait_file(self, token: str, client_id: str | None, code: str, report_type: str) -> bytes:
        """code → ожидание готовности (/v1/report/info) → файл отчёта. Общий хвост для всех отчётов Ozon."""
        cfg = get_settings()
        for attempt in range(1, max(1, cfg.ozon_report_poll_attempts) + 1):
            await self._sleep(cfg.ozon_min_interval_seconds)
            resp = await self._post(INFO_PATH, token, client_id, {"code": code})
            if resp.status_code != 200:
                raise self._error_for(resp, daily=False)
            info = self._json(resp, "информация об отчёте")
            status = str(info.get("status", "")).lower()
            if str(info.get("report_type") or "").strip().upper() not in ("", report_type):       # регистр у Ozon разный: FINANCE_… и finance_…
                raise BadRequest(f"Ozon вернул отчёт другого типа ({info.get('report_type')}), ожидался {report_type}.")
            if status in ("waiting", "processing"):
                log.info("ozon report pending", extra={"ctx": {"attempt": attempt, "status": status}})
                await self._sleep(cfg.ozon_report_poll_seconds)
                continue
            if status == "failed":
                raise TemporaryError(f"Ozon не смог сформировать отчёт ({info.get('error') or 'без кода ошибки'}). Повтор будет позже.")
            if status != "success":
                raise ParseError(f"Неизвестный статус отчёта Ozon: {status or 'пусто'}")
            exp = info.get("expires_at")
            if exp:
                try:
                    if datetime.fromisoformat(str(exp).replace("Z", "+00:00")) <= datetime.now(timezone.utc):
                        raise TemporaryError("Ссылка на отчёт Ozon уже истекла. Отчёт будет запрошен заново.")
                except ValueError:
                    pass                                   # непонятный формат даты — не блокируем загрузку
            return await self._get_file(info.get("file"))
        raise TemporaryError("Отчёт Ozon ещё формируется. Повтор будет позже.")

    async def _get_file(self, url: object) -> bytes:
        """Скачивание файла отчёта (XLSX или CSV) по ссылке из /v1/report/info — БЕЗ заголовков Client-Id / Api-Key; только https, без IP-адресов и локальных имён."""
        if not isinstance(url, str) or not url:
            raise ParseError("Ozon не вернул ссылку на файл отчёта")
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        bad = parts.scheme != "https" or not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost"))
        if not bad:
            try:
                ipaddress.ip_address(host)
                bad = True
            except ValueError:
                pass
        if bad:
            raise ParseError("Ссылка на файл отчёта Ozon небезопасна (разрешён только https и доменное имя)")
        try:
            async with self._http.stream("GET", url, follow_redirects=True) as r:
                if r.status_code != 200:
                    if r.status_code == 429 or r.status_code >= 500 or r.status_code in (403, 404):
                        raise TemporaryError(f"Файл отчёта Ozon недоступен ({r.status_code}). Повтор будет позже.")
                    raise BadRequest(f"Не удалось скачать файл отчёта Ozon ({r.status_code}).")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_FILE_BYTES:
                        raise ParseError("Файл отчёта Ozon слишком большой")
        except httpx.TimeoutException as e:
            raise TemporaryError("Таймаут при скачивании файла отчёта Ozon") from e
        except httpx.HTTPError as e:
            raise TemporaryError("Сетевая ошибка при скачивании файла отчёта Ozon") from e
        return bytes(buf)

    async def _load(self, token: str, client_id: str | None, reports: list[tuple[str, date, date]]) -> list[dict]:
        rows: list[dict] = []
        for number, _, _ in reports:
            data = await self._download(token, client_id, number)
            rows += await asyncio.to_thread(parse_realization_xlsx, data, start_row=len(rows))
        return rows

    async def _month_report(self, token, client_id, month: date, cursor: int, last: bool, steps) -> Page:
        first, end = month, date(month.year, month.month, monthrange(month.year, month.month)[1])
        resp = await self._list_resp(token, client_id, first, end)
        log.info("ozon response", extra={"ctx": {"method": "report-list/month", "status": resp.status_code, "period": month.strftime("%Y-%m")}})
        if resp.status_code == 404:
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=MONTH_ENDPOINT, meta={"missing": month.strftime("%Y-%m")})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        picks = self._pick_period(self._reports(resp, (first, end)), first, end)
        if not picks:                                     # отчёт за месяц ещё не сформирован — не ошибка, данные не трогаем
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=MONTH_ENDPOINT, meta={"missing": month.strftime("%Y-%m")})
        rows = await self._load(token, client_id, picks)
        records = [{"_month": month.strftime("%Y-%m"), "_granularity": "month", **r} for r in rows]
        base = month_base(month)
        return Page(records=records, next_cursor=cursor + 1, done=last, replace_range=(base, base + MONTH_ROW_SPACE - 1), source_endpoint=MONTH_ENDPOINT)

    async def _day_report(self, token, client_id, day: date, cursor: int, last: bool, steps) -> Page:
        resp = await self._list_resp(token, client_id, day, day)
        log.info("ozon response", extra={"ctx": {"method": "report-list/day", "status": resp.status_code, "period": day.isoformat()}})
        if resp.status_code == 403:                       # нет Premium: дневные отчёты недоступны — базовый (помесячный) режим
            return self._skip_days(steps)
        if resp.status_code == 404:
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=DAY_ENDPOINT, meta={"missing": day.isoformat()})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=True)
        reports = self._reports(resp)
        daily = [r for r in reports if r[1] == r[2] == day]
        if not daily:
            if any(r[1] < r[2] for r in reports):         # вместо отчёта за сутки — только периодные: суточных отчётов у аккаунта нет
                return self._skip_days(steps)
            return Page(records=[], next_cursor=cursor + 1, done=last, source_endpoint=DAY_ENDPOINT, meta={"missing": day.isoformat()})
        rows = await self._load(token, client_id, daily)
        records = [{"_day": day.isoformat(), "_granularity": "day", **r} for r in rows]
        base = day_base(day)
        return Page(records=records, next_cursor=cursor + 1, done=last, replace_range=(base, base + ROW_SPACE - 1),
                    source_endpoint=DAY_ENDPOINT, meta={"mode": "premium", "loaded_day": day.isoformat()})


    # ------------------------------- начисления и баланс -------------------------------
    async def _accrual_step(self, token, client_id, step: tuple, cursor: int, last: bool, pending_postings) -> Page:
        what, d = step[0], step[1]
        nxt = cursor + 1

        def skipped(endpoint: str, status: int, method: str) -> Page:
            # метод недоступен ключу/аккаунту — не роняем всё задание (отчёт реализации и остальные методы уже загружены)
            log.warning("ozon accrual method unavailable", extra={"ctx": {"method": method, "status": status}})
            return Page(records=[], next_cursor=nxt, done=last, source_endpoint=endpoint,
                        meta={"warning": f"Ozon не отдал {method}: HTTP {status}. Проверьте права ключа (роль «Финансы»)."})

        if what == "accr_types":
            resp = await self._post("/v1/finance/accrual/types", token, client_id, {})
            log.info("ozon response", extra={"ctx": {"method": "accrual/types", "status": resp.status_code}})
            if resp.status_code in (403, 404):
                return skipped(ACCR_DAY_ENDPOINT, resp.status_code, "справочник начислений")
            if resp.status_code != 200:
                raise self._error_for(resp, daily=False)
            types = self._json(resp, "справочник начислений").get("accrual_types")
            if types is None:
                types = []
            if not isinstance(types, list) or not all(isinstance(t, dict) for t in types):
                raise ParseError("Справочник начислений Ozon имеет неожиданную структуру")
            return Page(records=[], next_cursor=nxt, done=last, source_endpoint=ACCR_DAY_ENDPOINT, meta={"accrual_types": types})

        if what == "balance":
            d2 = step[2]
            resp = await self._post("/v1/finance/balance", token, client_id, {"date_from": d.isoformat(), "date_to": d2.isoformat()})
            log.info("ozon response", extra={"ctx": {"method": "balance", "status": resp.status_code, "period": f"{d}:{d2}"}})
            if resp.status_code in (403, 404):
                return skipped(ACCR_DAY_ENDPOINT, resp.status_code, "баланс")
            if resp.status_code != 200:
                raise self._error_for(resp, daily=False)
            return Page(records=[], next_cursor=nxt, done=last, source_endpoint=ACCR_DAY_ENDPOINT,
                        meta={"balance": {"from": d.isoformat(), "to": d2.isoformat(), "data": self._json(resp, "баланс")}})

        if what == "accr_day":
            return await self._accrual_day(token, client_id, d, nxt, last)

        if what == "products_report":
            return await self._products_report(token, client_id, d, nxt, last, skipped)

        # accr_postings: одна пачка ≤ 200 номеров; шаг повторяется, пока есть отправления без свежих данных
        numbers = list(await pending_postings(POSTINGS_BATCH)) if pending_postings else []
        if not numbers:
            return Page(records=[], next_cursor=nxt, done=last, source_endpoint=POSTINGS_ENDPOINT)
        resp = await self._post("/v1/finance/accrual/postings", token, client_id, {"posting_numbers": numbers})
        log.info("ozon response", extra={"ctx": {"method": "accrual/postings", "status": resp.status_code, "count": len(numbers)}})
        if resp.status_code in (403, 404):
            return skipped(POSTINGS_ENDPOINT, resp.status_code, "начисления по отправлениям")
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        items = self._json(resp, "начисления по отправлениям").get("posting_accruals")
        if items is None:
            items = []
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ParseError("Начисления по отправлениям Ozon имеют неожиданную структуру")
        found: dict[str, dict] = {}
        for it in items:
            pn = it.get("posting_number")
            if pn:
                found.setdefault(str(pn), it)
        # номер, по которому Ozon ничего не вернул, тоже сохраняется (пустой): иначе он вечно оставался бы «ожидающим»
        records = [{"_kind": "accr_posting", "_posting": pn, **({k: v for k, v in found[pn].items()} if pn in found else {"posting_number": pn, "accruals": []})}
                   for pn in numbers]
        for pn in found:
            if pn not in numbers:
                records.append({"_kind": "accr_posting", "_posting": pn, **found[pn]})
        ids = [posting_source_id(r["_posting"]) for r in records]
        return Page(records=records, next_cursor=cursor, done=False, replace_ids=ids, source_endpoint=POSTINGS_ENDPOINT,
                    meta={"postings_requested": len(numbers), "postings_unmatched": sum(1 for pn in numbers if pn not in found)})

    async def _products_report(self, token, client_id, day: date, nxt: int, last: bool, skipped) -> Page:
        """Отчёт по товарам (SELLER_PRODUCTS): /v1/report/products/create → code → /v1/report/info → файл. Снимок каталога заменяет прежний."""
        await self._sleep(get_settings().ozon_min_interval_seconds)
        resp = await self._post(PRODUCTS_CREATE_PATH, token, client_id, {"language": "DEFAULT", "visibility": "ALL"})
        log.info("ozon response", extra={"ctx": {"method": "products/create", "status": resp.status_code}})
        if resp.status_code in (403, 404):
            return skipped(PRODUCTS_ENDPOINT, resp.status_code, "отчёт по товарам")
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        code = self._json(resp, "код отчёта по товарам").get("code")
        if not isinstance(code, str) or not code:
            raise ParseError("Ozon не вернул код отчёта по товарам (code)")
        data = await self._wait_file(token, client_id, code, PRODUCTS_REPORT_TYPE)
        rows = await asyncio.to_thread(parse_products_file, data)
        records = [{"_kind": "product", "_loaded": day.isoformat(), **r} for r in rows]
        if not records:                                   # пустой файл не стирает прежний снимок каталога
            return Page(records=[], next_cursor=nxt, done=last, source_endpoint=PRODUCTS_ENDPOINT, meta={"products": 0})
        return Page(records=records, next_cursor=nxt, done=last, replace_range=(0, MAX_SOURCE_ID), source_endpoint=PRODUCTS_ENDPOINT,
                    meta={"products": len(records)})

    async def _accrual_day(self, token, client_id, day: date, nxt: int, last: bool) -> Page:
        cfg = get_settings()
        records: list[dict] = []
        last_id, seen = "", set()
        for _ in range(max(1, cfg.ozon_accrual_max_pages)):
            resp = await self._post("/v1/finance/accrual/by-day", token, client_id, {"date": day.isoformat(), "last_id": last_id})
            log.info("ozon response", extra={"ctx": {"method": "accrual/by-day", "status": resp.status_code, "period": day.isoformat()}})
            if resp.status_code in (403, 404):
                log.warning("ozon accrual method unavailable", extra={"ctx": {"method": "by-day", "status": resp.status_code}})
                return Page(records=[], next_cursor=nxt, done=last, source_endpoint=ACCR_DAY_ENDPOINT,
                            meta={"warning": f"Ozon не отдал начисления за день: HTTP {resp.status_code}. Проверьте права ключа (роль «Финансы»)."})
            if resp.status_code != 200:
                raise self._error_for(resp, daily=False)
            data = self._json(resp, "начисления за день")
            accruals = data.get("accruals")
            if accruals is None:
                accruals = []
            if not isinstance(accruals, list) or not all(isinstance(a, dict) for a in accruals):
                raise ParseError("Начисления Ozon за день имеют неожиданную структуру")
            records += [{"_kind": "accr_day", "_day": day.isoformat(), **a} for a in accruals]
            nid = data.get("last_id") or ""
            if not nid or not accruals:
                break
            if nid in seen or nid == last_id:
                raise ParseError("Ozon вернул повторяющийся last_id — остановлено, чтобы не зациклиться")
            seen.add(nid)
            last_id = nid
            await self._sleep(get_settings().ozon_min_interval_seconds)
        else:
            raise TemporaryError("Слишком много страниц начислений за день — повтор будет позже")
        return Page(records=records, next_cursor=nxt, done=last, replace_where=("_day", day.isoformat()),
                    source_endpoint=ACCR_DAY_ENDPOINT, meta={"accrual_day": day.isoformat()})

    async def finance_balance(self, token: str, *, client_id: str | None, date_from: date, date_to: date) -> dict:
        """Баланс Ozon за окно (≤ 30 дней): начисления, возвраты, комиссии, услуги, выплаты. Для сверки."""
        resp = await self._post("/v1/finance/balance", token, client_id, {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()})
        if resp.status_code != 200:
            raise self._error_for(resp, daily=False)
        data = self._json(resp, "баланс")
        return data

    async def validate(self, token: str, *, client_id: str | None = None) -> None:
        """Проверка ключей методом, доступным без Premium: список отчётов (новый способ) или месячный отчёт (прежний) за прошлый месяц.
        200 и 404 (отчёта ещё нет) означают, что ключи приняты; 401/403 — нет."""
        m = add_months(today_msk(), -1)
        if self._api != "legacy":
            resp = await self._list_resp(token, client_id, m, date(m.year, m.month, monthrange(m.year, m.month)[1]))
            if resp.status_code == 200:
                self._reports(resp, (m, date(m.year, m.month, monthrange(m.year, m.month)[1])))
                return
            if resp.status_code == 404:
                return
            raise self._error_for(resp, daily=False)
        resp = await self._post(MONTH_PATH, token, client_id, {"month": m.month, "year": m.year})
        if resp.status_code == 200:
            self._rows(resp)
            return
        if resp.status_code == 404:
            return
        raise self._error_for(resp, daily=False)

    async def aclose(self) -> None:
        await self._http.aclose()
