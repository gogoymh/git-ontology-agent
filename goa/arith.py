"""Arithmetic said in a message: "(3 + 4) * 12", "매출 - 원가", "1200 곱하기 35", "max(매출 - 원가, 0)", "원금 * 1.05 ^ 10".

`parse` turns it into the expression shape the specs use ({"sub": [{"ref": "매출"}, 200000]}), which
`specskill.evaluate` computes. It is a parser of its own for + - * / ^, parentheses, %, signs, comparisons and the
functions in FUNCTIONS, with limits on the length, the depth, the size of a number and the size of a power: 9^9^9^9 is
refused before anything is multiplied. Nothing is ever run as code."""
from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

MAX_CHARS = 400
MAX_DEPTH = 20
MAX_TOKENS = 120
MAX_NUMBER = 10 ** 15
MAX_POWER = 10 ** 60       # a power larger than this is refused, from its logarithm and before it is worked out

# What a function is called -> its operation. "만약" is `if(condition, then, else)`.
FUNCTIONS = {"max": "max", "min": "min", "round": "round", "ceil": "ceil", "floor": "floor", "abs": "abs", "sqrt": "sqrt", "if": "if",
             "최댓값": "max", "최대값": "max", "최대": "max", "최솟값": "min", "최소값": "min", "최소": "min", "반올림": "round", "올림": "ceil", "내림": "floor",
             "절댓값": "abs", "절대값": "abs", "제곱근": "sqrt", "루트": "sqrt", "만약": "if"}
_ARITY = {"max": (1, 60), "min": (1, 60), "round": (1, 2), "ceil": (1, 1), "floor": (1, 1), "abs": (1, 1), "sqrt": (1, 1), "if": (3, 3)}
CALL = re.compile(rf"(?<![\w.])({'|'.join(sorted(FUNCTIONS, key=len, reverse=True))})\s*\(", re.IGNORECASE)
_COMPARE = {">=": "gte", "<=": "lte", "≥": "gte", "≤": "lte", "==": "eq", "!=": "ne", "=": "eq", ">": "gt", "<": "lt"}
_SIGN = re.compile(r">=|<=|==|!=|[<>≥≤=]")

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
    """The text is no expression this can read. `reason` is "syntax", "long", "deep", "big" or "root" (of a negative number)."""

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
        call = CALL.match(text, i)
        if call:
            out += [("call", FUNCTIONS[call.group(1).lower()]), ("op", "(")]
            i = call.end()
        elif _SIGN.match(text, i):
            sign = _SIGN.match(text, i).group()  # type: ignore[union-attr]
            out.append(("cmp", _COMPARE[sign]))
            i += len(sign)
        elif text.startswith("**", i) or c == "^":
            out.append(("op", "^"))
            i += 1 if c == "^" else 2
        elif c in _OPS or c in "(),":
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
    toks = _lex(_spaced(spelled(text)))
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
        if kind == "call":
            at += 1
            args = [_plain(whole(depth + 1))]
            while peek() == ",":
                at += 1
                args.append(_plain(whole(depth + 1)))
            low, high = _ARITY[value]
            if peek() != ")" or not low <= len(args) <= high:
                raise ParseError("syntax")
            at += 1
            if value == "round" and len(args) == 2:
                if type(args[1]) is not int or not -15 <= args[1] <= 10:
                    raise ParseError("syntax")
                return {"round": args}
            return {value: args if value in ("max", "min", "if") else args[0]}
        if kind == "cmp":
            raise ParseError("syntax")
        if value in "+-":
            inner = power(depth + 1)
            if value == "+":
                return inner
            if isinstance(inner, Pct):
                return Pct(-inner.value)
            return -inner if isinstance(inner, (int, float)) else {"mul": [inner, -1]}
        if value == "(":
            inner = whole(depth + 1)
            if peek() != ")":
                raise ParseError("syntax")
            at += 1
            return inner
        raise ParseError("syntax")

    def power(depth: int) -> Any:
        """"2 ^ 3 ^ 2" is 2 ^ 9, and "-2 ^ 2" is -4."""
        nonlocal at
        left = factor(depth)
        if peek() != "^":
            return left
        at += 1
        return _fits({"power": [_plain(left), _plain(power(depth + 1))]})

    def product(depth: int) -> Any:
        nonlocal at
        left = power(depth)
        while peek() in ("*", "/"):
            op = "mul" if peek() == "*" else "div"
            at += 1
            left = {op: [_plain(left), _plain(power(depth))]}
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

    def whole(depth: int) -> Any:
        nonlocal at
        left = total(depth)
        if at < len(toks) and toks[at][0] == "cmp":
            op = toks[at][1]
            at += 1
            return {op: [_plain(left), _plain(total(depth))]}
        return left

    out = _plain(whole(0))
    if at != len(toks):
        raise ParseError("syntax")
    return out


def _spaced(text: str) -> str:
    """`text` with "max(100,200)" written "max(100, 200)": inside such a call a comma is no part of a number."""
    out, last = [], 0
    for m in re.finditer(r"(?<![\w.])(?:max|min|if|최댓값|최대값|최대|최솟값|최소값|최소|만약)\s*\(([^()]*)\)", text, re.IGNORECASE):
        if ", " not in m.group(1):
            out += [text[last:m.start(1)], m.group(1).replace(",", ", ")]
            last = m.end(1)
    return "".join(out) + text[last:]


def _constant(e: Any) -> bool:
    if isinstance(e, dict):
        return "ref" not in e and all(_constant(x) for x in e.values())
    return all(_constant(x) for x in e) if isinstance(e, (list, tuple)) else True


def _fits(e: Any) -> Any:
    """`e`, a power, once it is sure that it is not too large where it can be told already."""
    if _constant(e):
        try:
            exact(e)
        except ZeroDivisionError:
            pass
    return e


def power(a: Fraction, b: Fraction) -> Fraction:
    """`a` to the `b`. ParseError "big" for one past MAX_POWER, "root" for a fractional power of a negative number."""
    if a == 0 and b < 0:
        raise ZeroDivisionError
    if a in (0, 1) or b == 0:
        return Fraction(1) if b == 0 or a == 1 else Fraction(0)
    size = abs(b) * abs(Fraction(math.log10(abs(a.numerator)) - math.log10(a.denominator)))
    if size > math.log10(MAX_POWER) or b.denominator == 1 and abs(b) > 10 ** 6:
        if a in (-1,):
            return Fraction(1 if b % 2 == 0 else -1)
        raise ParseError("big")
    if b.denominator == 1 and abs(b) * max(a.numerator.bit_length(), a.denominator.bit_length()) < 20000:
        return a ** int(b)
    if a < 0 and b.denominator != 1:
        raise ParseError("root")
    return Fraction(repr(float(a) ** float(b)))


def is_sum(e: Any) -> bool:
    """Whether `e` computes something, and is not one number or one name."""
    return isinstance(e, dict) and "ref" not in e


def exact(e: Any) -> Fraction:
    """The value of an expression without names. ZeroDivisionError when it divides by zero."""
    if not isinstance(e, dict):
        return Fraction(repr(e)) if isinstance(e, float) else Fraction(e)
    (op, args), = e.items()
    if op == "if":
        return exact(args[1]) if exact(args[0]) else exact(args[2])
    vals = [exact(x) for x in args] if isinstance(args, list) else [exact(args)]
    a, b = (vals + [Fraction(0)])[:2]
    if op in ("max", "min"):
        return max(vals) if op == "max" else min(vals)
    if op == "power":
        return power(a, b)
    if op == "sqrt":
        root = Fraction(math.isqrt(a.numerator), math.isqrt(a.denominator)) if a >= 0 else Fraction(0)
        return root if a >= 0 and root * root == a else power(a, Fraction(1, 2))
    if op in _UNARY:
        return _UNARY[op](a)
    if op == "round":
        scale = Fraction(10) ** int(b)
        return Fraction(math.floor(abs(a) * scale + Fraction(1, 2))) / scale * (-1 if a < 0 else 1)
    if op in _TESTS:
        return Fraction(_TESTS[op](a, b))
    return a * b if op == "mul" else a + b if op == "sum" else a - b if op == "sub" else a / b


_UNARY: Any = {"abs": abs, "ceil": lambda a: Fraction(math.ceil(a)), "floor": lambda a: Fraction(math.floor(a))}
_TESTS: Any = {"gt": lambda a, b: a > b, "lt": lambda a, b: a < b, "gte": lambda a, b: a >= b, "lte": lambda a, b: a <= b, "eq": lambda a, b: a == b, "ne": lambda a, b: a != b}


def tidy(x: Fraction) -> Any:
    """A Fraction as an answer holds it: an int when it is whole, else a float of at most ten decimals."""
    if x.denominator == 1:
        return int(x)
    y = round(float(x), 10)
    return int(y) if y.is_integer() else y
