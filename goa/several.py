"""One input tried at several values: "수량이 10개, 20개, 30개일 때 합계를 각각", "10에서 50까지 10씩", "금리 3%랑 5% 비교해줘".

`spread` reads the values, whatever asks for them (a table in goa.tables, or `answer` here); `trials` computes them in
memory. No value is dropped in silence: one the input cannot take, and what goes over MAX_VALUES, is said."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, log, offers, settled, speech
from .inquiry import Job, Reply, _Words
from .ontology import DECISION, Claim, State
from .patterns import lazy
from .specskill import SpecSkill, _tokens

_log = log.get("several")

MAX_VALUES = 30
_AMOUNT = r"\d[\d,.]*\s?(?:천만|백만|십만|만|천|억)?"
_RANGE = lazy(rf"(?P<a>{_AMOUNT})[^\d,.]{{0,8}}?(?:부터|에서)\s*(?P<b>{_AMOUNT})[^\d]{{0,8}}?(?:까지|사이)")
_RANGE_EN = lazy(r"(?:from|between)\s+[₩$]?(?P<a>\d[\d,.]*\s?(?:k|m)?)\b[^\d]{0,12}?(?:to|and|through)\s+[₩$]?(?P<b>\d[\d,.]*\s?(?:k|m)?)")
_STEP = lazy(rf"(?P<s>{_AMOUNT})[^\d\s]{{0,3}}\s?(?:씩|단위|간격)")
_STEP_EN = lazy(r"(?:by|steps? of|every|increments? of)\s+[₩$]?(?P<s>\d[\d,.]*\s?(?:k|m)?)")
_BETWEEN = lazy(r"\s?%?[^\W\d_]{0,8}?%?(?:\s*,\s*(?:and\s+|or\s+|그리고\s*)?|\s(?:and|or|vs\.?|versus|및|또는|아니면)\s+|(?:이랑|랑|하고|과|와|이나|나|이면|면)\s+|\s*/\s*)[₩$]?")
_CUE = lazy(r"각각|각자|별로|씩|[\d가-힣%]일? ?(?:때|경우)|면(?:은|요)?(?=[\s,?？.!]|$)|(?:으로|로) ?(?:하면|바꾸면|했을)|비교|차이|\beach\b|\brespectively\b|\bcompar|\bvs\b|\bversus\b|\bdifference between\b|\b(?:if|when|with|at|for)\b")
_STATISTIC = lazy(r"평균|중앙값|표준 ?편차|분산|최빈|최대공약수|최소공배수|\b(?:mean|average|median|deviation|variance|gcd|lcm)\b")
# "10일 때": "일" ends the sentence there and counts no days
_WHEN = lazy(r"(?<=[\d가-힣%])일(?=\s?(?:때|경우))")


class Spread(NamedTuple):
    start: int
    end: int
    values: List[Any]     # MAX_VALUES of them at most
    many: int             # how many were asked for
    step: bool            # a range was said, not each value


def _one(text: str) -> Optional[Decimal]:
    nums = [n for n in _tokens(text.strip().rstrip(".,")) if n.value is not None]
    return Decimal(repr(nums[0].value)) if len(nums) == 1 and abs(nums[0].value) < 1e16 else None


def _plain(v: Decimal) -> Any:
    return int(v) if v == v.to_integral_value() else float(v)


def _round_step(width: Decimal) -> Decimal:
    """A step of 1, 2 or 5 times a power of ten that makes at most eleven rows."""
    if width <= 10:
        return Decimal(1)
    size = Decimal(10) ** (len(str(int(width))) - 2)
    return next(size * k for k in (1, 2, 5, 10, 20) if width / (size * k) <= 10)


def spread(t: str) -> Optional[Spread]:
    """The values `t` (lowercased) lists or gives a range of; None when it says no two. A step of 0 leaves no values."""
    m = _RANGE.search(t) or _RANGE_EN.search(t)
    if m:
        a, b = _one(m.group("a")), _one(m.group("b"))
        if a is None or b is None:
            return None
        step = _STEP.search(t[m.end():]) or _STEP_EN.search(t[m.end():])
        by = _one(step.group("s")) if step else _round_step(abs(b - a))
        end = m.end() + step.end() if step else m.end()
        if not by:
            return Spread(m.start(), end, [], 0, True)
        many = int(abs(b - a) / by) + 1
        way = 1 if b >= a else -1
        return Spread(m.start(), end, [_plain(a + way * by * k) for k in range(min(many, MAX_VALUES))], many, True)
    runs: List[List[Any]] = [[]]
    for n in _tokens(t):
        if n.value is None:
            runs.append([])
            continue
        if runs[-1] and not _BETWEEN.fullmatch(t[runs[-1][-1].end:n.start]):
            runs.append([])
        runs[-1].append(n)
    best = max(runs, key=len)
    if len(best) < 2:
        return None
    return Spread(best[0].start, best[-1].end, [n.value for n in best[:MAX_VALUES]], len(best), False)


def input_of(t: str, got: Spread, job: Job, base: State) -> str:
    """The number input of `job` the values are of: the one named right before them, else after, else what they count."""
    skill = job.skill
    left = t[:got.start] + " " * (got.end - got.start) + t[got.end:]
    said = [s for s in inquiry._spoken(left, skill, base) if s.cid in skill._items and skill._items[s.cid]["parse"] == "number"]
    before = [s.cid for s in said if s.start < got.start]
    if before:
        return before[-1]
    # one of the values alone, read as any message is: "노트북이 2대", "할인을 5%", "금리 3%"
    if not got.step:
        first = t[got.start:got.start + _tokens(t[got.start:got.end])[0].end]
        read = {c.id for c in skill.interpret(t[:got.start] + first + t[got.end:], "probe", base, 0) if skill._items[c.id]["parse"] == "number"}
        if len(read) == 1:
            return read.pop()
    if said:
        return said[0].cid
    near = t[got.start:got.end] + t[got.end:got.end + 12]
    units = [cid for cid, words in skill._num_keywords if any(
        re.search(r"\d\s?(?:천만|백만|십만|만|천|억)?\s?" + re.escape(w) + (r"(?![a-z])" if w.isascii() else ""), near) for w in words)]
    return units[0] if units else ""


def trials(skill: SpecSkill, base: State, cid: str, values: Sequence[Any]) -> List[Tuple[Any, State]]:
    item, label = skill._items[cid], skill.label(cid)
    return [(v, inquiry._suppose(skill, base, [Claim(cid, item["type"], v, "probe", label=label)])) for v in values]


def results_of(skill: SpecSkill, base: State, cid: str, runs: Sequence[Tuple[Any, State]], most: int) -> List[str]:
    """The numbers that change with `cid`, the decisions of the work before what they are built on."""
    behind = set(base.dependents([cid]))
    number = lambda st, c: st.get(c) is not None and inquiry._number(st.get(c).value)  # noqa: E731
    moved = [c for c in skill.produces if c in behind and (number(base, c) or any(number(s, c) for _, s in runs))]
    decided = [c for c in moved if skill.work[c]["type"] == DECISION]
    return (decided or moved)[-most:]


def _asks_for(t: str) -> bool:
    return bool(_CUE.search(t)) and not _STATISTIC.search(t) and not speech.ORDER.search(t) and (
        speech.asks(t) or bool(re.search(r"각각|비교|면\s*$", t)))


def answer(text: str, jobs: Sequence[Job], skills: Sequence[Any], lang: str) -> Optional[Reply]:
    """A result for each of several values of one input, or None when `text` does not ask for that."""
    t = _WHEN.sub(" ", text.lower())
    if len(t) > 600 or not re.search(r"\d", t) or not _asks_for(t):
        return None
    got = spread(t)
    if got is None:
        return None
    own = {s.name for s in settled.owners(skills, text)}
    among = [j for j in jobs if j.skill.name in own] or ([] if own else list(jobs))
    say = _Words(lang)
    found: List[Tuple[int, Reply]] = []
    for job in among:
        if not isinstance(job.skill, SpecSkill):
            continue
        base = inquiry._finish(job.skill, job.state.copy())
        cid = input_of(t, got, job, base)
        if not cid:
            continue
        left = t[:got.start] + " " * (got.end - got.start) + t[got.end:]
        said = inquiry._spoken(left, job.skill, base)
        body = _rows(job, base, cid, got, [s.cid for s in said if s.cid in job.skill.produces], say)
        found.append((len({s.cid for s in said}), Reply("compare", body, job.ref)))
    return max(found, key=lambda f: f[0])[1] if found else None


def _rows(job: Job, base: State, cid: str, got: Spread, asked: Sequence[str], say: _Words) -> str:
    skill, label = job.skill, job.skill.label(cid)
    kept = say("저장된 값은 바꾸지 않았습니다.", "Nothing stored was changed.")
    if not got.values:
        return say("간격은 0보다 커야 합니다. 예: ‘10씩’.", "The step has to be more than 0, like “in steps of 10”.")
    refused = [v for v in got.values if skill._outside(cid, v)]
    runs = trials(skill, base, cid, [v for v in got.values if v not in refused])
    out = list(dict.fromkeys(asked)) or results_of(skill, base, cid, runs, 4)
    texts = [] if asked else [c for c in skill.produces if c in base.dependents([cid]) and c not in out and any(
        s.get(c) is not None and isinstance(s.get(c).value, str) for _, s in runs)][-1:]
    out = out or texts
    lines = []
    for v, trial in runs:
        offers.put(skill.name, job.ref, [(cid, v)])
        row = [say.named(skill, trial, c, trial.get(c).value) for c in out if trial.get(c) is not None and trial.get(c).status == "confirmed"]
        lines.append(f"- {label} {say.value(skill, cid, v)}: " + " ".join([", ".join(row), *skill.waiting(trial)]).strip())
    if len(runs) > 1 and all(all(settled.same(runs[0][1].get(c), s.get(c)) for c in out) for _, s in runs):
        name = ", ".join(skill.label(c) for c in out)
        lines.append(say(f"{label}에 따라 {i18n.josa(name, '은/는')} 달라지지 않습니다." if name else f"{i18n.josa(label, '을/를')} 바꿔도 달라지는 결과가 없습니다.",
                         f"The {name} does not change with the {label}." if name else f"Nothing changes with the {label}."))
    if got.many > len(got.values):
        lines.append(say(f"{got.many:,}개 가운데 앞 {len(got.values)}개만 계산했습니다.", f"That is {got.many:,} values; I worked out the first {len(got.values)}."))
    if refused:
        shown = ", ".join(i18n.number(v) for v in refused[:5])
        why = skill._why(cid, shown, *skill._outside(cid, refused[0]))
        lines.append(why)
    now = base.get(cid)
    if now is not None and now.value is not None:
        lines.append(say(f"지금 값은 {say.value(skill, cid, now.value)}이고 바꾸지 않았습니다.", f"It is {say.value(skill, cid, now.value)} now, and nothing was changed."))
    else:
        lines.append(kept)
    if say.unfinished(job):
        lines.append(say.unfinished(job))
    _log.info("%s tried at %d values", cid, len(runs))
    return "\n".join([say(f"{label}별 결과입니다.", f"Here is each {label}."), *lines])


__all__ = ["MAX_VALUES", "Spread", "answer", "input_of", "results_of", "spread", "trials"]
