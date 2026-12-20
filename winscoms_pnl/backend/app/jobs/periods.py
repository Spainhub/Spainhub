from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")   # даты отчётов WB — по Москве (UTC+3); в БД моменты времени — UTC


def today_msk(now: datetime | None = None) -> date:
    return (now or datetime.now(MSK)).astimezone(MSK).date()


def initial_period(months: int, today: date | None = None) -> tuple[date, date]:
    """С 1-го числа месяца `months` месяцев назад по сегодня (МСК): последние N календарных месяцев."""
    today = today or today_msk()
    y, m = today.year, today.month - months
    while m <= 0:
        m += 12
        y -= 1
    return date(y, m, 1), today


def daily_period(today: date | None = None, overlap_days: int = 7) -> tuple[date, date]:
    """Ежедневная загрузка с перекрытием: WB может публиковать данные с задержкой."""
    today = today or today_msk()
    return today - timedelta(days=overlap_days), today


def add_months(d: date, n: int) -> date:
    """Первое число месяца, сдвинутого на n месяцев от месяца даты d."""
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def ozon_period(today: date | None = None, full_months: int = 3) -> tuple[date, date]:
    """Окно задания Ozon: с 1-го числа месяца, отстоящего на `full_months` назад (последние полные месяцы),
    по вчера (сегодняшний день ещё не сформирован)."""
    today = today or today_msk()
    return add_months(today, -full_months), today - timedelta(days=1)


def ozon_steps(period_from: date, period_to: date, kind: str, *, full_months: int = 3,
               initial_days: int = 30, update_days: int = 3) -> list[tuple[str, date]]:
    """Детерминированный план задания Ozon (курсор = индекс шага).

    1) помесячный метод для каждого из последних полных месяцев — всегда (закрывает пропуски прошлых загрузок);
    2) затем дневной метод за последние N дней до period_to: 30 при первичной загрузке, 3 при обновлении."""
    steps: list[tuple[str, date]] = [("month", add_months(period_from, i)) for i in range(full_months)]
    n = initial_days if kind == "initial" else update_days
    steps += [("day", period_to - timedelta(days=n - 1 - i)) for i in range(n)]
    return steps


def balance_windows(d1: date, d2: date) -> list[tuple[date, date]]:
    """Окна для /v1/finance/balance: по календарным месяцам, каждое не длиннее 30 дней (ограничение метода)."""
    out, cur = [], d1
    while cur <= d2:
        month_end = add_months(cur, 1) - timedelta(days=1)
        end = min(d2, month_end, cur + timedelta(days=29))
        out.append((cur, end))
        cur = end + timedelta(days=1)
    return out


def ozon_accrual_steps(period_from: date, period_to: date, kind: str, *, update_days: int = 7, max_days: int = 400) -> list[tuple]:
    """Шаги начислений Ozon после шагов отчёта реализации (индексы прежних шагов не меняются).

    ("accr_types", d)           справочник типов начислений (один запрос);
    ("accr_day", day)           /v1/finance/accrual/by-day за день: первичная загрузка — весь период задания, обновление — последние дни;
    ("balance", d1, d2)         /v1/finance/balance по окнам ≤ 30 дней за тот же диапазон;
    ("products_report", d)      каталог товаров: /v1/report/products/create → /v1/report/info (SELLER_PRODUCTS), снимок заменяет прежний;
    ("accr_postings", d)        /v1/finance/accrual/postings по отправлениям из начислений дня; шаг повторяется, пока есть
                                отправления без свежих данных, поэтому он всегда последний."""
    if kind == "initial":
        first = max(period_from, period_to - timedelta(days=max_days - 1))
    else:
        first = max(period_from, period_to - timedelta(days=update_days - 1))
    days = [first + timedelta(days=i) for i in range((period_to - first).days + 1)]
    steps: list[tuple] = [("accr_types", period_to)]
    steps += [("accr_day", d) for d in days]
    if days:
        steps += [("balance", a, b) for a, b in balance_windows(days[0], days[-1])]
    steps.append(("products_report", period_to))
    steps.append(("accr_postings", period_to))
    return steps
