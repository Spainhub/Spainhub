from dataclasses import dataclass
from datetime import date
from typing import Protocol


@dataclass(frozen=True)
class Page:
    """Страница ответа маркетплейса.

    WB (курсорная пагинация): заполнен только records; пустой список = конец (HTTP 204), следующий курсор —
    id последней записи.
    Ozon (по дням): клиент сам задаёт next_cursor и done — пустой день не означает конец периода;
    replace_range — диапазон source_id дня: перед вставкой записи этого диапазона заменяются (данные дня могут
    быть уточнены маркетплейсом)."""

    records: list[dict]
    next_cursor: int | None = None
    done: bool | None = None
    replace_range: tuple[int, int] | None = None
    replace_where: tuple[str, str] | None = None   # заменить записи endpoint, у которых payload->>ключ == значение (начисления дня)
    replace_ids: list[int] | None = None            # заменить записи endpoint с этими source_id (начисления отправлений)
    source_endpoint: str | None = None      # если страница относится не к основному endpoint клиента (Ozon: помесячный отчёт)
    meta: dict | None = None                # служебные сведения шага: {"mode": "premium"|"base", "loaded_day": "ГГГГ-ММ-ДД"}

    @property
    def is_end(self) -> bool:
        return self.done if self.done is not None else not self.records


class SalesReportClient(Protocol):
    """Интерфейс адаптера маркетплейса для загрузки финансовых отчётов.

    Движок P&L не знает про форматы конкретных маркетплейсов: он работает с нормализованными
    записями, а адаптеры отвечают за запросы, пагинацию и разбор ответов.
    """

    source_endpoint: str

    async def validate(self, token: str, *, client_id: str | None = None) -> None: ...

    async def fetch_page(
        self, token: str, *, date_from: date, date_to: date, cursor: int, limit: int, client_id: str | None = None
    ) -> Page: ...

    def record_id(self, record: dict) -> int: ...
