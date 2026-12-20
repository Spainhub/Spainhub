"""Начисления Ozon (/v1/finance/accrual/*): идентификаторы сырых строк и разбор в плоские строки сумм.

Сырые ответы хранятся без потерь (raw_records). Здесь — только механический разбор структуры в строки «что, за что, сколько»;
решения о том, к какой статье относится строка, принимает суперадминистратор (accrual_line_map), а не код.

Источники строк (`source`):
  by_day   — /v1/finance/accrual/by-day: начисление целиком (комиссии, услуги по товарам, контейнерные и внетоварные начисления);
  posting  — /v1/finance/accrual/postings: начисления одного отправления с датой каждого начисления.
Один и тот же факт может описываться обоими источниками, поэтому строки помечены источником и в отчётах их не смешивают молча.

Ключ строки `line_code`: `type:<id>` — типизированное начисление (см. справочник типов); `commission.<поле>` и
`delivery.total_accrued` — суммы блока товара без типа; `total` — итог начисления (контрольная величина, а не отдельная статья).
"""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

DAY_ENDPOINT = "ozon:accrual/by-day"
POSTINGS_ENDPOINT = "ozon:accrual/postings"
ACCRUAL_ENDPOINTS = (DAY_ENDPOINT, POSTINGS_ENDPOINT)
MAX_SOURCE_ID = 2**63 - 1
LINES_VERSION = 1       # версия разбора: при её росте строки пересобираются из сырых данных (services.accruals.rebuild_lines)

COMMISSION_FIELDS = ("commission", "bonus", "coinvestment", "sale_amount", "sale_commission", "sale_price", "seller_price")


def _digest(*parts: str) -> int:
    h = hashlib.blake2b("\x1f".join(parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(h, "big") & MAX_SOURCE_ID


def day_source_id(record: dict) -> int:
    """accrual_id, если он есть и помещается в bigint; иначе устойчивый хэш содержимого (строка не теряется и не дублируется)."""
    n = record.get("accrual_id")
    if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_SOURCE_ID:
        return n
    body = {k: v for k, v in record.items() if not k.startswith("_")}
    return _digest(str(record.get("_day", "")), json.dumps(body, sort_keys=True, ensure_ascii=False))


def posting_source_id(posting_number: str) -> int:
    return _digest("posting", posting_number)


@dataclass
class Line:
    source: str
    scope: str                       # item | container | non_item | posting_commission | posting_delivery | posting_detail | total
    line_code: str
    amount: Decimal
    currency: str | None = None
    type_id: int | None = None
    component: str | None = None
    sku: int | None = None
    quantity: int | None = None
    entry_date: date | None = None
    seller_price: Decimal | None = None
    issues: list[str] = field(default_factory=list)


@dataclass
class Parsed:
    unit_number: str | None
    accrual_id: int | None
    accrued_category: str | None
    lines: list[Line]


def money(v) -> tuple[Decimal | None, str | None]:
    """{"amount": "12.30", "currency": "RUB"} → (Decimal, "RUB"). Нет суммы → None (строка получит замечание, а не ноль)."""
    if not isinstance(v, dict):
        return None, None
    cur = v.get("currency") or v.get("currency_code")
    raw = v.get("amount", v.get("value"))
    if raw is None or raw == "":
        return None, cur
    try:
        d = Decimal(str(raw))
    except InvalidOperation:
        return None, cur
    return (d if d.is_finite() else None), cur


def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return int(v)
    return None


def _date(v, default: date | None) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return default


def _typed(source, scope, fee, *, date_, sku=None, qty=None) -> Line:
    amount, cur = money(fee.get("accrued") if isinstance(fee, dict) else None)
    tid = _int(fee.get("type_id")) if isinstance(fee, dict) else None
    issues = []
    if amount is None:
        issues.append("no_amount")
    if tid is None:
        issues.append("no_type_id")
    return Line(source=source, scope=scope, line_code=f"type:{tid}" if tid is not None else "type:unknown",
                amount=amount if amount is not None else Decimal(0), currency=cur, type_id=tid,
                sku=sku, quantity=qty, entry_date=date_, issues=issues)


def _component(scope, code, comp, value, *, date_, sku, qty) -> Line | None:
    amount, cur = money(value)
    if amount is None:
        return None                                  # необязательный блок не пришёл — строки нет (не ноль)
    return Line(source="by_day", scope=scope, line_code=code, component=comp, amount=amount, currency=cur,
                sku=sku, quantity=qty, entry_date=date_)


def parse_day(rec: dict) -> Parsed:
    """Запись by-day → строки. Не падает на неожиданной структуре: нераспознанное просто не даёт строк (сырьё остаётся)."""
    d = _date(rec.get("date"), _date(rec.get("_day"), None))
    lines: list[Line] = []
    nif = rec.get("non_item_fee")
    if isinstance(nif, dict) and nif:
        lines.append(_typed("by_day", "non_item", nif, date_=d))
    cf = rec.get("container_fees")
    for fee in (cf.get("fees") if isinstance(cf, dict) else None) or []:
        if isinstance(fee, dict):
            lines.append(_typed("by_day", "container", fee, date_=d))
    itf = rec.get("item_fees")
    for item in (itf.get("fees") if isinstance(itf, dict) else None) or []:
        if not isinstance(item, dict):
            continue
        sku, qty = _int(item.get("sku")), _int(item.get("quantity"))
        for fee in item.get("fees") or []:
            if isinstance(fee, dict):
                lines.append(_typed("by_day", "item", fee, date_=d, sku=sku, qty=qty))
    posting = rec.get("posting")
    for prod in (posting.get("products") if isinstance(posting, dict) else None) or []:
        if not isinstance(prod, dict):
            continue
        sku, qty = _int(prod.get("sku")), _int(prod.get("quantity"))
        com = prod.get("commission")
        if isinstance(com, dict):
            for f in COMMISSION_FIELDS:
                ln = _component("posting_commission", f"commission.{f}", f, com.get(f), date_=d, sku=sku, qty=qty)
                if ln:
                    lines.append(ln)
        dl = prod.get("delivery")
        if isinstance(dl, dict):
            for fee in dl.get("services") or []:
                if isinstance(fee, dict):
                    lines.append(_typed("by_day", "posting_delivery", fee, date_=d, sku=sku, qty=qty))
            ln = _component("posting_delivery", "delivery.total_accrued", "total_accrued", dl.get("total_accrued"), date_=d, sku=sku, qty=qty)
            if ln:
                lines.append(ln)
    total, cur = money(rec.get("total_amount"))
    if total is not None:
        lines.append(Line(source="by_day", scope="total", line_code="total", amount=total, currency=cur, entry_date=d))
    unit = rec.get("unit_number")
    return Parsed(unit_number=str(unit) if unit not in (None, "") else None, accrual_id=_int(rec.get("accrual_id")),
                  accrued_category=str(rec["accrued_category"]) if rec.get("accrued_category") is not None else None, lines=lines)


def parse_posting(rec: dict) -> Parsed:
    """Запись postings (одно отправление) → строки по каждому начислению."""
    pn = rec.get("posting_number") or rec.get("_posting")
    fallback = _date(rec.get("_day"), None)
    lines: list[Line] = []
    for a in rec.get("accruals") or []:
        if not isinstance(a, dict):
            continue
        amount, cur = money(a.get("accrued"))
        tid = _int(a.get("type_id"))
        sp, _ = money(a.get("seller_price"))
        issues = [i for i, bad in (("no_amount", amount is None), ("no_type_id", tid is None)) if bad]
        lines.append(Line(
            source="posting", scope="posting_detail", line_code=f"type:{tid}" if tid is not None else "type:unknown",
            amount=amount if amount is not None else Decimal(0), currency=cur, type_id=tid, sku=_int(a.get("sku")),
            quantity=_int(a.get("quantity")), entry_date=_date(a.get("accrual_date"), fallback), seller_price=sp, issues=issues))
    return Parsed(unit_number=str(pn) if pn else None, accrual_id=None, accrued_category=None, lines=lines)
