import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import OrgContext, client_ip, org_context, require_org_role
from app.db.session import get_session
from app.financial.pl_template import ALL_SPECS, MANUAL_CATEGORIES
from app.models import ManualEntry, OrgSettings, ProductCost, Role, SellerAccount
from app.schemas.pnl import CostOut, ManualEntryIn, ManualEntryOut, SettingsIn, SettingsOut
from app.services import audit, costs, pnl as pnl_service

router = APIRouter(prefix="/orgs/{org_id}", tags=["pnl"])
_admin = require_org_role(Role.admin)
_writer = require_org_role(Role.admin, Role.member)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ------------------------------- учётная политика -------------------------------
@router.get("/settings", response_model=SettingsOut | None)
async def get_settings(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    return await db.get(OrgSettings, oc.org_id)


@router.put("/settings", response_model=SettingsOut)
async def put_settings(body: SettingsIn, request: Request, oc: OrgContext = Depends(_admin), db: AsyncSession = Depends(get_session)):
    row = await db.get(OrgSettings, oc.org_id)
    if row is None:
        row = OrgSettings(organization_id=oc.org_id)
        db.add(row)
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    row.updated_by, row.updated_at = oc.auth.user.id, datetime.now(timezone.utc)
    audit.record(db, "org_settings.updated", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), tax_regime=body.tax_regime)
    await db.flush()
    return row


# ------------------------------- себестоимость -------------------------------
@router.get("/costs/template")
async def costs_template(oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    content = costs.build_template(await costs.products_for_template(db, oc.org_id))
    return Response(content, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="cost_template.xlsx"'})


@router.post("/costs/import")
async def costs_import(
    request: Request, file: UploadFile = File(...), currency: str = Query("RUB", pattern=r"^[A-Z]{3}$"),
    oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session),
):
    content = await file.read(costs.MAX_FILE_BYTES + 1)
    try:
        rows, skipped = costs.parse_workbook(content)
    except costs.CostImportError as e:
        raise HTTPException(422, detail={"message": "Файл не загружен: исправьте ошибки", "errors": e.errors})
    n = await costs.import_costs(db, oc.org_id, oc.auth.user.id, rows, currency)
    audit.record(db, "costs.imported", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), rows=n, skipped=skipped)
    return {"imported": n, "skipped_blank": skipped}


COST_START = date(2000, 1, 1)           # «действует с начала», если дата не указана


class CostItemIn(BaseModel):
    marketplace: str = Field(pattern="^(wildberries|ozon)$")
    vendor_code: str = Field(min_length=1, max_length=200)          # артикул продавца (WB: vendorCode, Ozon: offer_id)
    cost_per_unit: Decimal = Field(ge=0, max_digits=20, decimal_places=6)
    valid_from: date | None = None


@router.get("/costs/items")
async def cost_items(marketplace: str | None = Query(None, pattern="^(wildberries|ozon)$"), q: str = Query("", max_length=100),
                     only_missing: bool = False, limit: int = Query(300, ge=1, le=1000), offset: int = Query(0, ge=0),
                     oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    """Артикулы продавца из загруженных продаж ∪ введённая себестоимость: текущая цена, с какой даты, сколько продано, покрыт ли артикул."""
    rows = (await db.execute(text("""
        WITH art AS (SELECT ft.marketplace, ft.vendor_code AS code, max(ft.nm_id) AS nm_id, max(ft.product_name) AS name, sum(ft.quantity) AS qty
                     FROM financial_transactions ft WHERE ft.organization_id = :org AND ft.vendor_code IS NOT NULL AND ft.category = 'sale'
                     GROUP BY 1, 2),
        cst AS (SELECT DISTINCT ON (pc.marketplace, coalesce(pc.vendor_code, pc.nm_id::text)) pc.id, pc.marketplace, coalesce(pc.vendor_code, pc.nm_id::text) AS code,
                       pc.nm_id, pc.cost_per_unit, pc.valid_from
                FROM product_costs pc WHERE pc.organization_id = :org ORDER BY pc.marketplace, coalesce(pc.vendor_code, pc.nm_id::text), pc.valid_from DESC)
        SELECT coalesce(a.marketplace, c.marketplace) AS marketplace, coalesce(a.code, c.code) AS vendor_code, coalesce(a.nm_id, c.nm_id) AS nm_id, a.name,
               coalesce(a.qty, 0) AS sold_qty, c.id AS cost_id, c.cost_per_unit::text AS cost_per_unit, c.valid_from
        FROM art a FULL OUTER JOIN cst c ON c.marketplace = a.marketplace AND c.code = a.code
        WHERE (CAST(:mp AS text) IS NULL OR coalesce(a.marketplace, c.marketplace) = :mp)
          AND (:q = '' OR coalesce(a.code, c.code) ILIKE '%' || :q || '%' OR coalesce(a.name, '') ILIKE '%' || :q || '%')
          AND (NOT :missing OR c.id IS NULL)
        ORDER BY (c.id IS NULL) DESC, coalesce(a.qty, 0) DESC, 2 LIMIT :lim OFFSET :off"""),
        {"org": oc.org_id, "mp": marketplace, "q": q.strip(), "missing": only_missing, "lim": limit, "off": offset})).mappings().all()
    return [{**dict(r), "covered": r["cost_id"] is not None} for r in rows]


@router.put("/costs/items")
async def put_cost_item(body: CostItemIn, request: Request, oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session)):
    """Ввести/изменить себестоимость единицы по артикулу продавца с даты valid_from (пусто — с начала). Прошлые даты не пересчитываются: у каждой записи свой период."""
    vf = body.valid_from or COST_START
    code = body.vendor_code.strip()
    if not code:
        raise HTTPException(422, "Укажите артикул продавца")
    row = (await db.execute(select(ProductCost).where(
        ProductCost.organization_id == oc.org_id, ProductCost.marketplace == body.marketplace, ProductCost.vendor_code == code,
        ProductCost.nm_id.is_(None), ProductCost.currency == "RUB", ProductCost.valid_from == vf))).scalar_one_or_none()
    if row is None:
        row = ProductCost(organization_id=oc.org_id, marketplace=body.marketplace, vendor_code=code, nm_id=None, currency="RUB", valid_from=vf,
                          cost_per_unit=body.cost_per_unit, created_by=oc.auth.user.id)
        db.add(row)
    else:
        row.cost_per_unit, row.created_by = body.cost_per_unit, oc.auth.user.id
    audit.record(db, "cost.saved", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), marketplace=body.marketplace, vendor_code=code)
    await db.flush()
    return CostOut.model_validate(row)


@router.delete("/costs/{cost_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_cost(cost_id: int, request: Request, oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session)):
    row = (await db.execute(select(ProductCost).where(ProductCost.id == cost_id, ProductCost.organization_id == oc.org_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Запись не найдена")
    await db.delete(row)
    audit.record(db, "cost.deleted", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), marketplace=row.marketplace, vendor_code=row.vendor_code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/costs", response_model=list[CostOut])
async def list_costs(limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                     oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    q = select(ProductCost).where(ProductCost.organization_id == oc.org_id).order_by(ProductCost.marketplace, ProductCost.nm_id, ProductCost.valid_from).limit(limit).offset(offset)
    return list((await db.execute(q)).scalars())


# ------------------------------- ручные записи -------------------------------
def _check_category(cat: str) -> None:
    if cat not in MANUAL_CATEGORIES and cat != "vat_input_purchases":
        raise HTTPException(422, f"Неизвестная категория: {cat}")


async def _check_account(db: AsyncSession, oc: OrgContext, account_id: uuid.UUID | None) -> SellerAccount | None:
    if account_id is None:
        return None
    acc = (await db.execute(select(SellerAccount).where(SellerAccount.id == account_id, SellerAccount.organization_id == oc.org_id))).scalar_one_or_none()
    if acc is None:
        raise HTTPException(404, "Аккаунт не найден")
    return acc


async def _entry_fields(db: AsyncSession, org_id: uuid.UUID, body: ManualEntryIn) -> dict:
    """Дата периода и разбивка на НДС по учётной политике: при ОСНО — с НДС / без НДС (по умолчанию без), при УСН НДС нет."""
    d = body.entry_date.replace(day=1) if body.granularity == "month" else body.entry_date
    out: dict = {"entry_date": d, "vat_included": None, "vat_rate": None, "amount_net": None, "amount_vat": None}
    st = await db.get(OrgSettings, org_id)
    if st is not None and st.tax_regime == "osno":
        rate, amount = st.vat_services_rate, body.amount
        inc = bool(body.vat_included)
        net = amount / (1 + rate / 100) if inc else amount
        vat = amount - net if inc else amount * rate / 100
        q = Decimal("0.000001")
        out.update(vat_included=inc, vat_rate=rate, amount_net=net.quantize(q), amount_vat=vat.quantize(q))
    return out


@router.get("/manual-categories")
async def manual_categories(oc: OrgContext = Depends(org_context)):
    return [{"category": c, "name": n} for c, n in {**MANUAL_CATEGORIES, "vat_input_purchases": "НДС по закупкам к вычету (ОСНО)"}.items()]


@router.get("/manual-entries", response_model=list[ManualEntryOut])
async def list_manual(date_from: date | None = None, date_to: date | None = None, category: str | None = None,
                      limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0),
                      oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session)):
    q = select(ManualEntry).where(ManualEntry.organization_id == oc.org_id)
    if date_from:
        q = q.where(ManualEntry.entry_date >= date_from)
    if date_to:
        q = q.where(ManualEntry.entry_date <= date_to)
    if category:
        q = q.where(ManualEntry.category == category)
    return list((await db.execute(q.order_by(ManualEntry.entry_date.desc(), ManualEntry.id.desc()).limit(limit).offset(offset))).scalars())


@router.post("/manual-entries", response_model=ManualEntryOut, status_code=status.HTTP_201_CREATED)
async def create_manual(body: ManualEntryIn, request: Request, oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session)):
    _check_category(body.category)
    acc = await _check_account(db, oc, body.seller_account_id)
    row = ManualEntry(organization_id=oc.org_id, created_by=oc.auth.user.id, marketplace=acc.marketplace if acc else None,
                      **{**body.model_dump(), **await _entry_fields(db, oc.org_id, body)})
    db.add(row)
    await db.flush()
    audit.record(db, "manual_entry.created", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), entry_id=row.id, category=body.category)
    return row


async def _get_manual(db: AsyncSession, oc: OrgContext, entry_id: int) -> ManualEntry:
    row = (await db.execute(select(ManualEntry).where(ManualEntry.id == entry_id, ManualEntry.organization_id == oc.org_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Запись не найдена")
    return row


@router.put("/manual-entries/{entry_id}", response_model=ManualEntryOut)
async def update_manual(entry_id: int, body: ManualEntryIn, request: Request, oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session)):
    _check_category(body.category)
    row = await _get_manual(db, oc, entry_id)
    acc = await _check_account(db, oc, body.seller_account_id)
    for k, v in {**body.model_dump(), **await _entry_fields(db, oc.org_id, body)}.items():
        setattr(row, k, v)
    row.marketplace = acc.marketplace if acc else None
    row.updated_at = datetime.now(timezone.utc)
    audit.record(db, "manual_entry.updated", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), entry_id=row.id)
    return row


@router.delete("/manual-entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_manual(entry_id: int, request: Request, oc: OrgContext = Depends(_writer), db: AsyncSession = Depends(get_session)):
    row = await _get_manual(db, oc, entry_id)
    await db.delete(row)
    audit.record(db, "manual_entry.deleted", actor=oc.auth.user.id, org=oc.org_id, ip=client_ip(request), entry_id=entry_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------- отчёт -------------------------------
def _range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise HTTPException(422, "date_to раньше date_from")


@router.get("/reports/pnl")
async def pnl_report(
    date_from: date, date_to: date, granularity: str = Query("month", pattern="^(total|month|day)$"),
    account_id: uuid.UUID | None = None, currency: str | None = Query(None, pattern=r"^[A-Z]{3}$"),
    marketplace: str | None = Query(None, pattern="^(wildberries|ozon)$"),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    _range(date_from, date_to)
    if account_id:
        (await _check_account(db, oc, account_id))
    return await pnl_service.build_pnl(db, org_id=oc.org_id, account_id=account_id, d1=date_from, d2=date_to,
                                       granularity=granularity, currency=currency, marketplace=marketplace)


@router.get("/reports/pnl/drilldown")
async def pnl_drilldown(
    line: str, date_from: date, date_to: date, account_id: uuid.UUID | None = None,
    currency: str = Query("RUB", pattern=r"^[A-Z]{3}$"), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
    marketplace: str | None = Query(None, pattern="^(wildberries|ozon)$"),
    oc: OrgContext = Depends(org_context), db: AsyncSession = Depends(get_session),
):
    """Из чего сложена строка: импортированные транзакции, ручные записи или проданные штуки с применённой себестоимостью."""
    _range(date_from, date_to)
    spec = ALL_SPECS.get(line)
    if spec is None:
        raise HTTPException(404, "Строка не найдена")
    p = {"org": oc.org_id, "d1": date_from, "d2": date_to, "cur": currency, "acc": account_id, "lim": limit, "off": offset, "mp": marketplace}
    acc_sql = ("AND {a}.seller_account_id = :acc" if account_id else "") + (
        " AND {a}.seller_account_id IN (SELECT sa.id FROM seller_accounts sa WHERE sa.marketplace = :mp)" if marketplace else "")
    if spec.kind == "imported" and spec.line_types:
        rows = (await db.execute(text(f"""
            SELECT fe.id, fe.transaction_id, ft.source_id, fe.entry_date, fe.line_type, fe.amount::text, fe.nm_id,
                   ft.vendor_code, ft.source_operation, ft.bonus_type, ft.status
            FROM financial_entries fe JOIN financial_transactions ft ON ft.id = fe.transaction_id
            WHERE fe.organization_id = :org AND fe.entry_date BETWEEN :d1 AND :d2 AND fe.currency = :cur
              AND fe.line_type = ANY(:types) {acc_sql.format(a='fe')}
            ORDER BY fe.entry_date, fe.id LIMIT :lim OFFSET :off"""), {**p, "types": list(spec.line_types)})).mappings().all()
        return {"line": line, "kind": "import", "items": [dict(r) for r in rows]}
    if spec.kind == "manual":
        q = select(ManualEntry).where(ManualEntry.organization_id == oc.org_id, ManualEntry.category == spec.category,
                                      ManualEntry.entry_date.between(date_from, date_to), ManualEntry.currency == currency)
        if account_id:
            q = q.where(ManualEntry.seller_account_id == account_id)
        rows = (await db.execute(q.order_by(ManualEntry.entry_date, ManualEntry.id).limit(limit).offset(offset))).scalars()
        return {"line": line, "kind": "manual", "items": [ManualEntryOut.model_validate(r).model_dump(mode="json") for r in rows]}
    if spec.kind == "cogs":
        rows = (await db.execute(text(f"""
            SELECT ft.id AS transaction_id, ft.source_id, ft.entry_date, ft.nm_id, ft.vendor_code, ft.quantity,
                   c.cost::text AS cost_per_unit, (ft.quantity * c.cost)::text AS cogs
            FROM financial_transactions ft
            LEFT JOIN LATERAL (SELECT pc.cost_per_unit AS cost FROM product_costs pc
                WHERE pc.organization_id = ft.organization_id AND pc.marketplace = ft.marketplace AND pc.nm_id = ft.nm_id AND pc.currency = ft.currency
                  AND pc.valid_from <= ft.entry_date ORDER BY pc.valid_from DESC LIMIT 1) c ON true
            WHERE ft.organization_id = :org AND ft.category = 'sale' AND ft.status IN ('ok','review')
              AND ft.entry_date BETWEEN :d1 AND :d2 AND ft.currency = :cur {acc_sql.format(a='ft')}
            ORDER BY ft.entry_date, ft.id LIMIT :lim OFFSET :off"""), p)).mappings().all()
        return {"line": line, "kind": "cogs", "items": [dict(r) for r in rows]}
    raise HTTPException(422, "Для расшифровки выберите листовую строку (импорт, ручная или себестоимость); итоговые строки — формулы над другими строками")
