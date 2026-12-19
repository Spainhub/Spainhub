import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Identity, Index, Integer, Numeric, String, Text, UniqueConstraint, func, text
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
    entry_date: Mapped[date | None] = mapped_column(Date)                     # дата строки отчёта (rrDate, МСК)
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
