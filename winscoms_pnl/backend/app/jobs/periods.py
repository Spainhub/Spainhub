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
