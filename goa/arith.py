"""Arithmetic said in a message: "(3 + 4) * 12", "매출 - 원가", "1200 곱하기 35".

`parse` turns it into the expression shape the specs use ({"sub": [{"ref": "매출"}, 200000]}), which
`specskill.evaluate` computes. It is a parser of its own for + - * /, parentheses, % and signs, with limits on the
length, the depth and the size of a number. Nothing is ever run as code."""
from __future__ import annotations

import re
from decimal import Decimal
from fractions import Fraction
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

MAX_CHARS = 400
MAX_DEPTH = 20
MAX_TOKENS = 120
MAX_NUMBER = 10 ** 15

SCALE = {"천": 10 ** 3, "만": 10 ** 4, "십만": 10 ** 5, "백만": 10 ** 6, "천만": 10 ** 7, "억": 10 ** 8, "k": 10 ** 3, "m": 10 ** 6,
         "thousand": 10 ** 3, "million": 10 ** 6}
# One amount: "15,000", "2.5", "3천만", "1억 5천만".
_ONE = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,40}(?:\.\d{1,20})?"
_SCALED = r"\s?(?:천만|백만|십만|만|천|억)|(?:k|m)(?![a-z])|\s(?:thousand|million)\b"
AMOUNT = rf"(?:{_ONE})(?:{_SCALED})?(?:\s?(?:{_ONE})(?:\s?(?:천만|백만|십만|만|천)))*"
_AMOUNT = re.compile(AMOUNT, re.IGNORECASE)
_PIECE = re.compile(rf"({_ONE})(?:\s?(천만|백만|십만|만|천|억|k|m|thousand|million))?", re.IGNORECASE)
# What an amount may be counted in; it changes nothing about the sum.
COUNTS = r"(?:원|won\b|krw\b|개월|개|명|건|대|편|회|시간|인분|장|권|잔|병|units?\b|people\b|persons?\b|달러|dollars?\b|usd\b)"
_PERCENT = re.compile(r"\s?(?:%|퍼센트|프로(?![가-힣])|percent\b)", re.IGNORECASE)
_WORDS = ((re.compile(r"\s*(?:곱하기|\btimes\b|\bmultiplied by\b)\s*", re.I), " * "), (re.compile(r"\s*(?:더하기|\bplus\b)\s*", re.I), " + "),
          (re.compile(r"\s*(?:빼기|\bminus\b)\s*", re.I), " - "), (re.compile(r"\s*(?:나누기|\bdivided by\b|\bover\b)\s*", re.I), " / "))
_NAME = re.compile(r"[^\W\d_][\w.]*(?:[ ]+[^\W_][\w.]*)*")
_OPS = {"+": "+", "-": "-", "−": "-", "–": "-", "*": "*", "×": "*", "✕": "*", "/": "/", "÷": "/"}


class ParseError(ValueError):
    """The text is no expression this can read. `reason` is "syntax", "long", "deep" or "big"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Pct(NamedTuple):
    """A percentage written in an expression: a part of what stands before it after + or -, else a hundredth."""
    value: Any


def amount(text: str) -> Any:
    """The number an AMOUNT writes, an int when it is whole."""
    total = Decimal(0)
    for m in _PIECE.finditer(text):
        total += Decimal(m.group(1).replace(",", "")) * SCALE.get((m.group(2) or "").lower(), 1)
    if abs(total) > MAX_NUMBER:
        raise ParseError("big")
    return int(total) if total == total.to_integral_value() else float(total)


def spelled(text: str) -> str:
    """`text` with the words for the four operations as signs."""
    for pat, sign in _WORDS:
        text = pat.sub(sign, text)
    return re.sub(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])", " * ", text)


def _lex(text: str) -> List[Tuple[str, Any]]:
    out: List[Tuple[str, Any]] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c.isspace() or c in "₩$":
            i += 1
            continue
        if c in _OPS or c in "()":
            out.append(("op", _OPS.get(c, c)))
            i += 1
        elif c.isdigit():
            m = _AMOUNT.match(text, i)
            value, i = amount(m.group()), m.end()
            pct = _PERCENT.match(text, i)
            if pct:
                out.append(("num", Pct(value)))
                i = pct.end()
            else:
                out.append(("num", value))
                unit = re.compile(r"\s?" + COUNTS, re.I).match(text, i)
                i = unit.end() if unit else i
            if re.match(r"[\w.]", text[i:i + 1]):
                raise ParseError("syntax")
        else:
            m = _NAME.match(text, i)
            if not m:
                raise ParseError("syntax")
            out.append(("name", " ".join(m.group().split())))
            i = m.end()
        if len(out) > MAX_TOKENS:
            raise ParseError("long")
    return out


def _plain(x: Any) -> Any:
    if not isinstance(x, Pct):
        return x
    return {"div": [x.value, 100]} if isinstance(x.value, dict) else float(Decimal(repr(x.value)) / 100)


def parse(text: str, name: Optional[Callable[[str], Any]] = None) -> Any:
    """The expression `text` writes. `name` gives the expression of a name in it; without it a name is an error."""
    if len(text) > MAX_CHARS:
        raise ParseError("long")
    toks = _lex(spelled(text))
    at = 0

    def peek() -> Any:
        return toks[at][1] if at < len(toks) and toks[at][0] == "op" else None

    def factor(depth: int) -> Any:
        nonlocal at
        if depth > MAX_DEPTH:
            raise ParseError("deep")
        if at >= len(toks):
            raise ParseError("syntax")
        kind, value = toks[at]
        at += 1
        if kind == "num":
            return value
        if kind == "name":
            if name is None:
                raise ParseError("syntax")
            return name(value)
        if value in "+-":
            inner = factor(depth + 1)
            if value == "+":
                return inner
            if isinstance(inner, Pct):
                return Pct(-inner.value)
            return -inner if isinstance(inner, (int, float)) else {"mul": [inner, -1]}
        if value == "(":
            inner = total(depth + 1)
            if peek() != ")":
                raise ParseError("syntax")
            at += 1
            return inner
        raise ParseError("syntax")

    def product(depth: int) -> Any:
        nonlocal at
        left = factor(depth)
        while peek() in ("*", "/"):
            op = "mul" if peek() == "*" else "div"
            at += 1
            left = {op: [_plain(left), _plain(factor(depth))]}
        return left

    def total(depth: int) -> Any:
        nonlocal at
        left = product(depth)
        while peek() in ("+", "-"):
            op = "sum" if peek() == "+" else "sub"
            at += 1
            right = product(depth)
            if isinstance(right, Pct) and not isinstance(left, Pct):  # "1000 + 10%": a tenth of the thousand
                right = {"mul": [_plain(left), _plain(right)]}
            left = {op: [_plain(left), _plain(right)]}
        return left

    out = _plain(total(0))
    if at != len(toks):
        raise ParseError("syntax")
    return out


def is_sum(e: Any) -> bool:
    """Whether `e` computes something, and is not one number or one name."""
    return isinstance(e, dict) and "ref" not in e


def exact(e: Any) -> Fraction:
    """The value of an expression without names. ZeroDivisionError when it divides by zero."""
    if not isinstance(e, dict):
        return Fraction(repr(e)) if isinstance(e, float) else Fraction(e)
    (op, args), = e.items()
    vals = [exact(x) for x in args]
    a, b = vals
    return a * b if op == "mul" else a + b if op == "sum" else a - b if op == "sub" else a / b


def tidy(x: Fraction) -> Any:
    """A Fraction as an answer holds it: an int when it is whole, else a float of at most ten decimals."""
    if x.denominator == 1:
        return int(x)
    y = round(float(x), 10)
    return int(y) if y.is_integer() else y
