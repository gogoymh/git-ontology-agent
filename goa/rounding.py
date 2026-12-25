"""Rounding to a place: "단가를 천원 단위로 반올림해줘", "합계를 만원 단위로 내림하면?", "Round the total down to the nearest thousand".

"천원 단위" is a place, never an amount. Rounding a condition that is stored is a correction of it; a result is worked out from
the conditions, so what it would be rounded is only told and nothing is stored."""
from __future__ import annotations

import re
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Tuple

from . import i18n, inquiry, log, notes, settled
from .ontology import CONFIRMED, DECISION, Claim
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("rounding")

_WORD = {"십": 10, "백": 100, "천": 1000, "만": 10 ** 4, "십만": 10 ** 5, "백만": 10 ** 6, "천만": 10 ** 7, "억": 10 ** 8}
_EN = {"ten": 10, "hundred": 100, "thousand": 1000, "ten thousand": 10 ** 4, "hundred thousand": 10 ** 5, "million": 10 ** 6}
_NTH = {"첫": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "1": 1, "2": 2, "3": 3, "one": 1, "two": 2, "three": 3}
_PLACE = lazy(r"(?P<n>\d[\d,]{0,14})?\s?(?P<w>천만|백만|십만|억|만|천|백|십)?\s?(?:원|개|명|점)?\s?(?:단위|자리)(?:까지|에서|로|으로|만)*"
              r"|소수(?:점)?\s?(?:아래\s?)?(?:(?P<d>[1-3첫둘두셋세])\s?(?:째|번째)?\s?자리)?(?P<int>\s?이하)?(?:까지|에서|로|으로|를|는)*|(?P<whole>정수|일의 ?자리|원 ?단위)(?:까지|에서|로|으로)*"
              r"|\b(?:to|at) the nearest (?P<en>hundred thousand|ten thousand|million|thousand|hundred|ten|whole(?: number)?|won|integer|(?P<en_n>\d[\d,]{0,14}))s?\b|\bto (?P<dp>one|two|three|[1-3]) decimals?(?: places?)?")
_UP = lazy(r"(?<!반)올림|올려서|절상|\bround(?:ed|ing)?\b.{0,40}?\bup\b|\bceil")
_DOWN = lazy(r"내림|버림|버리|버려|절사|절하|\bround(?:ed|ing)?\b.{0,40}?\bdown\b|\btruncat|\bfloor\b")
_NEAR = lazy(r"반올림|\bround(?:ed|ing)?\b")
_ASKS = lazy(r"[?？]|얼마|하면\s*$|\bhow much\b|\bwhat\b|\bif\b")


class Read(NamedTuple):
    place: Decimal
    how: str           # "up", "down" or "near"
    at: Tuple[int, int]


def read(t: str) -> Optional[Read]:
    """The place and the direction `t` (lowercased) rounds to; None when it rounds nothing."""
    how = "down" if _DOWN.search(t) else "up" if _UP.search(t) else "near" if _NEAR.search(t) else ""
    m = _PLACE.search(t) if how else None
    if not m:
        return None
    g = m.groupdict()
    if g["d"] or g["dp"]:
        place = Decimal(1).scaleb(-_NTH[g["d"] or g["dp"]])
    elif g["n"] or g["w"]:
        place = Decimal((g["n"] or "1").replace(",", "")) * _WORD.get(g["w"] or "", 1)
    elif g["en_n"]:
        place = Decimal(g["en_n"].replace(",", ""))
    else:
        place = Decimal(_EN.get(g["en"] or "", 1))
    return Read(place, how, m.span()) if 0 < place <= 10 ** 12 else None


def rounded(value: Any, r: Read) -> Any:
    x = Decimal(repr(value)) / r.place
    out = x.to_integral_value({"up": ROUND_CEILING, "down": ROUND_FLOOR, "near": ROUND_HALF_UP}[r.how]) * r.place
    return int(out) if out == out.to_integral_value() else float(out)


def named(t: str, a: "Agent") -> List[Tuple[Any, Any, str]]:
    """(job, its finished state, id) of the numbers `t` names; the total of the one piece of work there is when it names none."""
    out = []
    jobs = [j for j in a._jobs() if j.skill.settled]
    own = [j for j in jobs if j.skill.owns(t)]
    for j in own or jobs:
        state = inquiry._finish(j.skill, j.state.copy())
        said = [s for s in inquiry._spoken(t, j.skill, state) or inquiry._by_keyword(t, j.skill, state) if inquiry._number(state.get(s.cid).value) and state.get(s.cid).status == CONFIRMED]
        out += [(j, state, cid) for cid in dict.fromkeys(s.cid for s in said)]
    return out


def main_result(a: "Agent") -> List[Tuple[Any, Any, str]]:
    """The number the one piece of work there is comes to."""
    jobs = [j for j in a._jobs() if j.skill.settled]
    if len(jobs) != 1:
        return []
    state = inquiry._finish(jobs[0].skill, jobs[0].state.copy())
    ends = [c for c in jobs[0].skill.produces if state.get(c) is not None and state.get(c).status == CONFIRMED and inquiry._number(state.get(c).value)]
    total = [c for c in ends if state.get(c).type == DECISION] or [c for c in ends if inquiry._TOTAL_NAME.search((state.get(c).label or "").lower())] or ends
    return [(jobs[0], state, total[-1])] if total else []


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower()
    r = read(t) if len(t) < 160 else None
    if r is None:
        return None
    left = t[:r.at[0]] + " " + t[r.at[1]:]
    hits = named(left, a) or main_result(a)
    if not hits or any(settled.another(text, j.skill) for j, _, _ in hits):
        return None
    say = inquiry._Words(a.lang)
    job, state, cid = hits[0]
    skill, c = job.skill, state.get(cid)
    new, label = rounded(c.value, r), c.label or cid
    how = say({"up": "올림", "down": "내림", "near": "반올림"}[r.how], {"up": "rounded up", "down": "rounded down", "near": "rounded"}[r.how])
    place = i18n.number(int(r.place)) if r.place >= 1 else str(r.place.normalize())
    _log.info("req.%d rounds %s %s to %s: %s -> %s", n, cid, r.how, r.place, c.value, new)
    if cid in skill.produces or not isinstance(skill, SpecSkill):
        return notes.tell(a, text, n, "sum", say(f"{i18n.josa(label, '을/를')} {place} 단위로 {how}하면 {i18n.number(new)}입니다. 저장된 값은 {say.exact(skill, cid, c.value)} 그대로입니다.",
                                                 f"The {label} {how} to {place} is {i18n.number(new)}. It stays {say.exact(skill, cid, c.value)} as stored."), job.ref)
    claim = Claim(cid, skill._items[cid]["type"], new, "probe", label=label)
    why = skill._outside(cid, new)
    if why:
        return notes.tell(a, text, n, "sum", skill._why(cid, i18n.number(new), *why), job.ref)
    if _ASKS.search(t):
        said = inquiry.suppose(t, job, [claim], [], say)
        return notes.tell(a, text, n, "what-if", said, job.ref) if said else None
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, [claim], text, n, {})
    return a._correct_main(settled.Reading(skill, [claim], []), text, n, bool(a.open_tasks()))


__all__ = ["answer", "main_result", "named", "read", "rounded"]
