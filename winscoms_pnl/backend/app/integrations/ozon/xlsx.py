"""Разбор XLSX «Отчёт о реализации» Ozon (FINANCE_REALIZATION_NUMBER) в строки прежней модели.

Новый метод выгрузки отдаёт файл, а не JSON. Чтобы нормализация (mapper.normalize), расчёты и дашборд не менялись,
каждая строка файла приводится к тому же виду, что давал JSON-метод:

    {"rowNumber", "item": {"sku", "offer_id", "name", "barcode"}, "seller_price_per_instance", "commission_ratio",
     "delivery_commission": {amount, bonus, commission, compensation, price_per_instance, quantity, standard_fee,
                             bank_coinvestment, stars, pick_up_point_coinvestment, total},
     "return_commission": {…те же поля…}}

ДОПУЩЕНИЕ (образец файла Ozon к задаче не прикладывался): названия колонок распознаются по смыслу, а не по позиции —
регистр, «ё», знаки препинания и порядок колонок не важны; блоки «Доставка» / «Возврат» поддерживаются как в одной
строке заголовка («Доставка: Сумма»), так и двумя строками (группа над названием). Если обязательные колонки
(Доставка: сумма, комиссия, количество) не найдены — это ParseError с перечнем найденных заголовков, а не тихие нули.
Таблицу синонимов (COLUMNS) достаточно поправить, когда станет ясна точная раскладка настоящего файла.
Безопасность: файл читается в режиме read_only без вычисления формул и внешних ссылок, размер и число строк ограничены.
"""
import io
import re
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

from app.integrations.errors import ParseError

MAX_FILE_BYTES = 30 * 1024 * 1024
MAX_ROWS = 200_000
HEADER_SCAN_ROWS = 25

BLOCKS = {"delivery_commission": ("доставк", "delivery"), "return_commission": ("возврат", "return")}
# Порядок важен: более специфичные фразы проверяются раньше («стандартная комиссия» раньше «комиссия»).
BLOCK_FIELDS: list[tuple[str, tuple[str, ...]]] = [
    ("standard_fee", ("стандартная комиссия", "стандартн", "standard fee")),
    ("bank_coinvestment", ("соинвестирование банка", "банк соинвестирование", "bank coinvestment")),
    ("pick_up_point_coinvestment", ("соинвестирование пвз", "пвз соинвестирование", "pick up point coinvestment")),
    ("price_per_instance", ("цена за единицу", "цена за экземпляр", "цена за ед", "price per instance")),
    ("compensation", ("компенсация", "compensation")),
    ("bonus", ("бонус", "bonus")),
    ("stars", ("баллы", "звезды", "stars")),
    ("total", ("итого", "всего", "total")),
    ("quantity", ("количество", "кол во", "quantity")),
    ("commission", ("комиссия", "commission")),
    ("amount", ("сумма", "amount")),
]
SCALARS: list[tuple[str, tuple[str, ...]]] = [
    ("commission_ratio", ("доля комиссии", "процент комиссии", "ставка комиссии", "commission ratio")),
    ("seller_price", ("цена продавца", "seller price")),
    ("offer_id", ("артикул", "offer id", "offerid")),
    ("name", ("наименование", "название", "name")),
    ("barcode", ("штрихкод", "штрих код", "barcode")),
    ("sku", ("sku", "ozon id")),
    ("row_number", ("номер строки", "row number", "rownumber")),
]
REQUIRED = (("delivery_commission", "amount"), ("delivery_commission", "commission"), ("delivery_commission", "quantity"))
_NUM_CLEAN = re.compile(r"[\s ]")


def _norm(v: object) -> str:
    s = "" if v is None else str(v)
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[^\w%]+", " ", s)                       # знаки препинания и подчёркивания → пробел
    return re.sub(r"\s+", " ", s.replace("_", " ")).strip()


def _has(h: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}", h) is not None


def classify(label: str) -> tuple[str, str] | None:
    """Нормализованный заголовок → ('delivery_commission'|'return_commission', поле) или ('', скаляр) или None."""
    h = _norm(label)
    if not h:
        return None
    for block, words in BLOCKS.items():
        if any(_has(h, w) for w in words):
            for field, phrases in BLOCK_FIELDS:
                if any(_has(h, p) for p in phrases):
                    return block, field
            return None                                    # колонка блока с неизвестным полем — пропускаем
    for field, phrases in SCALARS:
        if any(_has(h, p) for p in phrases):
            return "", field
    return None


def _mapping(labels: list[str]) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    seen: set[tuple[str, str]] = set()
    for i, lab in enumerate(labels):
        c = classify(lab)
        if c and c not in seen:                            # при повторе названия берём первую колонку
            seen.add(c)
            out[i] = c
    return out


def _ok(m: dict[int, tuple[str, str]]) -> bool:
    have = set(m.values())
    return all(r in have for r in REQUIRED)


def _forward_fill(cells: list[object]) -> list[str]:
    out, last = [], ""
    for c in cells:
        t = "" if c is None else str(c).strip()
        if t:
            last = t
        out.append(last)
    return out


def _num(v: object) -> object:
    """Число из ячейки: числа — как есть; текст «1 234,56» / «15%» → число; пусто → None; прочее остаётся строкой (поймает нормализатор)."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, Decimal)):
        return v
    s = _NUM_CLEAN.sub("", str(v)).replace(",", ".")
    pct = s.endswith("%")
    try:
        d = Decimal(s.rstrip("%"))
    except InvalidOperation:
        return str(v).strip()
    if pct:
        d = d / 100
    return int(d) if d == d.to_integral_value() and "." not in s else float(d)


def _text(v: object) -> str | None:
    if v is None or str(v).strip() == "":
        return None
    if isinstance(v, float) and v == int(v):
        return str(int(v))                                 # штрихкод и артикул-число без «.0»
    return str(v).strip()


def _int(v: object) -> int | None:
    n = _num(v)
    if isinstance(n, (int, float)) and not isinstance(n, bool) and n == int(n):
        return int(n)
    return None


def _ratio(v: object) -> object:
    n = _num(v)
    if isinstance(n, (int, float)) and not isinstance(n, bool):
        return n / 100 if n > 1 else n                     # «15» → 0.15; «0,15» и «15%» → 0.15
    return n


def _find_header(rows: list[list[object]]) -> tuple[dict[int, tuple[str, str]], int]:
    """Строка(и) заголовка → (колонка → (блок, поле), индекс первой строки данных)."""
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        single = _mapping([("" if c is None else str(c)) for c in row])
        if _ok(single):
            return single, i + 1
        if i + 1 < len(rows):                              # две строки: группа («Доставка») над названием поля («Сумма»)
            top, sub = _forward_fill(row), rows[i + 1]
            both = _mapping([f"{t} {'' if s is None else s}".strip() for t, s in zip(top, sub)])
            if _ok(both):
                return both, i + 2
    first = next((r for r in rows if any(c not in (None, "") for c in r)), [])
    found = ", ".join(str(c).strip() for c in first if c not in (None, ""))[:300]
    raise ParseError("В файле отчёта Ozon не найдены колонки «Доставка: сумма / комиссия / количество»"
                     f"{' (заголовки в файле: ' + found + ')' if found else ''}. Формат отчёта изменился — требуется обновить разбор.")


def parse_realization_xlsx(data: bytes, *, start_row: int = 0) -> list[dict]:
    """XLSX → строки прежней JSON-модели. rowNumber — сквозной номер строки данных (start_row + 1, …)."""
    if len(data) > MAX_FILE_BYTES:
        raise ParseError("Файл отчёта Ozon слишком большой")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:                                 # не zip / повреждён / не xlsx
        raise ParseError("Файл отчёта Ozon не открывается как XLSX") from e
    try:
        ws = wb.worksheets[0] if wb.worksheets else None
        if ws is None:
            raise ParseError("В файле отчёта Ozon нет листов")
        rows: list[list[object]] = []
        for n, r in enumerate(ws.iter_rows(values_only=True)):
            if n >= MAX_ROWS + HEADER_SCAN_ROWS:
                raise ParseError("В файле отчёта Ozon слишком много строк")
            rows.append(list(r))
    finally:
        wb.close()
    colmap, first = _find_header(rows)
    out: list[dict] = []
    for raw in rows[first:]:
        cell = lambda block, field: next((raw[i] for i, c in colmap.items() if c == (block, field) and i < len(raw)), None)  # noqa: E731
        item = {"sku": _int(cell("", "sku")), "offer_id": _text(cell("", "offer_id")), "name": _text(cell("", "name")), "barcode": _text(cell("", "barcode"))}
        if not (item["sku"] or item["offer_id"] or item["barcode"]):
            continue                                       # пустая строка, «Итого» и подвал файла: у строки товара есть SKU, артикул или штрихкод
        rec: dict = {"rowNumber": start_row + len(out) + 1, "item": item}
        price, ratio = cell("", "seller_price"), cell("", "commission_ratio")
        if price not in (None, ""):
            rec["seller_price_per_instance"] = _num(price)
        if ratio not in (None, ""):
            rec["commission_ratio"] = _ratio(ratio)
        for block in BLOCKS:
            vals: dict = {}
            for field, _ in BLOCK_FIELDS:
                v = cell(block, field)
                if v in (None, ""):
                    continue
                vals[field] = _int(v) if field == "quantity" else _num(v)
                if field == "quantity" and vals[field] is None:
                    vals[field] = _num(v)                  # нецелое — пусть заметит нормализатор (bad_number)
            rec[block] = vals
        out.append(rec)
    return out
