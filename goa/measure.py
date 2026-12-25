"""Questions that measure a result of the work: is it over an amount, what is it in dollars, how much is the deposit.

    over      "합계가 100만원 넘어?"             yes or no, and by how much
    currency  "합계를 달러로 바꾸면? 환율 1380원"    at the rate the message gives, asked for when it gives none
    share     "계약금 30%는 얼마야?"              a part of the total people name without the total
    total     "최종 얼마죠?"                      the figure the work ends in

Only results are read, in memory: a rate, a share or an amount to compare with never becomes a value of the work."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import Any, List, Optional, Sequence, Tuple

from . import i18n, inquiry, log, settled, speech, unplaced
from .inquiry import Job, Reply, _finish, _number, _spoken, _Words
from .ontology import CONFIRMED, DECISION, State
from .patterns import lazy
from .skills import Skill
from .specskill import SpecSkill, _tokens

_log = log.get("measure")

_OVER = lazy(r"(?:을|를|은|이|가|도)?\s*(?:(?P<up>넘|초과|이상|보다 ?(?:커|크|많|높|비싸|위))|(?P<down>안 ?(?:넘|되)|못 ?(?:넘|미치)|미만|이하|이내|보다 ?(?:작|적|낮|싸|아래)|밑|아래))")
_OVER_EN = lazy(r"\b(?:(?P<up>over|above|more than|at least|exceed|higher than|greater than)|(?P<down>under|below|less than|at most|within|lower than))\b")
_YES_NO = lazy(r"(?:넘|초과|이상|이하|미만|이내|안|커|크|많|높|비싸|작|적|낮|싸|위|아래|밑|되|돼|미치)[가-힣 ]{0,10}\s*[?？]\s*$|^\W*(?:is|are|was|were|does|do|did|will)\b.*[?？]\s*$")
_IN = lazy(rf"(?P<c>{unplaced.MONEY})\s?(?:로|으로|화로|기준)|\b(?:in|to|into) (?P<en>{unplaced.MONEY})|몇\s?(?P<how>{unplaced.MONEY})", re.IGNORECASE)
_PARTS = r"계약금|선금|선수금|선급금|착수금|중도금|잔금|보증금|예약금|수수료|커미션"
_SHARE = lazy(rf"(?<![가-힣])(?P<name>{_PARTS})\s*(?:은|는|이|가|을|를)?\s*(?P<p>\d+(?:\.\d+)?)\s?(?:%|퍼센트|프로)|\b(?P<en>deposit|down ?payment|upfront|advance|retainer|commission)\b[a-z ]{{0,12}}?(?P<p2>\d+(?:\.\d+)?)\s?(?:%|percent)"
              r"|(?P<p3>\d+(?:\.\d+)?)\s?(?:%|percent) (?P<en2>deposit|down ?payment|upfront|advance|retainer|commission)\b", re.IGNORECASE)
_REST = lazy(r"잔금|나머지|잔액|\b(?:rest|balance|remainder|remaining)\b")
_WHOLE = lazy(r"^\W*(?:(?:그래서|그럼|그러면|결국|그니까|자|음|아|최종|최종적으로|총|전부|모두|다|다 ?해서|합쳐서|합하면|결과|결과는|다 ?합치면|지금|현재|이제|이거|그거|이게|이건|가격|금액|비용|값|돈)(?:은|는|이|가|으로)?[\s,]+)+"
               r"(?:얼마|몇 ?원)(?:야|예요|에요|죠|지|이죠|이지|인가요?|인지|일까요?|나 ?(?:돼|나와|되나요|나와요|나왔어|드나요|들어)|가 ?(?:돼|나와))?(?:요)?\s*(?:알려 ?(?:줘|주세요))?\W*$"
               r"|^\W*(?:so |ok |and )*(?:how much is (?:it|that|everything)(?: (?:in total|altogether|all together))?|what['’]?s (?:the )?(?:final|bottom line|grand total)(?: (?:amount|price|figure))?|how much (?:in total|altogether))\W*$")


def _ends(job: Job, state: State) -> str:
    """The number the work of `job` ends in: its last decided amount."""
    ids = [cid for cid in job.skill.produces if not (cid.startswith("own.") and job.skill.name != "own") and state.get(cid) is not None
           and state.get(cid).status == CONFIRMED and _number(state.get(cid).value)]
    decided = [cid for cid in ids if state.get(cid).type == DECISION]
    return (decided or ids or [""])[-1]


def _named(t: str, job: Job, state: State) -> str:
    said = [s.cid for s in _spoken(t, job.skill, state) if _number(state.get(s.cid).value) and state.get(s.cid).status == CONFIRMED]
    return next((c for c in said if c in job.skill.produces), said[0] if said else "")


def _sure(job: Job) -> bool:
    return isinstance(job.skill, SpecSkill)


def _over(t: str, job: Job, state: State, say: _Words) -> Optional[str]:
    cid = _named(t, job, state)
    if not cid or not _YES_NO.search(t) or speech.supposes(t) or settled.CHANGE.search(t) or re.search(r"몇|얼마|\bhow\b|\bwhat\b", t):
        return None
    said = [s for s in _spoken(t, job.skill, state) if s.cid == cid][0]
    nums = [x for x in _tokens(t) if x.value is not None and x.start >= said.end]
    if len(nums) != 1:
        return None
    n, c = nums[0], state.get(cid)
    m = _OVER.search(t, n.end) or _OVER_EN.search(t, said.end, n.start) or _OVER_EN.search(t)
    if not m:
        return None
    value, by = c.value, abs(c.value - n.value)
    up = bool(m.group("up"))
    word, same = m.group(), value == n.value
    holds = (value >= n.value if re.search(r"이상|at least", word) else value > n.value) if up else (value <= n.value if re.search(r"이하|이내|at most|within|안 ?넘|못 ?넘", word) else value < n.value)
    label, size, bound = c.label or cid, i18n.number(round(by, 6)), i18n.number(n.value)
    tail = say("와 같습니다" if same else f"보다 {size} {'많습니다' if value > n.value else '적습니다'}", f"exactly {bound}" if same else f"{size} {'more' if value > n.value else 'less'} than {bound}")
    return say(f"{'네' if holds else '아니요'}, {i18n.josa(label, '은/는')} {i18n.number(value)}으로 {bound}{tail}.".replace(f"{i18n.number(value)}으로", i18n.josa(i18n.number(value), "으로/로")),
               f"{'Yes' if holds else 'No'}: the {label} is {i18n.number(value)}, {tail}.")


def _currency(text: str, t: str, job: Job, state: State, say: _Words) -> Optional[str]:
    rate, left = unplaced.rate_in(text)
    m = _IN.search(left)
    if not m or not (speech.asks(t) or re.search(r"바꾸|환산|바꿔|convert", t)):
        return None
    cid = _named(left.lower(), job, state)
    if not cid and re.search(r"\d", left):
        return None
    cid = cid or _ends(job, state)
    if not cid:
        return None
    c, name = state.get(cid), unplaced.currency(m.group("c") or m.group("en") or m.group("how"))
    en = {"달러": "dollars", "유로": "euros", "엔": "yen", "위안": "yuan", "파운드": "pounds"}[name]
    if not rate:
        return say(f"환율은 매일 바뀌어서 제가 정할 수 없습니다. ‘{c.label or cid} {name}로 환율 1400원’처럼 1{name}에 몇 원인지 함께 알려 주세요.",
                   f"Exchange rates change every day, so I don't assume one. Say it with the rate, like “the {c.label or cid} in {en}, exchange rate 1400”.")
    out = i18n.number(round(c.value / rate, 2))
    return say(f"{i18n.josa(c.label or cid, '은/는')} {out}{name}입니다. {i18n.number(c.value)}원을 말씀하신 환율 {i18n.number(rate)}원으로 나눴습니다. 저장된 값은 그대로입니다.",
               f"The {c.label or cid} is {out} {en}: {i18n.number(c.value)} won at the rate of {i18n.number(rate)} you gave. Nothing stored was changed.")


def _share(t: str, job: Job, state: State, say: _Words) -> Optional[str]:
    m = _SHARE.search(t)
    if not m or settled.CHANGE.search(t) or not speech.asks(t):
        return None
    if any(_spoken(m.group(), job.skill, state)):
        return None  # the work has a value of that name
    cid = _named(t[:m.start()] + " " * len(m.group()) + t[m.end():], job, state)
    cid = cid if cid in job.skill.produces else _ends(job, state)
    if not cid:
        return None
    c, part = state.get(cid), Fraction(m.group("p") or m.group("p2") or m.group("p3"))
    if part > 100:
        return None
    size = i18n.number(_tidy(Fraction(repr(c.value)) * part / 100))
    name, pct = m.group("name") or (m.group("en") or m.group("en2")).lower(), i18n.number(float(part))
    out = [say(f"{name} {pct}%는 {size}입니다. {c.label or cid} {i18n.number(c.value)} 기준입니다.", f"A {pct}% {name} is {size}, of the {c.label or cid} {i18n.number(c.value)}.")]
    rest = _REST.search(t[m.end():])
    if rest:
        left = i18n.number(_tidy(Fraction(repr(c.value)) * (100 - part) / 100))
        out.append(say(f"{i18n.josa(rest.group(), '은/는')} {left}입니다.", f"The rest is {left}."))
    return " ".join(out)


def _tidy(x: Fraction) -> Any:
    return int(x) if x.denominator == 1 else round(float(x), 2)


def _total(t: str, job: Job, state: State, say: _Words) -> Optional[str]:
    if not _WHOLE.match(t):
        return None
    cid = _ends(job, state)
    c = state.get(cid) if cid else None
    return say(f"{i18n.josa(c.label or cid, '은/는')} {i18n.number(c.value)}입니다.", f"The {c.label or cid} is {i18n.number(c.value)}.") if c is not None else None


def answer(text: str, jobs: Sequence[Job], skills: Sequence[Skill], lang: str) -> Optional[Reply]:
    t = text.lower()
    if not jobs or len(t) > 200:
        return None
    own = {s.name for s in settled.owners(skills, text)}
    about = [j for j in jobs if _sure(j) and (not own or j.skill.name in own)]
    if not about or any(settled.another(text, j.skill) for j in about):
        return None
    say = _Words(lang)
    for kind, read in (("over", _over), ("currency", None), ("share", _share), ("total", _total)):
        found: List[Tuple[Job, str]] = []
        for job in about:
            state = _finish(job.skill, job.state.copy())
            got = read(t, job, state, say) if read else _currency(text, t, job, state, say)
            if got:
                found.append((job, got))
        if found:
            _log.info("a %s question about %s", kind, [j.skill.name for j, _ in found])
            body = found[0][1] if len(found) == 1 else "\n".join(f"{j.skill.title_on('', j.state)}: {x}" for j, x in found[:4])
            return Reply(kind, body, found[0][0].ref)
    return None
