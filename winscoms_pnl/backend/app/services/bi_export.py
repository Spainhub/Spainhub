"""Выгрузка отчёта конструктора в Excel: те же строки и числа, что на экране (числа — числами, формат по настройкам показателя)."""
import io
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.services.pnl_export import _FILL_HEADER, _number_format, _text, period_label

DIM_TITLES = {"period": "Период", "store": "Магазин", "vendor_code": "Артикул", "brand": "Бренд", "operation": "Вид операции", "doc_type": "Тип документа",
              "category": "Категория", "accrual_class": "Класс начисления"}


def _num(v):
    try:
        return None if v is None else float(Decimal(v))
    except (InvalidOperation, ValueError):
        return None


def build_bi_xlsx(d: dict, title: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = _text(title)[:31].replace("/", "-").replace("\\", "-").replace("*", "").replace("?", "").replace("[", "(").replace("]", ")").replace(":", "-") or "Отчёт"
    by_period = any(c["key"] != "total" for c in d["columns"])
    xz = d.get("xyz")
    measures = d["measures"]
    abc = d.get("abc")
    ws.append([_text(title)])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Период: {d['date_from']} — {d['date_to']}"])
    ws.append([])
    heads = [period_label(c["key"]) for c in d["columns"]] if by_period else [m["name"] for m in measures]
    fmts = [_number_format(measures[0])] * len(heads) if by_period else [_number_format(m) for m in measures]
    header = [DIM_TITLES.get(d["rows"], d["rows"]), *[_text(h) for h in heads]] + (["Доля, %", "Накопленная доля, %", "Класс"] if abc else []) + (([] if not d.get("abc_measure") else ["Класс ABC"]) + ["Среднее за период", "Коэф. вариации, %", "Класс XYZ"] if xz else [])
    ws.append(header)
    hr = ws.max_row
    for c in ws[hr]:
        c.font, c.fill, c.alignment = Font(bold=True), _FILL_HEADER, Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r in d["table"]:
        cells = [r["cells"].get(c["key"], {}).get(measures[0]["code"]) for c in d["columns"]] if by_period else [r["cells"]["total"].get(m["code"]) for m in measures]
        extra = [_num(abc["rows"][r["key"]]["share"]), _num(abc["rows"][r["key"]]["cum"]), abc["rows"][r["key"]]["cls"]] if abc and r["key"] in abc["rows"] else ([None, None, None] if abc else [])
        if xz and r["key"] in xz["rows"]:
            z = xz["rows"][r["key"]]
            extra = ([z.get("abc", "-")] if d.get("abc_measure") else []) + [_num(z["mean"]), _num(z["cv"]), z["cls"]]
        ws.append([_text(r["label"]), *[_num(v) for v in cells], *extra])
        for i, f in enumerate(fmts):
            ws.cell(ws.max_row, 2 + i).number_format = f
    if d["config"].get("totals", True) and d["table"] and d["rows"] != "period":
        tot = [d["totals"].get(measures[0]["code"]) if h == "total" else None for h in (c["key"] for c in d["columns"])] if by_period else [d["totals"].get(m["code"]) for m in measures]
        ws.append(["Итого", *[_num(v) for v in tot]])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True)
        for i, f in enumerate(fmts):
            ws.cell(ws.max_row, 2 + i).number_format = f
    ws.column_dimensions["A"].width = 34
    for i in range(2, len(header) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 18
    ws.freeze_panes = ws.cell(hr + 1, 2)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
