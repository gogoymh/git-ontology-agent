"""Two results at once: "견적 합계랑 실수령액 차이는?", "how much less is it with a 20% discount than with 10%?", and a part of an
amount put aside every month: "월급의 10% 저축하면 1년에 얼마야?".

Each is worked out from stored values and is itself never stored."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Sequence, Tuple

from . import earlier, i18n, inquiry, log, measure, notes, several, settled
from .lists import ListSkill
from .ontology import CONFIRMED, State
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("across")
MAX_CHARS = 160
_GAP = lazy(r"차이|차액|보다|격차|빼면|\b(?:difference|gap|more than|less than|minus|exceed|compared (?:to|with))\b|\bhow much (?:more|less|higher|lower|bigger|smaller)\b")
_SUM = lazy(r"더하|더한|더해|합치|합친|합하|합한|합쳐|플러스|\b(?:add(?:ed)?|plus|sum of|together|combined|in total)\b")
_AND = lazy(r"[가-힣](?:이랑|랑|하고|과|와|보다|에서|에|이)(?=\s|$)|\b(?:and|than|plus|to|from|minus)\b")
_STORE = lazy(r"(?:넣어|바꿔|변경|추가|저장|수정)\s?(?:줘|주세요)|\b(?:set|change|store|save|put)\b")
_TWO = lazy(r"(?P<a>\d+(?:\.\d+)?)\s?(?P<u>%|퍼센트|percent|개|박스|명|개월|년|시간|units?|months?|years?)\s*(?:할인)?(?:일 ?때|이면|일|면|인 ?경우|으로 하면)?\s*(?:와|과|랑|이랑|하고|보다|vs|discount than(?: with| for| at)?|discount and|than(?: with| for| at)?|and|or)\s*(?:a |the )?(?P<b>\d+(?:\.\d+)?)\s?(?P=u)")
_ASIDE = lazy(r"(?P<p>\d{1,2}(?:\.\d+)?|100)\s?(?:%|퍼센트|프로)(?:를|을|씩)*\s*(?:매달\s*|매월\s*|다달이\s*)?(?:저축|저금|적금|모으|모아|투자|기부|떼어)[가-힣 ]*?(?:(?P<n>\d{1,2}|일)\s?년|(?P<m>\d{1,3})\s?(?:개월|달))|\b(?:save|put aside|set aside|invest) (?P<p2>\d{1,2}(?:\.\d+)?)\s?(?:%|percent) of .{0,40}?\b(?:in|over|a|per|for) ?(?P<n2>a|one|\d{1,2})? ?years?\b")
_PAY = lazy(r"월급|급여|기본급|세전|\b(?:salary|base pay|pay|wage)\b")


def _results(a: "Agent", t: str) -> List[Tuple[int, str, Any, "inquiry.Job"]]:
    """The amounts `t` names, one a piece of work, in the order said: (where, name, value, job)."""
    found = []
    for job in a._jobs():
        if not isinstance(job.skill, SpecSkill):
            continue
        state = inquiry.done(job)
        found += [(s.end - s.start, s.start, s.cid, job, state) for s in inquiry._spoken(t, job.skill, state)
                  if s.cid in job.skill.produces and state.get(s.cid) is not None and state.get(s.cid).status == CONFIRMED and inquiry._number(state.get(s.cid).value)]
        cid = measure._ends(job, state)   # "견적이랑 급여 더하면": what each comes to
        found += [(0, m.start(), cid, job, state) for w in job.skill.triggers for m in [re.search(re.escape(w.lower()), t)] if m and cid]
    out: List[Tuple[int, str, Any, "inquiry.Job"]] = []
    taken: List[Tuple[int, int]] = []
    for size, at, cid, job, state in sorted(found, key=lambda x: (-x[0], x[1])):   # "net pay" is no "net" of other work
        if any(j.skill.name == job.skill.name for *_, j in out) or any(at < b and x < at + size for x, b in taken):
            continue
        taken.append((at, at + size))
        out.append((at, state.get(cid).label, state.get(cid).value, job))
    return sorted(out, key=lambda x: x[0])


def _titled(a: "Agent", rows: Sequence[Tuple[int, str, Any, "inquiry.Job"]]) -> List[str]:
    return [f"{j.skill.title_on('', j.state)} {label}" for _, label, _, j in rows]


_THE_TWO = lazy(r"\b(?:both|the two|them|the totals)\b|(?<![가-힣])(?:둘|두 (?:개|업무|합계|결과))")


def _the_two(a: "Agent", t: str) -> List[Tuple[int, str, Any, "inquiry.Job"]]:
    """What each of the only two pieces of work comes to, for "add up the two totals"."""
    if not _THE_TWO.search(t):
        return []
    out = []
    for i, job in enumerate(j for j in a._jobs() if isinstance(j.skill, SpecSkill)):
        state = inquiry.done(job)
        c = state.get(measure._ends(job, state) or "")
        if c is None or not inquiry._number(c.value):
            return []
        out.append((i, c.label, c.value, job))
    return out


def _both(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    gap, total = _GAP.search(t), _SUM.search(t)
    if not (gap or total) or re.search(r"\d", t):
        return None
    rows = _results(a, t) if _AND.search(t) else []
    rows = rows or (_the_two(a, t) if total else [])
    if len(rows) != 2 or rows[0][3].skill.name == rows[1][3].skill.name:
        return None
    if len({str(c.value) for r in rows for c in r[3].state if c.id.partition("@")[0].endswith(".currency") and c.value} | {"KRW"}) > 1:
        return None   # two currencies make no sum
    say, (x, y), names = inquiry._Words(a.lang), (rows[0][2], rows[1][2]), _titled(a, rows)
    num = i18n.number
    if gap:
        big, small = (0, 1) if x >= y else (1, 0)
        d = abs(x - y)
        basis = f"{names[big]} {num(rows[big][2])} − {names[small]} {num(rows[small][2])}"
        said = say(f"차이는 {num(d)}입니다({basis}).", f"The difference is {num(d)} ({basis}).") if d else say(f"둘은 같습니다({num(x)}).", f"They are the same ({num(x)}).")
    else:
        basis = f"{names[0]} {num(x)} + {names[1]} {num(y)}"
        said = say(f"더하면 {num(x + y)}입니다({basis}).", f"Together they are {num(x + y)} ({basis}).")
    return notes.tell(a, text, n, "across", said)


def _versus(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    """The result with one value of an input beside the result with another."""
    m = _TWO.search(t)
    if not m or not _GAP.search(t) or len(re.findall(r"\d+(?:\.\d+)?", t)) != 2:
        return None
    x, y = (float(v) if "." in v else int(v) for v in (m.group("a"), m.group("b")))
    if x == y:
        return None
    left, hits = t[:m.start()] + " " + t[m.end():], []
    own = {s.name for s in settled.owners(a.skills, text)}
    for job in a._jobs():
        skill = job.skill
        if not isinstance(skill, SpecSkill) or own and skill.name not in own and any(j.skill.name in own for j in a._jobs()):
            continue
        base = inquiry.done(job)
        said = [s.cid for s in inquiry._spoken(t, skill, base) if s.cid in skill._items and skill._items[s.cid]["parse"] == "number"]
        if len(set(said)) == 1 and not any(skill._outside(said[0], v) for v in (x, y)):
            hits.append((job, base, said[0]))
    if len(hits) != 1:
        return None
    job, base, cid = hits[0]
    asked = [s.cid for s in inquiry._spoken(left, job.skill, base) if s.cid in job.skill.produces]
    runs = several.trials(job.skill, base, cid, [x, y])
    ends = asked[0] if asked else measure._ends(job, base)
    got = [s.get(ends) for _, s in runs]
    if not ends or any(c is None or not inquiry._number(c.value) for c in got):
        return None
    say, unit = inquiry._Words(a.lang), m.group("u") if m.group("u") in ("%", "개", "명", "개월", "년", "시간") else ""
    rows = ", ".join(f"{job.skill.label(cid)} {v:g}{unit}: {i18n.number(c.value)}" for (v, _), c in zip(runs, got))
    d, label = abs(got[0].value - got[1].value), got[0].label
    d = round(d, 4)
    return notes.tell(a, text, n, "across", say(f"{label} 차이는 {i18n.number(d)}입니다({rows}). 저장된 값은 바꾸지 않았습니다.", f"The {label} differs by {i18n.number(d)} ({rows}). Nothing stored was changed."), job.ref)


def _aside(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    m = _ASIDE.search(t)
    if not m or not _PAY.search(t):
        return None
    p, g = float(m.group("p") or m.group("p2")), m.groupdict()
    word = g["n"] or g["n2"] or "1"
    months = int(g["m"]) if g["m"] else 12 * (int(word) if word.isdigit() else 1)
    for job in a._jobs():
        if not isinstance(job.skill, SpecSkill) or isinstance(job.skill, ListSkill):
            continue
        state: State = inquiry.done(job)
        said = [s.cid for s in inquiry._spoken(t, job.skill, state) if inquiry._number(state.get(s.cid).value)]
        if not said and not job.skill.owns(t):
            continue
        cid = said[0] if said else next((i["id"] for i in job.skill.inputs if i["parse"] == "number" and state.get(i["id"]) is not None), "")
        c = state.get(cid) if cid else None
        if c is None or not inquiry._number(c.value):
            continue
        x = round(c.value * p / 100 * months, 2)
        x, say = int(x) if float(x).is_integer() else x, inquiry._Words(a.lang)
        return notes.tell(a, text, n, "across", say(f"{months}개월이면 {i18n.number(x)}입니다({c.label} {i18n.number(c.value)} × {p:g}% × {months}개월, 이자 제외).",
                                                    f"{i18n.number(x)} in {months} months ({c.label} {i18n.number(c.value)} × {p:g}% × {months}, without interest)."), job.ref)
    return None


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or _STORE.search(t) or not (inquiry._asks(t) or re.search(r"차이|얼마|알려|[?？]", t) or earlier.SUM_UP.search(t) and _THE_TWO.search(t)):
        return None
    for read in (_aside, _versus, _both):
        got = read(a, t, text, n)
        if got is not None:
            _log.info("req.%d: %s", n, read.__name__.strip("_"))
            return got
    return None


__all__ = ["answer"]
