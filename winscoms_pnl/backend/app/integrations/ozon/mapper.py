"""Ozon «Реализация по дням» → общая финансовая модель.

Строка отчёта — товар за день: блоки delivery_commission (реализовано) и return_commission (возвраты),
товар в item, цена продавца с учётом скидки — seller_price_per_instance.

ДОПУЩЕНИЯ (смысл полей в документации заказчика не раскрыт; помечены для подтверждения):
  * delivery_commission.amount — сумма реализации по строке (продажи продавца); return_commission.amount — сумма
    возвратов. Выручка = amount реализации; возвраты — отдельная строка (return_revenue), вычитаемая из выручки.
  * delivery_commission.commission / return_commission.commission — комиссия Ozon за реализацию / её возврат.
    Комиссия в P&L = комиссия реализации − комиссия возвратов.
  * Знак чисел в блоках заранее неизвестен, поэтому берётся модуль, а нетто = реализация − возвраты
    (корректно и при положительных, и при отрицательных значениях, пока возвраты противоположны реализации).
  * total — «начислено продавцу»; используется только как справка для сверки (аналог forPay у WB), не как выручка.
  * bonus, compensation, standard_fee, bank/pick_up_point coinvestment, stars — справочная расшифровка начислений;
    в P&L не входят, пока не подтверждён их смысл.
  * Валюта в строках отсутствует — принимается RUB (настройка, если у аккаунта иное).
  * Диагностика: если amount ≠ price_per_instance × quantity, в issues попадает info:amount_differs_from_price_x_qty
    (на статус не влияет — подсказка при уточнении смысла amount).
Логистики, хранения, рекламы в этом методе нет: это пробелы данных (registry.DATA_GAPS), а не нули.
"""
from calendar import monthrange
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

from app.financial.model import INCONSISTENT, OK, Entry, NormalizedRecord

Q = Decimal("0.000001")
AMOUNT_TOL = Decimal("0.02")
BLOCK_FIELDS = ("amount", "bonus", "commission", "compensation", "price_per_instance", "quantity", "standard_fee",
                "bank_coinvestment", "stars", "pick_up_point_coinvestment", "total")
INFO_COMPONENTS = {
    "bonus": "ozon_bonus", "compensation": "ozon_compensation", "standard_fee": "ozon_standard_fee",
    "bank_coinvestment": "ozon_bank_coinvestment", "stars": "ozon_stars", "pick_up_point_coinvestment": "ozon_pvz_coinvestment",
}
CRITICAL_DELIVERY = ("amount", "commission", "quantity")
CURRENCY = "RUB"


def _q(x: Decimal) -> Decimal:
    return x.quantize(Q, rounding=ROUND_HALF_EVEN)


def _dec(v: object, where: str, issues: list[str]) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        issues.append(f"bad_number:{where}")
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        issues.append(f"bad_number:{where}")
        return None
    if not d.is_finite():
        issues.append(f"bad_number:{where}")
        return None
    return d


def _block(payload: dict, name: str, issues: list[str]) -> dict[str, Decimal | None]:
    raw = payload.get(name)
    raw = raw if isinstance(raw, dict) else {}
    return {f: _dec(raw.get(f), f"{name}.{f}", issues) for f in BLOCK_FIELDS}


def _abs(v: Decimal | None) -> Decimal:
    return abs(v) if v is not None else Decimal(0)


def normalize(payload: dict) -> NormalizedRecord:
    """Никогда не бросает исключений: ошибки превращаются в issues и статус записи."""
    issues: list[str] = []
    try:
        item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
        sku = item.get("sku")
        day: date | None = None
        try:
            if payload.get("_day"):
                day = date.fromisoformat(str(payload.get("_day")))
            elif payload.get("_month"):                  # помесячный отчёт: строка датируется последним днём месяца
                y, m = str(payload["_month"]).split("-")
                day = date(int(y), int(m), monthrange(int(y), int(m))[1])
        except ValueError:
            issues.append("bad_date:_day")
        if day is None and "bad_date:_day" not in issues:
            issues.append("missing_date:_day")

        d = _block(payload, "delivery_commission", issues)
        r = _block(payload, "return_commission", issues)
        has_delivery = isinstance(payload.get("delivery_commission"), dict)
        if not has_delivery:
            issues.append("missing_field:delivery_commission")
        else:
            for f in CRITICAL_DELIVERY:
                if d[f] is None:
                    issues.append(f"missing_field:delivery_commission.{f}")

        dq, rq = _abs(d["quantity"]), _abs(r["quantity"])
        for name, q in (("delivery_commission.quantity", d["quantity"]), ("return_commission.quantity", r["quantity"])):
            if q is not None and (q < 0 or q != q.to_integral_value()):
                issues.append(f"bad_number:{name}")

        rec = NormalizedRecord(
            category="sale", status=INCONSISTENT, issues=issues, entry_date=day, currency=CURRENCY,
            nm_id=sku if isinstance(sku, int) and not isinstance(sku, bool) and sku > 0 else None,
            vendor_code=None if item.get("offer_id") in (None, "") else str(item["offer_id"]),
            sku=None if item.get("barcode") in (None, "") else str(item["barcode"]),
            product_name=None if item.get("name") in (None, "") else str(item["name"]),
            quantity=int(dq - rq) if dq == dq.to_integral_value() and rq == rq.to_integral_value() else None,
            source_operation="realization",
        )

        def add(line_type: str, amount: Decimal | None) -> None:
            if amount is not None:
                rec.entries.append(Entry(line_type, _q(amount)))

        if has_delivery:
            if d["amount"] is not None:
                add("sale_revenue", abs(d["amount"]))
            if d["commission"] is not None:
                add("commission_gross", abs(d["commission"]) - _abs(r["commission"]))
            if d["total"] is not None:
                add("for_pay", abs(d["total"]) - _abs(r["total"]))
        if r["amount"] is not None:
            add("return_revenue", abs(r["amount"]))
        add("units_sold", dq)
        add("units_returned", rq)
        for src, line_type in INFO_COMPONENTS.items():
            if d[src] is not None or r[src] is not None:
                add(line_type, _abs(d[src]) - _abs(r[src]))

        ppi = d["price_per_instance"]
        if ppi is not None and d["amount"] is not None and abs(abs(d["amount"]) - abs(ppi) * dq) > AMOUNT_TOL:
            issues.append("info:amount_differs_from_price_x_qty")

        bad = ("missing_field", "missing_date", "bad_number", "bad_date")
        if day is None or any(i.startswith(bad) for i in issues):
            rec.status = INCONSISTENT
            if day is None:
                rec.entries = []             # без даты суммы нельзя отнести к периоду
        else:
            rec.status = OK
        return rec
    except Exception as e:                  # страховка: нормализатор не должен ронять синхронизацию
        return NormalizedRecord(category="unclassified", status="unclassified", issues=[f"normalizer_error:{type(e).__name__}"])


# ------------------------------- внутренняя модель строки реализации -------------------------------
CENT = Decimal("0.01")
_BLOCK_OUT = ("amount", "bonus", "commission", "compensation", "price_per_instance", "quantity", "standard_fee",
              "bank_coinvestment", "stars", "pick_up_point_coinvestment", "total")


def _money(v: object) -> str | None:
    """Сумма с двумя знаками (строкой, без потери точности)."""
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, AttributeError):
        return None
    return str(d.quantize(CENT, rounding=ROUND_HALF_EVEN)) if d.is_finite() else None


def realization_row(payload: dict) -> dict:
    """Строка ответа Ozon (дневного или месячного) → единая модель: период, тип, номер строки, SKU, артикул, название,
    штрихкод (текстом), цена продавца (2 знака), доля комиссии (в процентах) и блоки «Доставка» / «Возврат»
    (сумма, бонус, комиссия, компенсация, цена за единицу, количество, стандартная комиссия, банковское
    соинвестирование, баллы, соинвестирование ПВЗ, итого). Деньги — строки с двумя знаками; количество — целое."""
    item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
    ratio = _money(Decimal(str(payload["commission_ratio"])) * 100) if payload.get("commission_ratio") not in (None, "") else None

    def blk(name: str) -> dict:
        raw = payload.get(name) if isinstance(payload.get(name), dict) else {}
        out: dict = {}
        for f in _BLOCK_OUT:
            v = raw.get(f)
            if f == "quantity":
                out[f] = int(Decimal(str(v))) if v not in (None, "") else None
            else:
                out[f] = _money(v) if v not in (None, "") else None
        return out

    return {
        "period": payload.get("_month") or payload.get("_day"),
        "type": "month" if payload.get("_month") else "day",
        "row_number": payload.get("rowNumber"),
        "sku": item.get("sku"),
        "article": item.get("offer_id"),
        "name": item.get("name"),
        "barcode": None if item.get("barcode") in (None, "") else str(item["barcode"]),
        "seller_price": _money(payload.get("seller_price_per_instance")),
        "commission_share_pct": ratio,
        "delivery": blk("delivery_commission"),
        "return": blk("return_commission"),
    }
