"""Поля отчётов: что админ видит в выборе полей.

Состав берётся ИЗ СОХРАНЁННЫХ ДАННЫХ (ключи реальных строк raw_records отчёта), дополняется известным справочником
(подписи и типы) — чтобы формулы можно было готовить и до первой загрузки. Вложенные поля Ozon записываются через точку:
delivery_commission.amount. Значения в данных могут быть числами или числовыми строками — оба варианта считаются числом."""
import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.calc.expr import DATE, NUMERIC, STRING, FieldInfo

REPORTS = {"wildberries": "Wildberries", "ozon": "Ozon"}
SAMPLE_ROWS = 300


COST_FIELD = FieldInfo("_cost", "Себестоимость единицы (раздел «Себестоимость»)", NUMERIC)


def _wb() -> dict[str, FieldInfo]:
    num = ("reportType rrdId giId dlvPrc nmId quantity retailPrice retailAmount salePercent commissionPercent shkId retailPriceWithDisc "
           "deliveryAmount returnAmount deliveryService productDiscountForReport sellerPromo spp kvwBase kvw supRatingUp isKgvpV2 "
           "ppvzSalesCommission forPay ppvzReward acquiringFee acquiringPercent vw vwNds ppvzOfficeId stickerId penalty additionalPayment "
           "rebillLogisticCost paidStorage deduction paidAcceptance orderId trbxId installmentCofinancingAmount wibesDiscountPercent "
           "cashbackAmount cashbackDiscount cashbackCommissionChange paymentSchedule sellerPromoId sellerPromoDiscount loyaltyId "
           "loyaltyDiscount salePricePromocodeDiscountPrc salePriceAffiliatedDiscountPrc salePriceWholesaleDiscountPrc warehouseLogisticsCoeff reportId").split()
    date = "dateFrom dateTo createDate orderDt saleDt rrDate".split()
    txt = ("currency subjectName brandName vendorCode title techSize sku docTypeName officeName sellerOperName ppvzOfficeName bonusTypeName "
           "country deliveryMethod orderUid srid paymentProcessing acquiringBank giBoxTypeName srvDbs isB2b paidWithSocialCertificate").split()
    out = {k: FieldInfo(k, k, NUMERIC) for k in num}
    out.update({k: FieldInfo(k, k, DATE) for k in date})
    out.update({k: FieldInfo(k, k, STRING) for k in txt})
    out["_cost"] = COST_FIELD
    return out


# Строки начислений Ozon (/v1/finance/accrual/*) в расчётах отчёта Ozon. Считаются отдельными агрегатами: SUM([acc.amount]) — но не в одном
# выражении с полями реализации. Статья (acc.class_code / acc.class_title) задаётся суперадмином в «Начисления Ozon» и применяется сразу.
ACCRUAL_FIELDS: dict[str, FieldInfo] = {
    "acc.amount": FieldInfo("acc.amount", "Начисления: сумма", NUMERIC),
    "acc.quantity": FieldInfo("acc.quantity", "Начисления: количество", NUMERIC),
    "acc.seller_price": FieldInfo("acc.seller_price", "Начисления: цена продавца", NUMERIC),
    "acc.sku": FieldInfo("acc.sku", "Начисления: SKU", NUMERIC),
    "acc.type_id": FieldInfo("acc.type_id", "Начисления: id типа", NUMERIC),
    "acc.accrual_id": FieldInfo("acc.accrual_id", "Начисления: id начисления", NUMERIC),
    "acc.class_code": FieldInfo("acc.class_code", "Начисления: код статьи (_none — без статьи)", STRING),
    "acc.class_title": FieldInfo("acc.class_title", "Начисления: статья", STRING),
    "acc.type_name": FieldInfo("acc.type_name", "Начисления: тип (из справочника)", STRING),
    "acc.line_code": FieldInfo("acc.line_code", "Начисления: ключ строки (type:N, total…)", STRING),
    "acc.source": FieldInfo("acc.source", "Начисления: источник (by_day / posting)", STRING),
    "acc.scope": FieldInfo("acc.scope", "Начисления: вид строки (item, non_item, total…)", STRING),
    "acc.currency": FieldInfo("acc.currency", "Начисления: валюта", STRING),
    "acc.category": FieldInfo("acc.category", "Начисления: категория начисления", STRING),
    "acc.posting": FieldInfo("acc.posting", "Начисления: отправление", STRING),
}


def _ozon() -> dict[str, FieldInfo]:
    out = {
        "_day": FieldInfo("_day", "Период (день)", DATE), "_month": FieldInfo("_month", "Период (месяц)", DATE),
        "_granularity": FieldInfo("_granularity", "Тип (day/month)", STRING),
        "rowNumber": FieldInfo("rowNumber", "№ строки", NUMERIC),
        "item.sku": FieldInfo("item.sku", "SKU", NUMERIC), "item.offer_id": FieldInfo("item.offer_id", "Артикул (offer_id)", STRING),
        "item.name": FieldInfo("item.name", "Название", STRING), "item.barcode": FieldInfo("item.barcode", "Штрихкод", STRING),
        "seller_price_per_instance": FieldInfo("seller_price_per_instance", "Цена продавца (со скидкой)", NUMERIC),
        "commission_ratio": FieldInfo("commission_ratio", "Доля комиссии", NUMERIC),
        "_cost": COST_FIELD,
    }
    parts = {"amount": "Сумма", "bonus": "Бонус", "commission": "Комиссия", "compensation": "Компенсация", "price_per_instance": "Цена за единицу",
             "quantity": "Количество", "standard_fee": "Стандартная комиссия", "bank_coinvestment": "Соинвестирование банка",
             "stars": "Баллы", "pick_up_point_coinvestment": "Соинвестирование ПВЗ", "total": "Итого"}
    for block, title in (("delivery_commission", "Доставка"), ("return_commission", "Возврат")):
        for k, label in parts.items():
            out[f"{block}.{k}"] = FieldInfo(f"{block}.{k}", f"{title}: {label}", NUMERIC)
    out.update(ACCRUAL_FIELDS)
    return out


STATIC: dict[str, dict[str, FieldInfo]] = {"wildberries": _wb(), "ozon": _ozon()}
_NUMSTR = re.compile(r"^\s*-?\d+([.,]\d+)?([eE][-+]?\d+)?\s*$")
_DATESTR = re.compile(r"^\d{4}-\d{2}(-\d{2}([T ].*)?)?$")


def flatten(obj: dict, prefix: str = "", depth: int = 0) -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and depth < 2:
            out.update(flatten(v, key + ".", depth + 1))
        elif not isinstance(v, (dict, list)):
            out[key] = v
    return out


def infer_type(values: list[object]) -> str:
    vals = [v for v in values if v is not None and v != ""]
    if not vals:
        return STRING
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) or (isinstance(v, str) and _NUMSTR.match(v)) for v in vals):
        return NUMERIC
    if all(isinstance(v, str) and _DATESTR.match(v) for v in vals):
        return DATE
    return STRING


async def discover(db: AsyncSession, report: str) -> list[dict]:
    """Поля отчёта = ключи сохранённых строк ∪ справочник. in_data показывает, встретилось ли поле в данных."""
    rows = (await db.execute(text(
        "SELECT r.payload FROM raw_records r JOIN financial_transactions ft ON ft.raw_record_id = r.id "
        "WHERE ft.marketplace = :mp ORDER BY r.id DESC LIMIT :n"), {"mp": report, "n": SAMPLE_ROWS})).scalars().all()
    seen: dict[str, list[object]] = {}
    for p in rows:
        if isinstance(p, dict):
            for k, v in flatten(p).items():
                seen.setdefault(k, []).append(v)
    if report == "ozon":                                         # поля начислений: отмечаем, что данные уже есть, и подставляем пример значения
        from app.calc.compile import ACCRUAL_ROWS_SQL
        for p in (await db.execute(text(f"SELECT ft.payload FROM ({ACCRUAL_ROWS_SQL}) ft LIMIT :n"), {"n": 100})).scalars().all():
            for k, v in flatten(p).items():
                seen.setdefault(k, []).append(v)
    static = STATIC.get(report, {})
    out: list[dict] = []
    for k, info in static.items():
        out.append({"key": k, "label": info.label, "type": info.type, "in_data": k in seen, "sample": _sample(seen.get(k))})
    for k, vals in sorted(seen.items()):
        if k not in static and re.fullmatch(r"[A-Za-z0-9_.]{1,80}", k):
            out.append({"key": k, "label": k, "type": infer_type(vals), "in_data": True, "sample": _sample(vals)})
    return out


def _sample(vals: list[object] | None) -> str | None:
    for v in vals or []:
        if v is not None and v != "":
            return str(v)[:40]
    return None


def catalog_of(fields: list[dict]) -> dict[str, FieldInfo]:
    return {f["key"]: FieldInfo(f["key"], f["label"], f["type"]) for f in fields}
