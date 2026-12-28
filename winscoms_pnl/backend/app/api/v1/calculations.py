"""«Расчёты»: управление определениями (администратор платформы) и чтение вычисленных значений (участники организации)."""
import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_platform_admin
from app.calc import catalog as cat
from app.db.session import get_session
from app.services import calculations as svc
from app.services import combined
from app.services import general as general_svc
from app.services import dashboard as dash
from app.services import report_filters as rfs
from app.services.pnl_export import build_pnl_xlsx
from app.services.auth import AuthContext

admin_router = APIRouter(prefix="/admin/calculations", tags=["calculations"])
org_router = APIRouter(prefix="/orgs/{org_id}", tags=["calculations"])


class DisplayIn(BaseModel):
    """Как строка выглядит в таблице и на дашборде; на расчёт не влияет."""
    row_style: str = "normal"                  # normal | subtotal | header | memo
    level: int = 0
    decimals: int | None = None
    unit: str | None = Field(default=None, max_length=16)
    negative_style: str = "red"                # red | parens | plain
    show_total: bool = True
    description: str | None = Field(default=None, max_length=500)
    color: str | None = None
    on_dashboard: bool = False                 # значение в виджете дашборда
    in_chart: bool = False                     # сегмент диаграммы «по магазинам»
    in_combo: bool = False                     # комбинированная диаграмма (столбцы + линия)
    combo_line: bool = False                   # в диаграмме сравнения — линия, а не столбцы
    in_pie: bool = False                       # круговая диаграмма
    in_dynamics: bool = False                  # диаграмма «Динамика»
    in_analytics: bool = False                 # раздел «Аналитика»: структура
    hidden: bool = False                       # служебное поле: не показывается в отчётах и диаграммах, но доступно по {код}


class FilterIn(BaseModel):
    """Условие отбора строк данных для расчёта: поле, оператор (= <> > < >= <= in), значение («in» — список через «;»)."""
    field: str = Field(max_length=80)
    op: str = Field(default="=", max_length=4)
    value: str = Field(max_length=500)


class DefIn(DisplayIn):
    code: str = Field(max_length=64)
    name: str = Field(min_length=1, max_length=200)
    expression: str = Field(default="", max_length=2000)       # у заголовка раздела формулы нет
    output_type: str = "number"
    is_active: bool = True
    filters: list[FilterIn] = Field(default_factory=list, max_length=10)


class DefUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    expression: str = Field(default="", max_length=2000)
    output_type: str = "number"
    is_active: bool = True
    position: int | None = None
    display: DisplayIn | None = None
    filters: list[FilterIn] | None = Field(default=None, max_length=10)
    comment: str | None = Field(default=None, max_length=500)


class FilterDefIn(BaseModel):
    """Фильтр отчёта: подпись в панели фильтров + поле данных, по значениям которого фильтруются все расчёты."""
    name: str = Field(min_length=1, max_length=80)
    field: str = Field(min_length=1, max_length=80)
    kind: str = "select"                      # select — список значений · text — поле ввода для поиска
    is_active: bool = True
    position: int | None = None


class FilterDefOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    report: str
    name: str
    field: str
    kind: str
    position: int
    is_active: bool


class ReorderIn(BaseModel):
    codes: list[str] = Field(max_length=200)


class DefOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    report: str
    code: str
    name: str
    expression: str
    output_type: str
    position: int
    is_active: bool
    version: int
    updated_at: datetime
    row_style: str
    level: int
    decimals: int | None
    unit: str | None
    negative_style: str
    show_total: bool
    description: str | None
    color: str | None
    on_dashboard: bool
    in_chart: bool
    in_combo: bool
    combo_line: bool
    in_pie: bool
    in_dynamics: bool
    in_analytics: bool
    hidden: bool
    is_general: bool
    filters: list


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    version: int
    action: str
    name: str
    expression: str
    output_type: str
    is_active: bool
    display: dict | None = None
    comment: str | None = None
    changed_by: uuid.UUID | None
    changed_at: datetime


class ValidateIn(BaseModel):
    expression: str = Field(max_length=2000)
    code: str | None = Field(default=None, max_length=64)
    output_type: str = "number"
    # необязательный предпросмотр на данных организации
    org_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    filters: list[FilterIn] = Field(default_factory=list, max_length=10)


class GeneralIn(DisplayIn):
    code: str | None = Field(default=None, max_length=64)       # при создании; при обновлении берётся из адреса
    name: str = Field(min_length=1, max_length=200)
    output_type: str = "number"
    is_active: bool = True
    expressions: dict[str, str] = Field(default_factory=dict)  # маркетплейс → формула; пусто — маркетплейс в итог не входит


class GeneralOrderIn(BaseModel):
    codes: list[str] = Field(max_length=200)


@admin_router.get("/health")
async def calc_health(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Проверка целостности расчётов (ошибки формул, дубли, общие поля без формулы, неиспользуемые служебные поля)."""
    from app.services import schema_drift
    issues = await general_svc.health(db) + await schema_drift.issues(db)
    return {"ok": not any(i["severity"] in ("error", "warn") for i in issues), "issues": issues}


@admin_router.get("/general")
async def list_general(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Общие формулы: название, отображение и флаги диаграмм — общие, формула — по маркетплейсу."""
    return await general_svc.list_all(db)


@admin_router.post("/general", status_code=status.HTTP_201_CREATED)
async def create_general(body: GeneralIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    if not body.code:
        raise HTTPException(422, "Укажите код")
    svc._check_meta(body.code, body.name, body.output_type)
    return await general_svc.save(db, code=body.code, name=body.name, output_type=body.output_type, is_active=body.is_active, expressions=body.expressions,
                                  display=body.model_dump(include=set(DisplayIn.model_fields)), create=True, user_id=ctx.user.id, ip=client_ip(request))


@admin_router.put("/general-order", status_code=status.HTTP_204_NO_CONTENT)
async def reorder_general(body: GeneralOrderIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.reorder(db, body.codes)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.put("/general/{code}")
async def update_general(code: str, body: GeneralIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc._check_meta(None, body.name, body.output_type)
    return await general_svc.save(db, code=code, name=body.name, output_type=body.output_type, is_active=body.is_active, expressions=body.expressions,
                                  display=body.model_dump(include=set(DisplayIn.model_fields)), create=False, user_id=ctx.user.id, ip=client_ip(request))


@admin_router.delete("/general/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_general(code: str, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.remove(db, code, user_id=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get("/reports")
async def reports(_: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    out = []
    for rid, title in cat.REPORTS.items():
        out.append({"id": rid, "title": title, "fields": len(await svc.list_defs(db, rid))})
    return out


@admin_router.get("/{report}/fields")
async def fields(report: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Поля отчёта для выбора: ключи сохранённых данных ∪ справочник. in_data=false — поле известно, но в данных ещё не встречалось."""
    svc.check_report(report)
    return await cat.discover(db, report)


@admin_router.get("/{report}/definitions", response_model=list[DefOut])
async def definitions(report: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc.check_report(report)
    return await svc.list_defs(db, report)


@admin_router.get("/{report}/values")
async def values(report: str, field: str, q: str = "", _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Подсказки значений поля для фильтров расчёта (например, артикулы или категории из загруженных данных)."""
    return await svc.field_values(db, report, field, q)


@admin_router.post("/{report}/validate")
async def validate(report: str, body: ValidateIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    flt = [f.model_dump() for f in body.filters]
    v = await svc.validate(db, report, body.expression, code=body.code, filters=flt)
    if v["ok"] and body.org_id and body.date_from and body.date_to:
        if body.date_to < body.date_from:
            raise HTTPException(422, "date_to раньше date_from")
        r = await svc.evaluate(db, org_id=body.org_id, report=report, d1=body.date_from, d2=body.date_to, granularity="total",
                               extra=(body.code or "_preview", body.expression, body.output_type), extra_filters=flt)
        f = next((x for x in r["fields"] if x["code"] == (body.code or "_preview")), None)
        v["preview"] = {"value": f["values"].get("total") if f else None, "error": f["error"] if f else None}
    return v


@admin_router.post("/{report}/definitions", response_model=DefOut, status_code=status.HTTP_201_CREATED)
async def create(report: str, body: DefIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, body.code)
    return await svc.create(db, report=report, code=body.code, name=body.name, expression=body.expression, output_type=body.output_type,
                            is_active=body.is_active, user_id=ctx.user.id, ip=client_ip(request),
                            display=body.model_dump(include=set(DisplayIn.model_fields)), filters=[f.model_dump() for f in body.filters])


@admin_router.put("/{report}/definitions/{code}", response_model=DefOut)
async def update(report: str, code: str, body: DefUpdate, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, code)
    return await svc.update(db, report=report, code=code, name=body.name, expression=body.expression, output_type=body.output_type,
                            is_active=body.is_active, position=body.position, user_id=ctx.user.id, ip=client_ip(request),
                            display=body.display.model_dump() if body.display else None,
                            filters=None if body.filters is None else [f.model_dump() for f in body.filters], comment=body.comment)


class ImpactIn(BaseModel):
    org_id: uuid.UUID
    date_from: date
    date_to: date
    granularity: str = "month"
    expression: str = Field(max_length=2000)
    output_type: str = "number"
    filters: list[FilterIn] | None = Field(default=None, max_length=10)


@admin_router.post("/{report}/definitions/{code}/impact")
async def impact(report: str, code: str, body: ImpactIn, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    """Предпросмотр правки: что изменится в отчёте организации за период (ничего не сохраняется)."""
    if (body.date_to - body.date_from).days > 800:
        raise HTTPException(422, "Период не длиннее ~2 лет")
    if body.granularity not in ("day", "week", "month", "quarter", "year", "total"):
        raise HTTPException(422, "Недопустимая детализация")
    return await svc.impact(db, org_id=body.org_id, report=report, code=code, expression=body.expression, output_type=body.output_type,
                            filters=None if body.filters is None else [f.model_dump() for f in body.filters],
                            d1=body.date_from, d2=body.date_to, granularity=body.granularity)


class RollbackIn(BaseModel):
    version: int = Field(ge=1)


@admin_router.post("/{report}/definitions/{code}/rollback", response_model=DefOut)
async def rollback(report: str, code: str, body: RollbackIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, code)
    return await svc.rollback(db, report=report, code=code, version=body.version, user_id=ctx.user.id, ip=client_ip(request))


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    base_version: int
    payload: dict
    comment: str | None = None
    created_by: uuid.UUID | None = None
    updated_at: datetime


class PublishIn(BaseModel):
    comment: str | None = Field(default=None, max_length=500)


@admin_router.get("/{report}/drafts")
async def list_drafts(report: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc.check_report(report)
    from sqlalchemy import select
    from app.models import CalculationDraft
    return [r for r in (await db.execute(select(CalculationDraft.code).where(CalculationDraft.report == report))).scalars()]


@admin_router.get("/{report}/definitions/{code}/draft", response_model=DraftOut | None)
async def get_draft(report: str, code: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc.check_report(report)
    return await svc.draft_get(db, report, code)


@admin_router.put("/{report}/definitions/{code}/draft", response_model=DraftOut)
async def save_draft(report: str, code: str, body: DefUpdate, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, code)
    return await svc.draft_save(db, report=report, code=code, name=body.name, expression=body.expression, output_type=body.output_type, is_active=body.is_active,
                                display=body.display.model_dump() if body.display else None,
                                filters=None if body.filters is None else [f.model_dump() for f in body.filters], comment=body.comment,
                                user_id=ctx.user.id, ip=client_ip(request))


@admin_router.delete("/{report}/definitions/{code}/draft", status_code=status.HTTP_204_NO_CONTENT)
async def discard_draft(report: str, code: str, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await svc.draft_discard(db, report=report, code=code, user_id=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.post("/{report}/definitions/{code}/draft/publish", response_model=DefOut)
async def publish_draft(report: str, code: str, body: PublishIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, code)
    return await svc.draft_publish(db, report=report, code=code, comment=body.comment, user_id=ctx.user.id, ip=client_ip(request))


@admin_router.delete("/{report}/definitions/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(report: str, code: str, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await general_svc.guard(db, report, code)
    await svc.delete(db, report=report, code=code, user_id=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get("/{report}/filters", response_model=list[FilterDefOut])
async def list_report_filters(report: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc.check_report(report)
    return await rfs.list_filters(db, report)


@admin_router.post("/{report}/filters", response_model=FilterDefOut, status_code=status.HTTP_201_CREATED)
async def create_report_filter(report: str, body: FilterDefIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return await rfs.create(db, report=report, name=body.name, field=body.field, kind=body.kind, is_active=body.is_active, user_id=ctx.user.id, ip=client_ip(request))


@admin_router.put("/{report}/filters/{filter_id}", response_model=FilterDefOut)
async def update_report_filter(report: str, filter_id: uuid.UUID, body: FilterDefIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    return await rfs.update(db, report=report, filter_id=filter_id, name=body.name, field=body.field, kind=body.kind, is_active=body.is_active, position=body.position,
                            user_id=ctx.user.id, ip=client_ip(request))


@admin_router.delete("/{report}/filters/{filter_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_report_filter(report: str, filter_id: uuid.UUID, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await rfs.delete(db, report=report, filter_id=filter_id, user_id=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.put("/{report}/order", status_code=status.HTTP_204_NO_CONTENT)
async def reorder(report: str, body: ReorderIn, request: Request, ctx: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    await svc.reorder(db, report=report, codes=body.codes, user_id=ctx.user.id, ip=client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get("/{report}/definitions/{code}/versions", response_model=list[VersionOut])
async def versions(report: str, code: str, _: AuthContext = Depends(require_platform_admin), db: AsyncSession = Depends(get_session)):
    svc.check_report(report)
    return await svc.versions(db, report, code)


def parse_accounts(account_id: uuid.UUID | None, account_ids: str | None) -> list[uuid.UUID] | None:
    """Выбранные магазины: account_ids — список через запятую (несколько), account_id — один (прежний параметр). Пусто — все."""
    ids = [account_id] if account_id else []
    try:
        ids += [uuid.UUID(x) for x in (account_ids or "").split(",") if x.strip()]
    except ValueError:
        raise HTTPException(422, "account_ids: список идентификаторов магазинов через запятую")
    return list(dict.fromkeys(ids)) or None


ALL, ALL_TITLE = "all", "все маркетплейсы"


async def _values(db, org_id, marketplace: str, d1: date, d2: date, granularity: str, accounts: list[uuid.UUID] | None, filters: str | None) -> dict:
    """Значения отчёта: marketplace=all — сводка общих полей по всем магазинам; иначе полный отчёт одного маркетплейса."""
    rows = await rfs.selected(db, filters)
    if marketplace == ALL:
        return await combined.evaluate_all(db, org_id=org_id, d1=d1, d2=d2, granularity=granularity, account_id=accounts, row_filters=rows)
    svc.check_report(marketplace)
    r = await svc.evaluate(db, org_id=org_id, report=marketplace, d1=d1, d2=d2, granularity=granularity, account_id=accounts, row_filters=rows)
    return {**r, "fields": [f for f in r["fields"] if not f.get("hidden")]}                  # служебные поля в отчёт не попадают


@org_router.get("/reports/calculations")
async def calculated_values(
    marketplace: str, date_from: date, date_to: date, granularity: str = Query("month", pattern="^(total|day|week|month|quarter)$"),
    account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000), filters: str | None = Query(None, max_length=4000),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Значения расчётных полей выбранного отчёта (маркетплейса) для организации — читается в P&L и на дашборде."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    return await _values(db, oc.org_id, marketplace, date_from, date_to, granularity, parse_accounts(account_id, account_ids), filters)


@org_router.get("/reports/calculations/trace")
async def trace_value(
    marketplace: str, code: str, period: str, date_from: date, date_to: date,
    granularity: str = Query("month", pattern="^(total|day|week|month|quarter)$"),
    account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000), filters: str | None = Query(None, max_length=4000),
    leaf: int | None = Query(None, ge=0, le=200), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=1_000_000),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Расшифровка ячейки отчёта: слагаемые формулы, а по выбранному слагаемому — строки данных организации (права и RLS как у отчёта)."""
    if marketplace == ALL:
        raise HTTPException(422, "Расшифровка доступна в отчёте маркетплейса: выберите Wildberries или Ozon")
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    svc.check_report(marketplace)
    return await svc.trace(db, org_id=oc.org_id, report=marketplace, code=code, granularity=granularity, key=period, d1=date_from, d2=date_to,
                           account_id=parse_accounts(account_id, account_ids), row_filters=await rfs.selected(db, filters), leaf=leaf, limit=limit, offset=offset)


@org_router.get("/reports/calculations/export")
async def export_calculated_values(
    marketplace: str, date_from: date, date_to: date, granularity: str = Query("month", pattern="^(total|day|week|month|quarter)$"),
    account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000), filters: str | None = Query(None, max_length=4000),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Тот же отчёт P&L, что на экране, — файлом Excel (.xlsx). Параметры и права те же, что у просмотра."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    data = await _values(db, oc.org_id, marketplace, date_from, date_to, granularity, parse_accounts(account_id, account_ids), filters)
    body = build_pnl_xlsx(data, title=f"P&L {ALL_TITLE if marketplace == ALL else rfs.titles().get(marketplace, marketplace)}")
    name = f"pnl_{marketplace}_{date_from.isoformat()}_{date_to.isoformat()}.xlsx"
    return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@org_router.get("/reports/granularities")
async def granularities(account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000), marketplace: str | None = None,
                        oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Доступные разбивки по периодам (дни, недели, месяцы, кварталы, итог) для выбранных магазинов — по реально загруженным данным."""
    return await combined.granularities(db, oc.org_id, parse_accounts(account_id, account_ids), marketplace or None)


@org_router.get("/reports/dashboard")
async def dashboard(
    date_from: date, date_to: date, granularity: str = Query("month", pattern="^(total|day|week|month|quarter)$"),
    account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000), marketplace: str | None = None,
    filters: str | None = Query(None, max_length=4000),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Дашборд: ключевые показатели, значения по магазинам и динамика — только по формулам администратора."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    return await dash.build_dashboard(db, org_id=oc.org_id, d1=date_from, d2=date_to, granularity=granularity, account_id=parse_accounts(account_id, account_ids),
                                      marketplace=marketplace or None, row_filters=await rfs.selected(db, filters))


@org_router.get("/reports/data-coverage")
async def data_coverage(date_from: date, date_to: date, oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Покрытие периода данными по каждому магазину: первая и последняя дата операций, число дней с данными за период.
    Пользователь видит, что отчёт за период может быть неполным (данные кончаются раньше конца периода)."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    rows = (await db.execute(text("""
        SELECT seller_account_id::text, min(entry_date), max(entry_date),
               count(DISTINCT entry_date) FILTER (WHERE entry_date BETWEEN :d1 AND :d2)
        FROM financial_transactions WHERE organization_id = :org GROUP BY seller_account_id"""), {"org": oc.org_id, "d1": date_from, "d2": date_to})).all()
    return {"days_in_period": (date_to - date_from).days + 1,
            "accounts": {r[0]: {"first_date": r[1].isoformat(), "last_date": r[2].isoformat(), "days_with_data": r[3]} for r in rows}}


@org_router.get("/reports/cogs-coverage")
async def cogs_coverage(date_from: date, date_to: date, account_id: uuid.UUID | None = None, account_ids: str | None = Query(None, max_length=1000),
                        oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Какая доля проданных за период единиц имеет заданную себестоимость. Без неё прибыль завышена — пользователь должен это видеть.
    missing — товары без себестоимости, по убыванию проданных штук (до 10)."""
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")
    accs = parse_accounts(account_id, account_ids)
    from app.calc.compile import _COST_SQL                           # то же сопоставление, что у расчётного поля «cogs»: по артикулу продавца или nmId/SKU
    rows = (await db.execute(text(f"""
        SELECT ft.marketplace, ft.nm_id, max(ft.vendor_code), coalesce(sum(ft.quantity), 0), (cost IS NOT NULL) AS has_cost
        FROM (SELECT ft.*, {_COST_SQL} AS cost FROM financial_transactions ft
              WHERE ft.organization_id = :org AND ft.category = 'sale' AND ft.status IN ('ok','review') AND ft.entry_date BETWEEN :d1 AND :d2
                {"AND ft.seller_account_id = ANY(:acc)" if accs else ""}) ft
        GROUP BY ft.marketplace, ft.nm_id, (cost IS NOT NULL)"""), {"org": oc.org_id, "d1": date_from, "d2": date_to, **({"acc": accs} if accs else {})})).all()
    total = sum(int(r[3]) for r in rows)
    costed = sum(int(r[3]) for r in rows if r[4])
    miss = sorted((r for r in rows if not r[4]), key=lambda r: -int(r[3]))
    return {"units_total": total, "units_costed": costed, "share": (costed / total) if total else None, "missing_products": len(miss),
            "missing": [{"marketplace": r[0], "nm_id": r[1], "vendor_code": r[2], "units": int(r[3])} for r in miss[:10]]}


@org_router.get("/report-filters")
async def report_filters(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Фильтры для панели отчётов (создаёт администратор): порядок — по отчёту и позиции; report показывает, к какому маркетплейсу относится."""
    return [{"id": str(f.id), "report": f.report, "report_title": rfs.titles().get(f.report, f.report), "name": f.name, "field": f.field, "kind": f.kind, "position": f.position}
            for f in await rfs.list_filters(db, only_active=True)]


@org_router.get("/report-filters/{filter_id}/values")
async def report_filter_values(filter_id: uuid.UUID, q: str = "", oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Значения поля фильтра из данных организации — список выбора в панели фильтров."""
    return await rfs.values(db, oc.org_id, filter_id, q)
