"""Units of stored work values, used for arithmetic and for links.

Older claims keep their original schema. The skill definition and its currency or
item-unit claims tell what the number represents. Missing metadata stays unknown.
"""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, NamedTuple, Optional

from . import i18n, quantity
from .ontology import CONFIRMED
from .patterns import later

lists = later("lists")

# Units of results predating the spec's "measure" field. These are declarations
# for individual claims, independent of their labels and of the values entered.
_LEGACY = {
    **dict.fromkeys(("invoice.subtotal", "invoice.discount_amount", "invoice.net", "invoice.tax", "invoice.total",
                      "payroll.net", "expense.covered", "homemove.total", "fuel.cost", "servercost.total",
                      "withholding.withheld", "withholding.net", "overtime.amount", "customs.total",
                      "deposits.net", "capitalgain.gain", "stockprofit.profit", "profit.operating",
                      "severance.amount", "refund.amount", "brokerage.fee", "electricity.charge",
                      "event.total", "pricing.price", "npv.value", "installment.monthly", "weeklyholiday.amount",
                      "ordervalue.value", "ltv.value", "savings.net", "trip.cost"), "KRW"),
    "bmi.index": "kg/m²", "bmi.square": "m²", "bmi.low": "kg", "bmi.high": "kg",
    "traveltime.hours": "hour", "concrete.volume": "m³",
    "invoice.qty": "units", "tiles.count": "units",
    "conversion.rate": "%", "roi.rate": "%", "stockprofit.rate": "%",
    "rentalyield.rate": "%/year", "adresults.roas": "%",
}
_CURRENCIES = {"KRW": ("원", "won"), "USD": ("달러", "USD"), "EUR": ("유로", "EUR"),
               "JPY": ("엔", "JPY"), "CNY": ("위안", "CNY"), "GBP": ("파운드", "GBP")}


class Unit(NamedTuple):
    kind: str
    size: Fraction
    name: str

    def shown(self, value: Any, ko: bool) -> str:
        if self.kind in quantity.MEASURED:
            return quantity.say(value, quantity.Measure(*self), ko, shown=True)
        n = i18n.number(quantity.scalar(value) if isinstance(value, Fraction) else value)
        if self.kind == "money":
            word = _CURRENCIES[self.name][0 if ko else 1]
        elif ko:
            word = {"%/year": "%/년", "%/month": "%/월"}.get(self.name, self.name)
        else:
            word = quantity.ENGLISH.get(self.name, self.name)
        return n if not word else n + ("" if ko or word.startswith("%") else " ") + word


def currency_id(cid: str) -> str:
    head, at, number = cid.partition("@")
    return head.split(".")[0] + ".currency" + at + number


def _declared(word: str) -> Optional[Unit]:
    if word in _CURRENCIES or word.lower() in ("won", "원"):
        return Unit("money", Fraction(1), word if word in _CURRENCIES else "KRW")
    if word == "kg/m²":
        return Unit(word, Fraction(1), word)
    if word == "scalar":
        return Unit("scalar", Fraction(1), "")
    if word in ("%", "%/year", "%/month"):
        # Annual and monthly rates require the convention of the particular work.
        return Unit(word, Fraction(1), word)
    m = quantity.measure(word)
    if m:
        return Unit(*m)
    rows = quantity.UNITS.get(word.lower(), ())
    return Unit(*rows[0]) if len(rows) == 1 and rows[0][0] != quantity.MONEY else None


def _list_word(skill: Any, state: Any, field: str) -> str:
    kind = skill.kind
    m = re.fullmatch(r"([a-z]+)(\d+)", field)
    key = m[1] if m else field
    if m and key == "a":
        y = state.get(f"{skill.name}.y{m[2]}")
        if y is not None:
            return str(y.value) if y.status == CONFIRMED else ""
    if kind in (lists.QUOTE, lists.SPENT, lists.SPLIT, lists.TABLE, lists.listkinds.LEDGER):
        if key in {"a", "u", "s", "sum", "total", "share", "net", "tax", "off", "less", "lesstotal"}:
            return "KRW"
        if key == "q":
            return "units"
    if kind == lists.listkinds.SCORE and key in {"a", "total", "avg"}:
        return "points"
    return ""


def unit(skill: Any, state: Any, cid: str) -> Optional[Unit]:
    head = cid.partition("@")[0]
    item = getattr(skill, "_items", {}).get(cid)
    result = getattr(skill, "work", {}).get(cid, {})
    definition = item if item is not None else result
    word = definition.get("measure") or definition.get("unit") or _LEGACY.get(head, "")
    if not word and head.startswith("list") and hasattr(skill, "kind"):
        word = _list_word(skill, state, head.partition(".")[2])
    if not word and item is not None:
        word = skill._home(cid) or ("%" if cid in skill._percents else "")
    if not word and head.startswith("own.r") and result:
        # A literal-only calculation has no units. A formula using saved inputs
        # needs explicit result metadata before it can be used across work.
        def literal(expr: Any) -> bool:
            return type(expr) in (int, float) or isinstance(expr, list) and all(map(literal, expr)) or (
                isinstance(expr, dict) and all(op in {"sum", "sub", "mul", "div", "min", "max", "pow", "round", "ceil"}
                                              and literal(value) for op, value in expr.items()))

        if literal(result.get("value")):
            word = "scalar"
    got = _declared(word)
    if got is not None and got.kind == "money":
        c = state.get(currency_id(cid))
        if c is not None:
            return _declared(c.value) if c.status == CONFIRMED and c.value in _CURRENCIES else None
    return got


def convert(value: Any, source: Optional[Unit], target: Optional[Unit]) -> Optional[Fraction]:
    if source is None or target is None or source.kind != target.kind or (source.kind == "money" and source.name != target.name):
        return None
    try:
        return Fraction(str(value)) * source.size / target.size
    except ValueError:  # a malformed or non-finite number in an old record
        return None


def refusal(ko: bool) -> str:
    return ("단위가 다르거나 확인되지 않아 계산에 쓸 수 없습니다." if ko
            else "The units differ or are unknown, so these values cannot be used together.")
