from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER = "CHANGE_ME"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://winscoms:winscoms@localhost:5432/winscoms"
    # URL владельца схемы для Alembic; если не задан — используется database_url.
    migration_database_url: str | None = None
    secret_key: str = _PLACEHOLDER
    # Ключи Fernet через запятую; первый шифрует, остальные только расшифровывают (ротация).
    encryption_keys: str = _PLACEHOLDER
    session_ttl_hours: int = 168        # абсолютный срок жизни сессии
    session_idle_hours: int = 12        # сессия без активности дольше этого срока недействительна
    wb_finance_api_url: str = "https://finance-api.wildberries.ru"
    wb_min_interval_seconds: int = 65     # лимит токена: 1 запрос/мин + запас
    wb_page_limit: int = 20000            # записей на страницу (API допускает до 100000)
    wb_request_timeout_seconds: int = 120
    wb_report_period: str = "daily"       # параметр period; ТРЕБУЕТ ПОДТВЕРЖДЕНИЯ по документации
    history_months: int = 3               # глубина первичной загрузки (WB)
    # Ozon: отчёт реализации по дням доступен не более 32 календарных дней назад (подписка Premium Plus/Pro)
    ozon_api_url: str = "https://api-seller.ozon.ru"   # адрес не из ТЗ — подтвердить
    ozon_min_interval_seconds: float = 0.4   # пауза между запросами Ozon
    ozon_full_months: int = 3             # сколько последних полных месяцев грузится помесячным методом при каждом обновлении
    ozon_initial_daily_days: int = 30     # первичная загрузка: дней дневного метода (Premium)
    ozon_update_daily_days: int = 3       # ежедневное обновление: дней дневного метода
    ozon_daily_retention_days: int = 90   # дневные строки старше — удаляются (только при ozon_keep_history=False)
    ozon_keep_history: bool = True        # хранить исходные строки Ozon без срока: финансовую историю нельзя терять (пересчёт, новые формулы задним числом)
    ozon_retry_attempts: int = 4          # попыток на запрос при 429/5xx
    ozon_retry_base_seconds: float = 1.0  # базовая задержка повтора (растёт ×2)
    ozon_request_timeout_seconds: int = 60
    ozon_accruals_enabled: bool = True    # загружать начисления (/v1/finance/accrual/*) и баланс вместе с отчётом реализации
    ozon_accrual_update_days: int = 7     # ежедневное обновление: дней начислений (недавние даты меняются — перезагружаем)
    ozon_accrual_max_days: int = 400      # потолок дней начислений за одно задание (защита от слишком длинного периода)
    ozon_accrual_max_pages: int = 500     # потолок страниц одного дня (защита от зацикливания last_id)
    ozon_realization_api: str = "new"     # new — цепочка /v1/report/finance/realization/list → number/create → /v1/report/info (XLSX);
                                          # legacy — прежние /v2/finance/realization и /by-day (Ozon отключает их 2027-01-17)
    ozon_report_poll_seconds: float = 2.0     # интервал опроса /v1/report/info, пока отчёт формируется
    ozon_report_poll_attempts: int = 15       # опросов за один шаг; не успел — шаг повторится позже (TemporaryError)
    daily_sync_overlap_days_wb: int = 7
    daily_sync_overlap_days_ozon: int = 7
    payment_url: str = "https://winscoms.com"   # оплата подписки — на сайте; кабинет только ведёт туда
    # ИИ-помощник (DeepSeek): только предлагает, ничего не применяет; выключен, пока нет ключа и ai_enabled
    ai_enabled: bool = False
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    ai_timeout_seconds: float = 45.0
    ai_max_prompt_chars: int = 12000
    # Оповещения о сбоях загрузки (пусто — только запись в лог)
    alert_telegram_token: str | None = None
    alert_telegram_chat_id: str | None = None
    alert_webhook_url: str | None = None
    alert_stale_hours: int = 48           # данные магазина старше — проблема
    alert_failed_jobs: int = 3            # столько загрузок подряд с ошибкой — проблема
    alert_repeat_hours: int = 24          # повтор одного и того же сообщения не чаще
    alert_check_minutes: int = 15
    daily_sync_hour_msk: int = 6          # час (МСК), после которого создаются ежедневные задания

    @model_validator(mode="after")
    def _forbid_unsafe_production(self) -> "Settings":
        if self.app_env != "production":
            return self
        missing = [
            name
            for name in ("secret_key", "encryption_keys")
            if not getattr(self, name) or _PLACEHOLDER in getattr(self, name)
        ]
        if "winscoms:winscoms@" in self.database_url or _PLACEHOLDER in self.database_url:
            missing.append("database_url")
        if missing:
            raise ValueError(
                "Небезопасная конфигурация production, задайте через окружение: "
                + ", ".join(missing)
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
