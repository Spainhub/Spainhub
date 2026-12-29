import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Identity, Index, Integer, LargeBinary, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class FinancialTransaction(Base):
    """Нормализованная строка отчёта маркетплейса (1:1 с raw_records)."""

    __tablename__ = "financial_transactions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    seller_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seller_accounts.id", ondelete="CASCADE"))
    raw_record_id: Mapped[int] = mapped_column(ForeignKey("raw_records.id", ondelete="CASCADE"), unique=True)
    marketplace: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[int] = mapped_column(BigInteger)                        # rrdId
    entry_date: Mapped[date | None] = mapped_column(Date)                     # дата учёта: WB — дата продажи (saleDt, запасная rrDate), Ozon — день отчёта
    currency: Mapped[str | None] = mapped_column(String(8))
    nm_id: Mapped[int | None] = mapped_column(BigInteger)
    vendor_code: Mapped[str | None] = mapped_column(Text)
    sku: Mapped[str | None] = mapped_column(Text)
    product_name: Mapped[str | None] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[int | None] = mapped_column(Integer)
    source_operation: Mapped[str | None] = mapped_column(Text)               # sellerOperName
    doc_type: Mapped[str | None] = mapped_column(Text)                        # docTypeName
    bonus_type: Mapped[str | None] = mapped_column(Text)                      # bonusTypeName
    source_report_id: Mapped[str | None] = mapped_column(String(40))          # reportId текстом (≥2^53)
    srid: Mapped[str | None] = mapped_column(Text)
    order_id: Mapped[int | None] = mapped_column(BigInteger)
    category: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))                           # ok|review|inconsistent|unclassified
    issues: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    normalizer_version: Mapped[int] = mapped_column(Integer)
    normalized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        Index("ix_fin_tx_org_account_date", "organization_id", "seller_account_id", "entry_date"),
        Index("ix_fin_tx_org_status", "organization_id", "status"),
    )


class FinancialEntry(Base):
    """Одна денежная величина строки: (line_type, amount). Движок P&L агрегирует только эту таблицу."""

    __tablename__ = "financial_entries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    seller_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seller_accounts.id", ondelete="CASCADE"))
    transaction_id: Mapped[int] = mapped_column(ForeignKey("financial_transactions.id", ondelete="CASCADE"), index=True)
    entry_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(8))
    nm_id: Mapped[int | None] = mapped_column(BigInteger)
    line_type: Mapped[str] = mapped_column(String(60))
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    __table_args__ = (
        Index("ix_fin_entries_report", "organization_id", "seller_account_id", "entry_date", "line_type"),
    )


class FinanceSummary(Base):
    """Сводка самого маркетплейса (WB: отчёт из списка отчётов; Ozon: баланс за окно) — эталон для сверки наших расчётов."""

    __tablename__ = "finance_summaries"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    seller_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seller_accounts.id", ondelete="CASCADE"))
    marketplace: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))                       # wb_report | ozon_balance
    external_id: Mapped[str] = mapped_column(String(64))
    period_from: Mapped[date] = mapped_column(Date)
    period_to: Mapped[date] = mapped_column(Date)
    payload: Mapped[dict] = mapped_column(JSONB)
    excluded: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))     # администратор исключил сводку из сверки
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("seller_account_id", "kind", "external_id", name="uq_finance_summaries"),)


class SchemaField(Base):
    """Реестр полей, которые встречались в строках отчётов (глобальный, без данных — только имена и типы)."""

    __tablename__ = "schema_fields"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(100))
    field: Mapped[str] = mapped_column(String(160))
    baseline: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    value_type: Mapped[str | None] = mapped_column(String(16))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    seen_count: Mapped[int] = mapped_column(BigInteger, server_default="0")
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("endpoint", "field", name="uq_schema_fields"),)


class FieldAlias(Base):
    """Псевдоним: маркетплейс переименовал поле `canonical` в `alias` — нормализатор читает и новое имя."""

    __tablename__ = "field_aliases"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    marketplace: Mapped[str] = mapped_column(String(32))
    canonical: Mapped[str] = mapped_column(String(80))
    alias: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("marketplace", "alias", name="uq_field_aliases"),)


class ReconciliationRule(Base):
    """Строка сверки, которую настраивает суперадминистратор: что показать из сводки маркетплейса и с чем из наших данных сравнить."""

    __tablename__ = "reconciliation_rules"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))                      # wb_report | ozon_balance
    code: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))                        # compare | info | list
    theirs_path: Mapped[str] = mapped_column(String(200))
    agg: Mapped[str] = mapped_column(String(8), server_default="number")
    ours_kind: Mapped[str] = mapped_column(String(16), server_default="none")
    ours_ref: Mapped[str | None] = mapped_column(String(200))
    theirs_abs: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    ours_abs: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    tolerance: Mapped[Decimal] = mapped_column(Numeric(12, 2), server_default="1.00")
    hint: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("source", "code", name="uq_reconciliation_rules"),)


class AccrualType(Base):
    """Справочник типов начислений маркетплейса (/v1/finance/accrual/types). Общий для всех кабинетов, без данных организаций."""

    __tablename__ = "accrual_types"

    marketplace: Mapped[str] = mapped_column(String(32), primary_key=True)
    type_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccrualClass(Base):
    """Статья управленческого учёта, которую создаёт суперадминистратор («Комиссия», «Логистика», «Реклама»…)."""

    __tablename__ = "accrual_classes"

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccrualLineMap(Base):
    """Привязка строки начисления (line_code) к статье. Нет привязки — строка идёт в «Не классифицировано»."""

    __tablename__ = "accrual_line_map"

    marketplace: Mapped[str] = mapped_column(String(32), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(80), primary_key=True)
    class_code: Mapped[str] = mapped_column(ForeignKey("accrual_classes.code", ondelete="CASCADE", onupdate="CASCADE"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AccrualLine(Base):
    """Одна денежная строка начисления Ozon: что (line_code), по какому товару и отправлению, когда и сколько. Связана с сырой записью."""

    __tablename__ = "accrual_lines"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    seller_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("seller_accounts.id", ondelete="CASCADE"))
    raw_record_id: Mapped[int] = mapped_column(ForeignKey("raw_records.id", ondelete="CASCADE"))
    marketplace: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(16))
    scope: Mapped[str] = mapped_column(String(24))
    line_code: Mapped[str] = mapped_column(String(80))
    type_id: Mapped[int | None] = mapped_column(Integer)
    component: Mapped[str | None] = mapped_column(String(40))
    accrual_id: Mapped[int | None] = mapped_column(BigInteger)
    accrued_category: Mapped[str | None] = mapped_column(String(60))
    unit_number: Mapped[str | None] = mapped_column(Text)
    entry_date: Mapped[date | None] = mapped_column(Date)
    sku: Mapped[int | None] = mapped_column(BigInteger)
    quantity: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 6))
    currency: Mapped[str | None] = mapped_column(String(8))
    seller_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    issues: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    version: Mapped[int] = mapped_column(Integer)


class AiCall(Base):
    """Журнал обращений к ИИ-помощнику: кто, когда, для чего и сколько символов ушло. Тексты запросов не хранятся (в них только агрегаты)."""

    __tablename__ = "ai_calls"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    feature: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(16))
    prompt_chars: Mapped[int] = mapped_column(Integer, server_default="0")
    response_chars: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[str | None] = mapped_column(String(300))


class BackupSettings(Base):
    """Внешнее хранилище резервных копий (одна запись). Ключи доступа хранятся зашифрованными и наружу не отдаются.
    Пока это заглушка: настройки сохраняются, но отправку копий выполняет серверный скрипт (OFFSITE_*), а не приложение."""

    __tablename__ = "backup_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    endpoint: Mapped[str] = mapped_column(String(300))
    bucket: Mapped[str | None] = mapped_column(String(200))
    path: Mapped[str | None] = mapped_column(String(300))
    access_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    secret_key_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_hint: Mapped[str | None] = mapped_column(String(8))
    encrypt_backups: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
