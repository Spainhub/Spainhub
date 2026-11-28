from collections.abc import Callable

from app.core.config import get_settings
from app.financial.model import NormalizedRecord
from app.integrations.base import SalesReportClient
from app.integrations.ozon import mapper as ozon_mapper
from app.integrations.ozon.client import OzonClient
from app.integrations.wildberries import mapper as wb_mapper
from app.integrations.wildberries.client import WildberriesClient

MARKETPLACES = ("wildberries", "ozon")
MARKETPLACE_TITLES = {"wildberries": "Wildberries", "ozon": "Ozon"}

# source_endpoint сырой записи → функция нормализации. Новый маркетплейс = строка здесь + свой mapper + client.
NORMALIZERS: dict[str, Callable[[dict], NormalizedRecord]] = {
    "wb:sales-reports/detailed": wb_mapper.normalize,
    "ozon:realization/by-day": ozon_mapper.normalize,
    "ozon:realization/month": ozon_mapper.normalize,
}

# source_endpoint → маркетплейс (поле financial_transactions.marketplace)
ENDPOINT_MARKETPLACE = {"wb:": "wildberries", "ozon:": "ozon"}

# Строки P&L, по которым у маркетплейса НЕТ данных в подключённом методе API (не нули!).
# Ozon «Реализация по дням» содержит только реализацию и комиссии; логистика, хранение, реклама и пр. — другие отчёты.
DATA_GAPS: dict[str, frozenset[str]] = {
    "ozon": frozenset({
        "logistics_to_customer_sale", "logistics_to_customer_cancel", "logistics_from_customer_cancel", "logistics_other",
        "storage", "acceptance", "advertising", "deduction_other",
    }),
}
GAP_NOTE = {"ozon": "В отчёте реализации Ozon нет логистики и услуг (хранение, реклама) — они не учтены"}
LOGISTICS_LINE_TYPES = ("logistics_to_customer_sale", "logistics_to_customer_cancel", "logistics_from_customer_cancel", "logistics_other")


def interval_seconds(marketplace: str) -> int:
    cfg = get_settings()
    return cfg.ozon_min_interval_seconds if marketplace == "ozon" else cfg.wb_min_interval_seconds


def build_clients() -> dict[str, SalesReportClient]:
    return {"wildberries": WildberriesClient(), "ozon": OzonClient()}


def get_clients() -> dict[str, SalesReportClient]:
    """Зависимость FastAPI (в тестах подменяется): клиенты маркетплейсов по имени."""
    return build_clients()
