import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CalculationField(Base):
    """Расчётное поле отчёта, заданное администратором: код, название, формула, тип вывода.
    Определения общие для платформы (применяются к данным каждой организации; данные изолированы RLS)."""

    __tablename__ = "calculation_fields"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    report: Mapped[str] = mapped_column(String(32))                       # wildberries | ozon
    code: Mapped[str] = mapped_column(String(64))                         # латинский идентификатор, на него ссылаются {code}
    name: Mapped[str] = mapped_column(String(200))
    expression: Mapped[str] = mapped_column(Text)
    output_type: Mapped[str] = mapped_column(String(16), server_default="number")
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("report", "code", name="uq_calculation_fields_report_code"),
        CheckConstraint("output_type in ('number','integer','currency','percent')", name="output_type_valid"),
    )


class CalculationFieldVersion(Base):
    """Журнал изменений определений (только добавление): кто, когда и что изменил — для просмотра и аудита."""

    __tablename__ = "calculation_field_versions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    field_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))       # без FK: история переживает удаление поля
    report: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(16))                       # create | update | delete
    name: Mapped[str] = mapped_column(String(200))
    expression: Mapped[str] = mapped_column(Text)
    output_type: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(Boolean)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_calc_versions_field", "field_id", "version"),)
