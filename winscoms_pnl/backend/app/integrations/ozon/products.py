"""Отчёт Ozon «Товары» (SELLER_PRODUCTS, /v1/report/products/create): файл CSV или XLSX → строки «заголовок → значение».

Заголовки колонок не зашиты в код: состав и названия колонок Ozon меняет (и они зависят от языка отчёта), поэтому строка сохраняется
как есть — ключ = заголовок файла, значение = текст ячейки. Какие колонки значат «SKU», «категория», «цена» и т.д., выбирает
суперадминистратор в конструкторе отчётов (разрезы «Свойство товара»); код ничего не угадывает.
Формат определяется по содержимому: XLSX (ZIP, начинается с «PK») или CSV (кодировка utf-8 / cp1251, разделитель «;», «,» или табуляция).
Безопасность: XLSX читается без вычисления формул, размер и число строк ограничены."""
import csv
import io

from openpyxl import load_workbook

from app.integrations.errors import ParseError

PRODUCTS_ENDPOINT = "ozon:products/report"
MAX_ROWS = 200_000
MAX_COLUMNS = 300
MAX_VALUE_LEN = 2000
HEADER_SCAN_ROWS = 10


def _clean(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)                                         # SKU/ID без «.0»
    return str(v).strip()[:MAX_VALUE_LEN]


def _headers(raw: list) -> list[str]:
    """Уникальные непустые заголовки: повтор получает суффикс « (2)», пустой — «колонка N»."""
    out, seen = [], {}
    for i, h in enumerate(raw, 1):
        name = _clean(h) or f"колонка {i}"
        if name.startswith("_"):
            name = f"колонка {name}"                       # служебные ключи записи (_row, _kind…) не затираются заголовком
        n = seen.get(name, 0) + 1
        seen[name] = n
        out.append(name if n == 1 else f"{name} ({n})")
    return out


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ParseError("Не удалось определить кодировку CSV отчёта по товарам")


def _from_matrix(matrix) -> list[dict]:
    rows = iter(matrix)
    header = None
    for _ in range(HEADER_SCAN_ROWS):                      # заголовок — первая непустая строка
        r = next(rows, None)
        if r is None:
            break
        if any(_clean(c) for c in r):
            header = r
            break
    if header is None:
        raise ParseError("В отчёте по товарам нет строки заголовков")
    names = _headers(list(header)[:MAX_COLUMNS])
    out: list[dict] = []
    for r in rows:
        vals = [_clean(c) for c in list(r)[: len(names)]]
        if not any(vals):
            continue
        if len(out) >= MAX_ROWS:
            raise ParseError("В отчёте по товарам слишком много строк")
        vals += [""] * (len(names) - len(vals))
        out.append({"_row": len(out) + 1, **dict(zip(names, vals))})
    return out


def parse_products_file(data: bytes) -> list[dict]:
    if not data:
        raise ParseError("Файл отчёта по товарам пуст")
    if data[:2] == b"PK":
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            return _from_matrix(wb.worksheets[0].iter_rows(values_only=True))
        except ParseError:
            raise
        except Exception as e:                             # noqa: BLE001 — повреждённый файл
            raise ParseError("Не удалось прочитать XLSX отчёта по товарам") from e
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
    except csv.Error:
        dialect = csv.excel_tab if "\t" in text[:4096] else csv.excel
        if text[:4096].count(";") > text[:4096].count(","):
            dialect = type("D", (csv.excel,), {"delimiter": ";"})
    return _from_matrix(csv.reader(io.StringIO(text), dialect))
