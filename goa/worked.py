"""Results a model gives a formula for: GOA works them out, and works them out again when a value they stand on changes.

A claim may carry `formula`, written with claim ids: "trip.people * trip.meal". Only `goa.arith` computes it, exactly and
with its limits on length, depth and size; nothing is run as code. "20명", "15,000원" and "1만 5천원" count as their
number, and "10%" as its hundredth."""
from __future__ import annotations

import re
from dataclasses import replace
from fractions import Fraction
from typing import Any, List, Optional, Sequence, Tuple

from . import arith, i18n, log
from .ontology import CONFIRMED, INVALID, Claim, State, same_value

_log = log.get("worked")

_WHY = {"syntax": "it is no expression of claim ids, numbers, + - * / ^, brackets, round, ceil, floor, min, max, abs or sqrt",
        "long": "it is too long", "deep": "it has too many brackets inside each other", "big": "its result is too large",
        "root": "it takes a root of a negative number"}


class Unworked(ValueError):
    """A formula that gives no value. The message is an English reason a model can act on."""


def number(value: Any) -> Optional[Fraction]:
    """The one number a claim value holds, or None: a day, a range and a sentence hold none that can be counted with."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(repr(value)) if value == value and abs(value) != float("inf") else None
    text = str(value).strip().lower()
    if not text or len(text) > 60:
        return None
    from .specskill import _tokens

    found = _tokens(text)
    if len(found) != 1 or found[0].value is None or abs(found[0].value) > arith.MAX_NUMBER:
        return None
    left, right = text[:found[0].start], text[found[0].end:]
    if re.search(r"\d", left + right) or len(left) + len(right) > 24:
        return None
    n = Fraction(repr(found[0].value)) if isinstance(found[0].value, float) else Fraction(found[0].value)
    return n / 100 if re.match(r"\s?(?:%|퍼센트|percent)", right) else n


def names(formula: str) -> List[str]:
    """The claim ids `formula` stands on. Unworked when it cannot be read."""
    out: List[str] = []

    def seen(name: str) -> Any:
        if name not in out:
            out.append(name)
        return {"ref": name}

    try:
        arith.parse(formula, seen)
    except (arith.ParseError, RecursionError, ZeroDivisionError, OverflowError) as e:
        raise Unworked(_WHY.get(getattr(e, "reason", ""), _WHY["big"])) from None
    return out


def compute(formula: str, state: State) -> Any:
    """The value of `formula` on the claims of `state`, an int when it is whole. Unworked says why there is none."""
    def held(name: str) -> Any:
        c = state.get(name)
        if c is None:
            raise Unworked(f"`{name}` is no claim")
        if c.status != CONFIRMED:
            raise Unworked(f"`{name}` is not settled")
        got = number(c.value)
        if got is None:
            raise Unworked(f"the value of `{name}` is not one number")
        return arith.tidy(got) if got.denominator == 1 else got

    try:
        out = arith.exact(_whole(arith.parse(formula, lambda n: {"at": held(n)})))
    except ZeroDivisionError:
        raise Unworked("it divides by zero") from None
    except (arith.ParseError, RecursionError, OverflowError) as e:
        raise Unworked(_WHY.get(getattr(e, "reason", ""), _WHY["big"])) from None
    if abs(out) > arith.MAX_NUMBER:
        raise Unworked(_WHY["big"])
    return arith.tidy(out)


def _whole(e: Any) -> Any:
    """`e` with the values that stood for names in it put in their places."""
    if isinstance(e, dict):
        return e["at"] if "at" in e else {k: _whole(v) for k, v in e.items()}
    return [_whole(x) for x in e] if isinstance(e, list) else e


_STYLE = re.compile(r"\s*(?P<head>[₩$€£¥]?\s?)(?P<num>\d[\d,]*(?:\.\d+)?)(?P<tail>\s?(?:[^\W\d_]{1,6}|%)?)\s*")


def styled(n: Any, like: Any) -> Any:
    """`n` written the way `like` is: "450,000원" beside "300,000원", a plain number beside anything else."""
    m = _STYLE.fullmatch(like) if isinstance(like, str) else None
    if not m or not (m.group("head") + m.group("tail")).strip():
        return n
    tail = m.group("tail")
    if tail.strip() == "%":
        n = arith.tidy(Fraction(repr(n)) * 100) if isinstance(n, float) else n * 100
    elif tail.strip()[:1] in "천만억" or tail.strip().lower() in ("k", "m", "thousand", "million"):
        rest = re.sub(r"^\s?(?:천만|백만|십만|만|천|억|k|m|thousand|million)", "", tail)
        return f"{m.group('head')}{i18n.number(n)}{rest}"
    return f"{m.group('head')}{i18n.number(n)}{tail}"


def redo(state: State, req: str, at: int) -> List[Claim]:
    """The invalid results of `state` that have a formula, worked out again as far as their bases are settled. `state` is
    not changed."""
    todo = [c for c in state if c.formula and c.status == INVALID]
    if not todo:
        return []
    trial, out = State(state), []   # type: State, List[Claim]
    while todo:
        done = []
        for c in todo:
            try:
                value = compute(c.formula, trial)
            except Unworked as e:
                _log.debug("%s waits: %s", c.id, e)
                continue
            new = replace(c, value=styled(value, c.value), status=CONFIRMED, from_=req, at=at, prev=None, alternatives=[])
            trial.put(new)
            out.append(new)
            done.append(c)
        if not done:
            break
        todo = [c for c in todo if c not in done]
    if out:
        _log.info("%s: worked out again without the model: %s", req, [(c.id, c.value) for c in out])
    return out


def follow(state: State, ids: Sequence[str]) -> Tuple[List[str], List[str]]:
    """(results with a formula, other results) that follow the claims `ids`, directly or not."""
    after = [state.get(cid) for cid in state.dependents(ids)]
    live = [c for c in after if c is not None and c.status in (CONFIRMED, INVALID)]
    return [c.id for c in live if c.formula], [c.id for c in live if not c.formula]


def agrees(value: Any, computed: Any) -> bool:
    """Whether the value a model wrote is what its formula gives."""
    n = number(value)
    return same_value(value, computed) or n is not None and abs(n - Fraction(str(computed))) < Fraction(1, 100)


__all__ = ["Unworked", "agrees", "compute", "follow", "names", "number", "redo", "styled"]
