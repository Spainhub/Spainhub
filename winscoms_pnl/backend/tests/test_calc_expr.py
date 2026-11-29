"""Язык формул: разбор, проверка типов и ошибки (без БД)."""
import pytest

from app.calc.catalog import STATIC
from app.calc.compile import Ctx, build_query, detect_cycle
from app.calc.expr import CalcError, FieldInfo, analyze, dependencies, parse

WB = STATIC["wildberries"]
OZ = STATIC["ozon"]


def err(expr, catalog=WB, **kw) -> str:
    with pytest.raises(CalcError) as e:
        analyze(expr, catalog, **kw)
    return e.value.message


def test_row_mode_for_plain_arithmetic_and_aggregate_mode_for_functions():
    a = analyze("[retailPriceWithDisc] * [quantity]", WB)
    assert a.mode == "row" and a.fields == {"retailPriceWithDisc", "quantity"}
    b = analyze('SUMIFS([forPay], [docTypeName], "Продажа") - [deliveryService]', WB)
    assert b.mode == "aggregate" and b.fields == {"forPay", "docTypeName", "deliveryService"}
    c = analyze("{revenue} / {units}", WB, known_calcs={"revenue", "units"})
    assert c.mode == "aggregate" and c.calcs == {"revenue", "units"}


def test_ozon_fields_by_key_or_label_and_nested_paths():
    a = analyze("[delivery_commission.amount] - [return_commission.amount]", OZ)
    assert a.fields == {"delivery_commission.amount", "return_commission.amount"}
    b = analyze("[Доставка: Сумма] - [Возврат: Сумма]", OZ)                       # подпись вместо ключа
    assert b.fields == a.fields


def test_errors_are_clear_and_positional():
    assert "нет в данных" in err("[nope] * 2")
    assert "не числовое" in err("[title] * 2")
    assert "Неизвестная функция" in err("EVAL([quantity])")
    assert "Недопустимый символ" in err("[quantity] ; 1")
    assert "Не закрыта" in err("[quantity")
    assert "пуста" in err("   ")
    assert "нет ни одного поля" in err("1 + 2")
    assert "SUMIFS" in err("SUMIFS([forPay], [docTypeName])")
    assert "критерий" in err("SUMIF([forPay], [docTypeName], [quantity])").lower()
    assert "только для числовых" in err('SUMIF([forPay], [docTypeName], ">a")')
    assert "само себя" in err("{x} + 1", known_calcs={"x"}, self_code="x")
    assert "нет в этом отчёте" in err("{y} + 1", known_calcs=set())
    assert "Внутри суммируемого" in err("SUM(SUM([forPay]))")
    e = None
    try:
        analyze("[quantity] +", WB)
    except CalcError as x:
        e = x
    assert e and e.pos is not None


def test_safety_no_code_execution_and_limits():
    for bad in ("__import__('os')", "[quantity].__class__", "open('x')", "[quantity]**2", "lambda: 1", "[quantity]; DROP TABLE users"):
        with pytest.raises(CalcError):
            analyze(bad, WB)
    with pytest.raises(CalcError):
        parse("(" * 100 + "1" + ")" * 100)
    with pytest.raises(CalcError):
        parse("1+" * 1500 + "1")


def test_compiled_sql_binds_everything_user_supplied():
    evil = 'x\'); DROP TABLE users; --'
    a = analyze(f'SUMIF([forPay], [docTypeName], "{evil}")', WB)
    ctx = Ctx(WB, {})
    sql = build_query(ctx, [("f", a.ast, a.mode, [])], granularity="month", with_account=False)
    assert "DROP" not in sql and evil in ctx.params.values()


def test_cycle_detection_and_dependencies():
    assert detect_cycle("a", {"a": {"b"}, "b": {"a"}}) == ["a", "b", "a"]
    assert detect_cycle("a", {"a": {"b"}, "b": set()}) is None
    assert dependencies(parse("{a} + SUM([quantity]) / {b}")) == {"a", "b"}


def test_extended_functions_parse_and_compile():
    for ok in ("IF([quantity] > 0, [forPay], 0)", "ABS([forPay])", "ROUND([forPay] * 0.22, 2)", "MAX(SUM([forPay]), 0)", "MIN({a}, 100)",
               'COUNTIFS([docTypeName], "Продажа", [quantity], ">0")', 'COUNTIF([docTypeName], "Продажа")', "COUNT()", "COUNT([nmId])",
               "IF(SUM([forPay]) >= 1000, SUM([forPay]) * 0.1, 0)", "SUMIFS(ABS([forPay]), [docTypeName], \"Продажа\")"):
        a = analyze(ok, WB, known_calcs={"a"})
        build_query(Ctx(WB, {"a": (analyze("[quantity]", WB).ast, "row", [])}), [("x", a.ast, a.mode, [])], granularity="total", with_account=False)
    assert analyze("IF([quantity] > 0, [forPay], 0)", WB).mode == "row"            # скалярные функции не делают формулу «по итогам»
    assert analyze("ROUND(SUM([forPay]) / COUNT(), 2)", WB).mode == "aggregate"


def test_extended_function_errors():
    assert "сравнение" in err("IF([quantity], 1, 0)")
    assert "от 2 до 10" in err("MIN([quantity])")
    assert "от 0 до 6" in err("ROUND([forPay], 9)")
    assert "ABS принимает" in err("ABS([a], [b])".replace("[a]", "[quantity]").replace("[b]", "[forPay]"))
    assert "Сравнение допустимо только" in err("[quantity] > 1")
    assert "COUNTIFS" in err('COUNTIFS([docTypeName])')
    assert "пары" in err('COUNTIFS([docTypeName], "Продажа", [quantity])')
    assert "COUNT" in err("COUNT([quantity], [forPay])")


def test_decimal_point_only_comma_separates_arguments():
    a = analyze("IF(SUM([forPay]) >= 1000,1,0)", WB)
    assert a.mode == "aggregate"
    assert analyze("[forPay] * 0.22", WB).mode == "row"
