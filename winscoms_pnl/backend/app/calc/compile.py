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

    def conds(self, own: list[str] | None = None) -> list[str]:
        return [c for layer in self.stack for c in layer] + (own or [])

    def p(self, value: object) -> str:
        name = f"c{self.n}"
        self.n += 1
        self.params[name] = value
        return f":{name}"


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
        return _sum(ctx, _num(ctx, node.name))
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
        if node.name == "COUNT":
            return _count(ctx, _text(ctx, node.args[0].name) if node.args else "*")
        return _count(ctx, "*", [_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[0::2], node.args[1::2])])
    if isinstance(node, Call):
        own = [_criterion_sql(ctx, f.name, c.value) for f, c in zip(node.args[1::2], node.args[2::2])]
        return _sum(ctx, row_sql(ctx, node.args[0]), own)
    raise CalcError("Неподдерживаемая конструкция")


def top_sql(ctx: Ctx, ast, mode: str, depth: int = 0, filters: list | tuple = ()) -> str:
    """Выражение поля. Его фильтры действуют на все агрегации внутри (и во вложенных {ссылках})."""
    ctx.stack.append([filter_sql(ctx, f) for f in filters or ()])
    try:
        return _sum(ctx, row_sql(ctx, ast)) if mode == "row" else agg_sql(ctx, ast, depth)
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


def build_query(ctx: Ctx, items: list[tuple], *, granularity: str, with_account: bool) -> str:
    """SELECT bucket, v0, v1… — одна выборка на все поля отчёта. items: (код, AST, режим, фильтры)."""
    bucket = {"day": "to_char(ft.entry_date, 'YYYY-MM-DD')", "week": "to_char(ft.entry_date, 'IYYY-\"W\"IW')",
              "month": "to_char(ft.entry_date, 'YYYY-MM')", "quarter": "to_char(ft.entry_date, 'YYYY-\"Q\"Q')", "total": "'total'"}[granularity]
    cols = ", ".join(f"{top_sql(ctx, ast, mode, 0, flt)} AS v{i}" for i, (_, ast, mode, flt) in enumerate(items))
    acc = " AND ft.seller_account_id = ANY(CAST(:acc AS uuid[]))" if with_account else ""
    return (f"SELECT {bucket} AS b, {cols} FROM raw_records r JOIN financial_transactions ft ON ft.raw_record_id = r.id "
            f"WHERE ft.organization_id = :org AND ft.marketplace = :mp AND ft.entry_date BETWEEN :d1 AND :d2{acc} GROUP BY 1 ORDER BY 1")
