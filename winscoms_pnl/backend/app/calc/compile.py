"""Проверенная формула → параметризованный SQL по сохранённым строкам (raw_records ⨝ financial_transactions).

Безопасность: в SQL попадают только фиксированные фрагменты; ключи полей, числа и критерии передаются БИНД-параметрами
(путь в JSONB — как text[]), поэтому ввод админа не может изменить структуру запроса. Имена функций и операторы — из белого списка."""
import re
from dataclasses import dataclass, field
from decimal import Decimal

from app.calc.expr import (
    Bin, Call, Calc, CalcError, Cmp, FieldInfo, Field, Neg, Num, Str, SCALAR_FUNCS, analyze, parse_criterion, NUMERIC,
)

MAX_CALC_DEPTH = 10
_NUM_RE = "'^ *-?[0-9]+([.,][0-9]+)?([eE][-+]?[0-9]+)? *$'"


@dataclass
class Ctx:
    catalog: dict[str, FieldInfo]
    defs: dict[str, tuple]                         # код → (AST, режим, фильтры) всех активных расчётных полей отчёта
    params: dict[str, object] = field(default_factory=dict)
    n: int = 0
    stack: list[list[str]] = field(default_factory=list)     # условия отбора строк: свои фильтры поля + унаследованные от внешних
    accruals: bool = False                         # отчёт Ozon: к строкам реализации добавлены строки начислений (поля acc.*)

    def conds(self, own: list[str] | None = None) -> list[str]:
        return [c for layer in self.stack for c in layer] + (own or [])

    def p(self, value: object) -> str:
        name = f"c{self.n}"
        self.n += 1
        self.params[name] = value
        return f":{name}"


ACC_PREFIX = "acc."
SRC_REAL, SRC_ACC = "realization", "accrual"

# Строки начислений Ozon в виде «payload», как у строк отчёта: поля лежат во вложенном объекте acc (путь acc.amount, acc.class_code…).
# Статья и название типа подставляются на лету из настроек суперадминистратора — правка привязки сразу меняет расчёты.
ACCRUAL_ROWS_SQL = """SELECT l.organization_id, l.seller_account_id, l.entry_date, l.marketplace, CAST(NULL AS text) AS vendor_code, CAST(NULL AS bigint) AS nm_id,
       'accrual' AS src, jsonb_build_object('acc', jsonb_build_object(
         'amount', l.amount, 'quantity', l.quantity, 'sku', l.sku, 'seller_price', l.seller_price, 'type_id', l.type_id,
         'line_code', l.line_code, 'class_code', coalesce(m.class_code, '_none'), 'class_title', coalesce(c.title, 'Не классифицировано'),
         'type_name', t.name, 'source', l.source, 'scope', l.scope, 'currency', l.currency, 'category', l.accrued_category,
         'posting', l.unit_number, 'accrual_id', l.accrual_id)) AS payload
FROM accrual_lines l
LEFT JOIN accrual_line_map m ON m.marketplace = l.marketplace AND m.line_code = l.line_code
LEFT JOIN accrual_classes c ON c.code = m.class_code
LEFT JOIN accrual_types t ON t.marketplace = l.marketplace AND t.type_id = l.type_id"""
REALIZATION_ROWS_SQL = """SELECT ft.organization_id, ft.seller_account_id, ft.entry_date, ft.marketplace, ft.vendor_code, ft.nm_id, 'realization' AS src, r.payload
FROM raw_records r JOIN financial_transactions ft ON ft.raw_record_id = r.id"""


def fields_in(node) -> list[str]:
    """Имена столбцов в поддереве формулы ({ссылки} на другие поля считаются в их собственных агрегациях)."""
    if isinstance(node, Field):
        return [node.name]
    if isinstance(node, Neg):
        return fields_in(node.x)
    if isinstance(node, (Bin, Cmp)):
        return fields_in(node.l) + fields_in(node.r)
    if isinstance(node, Call):
        return [n for a in node.args for n in fields_in(a)]
    return []


def source_of(names: list[str]) -> str:
    acc = [n for n in names if n.startswith(ACC_PREFIX)]
    if acc and len(acc) != len(names):
        raise CalcError("В одном агрегате нельзя смешивать поля начислений (acc.*) и поля отчёта реализации. "
                        "Считайте их отдельными суммами: SUM([acc.amount]) - SUM([delivery_commission.amount])")
    return SRC_ACC if acc else SRC_REAL


def check_sources(ast, mode: str) -> None:
    """Проверка при сохранении формулы: каждая агрегация берёт строки только одного источника."""
    if mode == "row":
        source_of(fields_in(ast))
        return

    def walk(n):
        if isinstance(n, Field) or (isinstance(n, Call) and (n.name.startswith("SUM") or n.name.startswith("COUNT"))):
            source_of(fields_in(n))
        elif isinstance(n, Neg):
            walk(n.x)
        elif isinstance(n, (Bin, Cmp)):
            walk(n.l); walk(n.r)
        elif isinstance(n, Call):
            for a in n.args:
                walk(a)

    walk(ast)


def src_conds(ctx: Ctx, names: list[str]) -> list[str]:
    """Строки реализации и начислений лежат в одной выборке: агрегат по полям одного источника не должен видеть строки другого
    (иначе, например, COUNT() и условия «не равно» посчитали бы и начисления)."""
    return [f"ft.src = '{source_of(names)}'"] if ctx.accruals else []


def _path(key: str) -> list[str]:
    return key.split(".")


COST_KEY = "_cost"
# Себестоимость единицы из раздела «Себестоимость»: по артикулу продавца (приоритет) или nmId/SKU; действует запись с наибольшей valid_from не позже даты строки.
_COST_SQL = ("(SELECT pc.cost_per_unit FROM product_costs pc WHERE pc.organization_id = ft.organization_id AND pc.marketplace = ft.marketplace "
             "AND ((ft.vendor_code IS NOT NULL AND pc.vendor_code = ft.vendor_code) OR (ft.nm_id IS NOT NULL AND pc.nm_id = ft.nm_id)) "
             "AND pc.valid_from <= ft.entry_date ORDER BY (pc.vendor_code IS NOT DISTINCT FROM ft.vendor_code) DESC, pc.valid_from DESC LIMIT 1)")


def _text(ctx: Ctx, key: str) -> str:
    if key == COST_KEY:
        return f"CAST({_COST_SQL} AS text)"
    return f"(r.payload #>> CAST({ctx.p(_path(key))} AS text[]))"


def _num(ctx: Ctx, key: str) -> str:
    if key == COST_KEY:
        return _COST_SQL
    t = _text(ctx, key)
    return f"(CASE WHEN {t} ~ {_NUM_RE} THEN CAST(replace({t}, ',', '.') AS numeric) END)"


_SQL_CMP = {"=": "=", "<>": "<>", ">": ">", "<": "<", ">=": ">=", "<=": "<="}


def scalar_sql(ctx: Ctx, node: Call, rec) -> str:
    """ABS / ROUND / MIN / MAX / IF поверх построчного (row_sql) или итогового (agg_sql) обхода аргументов."""
    n, a = node.name, node.args
    if n == "ABS":
        return f"abs({rec(a[0])})"
    if n == "ROUND":
        return f"round({rec(a[0])}, CAST({ctx.p(int(a[1].value))} AS integer))"
    if n in ("MIN", "MAX"):
        return f"{'LEAST' if n == 'MIN' else 'GREATEST'}({', '.join(rec(x) for x in a)})"
    c = a[0]
    return f"(CASE WHEN ({rec(c.l)} {_SQL_CMP[c.op]} {rec(c.r)}) THEN {rec(a[1])} ELSE {rec(a[2])} END)"


def row_sql(ctx: Ctx, node) -> str:
    if isinstance(node, Num):
        return f"CAST({ctx.p(node.value)} AS numeric)"
    if isinstance(node, Field):
        return _num(ctx, node.name)
    if isinstance(node, Neg):
        return f"(-{row_sql(ctx, node.x)})"
    if isinstance(node, Bin):
        a, b = row_sql(ctx, node.l), row_sql(ctx, node.r)
        return f"({a} / NULLIF({b}, 0))" if node.op == "/" else f"({a} {node.op} {b})"
    if isinstance(node, Call) and node.name in SCALAR_FUNCS:
        return scalar_sql(ctx, node, lambda x: row_sql(ctx, x))
    raise CalcError("Недопустимое построчное выражение")


def _criterion_sql(ctx: Ctx, key: str, text_: str) -> str:
    info = ctx.catalog[key]
    op, val = parse_criterion(text_, info)
    if isinstance(val, Decimal):
        col = _num(ctx, key)
        sql_op = {"=": "IS NOT DISTINCT FROM", "<>": "IS DISTINCT FROM"}.get(op, op)
        return f"({col} {sql_op} CAST({ctx.p(val)} AS numeric))"
    col = _text(ctx, key)
    if op == "=":
        return f"({col} IS NULL OR {col} = '')" if val == "" else f"({col} = {ctx.p(val)})"
    if op == "<>":
        return f"({col} IS DISTINCT FROM {ctx.p(val)})"
    return f"({col} {op} {ctx.p(val)})"                      # даты: ISO-текст сравнивается по порядку


FILTER_OPS = ("=", "<>", ">", "<", ">=", "<=", "in")


def filter_criteria(f: dict) -> list[str]:
    """Фильтр поля {field, op, value} → критерии в синтаксисе формул. «in» — список значений через «;» (любое из них)."""
    if f["op"] == "in":
        return ["=" + v.strip() for v in str(f["value"]).split(";") if v.strip()]
    return [f"{f['op']}{f['value']}"]


def filter_sql(ctx: Ctx, f: dict) -> str:
    key = f["field"]
    if key not in ctx.catalog:
        raise CalcError(f"Фильтр: поля «{key}» нет в данных этого отчёта")
    if f["op"] == "contains":                                  # поиск по вхождению без учёта регистра; % и _ из ввода — обычные символы
        needle = str(f["value"]).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        if not needle:
            raise CalcError("Фильтр: укажите значение")
        return f"({_text(ctx, key)} ILIKE {ctx.p('%' + needle + '%')} ESCAPE '\\')"
    parts = [_criterion_sql(ctx, key, c) for c in filter_criteria(f)]
    if not parts:
        raise CalcError("Фильтр: укажите значение")
    return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"


def _sum(ctx: Ctx, expr: str, own: list[str] | None = None) -> str:
    cs = ctx.conds(own)
    return f"COALESCE(SUM({expr}){' FILTER (WHERE ' + ' AND '.join(cs) + ')' if cs else ''}, 0)"


def _count(ctx: Ctx, arg: str, own: list[str] | None = None) -> str:
    cs = ctx.conds(own)
    return f"CAST(COUNT({arg}){' FILTER (WHERE ' + ' AND '.join(cs) + ')' if cs else ''} AS numeric)"


def agg_sql(ctx: Ctx, node, depth: int = 0) -> str:
    if isinstance(node, Num):
        return f"CAST({ctx.p(node.value)} AS numeric)"
    if isinstance(node, Field):                                # голый столбец = сумма столбца
        return _sum(ctx, _num(ctx, node.name), src_conds(ctx, [node.name]))
    if isinstance(node, Neg):
        return f"(-{agg_sql(ctx, node.x, depth)})"
    if isinstance(node, Bin):
        a, b = agg_sql(ctx, node.l, depth), agg_sql(ctx, node.r, depth)
        return f"({a} / NULLIF({b}, 0))" if node.op == "/" else f"({a} {node.op} {b})"
    if isinstance(node, Calc):
        if depth >= MAX_CALC_DEPTH:
            raise CalcError(f"Слишком глубокая цепочка расчётных полей (максимум {MAX_CALC_DEPTH})")
        if node.code not in ctx.defs:
            raise CalcError(f"Расчётного поля {{{node.code}}} нет или оно отключено")
        ast, mode, flt = ctx.defs[node.code]
        return top_sql(ctx, ast, mode, depth + 1, flt)
    if isinstance(node, Call) and node.name in SCALAR_FUNCS:
        return scalar_sql(ctx, node, lambda x: agg_sql(ctx, x, depth))
    if isinstance(node, Call) and node.name.startswith("COUNT"):
        names = fields_in(node)
        if node.name == "COUNT":
            return _count(ctx, _text(ctx, node.args[0].name) if node.args else "*", src_conds(ctx, names))
        return _count(ctx, "*", [_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[0::2], node.args[1::2])] + src_conds(ctx, names))
    if isinstance(node, Call):
        own = [_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[1::2], node.args[2::2])]
        return _sum(ctx, row_sql(ctx, node.args[0]), own + src_conds(ctx, fields_in(node)))
    raise CalcError("Неподдерживаемая конструкция")


def top_sql(ctx: Ctx, ast, mode: str, depth: int = 0, filters: list | tuple = ()) -> str:
    """Выражение поля. Его фильтры действуют на все агрегации внутри (и во вложенных {ссылках})."""
    ctx.stack.append([filter_sql(ctx, f) for f in filters or ()])
    try:
        return _sum(ctx, row_sql(ctx, ast), src_conds(ctx, fields_in(ast))) if mode == "row" else agg_sql(ctx, ast, depth)
    finally:
        ctx.stack.pop()


def detect_cycle(code: str, ast_deps: dict[str, set[str]]) -> list[str] | None:
    """Поиск цикла ссылок {a} → {b} → {a}; возвращает цепочку или None."""
    stack: list[str] = []

    def dfs(c: str) -> list[str] | None:
        if c in stack:
            return stack[stack.index(c):] + [c]
        stack.append(c)
        for d in ast_deps.get(c, ()):
            r = dfs(d)
            if r:
                return r
        stack.pop()
        return None

    return dfs(code)


# Измерения для разрезов (конструктор отчётов): ключ → (отчёты, SQL-выражение над ft/r). Белый список: из запроса пользователя SQL не берётся.
DIMENSIONS: dict[str, dict] = {
    "store": {"title": "Магазин", "reports": ("wildberries", "ozon"), "sql": "CAST(ft.seller_account_id AS text)"},
    "vendor_code": {"title": "Артикул продавца", "reports": ("wildberries", "ozon"), "sql": "coalesce(ft.vendor_code, 'Без артикула')"},
    "brand": {"title": "Бренд", "reports": ("wildberries",), "sql": "coalesce(ft.brand, 'Без бренда')"},
    "operation": {"title": "Вид операции", "reports": ("wildberries",), "sql": "coalesce(ft.source_operation, 'Без названия')"},
    "doc_type": {"title": "Тип документа", "reports": ("wildberries",), "sql": "coalesce(ft.doc_type, 'Без типа')"},
    "category": {"title": "Категория операции", "reports": ("wildberries",), "sql": "coalesce(ft.category, 'Без категории')"},
    "accrual_class": {"title": "Класс начисления", "reports": ("ozon",), "sql": "coalesce(r.payload #>> '{acc,class_title}', 'Реализация')"},
}


def build_query(ctx: Ctx, items: list[tuple], *, granularity: str, with_account: bool, dimension: str | None = None) -> str:
    """SELECT bucket, v0, v1… — одна выборка на все поля отчёта. items: (код, AST, режим, фильтры)."""
    bucket = {"day": "to_char(ft.entry_date, 'YYYY-MM-DD')", "week": "to_char(ft.entry_date, 'IYYY-\"W\"IW')",
              "month": "to_char(ft.entry_date, 'YYYY-MM')", "quarter": "to_char(ft.entry_date, 'YYYY-\"Q\"Q')", "total": "'total'"}[granularity]
    cols = ", ".join(f"{top_sql(ctx, ast, mode, 0, flt)} AS v{i}" for i, (_, ast, mode, flt) in enumerate(items))
    acc = " AND ft.seller_account_id = ANY(CAST(:acc AS uuid[]))" if with_account else ""
    if ctx.accruals:        # реализация ∪ начисления: ft — выборка с org/магазином/датой/источником, r — её payload
        src = f"FROM ({REALIZATION_ROWS_SQL} UNION ALL {ACCRUAL_ROWS_SQL}) ft CROSS JOIN LATERAL (SELECT ft.payload AS payload) r "
    else:
        src = "FROM raw_records r JOIN financial_transactions ft ON ft.raw_record_id = r.id "
    if dimension is None:
        return (f"SELECT {bucket} AS b, {cols} {src}"
                f"WHERE ft.organization_id = :org AND ft.marketplace = :mp AND ft.entry_date BETWEEN :d1 AND :d2{acc} GROUP BY 1 ORDER BY 1")
    dim = DIMENSIONS[dimension]["sql"]                       # только из белого списка
    return (f"SELECT {bucket} AS b, {dim} AS d, {cols} {src}"
            f"WHERE ft.organization_id = :org AND ft.marketplace = :mp AND ft.entry_date BETWEEN :d1 AND :d2{acc} GROUP BY 1, 2 ORDER BY 1, 2")
