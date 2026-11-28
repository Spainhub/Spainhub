"""Язык формул: разбор, привязка к полям отчёта и проверка типов. Никакого eval — только собственный разбор по грамматике:

    expr    := term (('+' | '-') term)*
    term    := unary (('*' | '/') unary)*
    unary   := '-' unary | primary
    primary := ЧИСЛО | [поле] | {расчётное_поле} | ИМЯ '(' [expr {',' expr}] ')' | "строка" | '(' expr ')'

  [поле]   — столбец исходных данных (ключ или подпись из каталога полей);
  {код}    — другое расчётное поле того же отчёта (композиция);
  SUM(выражение)                          — сумма построчного выражения;
  COUNT() / COUNT([поле])                 — число строк / строк, где поле заполнено;
  COUNTIF([поле], "критерий"), COUNTIFS([п1], "к1", [п2], "к2") — число строк по условиям;
  ABS(x), ROUND(x, знаков), MIN(a, b, …), MAX(a, b, …), IF(условие, то, иначе) — условие: a > b, a >= b, a < b, a <= b, a = b, a <> b;
  SUMIF(сумма, поле, "критерий")          — условная сумма;
  SUMIFS(сумма, поле1, "крит1", поле2, "крит2", …) — сумма строк, удовлетворяющих ВСЕМ критериям.
  Критерий: "Продажа" (равно), "=Продажа", "<>Продажа", ">0", ">=10", "<5", "<=5".

Правила суммирования (пользователю агрегацию писать не нужно):
  * формула без функций и без {ссылок} — ПОСТРОЧНАЯ: выражение считается для каждой строки и суммируется
    ([retailPriceWithDisc] * [quantity] = сумма произведений);
  * формула с функциями или {ссылками} — по ИТОГАМ: каждый «голый» столбец заменяется суммой этого столбца за период,
    функции дают свои суммы, затем выполняется арифметика над итогами.
Деление на ноль даёт «нет данных», а не 0.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

MAX_LEN = 2000
MAX_DEPTH = 30
MAX_CRITERIA = 10
AGG_FUNCS = {"SUM", "SUMIF", "SUMIFS", "COUNT", "COUNTIF", "COUNTIFS"}      # дают сумму/число по строкам → формула «по итогам»
SCALAR_FUNCS = {"ABS", "ROUND", "MIN", "MAX", "IF"}                              # работают и построчно, и над итогами
FUNCTIONS = AGG_FUNCS | SCALAR_FUNCS
CMP_OPS = (">=", "<=", "<>", ">", "<", "=")
NUMERIC, STRING, DATE = "number", "string", "date"
OUTPUT_TYPES = ("number", "integer", "currency", "percent")


class CalcError(ValueError):
    """Ошибка формулы с понятным админу сообщением и позицией в тексте (если известна)."""

    def __init__(self, message: str, pos: int | None = None) -> None:
        super().__init__(message)
        self.message, self.pos = message, pos

    def as_dict(self) -> dict:
        return {"message": self.message, "pos": self.pos}


# ------------------------------- AST -------------------------------
@dataclass(frozen=True)
class Num:
    value: Decimal
    pos: int = 0


@dataclass(frozen=True)
class Str:
    value: str
    pos: int = 0


@dataclass(frozen=True)
class Field:
    name: str              # как написал админ (ключ или подпись); после bind — канонический ключ
    pos: int = 0


@dataclass(frozen=True)
class Calc:
    code: str
    pos: int = 0


@dataclass(frozen=True)
class Neg:
    x: object
    pos: int = 0


@dataclass(frozen=True)
class Bin:
    op: str
    l: object
    r: object
    pos: int = 0


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple
    pos: int = 0


@dataclass(frozen=True)
class Cmp:
    op: str
    l: object
    r: object
    pos: int = 0


@dataclass(frozen=True)
class FieldInfo:
    key: str
    label: str
    type: str = NUMERIC


# ------------------------------- лексер -------------------------------
_NUM = re.compile(r"\d+(?:\.\d+)?")          # десятичный разделитель — точка; запятая разделяет аргументы функций
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass
class Tok:
    kind: str    # num str field calc ident op eof
    value: str
    pos: int


def tokenize(text: str) -> list[Tok]:
    if len(text) > MAX_LEN:
        raise CalcError(f"Формула слишком длинная (максимум {MAX_LEN} символов)")
    out: list[Tok] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c in "<>=":
            two = text[i:i + 2]
            op = two if two in (">=", "<=", "<>") else c
            out.append(Tok("op", op, i)); i += len(op)
        elif c in "+-*/(),":
            out.append(Tok("op", c, i)); i += 1
        elif c == "[":
            j = text.find("]", i + 1)
            if j < 0:
                raise CalcError("Не закрыта скобка «[» у имени поля", i)
            name = text[i + 1:j].strip()
            if not name:
                raise CalcError("Пустое имя поля в [ ]", i)
            out.append(Tok("field", name, i)); i = j + 1
        elif c == "{":
            j = text.find("}", i + 1)
            if j < 0:
                raise CalcError("Не закрыта скобка «{» у расчётного поля", i)
            code = text[i + 1:j].strip()
            if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code):
                raise CalcError(f"Некорректный код расчётного поля «{code}» (латиница, цифры, _)", i)
            out.append(Tok("calc", code, i)); i = j + 1
        elif c == '"':
            j = text.find('"', i + 1)
            if j < 0:
                raise CalcError("Не закрыта кавычка у текста", i)
            out.append(Tok("str", text[i + 1:j], i)); i = j + 1
        elif c.isdigit():
            m = _NUM.match(text, i)
            out.append(Tok("num", m.group(0), i)); i = m.end()
        elif c.isalpha() or c == "_":
            m = _IDENT.match(text, i)
            if not m:
                raise CalcError(f"Недопустимый символ «{c}»", i)
            out.append(Tok("ident", m.group(0), i)); i = m.end()
        else:
            raise CalcError(f"Недопустимый символ «{c}»", i)
    out.append(Tok("eof", "", n))
    return out


# ------------------------------- разбор -------------------------------
class _Parser:
    def __init__(self, toks: list[Tok]) -> None:
        self.t, self.i, self.depth = toks, 0, 0

    @property
    def cur(self) -> Tok:
        return self.t[self.i]

    def eat(self, kind: str, value: str | None = None) -> Tok | None:
        c = self.cur
        if c.kind == kind and (value is None or c.value == value):
            self.i += 1
            return c
        return None

    def expect_op(self, v: str) -> Tok:
        tok = self.eat("op", v)
        if tok is None:
            raise CalcError(f"Ожидалось «{v}»" + (f", найдено «{self.cur.value}»" if self.cur.kind != "eof" else ", формула оборвана"), self.cur.pos)
        return tok

    def parse(self):
        node = self.expr()
        if self.cur.kind == "op" and self.cur.value in CMP_OPS:
            raise CalcError("Сравнение допустимо только первым аргументом IF, например IF([a] > 0, [a], 0)", self.cur.pos)
        if self.cur.kind != "eof":
            raise CalcError(f"Неожиданный фрагмент «{self.cur.value}»", self.cur.pos)
        return node

    def expr(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise CalcError("Слишком глубокая вложенность формулы", self.cur.pos)
        node = self.term()
        while self.cur.kind == "op" and self.cur.value in "+-":
            op = self.cur
            self.i += 1
            node = Bin(op.value, node, self.term(), op.pos)
        self.depth -= 1
        return node

    def cond(self):
        """Условие IF: выражение, оператор сравнения, выражение."""
        left = self.expr()
        c = self.cur
        if c.kind == "op" and c.value in CMP_OPS:
            self.i += 1
            return Cmp(c.value, left, self.expr(), c.pos)
        raise CalcError("В IF первым аргументом должно быть сравнение, например IF([a] > 0, [a], 0)", c.pos)

    def term(self):
        node = self.unary()
        while self.cur.kind == "op" and self.cur.value in "*/":
            op = self.cur
            self.i += 1
            node = Bin(op.value, node, self.unary(), op.pos)
        return node

    def unary(self):
        if self.cur.kind == "op" and self.cur.value == "-":
            p = self.cur.pos
            self.i += 1
            return Neg(self.unary(), p)
        return self.primary()

    def primary(self):
        c = self.cur
        if c.kind == "num":
            self.i += 1
            try:
                return Num(Decimal(c.value), c.pos)
            except InvalidOperation:
                raise CalcError(f"Некорректное число «{c.value}»", c.pos)
        if c.kind == "str":
            self.i += 1
            return Str(c.value, c.pos)
        if c.kind == "field":
            self.i += 1
            return Field(c.value, c.pos)
        if c.kind == "calc":
            self.i += 1
            return Calc(c.value, c.pos)
        if c.kind == "ident":
            self.i += 1
            name = c.value.upper()
            if name not in FUNCTIONS:
                raise CalcError(f"Неизвестная функция «{c.value}». Доступны: {', '.join(sorted(FUNCTIONS))}", c.pos)
            self.expect_op("(")
            args = []
            if not self.eat("op", ")"):
                args.append(self.cond() if name == "IF" else self.expr())
                while self.eat("op", ","):
                    args.append(self.expr())
                self.expect_op(")")
            return Call(name, tuple(args), c.pos)
        if c.kind == "op" and c.value == "(":
            self.i += 1
            node = self.expr()
            self.expect_op(")")
            return node
        raise CalcError("Ожидалось число, поле или выражение" + ("" if c.kind == "eof" else f", найдено «{c.value}»"), c.pos)


def parse(text: str):
    if not text or not text.strip():
        raise CalcError("Формула пуста")
    return _Parser(tokenize(text)).parse()


# ------------------------------- привязка и проверка -------------------------------
@dataclass
class Analysis:
    ast: object                    # AST с каноническими ключами полей
    mode: str                      # row | aggregate
    fields: set[str] = field(default_factory=set)
    calcs: set[str] = field(default_factory=set)


def _resolve(name: str, pos: int, catalog: dict[str, FieldInfo], by_label: dict[str, str]) -> FieldInfo:
    if name in catalog:
        return catalog[name]
    k = by_label.get(name.lower())
    if k:
        return catalog[k]
    close = [f.key for f in catalog.values() if name.lower() in f.key.lower() or name.lower() in f.label.lower()][:3]
    hint = f" Возможно: {', '.join(close)}." if close else ""
    raise CalcError(f"Поля «{name}» нет в данных этого отчёта.{hint}", pos)


def analyze(text: str, catalog: dict[str, FieldInfo], *, known_calcs: set[str] | None = None, self_code: str | None = None) -> Analysis:
    """Разбор + проверка: поля существуют, типы совместимы, функции вызваны корректно. Бросает CalcError."""
    ast = parse(text)
    by_label = {f.label.lower(): f.key for f in catalog.values()}
    res = Analysis(ast, "row")
    has_agg = False
    counts_rows = False

    def num_field(node: Field) -> Field:
        info = _resolve(node.name, node.pos, catalog, by_label)
        if info.type != NUMERIC:
            raise CalcError(f"Поле «{info.label}» не числовое ({info.type}) — его нельзя использовать в арифметике и суммах. "
                            "Используйте его как критерий в SUMIF/SUMIFS/COUNTIFS", node.pos)
        res.fields.add(info.key)
        return Field(info.key, node.pos)

    def criteria(node: Call, args: tuple) -> list:
        """Пары «поле, критерий» (SUMIFS/COUNTIFS)."""
        if (len(args) // 2) > MAX_CRITERIA:
            raise CalcError(f"Слишком много критериев (максимум {MAX_CRITERIA})", node.pos)
        out: list = []
        for f, c in zip(args[0::2], args[1::2]):
            if not isinstance(f, Field):
                raise CalcError("Поле критерия должно быть именем столбца в [ ]", getattr(f, "pos", node.pos))
            info = _resolve(f.name, f.pos, catalog, by_label)
            res.fields.add(info.key)
            if isinstance(c, Num):
                c = Str(str(c.value), c.pos)
            if not isinstance(c, Str):
                raise CalcError('Критерий — это текст в кавычках, например ">0" или "Продажа"', getattr(c, "pos", node.pos))
            parse_criterion(c.value, info, c.pos)
            out += [Field(info.key, f.pos), c]
        return out

    def scalar(node: Call, rec):
        """ABS / ROUND / MIN / MAX / IF; rec — обход аргументов (построчный или по итогам)."""
        a, n = node.args, node.name
        if n == "ABS":
            if len(a) != 1:
                raise CalcError("ABS принимает одно значение: ABS([поле])", node.pos)
            return Call(n, (rec(a[0]),), node.pos)
        if n == "ROUND":
            if len(a) not in (1, 2):
                raise CalcError("ROUND(значение, знаков_после_запятой)", node.pos)
            digits = a[1] if len(a) == 2 else Num(Decimal(0))
            if not isinstance(digits, Num) or digits.value != digits.value.to_integral_value() or not (0 <= digits.value <= 6):
                raise CalcError("ROUND: число знаков — целое от 0 до 6", getattr(digits, "pos", node.pos))
            return Call(n, (rec(a[0]), digits), node.pos)
        if n in ("MIN", "MAX"):
            if len(a) < 2 or len(a) > 10:
                raise CalcError(f"{n} принимает от 2 до 10 значений: {n}([a], [b])", node.pos)
            return Call(n, tuple(rec(x) for x in a), node.pos)
        if len(a) != 3 or not isinstance(a[0], Cmp):                       # IF
            raise CalcError("IF(условие, значение_если_да, значение_если_нет); условие — сравнение: [a] > 0", node.pos)
        c = a[0]
        return Call(n, (Cmp(c.op, rec(c.l), rec(c.r), c.pos), rec(a[1]), rec(a[2])), node.pos)

    def row(node):
        """Построчное выражение: числа, числовые поля, арифметика, скалярные функции."""
        if isinstance(node, Num):
            return node
        if isinstance(node, Field):
            return num_field(node)
        if isinstance(node, Neg):
            return Neg(row(node.x), node.pos)
        if isinstance(node, Bin):
            return Bin(node.op, row(node.l), row(node.r), node.pos)
        if isinstance(node, Call) and node.name in SCALAR_FUNCS:
            return scalar(node, row)
        if isinstance(node, Str):
            raise CalcError("Текст допустим только как критерий в SUMIF/SUMIFS/COUNTIFS", node.pos)
        if isinstance(node, Cmp):
            raise CalcError("Сравнение допустимо только первым аргументом IF", node.pos)
        raise CalcError("Внутри суммируемого выражения нельзя использовать SUM/COUNT и {расчётные поля}", getattr(node, "pos", None))

    def agg(node):
        nonlocal has_agg
        if isinstance(node, Num):
            return node
        if isinstance(node, Str):
            raise CalcError("Текст допустим только как критерий в SUMIF/SUMIFS/COUNTIFS", node.pos)
        if isinstance(node, Cmp):
            raise CalcError("Сравнение допустимо только первым аргументом IF", node.pos)
        if isinstance(node, Field):
            return num_field(node)                    # «голый» столбец = сумма столбца
        if isinstance(node, Calc):
            has_agg = True
            if node.code == self_code:
                raise CalcError("Поле не может ссылаться на само себя", node.pos)
            if known_calcs is not None and node.code not in known_calcs:
                raise CalcError(f"Расчётного поля {{{node.code}}} нет в этом отчёте (или оно отключено)", node.pos)
            res.calcs.add(node.code)
            return node
        if isinstance(node, Neg):
            return Neg(agg(node.x), node.pos)
        if isinstance(node, Bin):
            return Bin(node.op, agg(node.l), agg(node.r), node.pos)
        if isinstance(node, Call):
            a, n = node.args, node.name
            if n in SCALAR_FUNCS:
                return scalar(node, agg)
            has_agg = True
            if n == "SUM":
                if len(a) != 1:
                    raise CalcError("SUM принимает одно выражение: SUM([поле] * [поле])", node.pos)
                return Call("SUM", (row(a[0]),), node.pos)
            if n == "SUMIF" and len(a) != 3:
                raise CalcError('SUMIF(сумма, поле_критерия, "критерий") — нужно 3 аргумента', node.pos)
            if n == "SUMIFS" and (len(a) < 3 or len(a) % 2 == 0):
                raise CalcError('SUMIFS(сумма, поле1, "критерий1", поле2, "критерий2", …) — после суммы пары «поле, критерий»', node.pos)
            if n in ("SUMIF", "SUMIFS"):
                return Call(n, (row(a[0]), *criteria(node, a[1:])), node.pos)
            if n == "COUNT":
                nonlocal counts_rows
                if len(a) > 1:
                    raise CalcError("COUNT() — число строк, COUNT([поле]) — строк с заполненным полем", node.pos)
                if a:
                    if not isinstance(a[0], Field):
                        raise CalcError("В COUNT укажите поле в [ ] или оставьте скобки пустыми", node.pos)
                    info = _resolve(a[0].name, a[0].pos, catalog, by_label)
                    res.fields.add(info.key)
                    return Call(n, (Field(info.key, a[0].pos),), node.pos)
                counts_rows = True
                return Call(n, (), node.pos)
            if n == "COUNTIF" and len(a) != 2:
                raise CalcError('COUNTIF([поле], "критерий") — нужно 2 аргумента', node.pos)
            if n == "COUNTIFS" and (len(a) < 2 or len(a) % 2 == 1):
                raise CalcError('COUNTIFS([поле1], "критерий1", [поле2], "критерий2", …) — пары «поле, критерий»', node.pos)
            return Call(n, tuple(criteria(node, a)), node.pos)
        raise CalcError("Неподдерживаемая конструкция", getattr(node, "pos", None))

    bound = agg(ast)
    res.ast, res.mode = bound, ("aggregate" if has_agg else "row")
    if not res.fields and not res.calcs and not counts_rows:
        raise CalcError("В формуле нет ни одного поля данных")
    return res


_CRIT = re.compile(r"^\s*(>=|<=|<>|>|<|=)?\s*(.*?)\s*$", re.S)


def parse_criterion(text: str, info: FieldInfo, pos: int | None = None) -> tuple[str, str | Decimal]:
    """«>0» → ('>', Decimal(0)); «Продажа» → ('=', 'Продажа'). Порядковые сравнения — только для чисел и дат."""
    op, val = _CRIT.match(text).groups()
    op = op or "="
    if op in (">", "<", ">=", "<="):
        if info.type == NUMERIC:
            try:
                return op, Decimal(val.replace(",", "."))
            except InvalidOperation:
                raise CalcError(f"Критерий «{text}»: для числового поля «{info.label}» после {op} нужно число", pos)
        if info.type == DATE:
            return op, val
        raise CalcError(f"Критерий «{text}»: сравнение {op} возможно только для числовых полей и дат, поле «{info.label}» — текстовое", pos)
    if info.type == NUMERIC and val != "":
        try:
            return op, Decimal(val.replace(",", "."))
        except InvalidOperation:
            raise CalcError(f"Критерий «{text}»: поле «{info.label}» числовое, а «{val}» — не число", pos)
    return op, val


def dependencies(ast) -> set[str]:
    out: set[str] = set()

    def walk(n):
        if isinstance(n, Calc):
            out.add(n.code)
        elif isinstance(n, (Neg,)):
            walk(n.x)
        elif isinstance(n, (Bin, Cmp)):
            walk(n.l); walk(n.r)
        elif isinstance(n, Call):
            for a in n.args:
                walk(a)

    walk(ast)
    return out
