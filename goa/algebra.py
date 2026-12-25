"""Equations in one unknown, up to the second degree: "2x + 5 = 17", "x^2 - 5x + 6 = 0".

`goa.arith` reads both sides, with its limits on length, depth and size, and what it read is folded into coefficients.
Roots are exact fractions where there are any, and rounded, and said to be, where there are none."""
from __future__ import annotations

import math
import re
from fractions import Fraction
from typing import Any, List, Optional, Tuple

from . import arith
from .calculator import Answer, _full, _n, _re

MAX_DEGREE = 4      # while folding; what is left has to be of the second degree or less
_SIDE = r"[\d.,\s+\-−*×/÷^²()a-z]{1,120}"
_TAIL = (r"(?:을|를|의)?\s*(?:(?:방정식(?:을|를)?|식(?:을|를)?)\s*)?(?:(?:이면|면|이라면|일 ?때|에서)\s*,?\s*)?(?:(?<![\da-z)])[a-z]\s*(?=[의값해근은는이가을를])(?:의\s*)?(?:값|해|근)?\s*(?:은|는|이|가|을|를)?\s*)?"
         r"(?:(?:해|근|답|값)(?:은|는|이|가|을|를)?\s*)?(?:(?:좀\s*)?(?:풀어|풀이|구해|계산해|알려|얼마|몇|뭐|무엇)[가-힣 ]{0,10})?")
_TOO_HARD = Answer("미지수가 하나이고 분모나 지수에 없는 이차 이하의 방정식만 풀 수 있습니다.",
                   "I can only solve equations in one unknown, up to the second degree, with the unknown in no denominator or exponent.")


class _Hard(Exception):
    pass


def _fold(e: Any) -> List[Fraction]:
    """The coefficients of an expression in the unknown, the constant first."""
    if not isinstance(e, dict):
        return [arith.exact(e)]
    (op, args), = e.items()
    if op == "ref":
        return [Fraction(0), Fraction(1)]
    if op not in ("sum", "sub", "mul", "div", "power"):
        raise _Hard
    a, b = _fold(args[0]), _fold(args[1])
    if op in ("sum", "sub"):
        size, sign = max(len(a), len(b)), 1 if op == "sum" else -1
        out = [(a[i] if i < len(a) else 0) + sign * (b[i] if i < len(b) else 0) for i in range(size)]
    elif op == "mul":
        out = _times(a, b)
    elif len(b) > 1:
        raise _Hard
    elif op == "div":
        out = [x / b[0] for x in a]
    elif len(a) == 1:
        out = [arith.power(a[0], b[0])]
    elif b[0].denominator != 1 or not 0 <= b[0] <= MAX_DEGREE:
        raise _Hard
    else:
        out = [Fraction(1)]
        for _ in range(int(b[0])):
            out = _times(out, a)
    while len(out) > 1 and out[-1] == 0:
        out.pop()
    return out


def _times(a: List[Fraction], b: List[Fraction]) -> List[Fraction]:
    if len(a) + len(b) - 2 > MAX_DEGREE:
        raise _Hard
    out = [Fraction(0)] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[i + j] += x * y
    return out


def root(x: Fraction) -> Optional[Fraction]:
    """The square root of `x` when it is a fraction."""
    a, b = math.isqrt(x.numerator), math.isqrt(x.denominator)
    return Fraction(a, b) if a * a == x.numerator and b * b == x.denominator else None


def quadratic(a: Fraction, b: Fraction, c: Fraction) -> Tuple[List[Fraction], bool]:
    """The real roots of ax² + bx + c = 0, the smaller first, and whether they are exact."""
    under = b * b - 4 * a * c
    if under < 0:
        return [], True
    exact = root(under)
    wide = exact if exact is not None else Fraction(math.sqrt(under))
    return sorted({(-b - wide) / (2 * a), (-b + wide) / (2 * a)}), exact is not None


def said(x: Fraction, exact: bool = True) -> str:
    """A root as an answer writes it: "7", "7/3", "1.6180"."""
    if not exact:
        return _n(Fraction(round(x, 4)))
    whole = Fraction(str(arith.tidy(x))) == x
    return _n(x) if whole else f"{x.numerator}/{x.denominator}"


def equation(t: str) -> Optional[Answer]:
    m = _full(rf"(?:(?:please |can you )?(?:solve|find [a-z](?: if| when| in)?|what is [a-z] (?:if|when)|what is the solution (?:to|of))\s*(?:the equation\s*)?(?:for [a-z]\s*:?\s*)?|(?:다음 )?(?:방정식|이차방정식|일차방정식)\s*)?"
              rf"({_SIDE}?)=({_SIDE}?)\s*(?:,?\s*(?:for|find|what is|solve for) [a-z]|{_TAIL})", t)
    if not m or not _re(r"\d").search(m.group(1) + m.group(2)):
        return None
    sides = [s.strip(" ,.") for s in m.groups()]
    letters = set(_re(r"[a-z]").findall("".join(sides)))
    if len(letters) != 1 or _re(r"[a-z]{2}").search("".join(sides)) or any(_re(r"[a-z]").fullmatch(s) for s in sides) and _re(r"\d[\d,.]*").fullmatch(sides[0] if _re(r"[a-z]").fullmatch(sides[1]) else sides[1]):
        return None  # "x = 3" gives a value, and asks for none
    x = letters.pop()
    try:
        trees = []
        for side in sides:
            side = side.replace("²", "^2").replace("−", "-")
            side = _re(r"(?<=[\d)a-z])\s*(?=[a-z(])").sub("*", side)       # 2x, 3(x + 1), x(x - 2)
            trees.append(arith.parse(side, lambda name: {"ref": name}))
        co = _fold({"sub": trees})
    except _Hard:
        return _TOO_HARD
    except arith.ParseError as e:
        return None if e.args and e.args[0] == "syntax" else _TOO_HARD
    if len(co) > 3:
        return _TOO_HARD
    if len(co) == 1:
        return Answer(f"{x}에 어떤 수를 넣어도 맞는 식입니다.", f"It holds for every {x}.") if co[0] == 0 else Answer("해가 없습니다.", "It has no solution.")
    if len(co) == 2:
        value = said(-co[0] / co[1])
        return Answer(f"{x} = {value}입니다.", f"{x} = {value}.")
    roots, exact = quadratic(co[2], co[1], co[0])
    if not roots:
        return Answer("실수 해가 없습니다.", "It has no real solution.")
    about_ko, about_en = ("", "") if exact else ("약 ", "about ")
    values = [said(r, exact) for r in roots]
    if len(values) == 1:
        return Answer(f"{x} = {values[0]}입니다(중근).", f"{x} = {values[0]}, a double root.")
    return Answer(f"{x} = {about_ko}{values[0]} 또는 {x} = {about_ko}{values[1]}입니다.", f"{x} = {about_en}{values[0]} or {x} = {about_en}{values[1]}.")


def two_numbers(t: str) -> Optional[Answer]:
    """"합이 10이고 차가 4인 두 수는?", also with a product."""
    num = r"(-?\d{1,12}(?:\.\d{1,6})?)"
    m = _full(rf"(?:두 수의 )?합이\s*{num}\s*(?:이고|이며|,)?\s*(차|곱)(?:이|가)\s*{num}\s*(?:인|이면|일 ?때)\s*(?:두 )?(?:수|숫자|자연수|정수)(?:는|를|은)?\s*[가-힣 ]{{0,12}}", t)
    if m:
        total, kind, other = m.groups()
    else:
        m = _full(rf"(?:what (?:are )?(?:the )?|find (?:the )?|which )?two numbers (?:that |which |whose |with )?(?:a |the )?(?:add up to|sum to|sum (?:of|is)?) ?{num},? and (?:a |the |whose |have a )?(differ(?:ence)?|product|multiply)(?: by| of| is| to)? {num}", t)
        if not m:
            return None
        total, kind, other = m.groups()
    s, d = Fraction(total), Fraction(other)
    if kind in ("차", "differ", "difference"):
        roots, exact = [(s - abs(d)) / 2, (s + abs(d)) / 2], True
    else:
        roots, exact = quadratic(Fraction(1), -s, d)
    if not roots:
        return Answer("그런 두 실수는 없습니다.", "There are no two such real numbers.")
    low, high = said(roots[0], exact), said(roots[-1], exact)
    return Answer(f"{'' if exact else '약 '}{high}, {low}입니다.", f"They are {'' if exact else 'about '}{high} and {low}.")


__all__ = ["equation", "quadratic", "root", "said", "two_numbers"]
