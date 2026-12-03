"""Выгрузка отчёта P&L в Excel: те же строки, отступы, стили и значения, что в таблице на экране.

Числа записываются числами (а не текстом), формат ячейки повторяет настройки поля: знаки после запятой, единица, стиль отрицательных."""
import io
import re
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

_MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
_FILL_HEADER, _FILL_SUBTOTAL = PatternFill("solid", fgColor="F1F2F4"), PatternFill("solid", fgColor="FAFAFA")
_UNSAFE = re.compile(r"^[=+\-@\t\r]")


def period_label(key: str) -> str:
    """Подпись колонки периода — как в таблице на экране."""
    if key == "total":
        return "Итого"
    if m := re.fullmatch(r"(\d{4})-W(\d{2})", key):
        return f"нед. {int(m[2])}, {m[1]}"
    if m := re.fullmatch(r"(\d{4})-Q([1-4])", key):
        return f"{m[2]} кв. {m[1]}"
    if m := re.fullmatch(r"(\d{4})-(\d{2})", key):
        return f"{_MONTHS[int(m[2]) - 1]} {m[1]}"
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", key):
        return f"{m[3]}.{m[2]}"
    return key


def _text(v: str) -> str:
    """Текст не должен исполняться как формула Excel (название поля задаёт администратор)."""
    return "'" + v if _UNSAFE.match(v) else v


def _number_format(f: dict) -> str:
    n = f.get("decimals")
    n = (0 if f.get("output_type") == "integer" else 2) if n is None else n
    body = "#,##0" + ("." + "0" * n if n else "")
    unit = f.get("unit") or ("₽" if f.get("output_type") == "currency" else "%" if f.get("output_type") == "percent" else "")
    suffix = f' "{unit}"' if unit else ""
    style = f.get("negative_style")
    neg = f"({body}{suffix})" if style == "parens" else f"[Red]-{body}{suffix}" if style == "red" else f"-{body}{suffix}"
    return f"{body}{suffix};{neg}"


def build_pnl_xlsx(data: dict, *, title: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    cols = [*data["periods"], "total"]
    ws.append(["Показатель", *[period_label(c) for c in cols]])
    for c in ws[1]:
        c.font, c.fill, c.alignment = Font(bold=True), _FILL_HEADER, Alignment(horizontal="left" if c.column == 1 else "right", vertical="center", wrap_text=True)
    for f in data["fields"]:
        row = ws.max_row + 1
        style = f.get("row_style")
        ws.cell(row=row, column=1, value=_text(str(f["name"]))).alignment = Alignment(indent=int(f.get("level") or 0) * 2, wrap_text=True, vertical="top")
        if style == "header":
            for col in range(1, len(cols) + 2):
                ws.cell(row=row, column=col).fill, ws.cell(row=row, column=col).font = _FILL_HEADER, Font(bold=True)
            continue
        if f.get("error"):
            ws.cell(row=row, column=2, value=_text(f"Формула не вычислена: {f['error']}"))
            continue
        for i, c in enumerate(cols, start=2):
            cell = ws.cell(row=row, column=i)
            v = f["values"].get(c)
            if c == "total" and not f.get("show_total"):
                v = None
            if v is None or v == "":
                cell.value, cell.alignment = "—", Alignment(horizontal="right")
                continue
            try:
                cell.value = float(Decimal(str(v)))
                cell.number_format = _number_format(f)
            except (InvalidOperation, ValueError):
                cell.value = _text(str(v))
            cell.alignment = Alignment(horizontal="right")
        if style == "subtotal":
            for col in range(1, len(cols) + 2):
                ws.cell(row=row, column=col).font, ws.cell(row=row, column=col).fill = Font(bold=True), _FILL_SUBTOTAL
    ws.column_dimensions["A"].width = 44
    for i in range(2, len(cols) + 2):
        ws.column_dimensions[get_column_letter(i)].width = 16
    ws.freeze_panes = "B2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
