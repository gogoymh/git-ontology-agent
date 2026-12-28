"""Answer a question about an existing value in the requested unit."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, NamedTuple, Optional

from . import i18n, inquiry, notes, quantity, restated, rounding, settled, unplaced
from .patterns import lazy
from .specskill import SpecSkill

_SCALES = {
    "만": (10000, "만"), "만원": (10000, "만원"),
    "억": (100000000, "억"), "억원": (100000000, "억원"),
    "천원": (1000, "천원"), "백만원": (1000000, "백만원"),
    "thousands": (1000, "thousand won"), "millions": (1000000, "million won"),
    "billions": (1000000000, "billion won"),
}
_WORDS = set(quantity.UNITS) | set(_SCALES) | {"초속", "분속", "시속"}
_UNITS = "|".join(re.escape(w) for w in sorted(_WORDS, key=lambda w: (-len(w), w)))
_KO = lazy(rf"몇\s?(?P<a>{_UNITS})(?=$|[^가-힣]|야|이야|이에요|인가|인지|입니까|로|으로|니|예요)|(?P<b>{_UNITS})\s?(?:단위\s?)?(?:으로|로)(?=\s|$)")
_EN = lazy(rf"\b(?:how (?:many|much)|in|into) (?P<u>{_UNITS})(?![a-z0-9])")
_KO_ASK = lazy(r"몇|얼마|알려|보여|[?？]|단위로\s*$")
_EN_ASK = lazy(r"^\W*(?:how|what|show|tell|give|express|convert|can you|could you|please)\b|\bin (?:thousands|millions|billions)\s*[?!.]*$")
_CONDITION = lazy(r"\d|\b(?:if|suppose|instead of)\b|(?:늘리|줄이|만약|가정하면|말고|비교)")
_LABEL_UNIT = lazy(r"\(([^()]+)\)$")
_SPEEDS = {"초속": "m/s", "분속": "m/min", "시속": "km/h"}


class Candidate(NamedTuple):
    job: Any
    cid: str
    label: str
    value: Any
    source: quantity.Measure
    rank: int


def _source(skill: SpecSkill, cid: str) -> Optional[quantity.Measure]:
    if cid in skill._items:
        if skill._items[cid].get("parse") != "number":
            return None
        if skill._home(cid) == "KRW":
            return quantity.Measure(quantity.MONEY, Fraction(1), "원")
        measure = restated.measured(skill).get(cid)
        if measure:
            return measure
    item = skill.work.get(cid, {})
    unit = item.get("measure")
    if not unit:
        match = _LABEL_UNIT.search(skill.label(cid))
        unit = match[1] if match else ""
    if unit in ("원", "won"):
        return quantity.Measure(quantity.MONEY, Fraction(1), "원")
    return quantity.measure(unit)


def _candidates(jobs: Any, text: str, kinds: set) -> list:
    found = []
    for job in jobs:
        skill = job.skill
        if not isinstance(skill, SpecSkill):
            continue
        state = inquiry.done(job)
        for cid in [*(i["id"] for i in skill.inputs), *skill.produces]:
            source = _source(skill, cid)
            claim = state.get(cid)
            if not source or source.kind not in kinds or claim is None or not inquiry._number(claim.value):
                continue
            item = skill.work.get(cid) or skill._items[cid]
            called = item.get("unit_names", ())
            names = [*skill.names(cid), *called, *(skill.called(cid) if cid in skill._items else ())]
            names = [n.lower() for n in names if n.lower() not in _WORDS]
            rank = max((len(n) for n in names if settled._at(n, text)), default=0)
            if item.get("unit_result") and not rank:
                rank = -1
            found.append(Candidate(job, cid, _LABEL_UNIT.sub("", skill.label(cid)).strip(), claim.value, source, rank))
    return found


def answer(agent: Any, text: str, n: int) -> Any:
    t = text.lower().strip()
    if len(t) > 200 or _CONDITION.search(t):
        return None
    ko = bool(re.search("[가-힣]", t))
    if not (_KO_ASK if ko else _EN_ASK).search(t):
        return None
    match = (_KO if ko else _EN).search(t)
    if not match or rounding.read(t):
        return None
    unit = next(g for g in match.groups() if g)
    target = quantity.measure(_SPEEDS.get(unit, unit))
    kinds = {row[0] for row in quantity.UNITS.get(unit, ()) if row[0] in quantity.MEASURED}
    if target:
        kinds.add(target.kind)
    scale = _SCALES.get(unit)
    foreign = unplaced.currency(unit)
    if scale or foreign:
        kinds.add(quantity.MONEY)
    if not kinds:
        return None
    remainder = t[:match.start()] + " " + t[match.end():]
    candidates = _candidates(agent._jobs(), remainder, kinds)
    best = max((c.rank for c in candidates), default=0)
    if best > 0:
        candidates = [c for c in candidates if c.rank == best]
    elif len(candidates) > 1:
        candidates = [c for c in candidates if c.rank == -1]
    if len(candidates) != 1:
        return None
    c = candidates[0]
    if c.source.kind == quantity.MONEY:
        if not scale:
            return notes.tell(agent, text, n, "value",
                              f"{c.label}을 환산할 환율을 알려 주세요." if ko else f"What exchange rate should I use for {c.label}?", c.job.ref)
        value, word = scale
        shown = i18n.number(float(Fraction(str(c.value)) / value))
        rendered = f"{shown}{word}" if ko else f"{shown} {word}"
    else:
        row = next((r for r in quantity.UNITS.get(_SPEEDS.get(unit, unit), ()) if r[0] == c.source.kind), None)
        if row is None:
            return None
        value = Fraction(str(c.value)) * c.source.size / row[1]
        rendered = quantity.say(value, quantity.Measure(*row), ko, shown=True)
        if ko and unit in _SPEEDS:
            rendered = f"{unit} {i18n.number(float(value))}{'m' if unit != '시속' else 'km'}"
    line = f"{i18n.josa(c.label, '은/는')} {rendered}입니다." if ko else f"{c.label.capitalize()} is {rendered}."
    if c.job.ref != "main":
        line += " 작업 중인 조건으로 계산했습니다." if ko else " This uses the conditions so far."
    return notes.tell(agent, text, n, "value", line, c.job.ref)
