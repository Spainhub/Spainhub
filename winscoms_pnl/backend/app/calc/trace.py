"""Расшифровка ячейки отчёта: из каких строк данных складывается значение поля за период.

Формула поля разбирается на «слагаемые» — отдельные суммирования (голый столбец, SUMIFS, COUNT, вложенное {поле}).
Для каждого слагаемого строится тот же отбор строк (фильтры поля и отчёта, критерии SUMIFS), что и в расчёте,
поэтому сумма показанных строк равна значению слагаемого в отчёте. Ничего не пересчитывается на клиенте."""
import re
from dataclasses import dataclass

from app.calc.compile import (ACCRUAL_ROWS_SQL, REALIZATION_ROWS_SQL, Ctx, _criterion_sql, _num, _text, fields_in, filter_sql, row_sql,
                              src_conds)
from app.calc.expr import Bin, Call, Calc, CalcError, Cmp, Field, Neg, Num, SCALAR_FUNCS

MAX_DEPTH = 8


@dataclass
class Leaf:
    label: str
    value: str          # SQL значения одной строки
    conds: list[str]    # SQL-условия отбора строки


def _label(kind: str, node) -> str:
    names = ", ".join(dict.fromkeys(fields_in(node)))
    return f"{kind}({names})" if names else kind


def leaves(ctx: Ctx, ast, mode: str, filters=(), depth: int = 0) -> list[Leaf]:
    """Слагаемые формулы в порядке появления. Параметры SQL накапливаются в ctx.params."""
    ctx.stack.append([filter_sql(ctx, f) for f in filters or ()])
    try:
        if mode == "row":
            return [Leaf("Σ по строкам", row_sql(ctx, ast), ctx.conds(src_conds(ctx, fields_in(ast))))]
        out: list[Leaf] = []
        _walk(ctx, ast, depth, out)
        return out
    finally:
        ctx.stack.pop()


def _walk(ctx: Ctx, node, depth: int, out: list[Leaf]) -> None:
    if isinstance(node, (Num,)):
        return
    if isinstance(node, Field):
        out.append(Leaf(f"Σ [{node.name}]", _num(ctx, node.name), ctx.conds(src_conds(ctx, [node.name]))))
    elif isinstance(node, Neg):
        _walk(ctx, node.x, depth, out)
    elif isinstance(node, Bin):
        _walk(ctx, node.l, depth, out); _walk(ctx, node.r, depth, out)
    elif isinstance(node, Cmp):
        _walk(ctx, node.l, depth, out); _walk(ctx, node.r, depth, out)
    elif isinstance(node, Calc):
        if depth >= MAX_DEPTH or node.code not in ctx.defs:
            raise CalcError(f"Поле {{{node.code}}} недоступно")
        ast, mode, flt = ctx.defs[node.code]
        for lf in leaves(ctx, ast, mode, flt, depth + 1):
            out.append(Leaf(f"{{{node.code}}}: {lf.label}", lf.value, lf.conds))
    elif isinstance(node, Call) and node.name in SCALAR_FUNCS:
        for a in node.args:
            _walk(ctx, a, depth, out)
    elif isinstance(node, Call) and node.name.startswith("COUNT"):
        names = fields_in(node)
        own = ([_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[0::2], node.args[1::2])] if node.name != "COUNT" else
               ([f"{_text(ctx, node.args[0].name)} IS NOT NULL"] if node.args else []))
        out.append(Leaf(_label(node.name, node), "1", ctx.conds(own + src_conds(ctx, names))))
    elif isinstance(node, Call):
        own = [_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[1::2], node.args[2::2])]
        out.append(Leaf(_label(node.name, node), row_sql(ctx, node.args[0]), ctx.conds(own + src_conds(ctx, fields_in(node)))))
    else:
        raise CalcError("Неподдерживаемая конструкция")


# Источник строк: как в расчёте (+ идентификатор строки в отчёте маркетплейса и название источника — для показа).
TRACE_REAL = REALIZATION_ROWS_SQL.replace("r.payload\nFROM", "r.payload, CAST(r.source_id AS text) AS source_id, r.source_endpoint AS endpoint\nFROM")
TRACE_ACC = ACCRUAL_ROWS_SQL.replace("AS payload\nFROM accrual_lines l",
                                    "AS payload, CAST(l.accrual_id AS text) AS source_id, 'ozon:accrual' AS endpoint\nFROM accrual_lines l")
assert "source_id" in TRACE_REAL and "source_id" in TRACE_ACC

BUCKET = {"day": "to_char(ft.entry_date, 'YYYY-MM-DD')", "week": "to_char(ft.entry_date, 'IYYY-\"W\"IW')",
          "month": "to_char(ft.entry_date, 'YYYY-MM')", "quarter": "to_char(ft.entry_date, 'YYYY-\"Q\"Q')"}
_KEY = re.compile(r"^(total|\d{4}-\d{2}-\d{2}|\d{4}-W\d{2}|\d{4}-\d{2}|\d{4}-Q\d)$")


def bucket_cond(granularity: str, key: str, params: dict) -> str:
    if not _KEY.match(key):
        raise CalcError("Неверный ключ периода")
    if key == "total" or granularity == "total":
        return ""
    params["bk"] = key
    return f" AND {BUCKET[granularity]} = :bk"


def source_sql(accruals: bool) -> str:
    if accruals:
        return f"FROM ({TRACE_REAL} UNION ALL {TRACE_ACC}) ft CROSS JOIN LATERAL (SELECT ft.payload AS payload) r "
    return ("FROM (SELECT ft.organization_id, ft.seller_account_id, ft.entry_date, ft.marketplace, ft.vendor_code, ft.nm_id, "
            "'realization' AS src, r.payload, CAST(r.source_id AS text) AS source_id, r.source_endpoint AS endpoint "
            "FROM raw_records r JOIN financial_transactions ft ON ft.raw_record_id = r.id) ft CROSS JOIN LATERAL (SELECT ft.payload AS payload) r ")
