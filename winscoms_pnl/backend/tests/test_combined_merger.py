"""Пересчёт процентов и отношений над итогами нескольких маркетплейсов (без БД)."""
from types import SimpleNamespace as NS

from app.services.combined import Merger


def mk(expr_wb, expr_oz, otype="percent", decimals=None):
    defs = {"wildberries": {"m": NS(expression=expr_wb)}, "ozon": {"m": NS(expression=expr_oz)}}
    meta = {c: {"decimals": decimals if c == "m" else None, "output_type": otype if c == "m" else "currency"} for c in ("m", "rev", "profit")}
    return Merger(defs, meta), meta


def per(rev_wb, rev_oz, pr_wb, pr_oz):
    return {"wildberries": {"rev": rev_wb, "profit": pr_wb, "m": "x"}, "ozon": {"rev": rev_oz, "profit": pr_oz, "m": "x"}}


def test_ratio_is_recomputed_not_averaged_and_sums_are_added():
    m, meta = mk("{profit} / {rev} * 100", "{profit} / {rev} * 100")
    p = per("100.00", "300.00", "50.00", "30.00")
    assert m.value(p, "m", meta["m"]) == "20.00"                       # (50+30)/(100+300), а не среднее 50 % и 10 %
    assert m.value(p, "rev", meta["rev"]) == "400.00" and m.value(p, "profit", meta["profit"]) == "80.00"


def test_function_division_by_zero_and_missing_values():
    m, meta = mk("ROUND({profit} / {rev} * 100, 1)", "ROUND({profit} / {rev} * 100, 1)", decimals=1)
    assert m.value(per("0", "0", "5", "5"), "m", meta["m"]) is None   # деление на ноль — «—», как NULLIF в SQL
    assert m.value(per("100", None, "50", None), "m", meta["m"]) == "50.0"
    m2, meta2 = mk("IF({rev} > 0, {profit} / {rev}, 0 - 1)", "IF({rev} > 0, {profit} / {rev}, 0 - 1)", otype="number")
    assert m2.value(per("10", "10", "5", "5"), "m", meta2["m"]) == "0.50"


def test_different_or_aggregate_formulas_give_no_total_but_one_marketplace_is_direct():
    m, meta = mk("{profit} / {rev} * 100", "{profit} / {rev}")
    assert m.value(per("1", "1", "1", "1"), "m", meta["m"]) is None   # формулы различаются — честно «—»
    agg, meta = mk("SUM([forPay]) / 2", "SUM([forPay]) / 2")
    assert agg.value(per("1", "1", "1", "1"), "m", meta["m"]) is None
    assert agg.value({"wildberries": {"m": "42.5"}}, "m", meta["m"]) == "42.5"   # один маркетплейс в выборке — его значение как есть
