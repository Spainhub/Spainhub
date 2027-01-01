import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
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
    # --- отображение (как строка выглядит в таблице P&L и на дашборде) ---
    row_style: Mapped[str] = mapped_column(String(16), server_default="normal")       # normal | subtotal | header | memo
    level: Mapped[int] = mapped_column(Integer, server_default="0")                   # отступ 0..3
    decimals: Mapped[int | None] = mapped_column(Integer)                             # знаков после запятой (по умолчанию по типу)
    unit: Mapped[str | None] = mapped_column(String(16))                              # подпись единицы: ₽, шт., %
    negative_style: Mapped[str] = mapped_column(String(12), server_default="red")     # red | parens | plain
    show_total: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))    # показывать колонку «Итого»
    description: Mapped[str | None] = mapped_column(Text)                             # подсказка при наведении
    color: Mapped[str | None] = mapped_column(String(7))                              # цвет в диаграммах (#rrggbb)
    on_dashboard: Mapped[bool] = mapped_column(Boolean, server_default=text("false")) # ключевой показатель дашборда
    in_chart: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))     # сегмент столбцов «по магазинам»
    in_combo: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))     # комбинированная диаграмма (столбцы + линия)
    combo_line: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))   # в диаграмме сравнения — линия (сравниваемый показатель)
    in_pie: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))       # круговая диаграмма
    in_dynamics: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))  # диаграмма «Динамика»
    in_analytics: Mapped[bool] = mapped_column(Boolean, server_default=text("false")) # раздел «Аналитика»: структура показателей
    hidden: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))       # служебное поле: не показывается в отчётах/диаграммах
    is_general: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))   # общее поле: одинаковый код в обоих отчётах, правится на вкладке «Общие формулы»
    filters: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))  # условия отбора строк данных: [{field, op, value}]
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        UniqueConstraint("report", "code", name="uq_calculation_fields_report_code"),
        CheckConstraint("output_type in ('number','integer','currency','percent')", name="output_type_valid"),
        CheckConstraint("row_style in ('normal','subtotal','header','memo')", name="row_style_valid"),
        CheckConstraint("negative_style in ('red','parens','plain')", name="negative_style_valid"),
        CheckConstraint("level between 0 and 3", name="level_valid"),
        CheckConstraint("decimals is null or decimals between 0 and 6", name="decimals_valid"),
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
    display: Mapped[dict | None] = mapped_column(JSONB)                   # снимок параметров отображения
    comment: Mapped[str | None] = mapped_column(String(500))              # комментарий к публикации
    changed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_calc_versions_field", "field_id", "version"),)


class CalculationDraft(Base):
    """Черновик правки поля: не влияет на отчёты, пока суперадминистратор его не опубликует. Один черновик на поле."""

    __tablename__ = "calculation_drafts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    report: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(64))
    base_version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSONB)
    comment: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("report", "code", name="uq_calculation_drafts_report_code"),)


class ReportFilter(Base):
    """Фильтр отчёта, созданный администратором: в панели фильтров показывается список значений поля данных
    (артикул, категория, бренд…); выбранное значение ограничивает строки данных во ВСЕХ расчётных значениях
    дашборда и P&L маркетплейса, к которому относится фильтр."""

    __tablename__ = "report_filters"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    report: Mapped[str] = mapped_column(String(32))                       # wildberries | ozon
    name: Mapped[str] = mapped_column(String(80))                         # подпись в панели фильтров
    field: Mapped[str] = mapped_column(String(80))                        # ключ поля данных (из каталога полей отчёта)
    kind: Mapped[str] = mapped_column(String(16), server_default="select")   # select — список значений · text — поле ввода (поиск «содержит»)
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("report", "name", name="uq_report_filters_report_name"),)


class AnalyticsWidget(Base):
    """Блок раздела «Аналитика», созданный суперадмином: вид диаграммы и список общих полей расчёта. Значения считаются теми же формулами."""

    __tablename__ = "analytics_widgets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    title: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))                         # combo — столбцы и линия по периодам · pie — доли показателей · stores — столбцы по магазинам
    fields: Mapped[list] = mapped_column(JSONB, server_default="[]")
    wide: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BiReport(Base):
    """Отчёт конструктора: вид (столбцы, линия, сводная…) и настройки (строки, столбцы, показатели, разбивка, топ-N). Создаёт суперадмин."""

    __tablename__ = "bi_reports"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    title: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    config: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    wide: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
