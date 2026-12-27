"""Questions about work that is open or finished, answered by reading and computing in memory: nothing is stored.

    what if      "만약 수량이 30이면?"                 the results with another input, next to the ones there are
    why          "합계가 왜 이렇게 나왔어?"            the values a result is built on, and where each came from
    compare      "금리 3%랑 5% 비교해줘"               the results of several values of one input, side by side
    limit        "합계 100만원 이하면 수량 몇 개까지?"  the furthest value of an input that keeps a result in bounds
    history      "원래 수량이 몇 개였어?"              what main or the branch held before, read from its commits

A what-if works on a copy of the state: the input is corrected there and only its `depends_on` closure is computed
again, by the skill's own steps. `last_correction` finds what "방금 바꾼 거 되돌려줘" takes back; the agent commits it.
All of it is for skills that own claims (`Skill.settled`); with an online model the model answers questions itself."""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from . import explain, i18n, links, lists, log, offers, relative, rules, seek, settled, speech
from .patterns import lazy
from .gitstore import Repo
from .intake import reading
from .ontology import (ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, PROGRESS, REQUEST, Claim, State,
                       _readable_alias, link_id, same_value)
from .skills import Skill
from .specskill import DEFAULT, CalcError, SpecSkill, _tokens

_log = log.get("inquiry")

MAX_JOBS = 3        # pieces of work one question is answered for
MAX_ROWS = 8        # results one answer names
MAX_STEPS = 200     # steps of one skill in one computation, as `Agent.run`
MAX_COMMITS = 400   # commits of main or a branch a question about the past reads


class Job(NamedTuple):
    """Work a question can be about: a skill with the state that holds it, on an open branch or on main."""
    skill: Skill
    state: State
    ref: str


class Reply(NamedTuple):
    kind: str
    text: str
    ref: str


# --- what kind of question it is ------------------------------------------------------------------------------------
_END, _IF_KO, _ORDER = speech._END, speech.IF_KO, speech.ORDER
_OUTCOME = lazy(r"어떻게|얼마|몇|만약|만일|\bwhat (?:happens|would)\b|\bhow (?:much|many)\b|\bwould\b")
_WHY = lazy(r"왜|이유|근거|어째서|어디서 ?(?:나온|나왔|온|왔|가져온)|출처|\bwhere (?:did|does|is) .*\b(?:come|came|from)\b|어떻게 ?(?:나온|나왔|계산)|\bwhy\b|\bhow come\b|\bhow (?:did|was|is|were) .*"
                  r"(?:calculated|computed|worked out|get|come (?:to|out))")
_SOURCE = lazy(r"(?:이|가|은|는)?\s?어디서 ?(?:나온|나왔|온|왔|가져온)\w*(?:\s?(?:값|수|숫자|금액|거|것)\w*)?|(?:의 ?)?출처\w*|\bwhere (?:did|does|is)\b|\b(?:come|came|comes|coming) from\b")
_WHY_ONLY = lazy(r"^\W*(?:이 ?|그 ?)?(?:결과|값|숫자|금액)?(?:이|가|는|은)?\s*왜 ?(?:이렇게|그렇게|이런|그런)?\s*(?:나왔|나온|됐|된|돼|거|결과|값)"
                       r"[가-힣 ]*\W*$|^\W*why (?:is|was) (?:it|this|that)(?: so| the result| like this)?\W*$|^\W*(?:왜|why)\W*$")
_COMPARE = lazy(r"비교|차이|\bcompar|\bvs\b|\bversus\b|\bdifference between\b|둘 ?중|중에? ?(?:뭐|어느|어떤|무엇)")
_AT_MOST = lazy(r"이하|이내|안으로|안에서|안쪽|안 ?넘|넘지|넘기지|미만|초과하지|못 ?넘|\b(?:under|below|within|at most|up to|no more than"
                      r"|not exceed|less than|or less|max(?:imum)? of)\b")
_AT_LEAST = lazy(r"이상|(?:최소|적어도)(?=\s*[\d₩])|초과|넘기려|넘으려|넘게|\b(?:over|above|at least|no less than|more than|or more|exceed|reach)\b")
_HOW_FAR = lazy(r"몇|얼마|최대|최소|한도|\bhow (?:many|much|long|far|large|big|high|low)\b"
                      r"|\b(?:max(?:imum)?|min(?:imum)?|most|least|largest|biggest|highest|lowest|smallest)\b|\bwhat\b")
_GOAL = lazy(r"맞추|맞춰|만들려|나오려|되려|되게 ?하|나오게|\bgives?\b|\bget(?:s|ting)?\b|\bmakes?\b|\bbrings?\b|\bfor (?:a|the)\b|\bneed(?:ed|s)?\b|\bto (?:get|make|have|be|reach|hit)\b")
_WAS = lazy(r"원래(?!대로)|처음|최초|당초|이전|(?<![가-힣])전(?:에|엔|에는)(?![가-힣])|(?:바꾸|바뀌|고치)기 ?전|직전"
                  r"|\boriginal(?:ly)?\b|\binitial(?:ly)?\b|\bbefore\b|\bprevious(?:ly)?\b|\bused to be\b|\bat first\b")
_CHANGED = lazy(r"(?:뭐|뭘|무엇|무슨|어떤|어디).{0,12}(?:바뀌|바꿨|바뀐|변경|달라|고쳤|고친)|(?:바뀐|바꾼|변경된?|고친) ?(?:거|것|게|내용|점|값|부분|항목|내역|사항)"
                      r"|변경 ?(?:내역|이력|사항)|(?:바뀐|수정) ?이력|\bwhat(?:['’]s| has| have| did)?(?: \w+)? change[ds]?\b|\bchange (?:history|log)\b"
                      r"|\b(?:list|show)(?: me)? .*\bchanges\b")
_IS_IT = lazy(r"(?:맞아요?|맞지|맞나요?|맞습니까|이?야|이?예요|이에요|인가요?|인지|입니까|이?지)\s*[?？]\s*$|^\W*(?:is|are|was|were)\b")
_UNDO = lazy(r"되돌려|되돌리자|되돌릴게|원래대로|원상 ?복구|이전 ?(?:값|상태|걸|것)?(?:으)?로 ?(?:돌려|복구|바꿔)"
                   r"|(?:방금|아까|직전|마지막).{0,8}(?:바꾼|바꿨던|고친|수정|정정|변경).{0,8}(?:취소|물러|없던)"
                   r"|\bundo\b|\brevert\b|\broll(?:ing)? ?(?:it |that )?back\b|\b(?:put|change|set) (?:it|that|this) back\b"
                   r"|\bback to (?:what|how) it was\b")
_NO_UNDO = lazy(r"되돌리면|되돌려도|되돌릴 ?수|\bhow (?:do|can|to)\b|\bcan i\b|\bif i\b|\bdon['’]?t\b|\bdo not\b|지 ?마")

_ORDINAL_KO = {w: n for n, w in enumerate(("첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열"), 1)}
_ORDINAL_EN = {i18n.ordinal(n, "en"): n for n in range(1, 11)}
_NTH = lazy(rf"(?P<ko>{'|'.join(_ORDINAL_KO)}) ?번째|(?P<n>\d+) ?(?:번째|st\b|nd\b|rd\b|th\b)|(?P<start>맨 ?처음|첫 (?!번))"
                  rf"|\b(?P<en>{'|'.join(_ORDINAL_EN)})\b|(?P<last>지난번?|저번|이전|\b(?:previous|last)\b)")
# Words such a question may hold besides the names of values and of the work.
_SMALL_TALK = lazy(
    r"왜|이유[가-힣]*|근거[가-힣]*|어째서|이렇게|그렇게|이런|그런|나왔[가-힣]*|나온[가-힣]*|된|됐[가-힣]*|된거야|거야|건가요?|건지|거지|그래[가-힣]*|그런[가-힣]*|거기[가-힣]*|그거[가-힣]*|그|값[가-힣]*|금액[가-힣]*|거예요|계산[가-힣]*"
    r"|설명[가-힣]*|원래[가-힣]*|처음[가-힣]*|최초[가-힣]*|당초|이전[가-힣]*|전에[가-힣]*|전엔|직전[가-힣]*|바뀌기|바꾸기|고치기|전|였[가-힣]*|이었[가-힣]*"
    r"|얼마였[가-힣]*|몇|개였[가-힣]*|[개명원일년주시간회건]+(?:였|이었)[가-힣]*|번째|첫|두|세|네|\d+|요청[가-힣]*|했[가-힣]*|줬[가-힣]*|높[가-힣]*|많[가-힣]*|낮[가-힣]*|비싸[가-힣]*|적[가-힣]*"
    r"|why|come|because|so|high|low|much|calculated|computed|worked|get|got|reason|explain|like|original(?:ly)?"
    r"|initial(?:ly)?|before|previous(?:ly)?|used|first|second|third|fourth|fifth|\d+(?:st|nd|rd|th)|change[ds]?|one")


def undo_asked(text: str) -> bool:
    t = text.lower()
    if re.search(r"되돌린 ?(?:거|것|걸)", t):
        return False
    return bool(_UNDO.search(t)) and not _NO_UNDO.search(t)


_asks, supposes = speech.asks, speech.supposes


def _premise(text: str) -> str:
    """The words that say the supposed value: "만약 수량이 30이면 합계가 얼마야?" -> "수량이 30"."""
    ends = [m for m in re.finditer(r"(?:이라면|라면|이면|면)(?:은|요)?" + _END, text) if m.start() > 0]
    if ends:
        return re.sub(r"만약에?|만일", " ", text[:ends[-1].start()]).strip()
    m = re.search(r"\bif\b(.*)", text, re.IGNORECASE | re.DOTALL)
    said = m.group(1) if m else text
    return re.split(r"[,?]\s*(?=(?:what|how|would|will)\b)|\?", said, flags=re.IGNORECASE)[0].strip()


# --- names of values --------------------------------------------------------------------------------------------------
class Said(NamedTuple):
    start: int
    end: int
    cid: str


_TAX = lazy(r"(?<![가-힣])(?:세금|부가세액?|부가 ?가치세액?|vat)(?![가-힣]*\s*(?:율|몇 ?(?:%|퍼센트|프로)))|\b(?:tax|vat)\b(?! rate)")   # what a person calls the amount
_TAX_NAME = lazy(r"세액|원천징수액|\btax (?:amount|withheld)\b")
_TOTAL = lazy(r"총 ?금액|총액|총합계?|전체 ?금액|전체 ?합계|합계 ?액|최종 ?금액|(?<![가-힣])합산|\b(?:total amount|overall total|total price|final amount|total|sum)\b")
_TOTAL_NAME = lazy(r"^합계|총액$|\btotal$")


def _spoken(t: str, skill: Skill, state: State) -> List[Said]:
    """Where `t` (lowercased) names a value of `skill`, in the order said. A full name wins over a shorter one inside
    it; one word of a longer name ("합계" for "합계 금액") counts when no full name says it."""
    known = getattr(state, "_names", None)   # of a state many readers of one message share (see `done`)
    if known is None or known.get(skill.name, (None,))[0] is not skill:
        ids = [c.id for c in state if c.type not in (REQUEST, PROGRESS) and "#" not in c.id and skill.names(c.id)]
        rows = [(n.lower().strip(), cid) for cid in ids for n in skill.names(cid)]
        parts_of = skill.part_names() if isinstance(skill, SpecSkill) else {}
        if known is not None:
            known[skill.name] = (skill, rows, ids, parts_of)
    else:
        rows, ids, parts_of = known[skill.name][1:]
    out: List[Said] = []
    left = t

    def take(name: str, cids: List[str]) -> None:
        nonlocal left
        while True:
            span = settled._at(name, left)
            if span is None:
                return
            out.extend(Said(span[0], span[1], c) for c in cids)
            left = left[:span[0]] + "\0" * (span[1] - span[0]) + left[span[1]:]

    by_name: Dict[str, List[str]] = {}
    for name, cid in rows:
        if name and cid not in by_name.setdefault(name, []):
            by_name[name].append(cid)
    for name in sorted(by_name, key=lambda n: (-len(n), n)):
        take(name, by_name[name])
    if isinstance(skill, SpecSkill):
        for word, cid in parts_of.items():
            if cid in ids and not (_TOTAL.fullmatch(word) and skill.produces and " " in t):   # "지출 총액" is no word for the item "견적 총액"
                take(word, [cid])
    # parts of names: results only (an input's short names are its keywords), a decision before a finding
    parts: Dict[str, List[str]] = {}
    for name, cid in rows:
        if cid in skill.produces and " " in name:
            for word in name.split():
                if len(word) >= 2 and word not in ("of", "per", "to", "in", "and", "the", "for") and word not in by_name and not skill.owns(word) and cid not in parts.setdefault(word, []):
                    parts[word].append(cid)
    for word in sorted(parts, key=lambda n: (-len(n), n)):
        cids = parts[word]
        decided = [c for c in cids if state.get(c).type == DECISION and _number(state.get(c).value)]
        if len(cids) == 1 or len(decided) == 1:
            take(word, cids if len(cids) == 1 else decided)
    m = _TOTAL.search(left)
    if m:  # "총액", "총 금액": the result a person calls the total, by whatever name the work has for it
        totals = list(dict.fromkeys(cid for name, cid in rows if cid in skill.produces and _TOTAL_NAME.search(name) and _number(state.get(cid).value)))
        totals = [c for c in totals if state.get(c).type == DECISION] or totals
        if len(totals) == 1:
            out.append(Said(m.start(), m.end(), totals[0]))
    m = _TAX.search(left)
    if m:
        taxes = list(dict.fromkeys(cid for name, cid in rows if cid in skill.produces and _TAX_NAME.search(name) and _number(state.get(cid).value)))
        if len(taxes) == 1:
            out.append(Said(m.start(), m.end(), taxes[0]))
    return sorted(out)


def _bare(t: str, said: Sequence[Said], skill: Skill) -> str:
    """`t` with the names of values and of the work blanked: "사무실 이전" says nothing about before."""
    for s in said:
        t = t[:s.start] + " " * (s.end - s.start) + t[s.end:]
    for trigger in sorted(getattr(skill, "triggers", ()), key=len, reverse=True):
        t = t.replace(trigger, " " * len(trigger)) if not trigger.isascii() else t
    return t


def _only_about(t: str, said: Sequence[Said], skill: Skill, state: State) -> bool:
    """Whether `t` says nothing besides names of values, names of the work, and the words of a question."""
    for s in said:
        t = t[:s.start] + " " * (s.end - s.start) + t[s.end:]
    about = {w for w in re.findall(r"[^\W_]+", skill.title_on("", state).lower())}
    about.update(w for trigger in getattr(skill, "triggers", ()) for w in trigger.split())
    left = [w for w in re.findall(r"[^\W_]+", t)
            if w not in settled._ASK_EN and not settled._ASK_KO.fullmatch(w) and not _SMALL_TALK.fullmatch(w)
            and not any(w == a or not a.isascii() and w.startswith(a) and (
                settled._ASK_KO.fullmatch(w[len(a):]) or w[len(a):] == "서") for a in about)]
    if left:
        _log.debug("not a question about the work: %s left", left)
    return not left


# --- computing in memory -----------------------------------------------------------------------------------------------
def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _finish(skill: Skill, state: State) -> State:
    """`state` (changed in place) with every step of `skill` that is left done; nothing is committed."""
    skill = skill.on(state)
    for _ in range(MAX_STEPS):
        claims = skill.next_step(state, "probe", 0)
        if not claims:
            break
        for c in claims:
            state.put(c)
    return state


def done(job: "Job") -> State:
    """The state of `job` with its work done, to read only. Every piece of work on the same state shares one copy, so a
    question that looks at each of them does not copy a long conversation over and over."""
    held = getattr(job.state, "_done", None)
    if held is None:
        held = (job.state.copy(), {})
        held[0]._names = {}  # type: ignore[attr-defined]
        job.state._done = held  # type: ignore[attr-defined]
    view, seen = held
    if seen.get(job.skill.name) is not job.skill:
        many = len(view.claims)
        _finish(job.skill, view)
        seen[job.skill.name] = job.skill
        if len(view.claims) != many:
            view._names.clear()  # type: ignore[attr-defined]
    return view


def running(skill: Skill, state: State, ref: str, skills: Sequence[Skill], main: State) -> List[Job]:
    """The jobs of an open request, as they will be with the conditions there are now: every reader is given finished work and
    work that still runs alike. The steps that are left are done in memory; `early` names what the branch does not hold as
    confirmed yet (see `so_far`). Formulas and linked work that lean on this work and are not on main come with it."""
    view = done(Job(skill, state, ref)) if isinstance(skill, SpecSkill) else state
    if view is not state and getattr(view, "early", None) is None:
        view.early = {c.id for c in view if c.type in (FINDING, DECISION) and "#" not in c.id and c.status == CONFIRMED  # type: ignore[attr-defined]
                      and (state.get(c.id) is None or state.get(c.id).status != CONFIRMED)}
    out = [Job(skill.on(view), view, ref)]
    if view is not state:
        out += [Job(s, view, ref) for s in links.followers(skill, view) if s.name != skill.name and any(main.get(c) is None for c in s.produces if view.get(c) is not None)]
    return out


_FIGURE = lazy(r"\d+(?:,\d{3})*(?:\.\d+)?(?:[-:]\d\d)*")


def so_far(text: str, jobs: Sequence[Job], ref: str, lang: str) -> str:
    """`text`, an answer, with a word that the work is not done when it says a result that is not confirmed yet."""
    say, open_ = _Words(lang), [j for j in jobs if j.ref != "main" and (ref == "main" or j.ref == ref)]
    if any(w in text for w in (say(*_OPEN_NOW), say(*_NOT_DONE))):
        return text
    said = set(_FIGURE.findall(text))
    for j in open_:
        for cid in getattr(j.state, "early", ()):
            c = j.state.get(cid)
            shown = {format(c.value, ","), j.skill.shown(cid, c.value) if isinstance(j.skill, SpecSkill) else ""} if _number(c.value) else {str(c.value)}
            for v in shown:
                found = _FIGURE.findall(str(v))
                if found and set(found) <= said and (len(found[0]) > 2 or (c.label or "").lower() in text.lower()):
                    return f"{text}{chr(10) if chr(10) in text else ' '}{say(*_OPEN_NOW)}"
    return text


_OPEN_NOW = ("작업이 끝나지 않아 지금 조건으로 계산한 값입니다.", "The work is still open; this is computed from what is set now.")
_NOT_DONE = ("작업이 끝나지 않아", "The work is still open")


def _suppose(skill: Skill, base: State, claims: Iterable[Claim]) -> State:
    trial = base.copy()
    trial.correct_all([c.clone() for c in claims])
    return _finish(skill, trial)


def _results(skill: Skill, state: State) -> Dict[str, Any]:
    return {cid: state.get(cid).value for cid in skill.produces
            if state.get(cid) is not None and state.get(cid).status == CONFIRMED}


class _Words:
    """The sentences of the answers, in Korean or English."""

    def __init__(self, lang: str):
        self.ko = i18n.template_lang(lang) == "ko"

    def __call__(self, ko: str, en: str) -> str:
        return ko if self.ko else en

    def value(self, skill: Skill, cid: str, v: Any) -> str:
        v = skill.shown(cid, v) if isinstance(skill, SpecSkill) else v
        if isinstance(v, (list, tuple)):
            return ", ".join(map(str, v))
        return i18n.number(v) if _number(v) else str(v)

    def exact(self, skill: Skill, cid: str, v: Any) -> str:
        """A value asked for by itself: every digit there is, not a rounded one."""
        return format(v, ",") if _number(v) else self.value(skill, cid, v)

    def named(self, skill: Skill, state: State, cid: str, v: Any) -> str:
        c = state.get(cid)
        label, shown = (c.label if c is not None else "") or cid, self.value(skill, cid, v)
        return shown if shown.startswith(label + " ") else f"{label} {shown}"

    def supposed(self, skill: Skill, state: State, c: Claim) -> str:
        """"수량 20 → 30", or "예산 30만원" when there was none."""
        old = state.get(c.id)
        if old is None or old.value is None:
            return f"{c.label or c.id} {self.value(skill, c.id, c.value)}"
        return f"{old.label or c.id} {self.value(skill, c.id, old.value)} → {self.value(skill, c.id, c.value)}"

    def moved(self, skill: Skill, state: State, cid: str, old: Any, new: Any) -> str:
        """"소계 300,000 → 450,000"; a sentence of a value is only said as it would be."""
        label = state.get(cid).label or cid
        if str(new).startswith(label + " "):
            return f"{self.value(skill, cid, old)} → {self.value(skill, cid, new)}" if old is not None else str(new)
        if old is None:
            return f"{label} {self.value(skill, cid, new)}"
        if _number(new) and _number(old) or len(f"{old}{new}") < 24:
            return f"{label} {self.value(skill, cid, old)} → {self.value(skill, cid, new)}"
        return f"{label} ‘{self.value(skill, cid, new)}’" if self.ko else f"{label} “{self.value(skill, cid, new)}”"

    def nth(self, req: str) -> str:
        tail = req.rpartition(".")[2]
        if not tail.isdigit():
            return ""
        nth = i18n.ordinal(int(tail), "ko" if self.ko else "en")
        return f"{nth} 요청" if self.ko else f"your {nth} request"

    def unfinished(self, job: Job) -> str:
        if not getattr(job.state, "early", None) and not job.skill.pending(job.state):
            return ""
        return self(*_OPEN_NOW)


def _rows(skill: Skill, ids: List[str], state: State) -> List[str]:
    """At most MAX_ROWS of `ids`: the decisions first, then the results closest to them, in the skill's order."""
    if len(ids) <= MAX_ROWS:
        return ids
    ranked = sorted(ids, key=lambda c: (state.get(c).type != DECISION, -ids.index(c)))[:MAX_ROWS]
    return [c for c in ids if c in ranked]


# --- the answers ---------------------------------------------------------------------------------------------------------
_MUCH = lazy(r"몇 ?(?:%|퍼센트|프로|배)|얼마나|얼마(?:를|가)? ?(?:더|덜)|\bhow much (?:more|less|higher|lower)\b|\bwhat percent|\bby how\b")


def _what_if(text: str, job: Job, say: _Words) -> Optional[str]:
    t, skill = text.lower(), job.skill
    if not supposes(t) or not isinstance(skill, SpecSkill) and not _OUTCOME.search(t):
        return None
    premise = _premise(text)
    beside = ""
    doubt = skill.percent_doubt(premise, job.state) if isinstance(skill, SpecSkill) else None
    if doubt is not None:  # "금리가 10% 오르면" on 4%: a part of it, as said; what points would be is said too
        points = skill.interpret(relative.as_points(premise, doubt[0]), "probe", job.state, 0)
        premise = relative.as_ratio(premise, doubt[0])
        if points:
            words = i18n.number(abs(doubt[0].amount))
            beside = say(f"{words}%p를 말씀하신 것이면 ‘{words}%p’라고 보내 주세요. 그때는 {i18n.number(points[0].value)}%로 계산합니다.",
                         f"If you meant {words} points, say “{words} points”: that would be {i18n.number(points[0].value)}%.")
    claims = [c for c in skill.interpret(premise, "probe", job.state, 0) if job.state.get(c.id) is not None
              or any(settled._at(n.lower(), t) for n in skill.names(c.id))]
    got = suppose(t, job, claims, skill.refused(premise, job.state), say)
    return " ".join(filter(None, [got, beside])) if got else None


def suppose(t: str, job: Job, claims: List[Claim], refused: List[str], say: _Words) -> Optional[str]:
    """What the results would be with `claims`, next to what they are; `t` is the question, for the result it asks about."""
    skill = job.skill
    kept = say("저장된 값은 그대로입니다.", "Nothing stored was changed.")
    if not claims:
        return " ".join([*refused, kept]) if refused else None
    base = _finish(skill, job.state.copy())
    if all(base.restated(c) for c in claims):
        same = ", ".join(say.named(skill, base, c.id, c.value) for c in claims)
        return " ".join([say(f"지금 값이 이미 {same}입니다.", f"That is what it is now: {same}."), *refused])
    trial = _suppose(skill, base, claims)
    offers.put(skill.name, job.ref, [(c.id, c.value) for c in claims])
    now, then = _results(skill, base), _results(skill, trial)
    moved = [c for c in then if not same_value(now.get(c), then[c])]
    beyond = []   # what the work that leans on this one comes to
    for s in links.followers(skill, base) if isinstance(skill, SpecSkill) else ():
        for c in [x for x in s.produces if x not in then and trial.get(x) is not None and trial.get(x).type == DECISION and _number(trial.get(x).value)]:
            if base.get(c) is not None and not same_value(base.get(c).value, trial.get(c).value):
                beyond.append(f"{s.kind_title} {say.moved(s, trial, c, base.get(c).value, trial.get(c).value)}")
    was = ", ".join(say.supposed(skill, base, c) for c in claims)
    out = [say(f"{i18n.josa(was, '으로/로')} 가정하면", f"With {was}:")]
    if moved:
        rows = ", ".join(say.moved(skill, trial, c, now.get(c), then[c]) for c in _rows(skill, moved, trial))
        rows = ", ".join([rows, *beyond[:MAX_ROWS]])
        out.append(say(f"{rows}입니다.", f"{rows}."))
        out += _difference(t, skill, base, now, then, moved, say)
    elif not skill.waiting(trial):
        out.append(say("결과는 달라지지 않습니다.", "the results stay the same."))
    out += skill.waiting(trial) + refused + [say("가정한 계산이라 저장된 값은 그대로입니다.", "This is only a what-if: nothing stored was changed.")]
    if say.unfinished(job):
        out.append(say.unfinished(job))
    return " ".join(out)


def _difference(t: str, skill: Skill, base: State, now: Dict[str, Any], then: Dict[str, Any], moved: List[str], say: _Words) -> List[str]:
    """How much the result asked about moves, in its own unit and as a percentage, for "얼마나 줄어?" and "몇 % 올라?"."""
    numbers = [c for c in moved if _number(now.get(c)) and _number(then[c])]
    if not numbers or not _MUCH.search(t):
        return []
    asked = [s.cid for s in _spoken(t, skill, base) if s.cid in numbers]
    decided = [c for c in numbers if base.get(c).type == DECISION] or numbers
    cid = asked[-1] if asked else decided[-1]
    by = round(then[cid] - now[cid], 6)
    label, size = base.get(cid).label or cid, i18n.number(abs(by))
    part = f"{i18n.number(round(abs(by) / abs(now[cid]) * 100, 2))}%" if now[cid] else ""
    return [say(f"{i18n.josa(label, '은/는')} {size}{f'({part})' if part else ''} {'늘어납니다' if by > 0 else '줄어듭니다'}.",
                f"The {label} goes {'up' if by > 0 else 'down'} by {size}{f' ({part})' if part else ''}.")]


_MOVED = lazy(r"(?:왜|이유|어째서).{0,30}(?:바뀌|바뀐|달라|올랐|오른|늘었|늘어|줄었|줄어|내렸|내린|떨어|커졌|작아|변했|변한)|(?:바뀌|바뀐|달라|올랐|오른|늘었|늘어난|줄었|줄어든|내린|커진|작아진|변한).{0,12}(?:왜|이유|때문)"
              r"|\bwhy\b.{0,40}\b(?:change[ds]?|go up|go down|went|increase[ds]?|decrease[ds]?|drop(?:ped)?|r[io]se|fall|fell|differ\w*)\b")


def _why_moved(text: str, job: Job, say: _Words, repo: Repo) -> Optional[str]:
    """"왜 합계가 바뀌었어?": the request that moved it last and the conditions that request changed."""
    t, skill = text.lower(), job.skill
    if not isinstance(skill, SpecSkill) or not _MOVED.search(t) or settled.CHANGE.search(re.sub(r"바뀌|내리|\bchanged?\b", " ", t)):
        return None
    state = _finish(skill, job.state.copy())
    ids = [cid for cid in dict.fromkeys(s.cid for s in _spoken(t, skill, state))] or [c for c in skill.produces if state.get(c) is not None and state.get(c).type == DECISION and _number(state.get(c).value)][-1:]
    if not ids:
        return None

    def moved_by(cid: str, lines: Dict[str, List[Claim]]) -> List[Tuple[str, List[Claim]]]:
        """The conditions that changed with the last change of `cid`."""
        new = lines[cid][-1]
        return [(k, v) for k, v in lines.items() if k not in skill.produces and k != cid and len(v) > 1 and (v[-1].from_ == new.from_ or v[-1].at == new.at)]

    asked = ids[:MAX_JOBS]
    lines = _lines(repo, job.ref, _owned_ids(job), lambda got: all(len(got.get(c, ())) > 1 and (c not in skill.produces or moved_by(c, got)) for c in asked))
    out = []
    for cid in asked:
        values = lines.get(cid) or []
        label = state.get(cid).label or cid
        if len(values) < 2:
            out.append(say(f"{i18n.josa(label, '은/는')} 바뀐 적이 없습니다. 처음부터 {say.exact(skill, cid, state.get(cid).value)}입니다.",
                           f"The {label} has not changed: it has been {say.exact(skill, cid, state.get(cid).value)} from the start."))
            continue
        old, new = values[-2], values[-1]
        causes = moved_by(cid, lines)
        because = ", ".join(f"{v[-1].label or k} {say.value(skill, k, v[-2].value)} → {say.value(skill, k, v[-1].value)}" for k, v in causes)
        if not because:
            later = [(k, v) for k, v in lines.items() if k in skill._items and len(v) > 1] if isinstance(skill, SpecSkill) else []
            later.sort(key=lambda r: r[1][-1].at)
            because = ", ".join(f"{v[-1].label or k} {say.value(skill, k, v[-2].value)} → {say.value(skill, k, v[-1].value)}" for k, v in later[-1:])
            causes = later[-1:]
        nth = say.nth(causes[0][1][-1].from_ if causes else new.from_)
        out.append(say(f"{i18n.josa(label, '은/는')} {say.value(skill, cid, old.value)}에서 {i18n.josa(say.value(skill, cid, new.value), '으로/로')} 바뀌었습니다." + (f" {nth}에서 {because}으로 바꾼 것이 이유입니다." if because else f" {nth}에서 바꿨습니다."),
                       f"The {label} went from {say.value(skill, cid, old.value)} to {say.value(skill, cid, new.value)}" + (f" because of {nth}: {because}." if because else f" in {nth}.")))
    return " ".join(out)


def _source(c: Claim, skill: Skill, say: _Words) -> str:
    if c.id in skill.produces:
        return ""
    if c.source_ref == DEFAULT:
        return say("기본값", "default")
    return say.nth(c.from_)


def _by_keyword(t: str, skill: Skill, state: State) -> List[Said]:
    """An input `t` calls by a word of its own that is no full name: "할인" for "할인율"."""
    if not isinstance(skill, SpecSkill):
        return []
    return [Said(*span, i["id"]) for i in skill.inputs if state.get(i["id"]) is not None for w in skill.called(i["id"])[:4] if not skill.owns(w)
            for span in [settled._at(w, t)] if span][:1]


def _why(text: str, job: Job, say: _Words) -> Optional[str]:
    t, skill = text.lower(), job.skill
    formula = explain.asked(t)
    if not _WHY.search(t) and not (formula and "=" not in t and not settled.CHANGE.search(t)):
        return None
    said = _spoken(t, skill, job.state) if not skill.pending(job.state) else []
    state = _finish(skill, job.state.copy())
    said = said or _spoken(t, skill, state) or _by_keyword(t, skill, state)
    ids = list(dict.fromkeys(s.cid for s in said))
    # "단가가 왜 15000원이야?": the value it has is no other subject
    bare = re.sub(r"[₩$]?\d[\d,.]*\s?(?:%|[가-힣]{1,3}?(?=이|인|야|예|으|로|\s|\?|$))?(?:이야|야|이에요|예요|인가요|인지|이죠|으로|로)?", lambda m: " " * len(m.group()), t)
    if formula:  # "세액 계산식 보여줘": the word for a formula names nothing either
        bare = re.sub(explain.FORMULA.pattern + r"(?:\s*(?:을|를|은|는|이|가|좀))?|값(?:은|이|을)?\s", lambda m: " " * len(m.group()), bare)
    bare = _SOURCE.sub(lambda m: " " * len(m.group()), bare)
    if ids and not _only_about(bare, said, skill, state):
        return None
    if not ids:
        if not _WHY_ONLY.search(t) and not (formula and _only_about(bare, said, skill, state)):
            return None
        built_on = {d for c in state for d in c.depends_on}
        ids = [c for c in skill.produces if c not in built_on][-1:]
        if formula:  # a sentence has no formula: the last amount it is made of does
            ids = [c for c in skill.produces if explain.rule(skill, state, c, say.ko)][-1:] or ids
    if formula:  # "세금 계산식" is the name of what the user wrote: how the tax came out is what is asked
        ids = [c.replace("own.f", "own.r", 1) if c.startswith("own.f") else c for c in ids]
    ids = [c for c in ids if c in skill.produces][:MAX_JOBS] or ids[:MAX_JOBS]
    out = []
    for cid in ids:
        c = state.get(cid)
        if c is None:
            continue
        label = c.label or cid
        value = say.value(skill, cid, c.value)
        deps = [state.get(d) for d in c.depends_on if state.get(d) is not None and state.get(d).status == CONFIRMED]
        if cid not in skill.produces or not deps:  # what was said, or what a rule or other work gives it
            if rules.why(skill, state, cid, say):
                out.append(rules.why(skill, state, cid, say))
                continue
            link = state.get(link_id(cid))
            if link is not None and link.source_ref:  # "단가가 왜 20500원이야?": the other work it follows
                out.append(say(f"{i18n.josa(label, '은/는')} {value}입니다. {say.nth(link.from_)}에서 {i18n.josa(str(link.value), '을/를')} 따라가도록 연결한 값입니다.",
                               f"{label}: {value}. {say.nth(link.from_)[:1].upper() + say.nth(link.from_)[1:]} linked it to the {link.value}."))
                continue
            source = _source(c, skill, say)
            out.append(say(f"{i18n.josa(label, '은/는')} {value}입니다." + (
                " 말씀하지 않으셔서 쓴 기본값입니다." if c.source_ref == DEFAULT else f" {source}에서 정한 값입니다." if source else ""),
                f"{label}: {value}." + (" You did not set it, so it is the default." if c.source_ref == DEFAULT
                                        else f" It was set in {source}." if source else "")))
            continue
        basis = []
        for d in deps:
            source = _source(d, skill, say)
            basis.append(say.named(skill, state, d.id, d.value) + (f"({source})" if say.ko else f" ({source})" if source else "")
                         if source else say.named(skill, state, d.id, d.value))
        out.append(say(f"{i18n.josa(label, '은/는')} {value}입니다. 근거: {', '.join(basis)}.",
                       f"{label}: {value}. It is built on {i18n.join(basis, 'en')}."))
        rule = explain.rule(skill, state, cid, say.ko)
        if rule:
            out.append(say(f"계산식: {rule}.", f"Formula: {rule}."))
    if out and say.unfinished(job):
        out.append(say.unfinished(job))
    return " ".join(out) or None


def _compare(text: str, job: Job, say: _Words) -> Optional[str]:
    t, skill = text.lower(), job.skill
    if not _COMPARE.search(t) or not isinstance(skill, SpecSkill):
        return None
    base = _finish(skill, job.state.copy())
    sets: List[Claim] = []
    for item in skill.inputs:  # several numbers of one input are read by goa.several
        said = [o for o in item.get("options", []) if skill._has(t, o.lower())
                or skill.shown(item["id"], o) != o and skill.shown(item["id"], o).lower() in t]
        if item["parse"] == "choice" and len(said) > 1:
            sets = [Claim(item["id"], item["type"], o, "probe", label=skill.label(item["id"])) for o in said]
    if not sets:
        return None
    cid = sets[0].id
    trials = [(c, _suppose(skill, base, [c])) for c in sets]
    found = [_results(skill, s) for _, s in trials]
    differ = [w for w in skill.produces if any(not same_value(f.get(w), found[0].get(w)) for f in found)]
    lines = []
    for (c, trial), f in zip(trials, found):
        rows = [say.named(skill, trial, w, f[w]) for w in _rows(skill, [w for w in differ if w in f], trial)]
        body = ", ".join(rows) or say("결과가 같습니다", "the same results")
        lines.append(f"- {say.named(skill, trial, cid, c.value)}: {' '.join([body, *skill.waiting(trial)])}")
    now = base.get(cid)
    if now is not None:
        lines.append(say(f"지금 값은 {say.value(skill, cid, now.value)}이고 바꾸지 않았습니다.",
                         f"It is {say.value(skill, cid, now.value)} now, and nothing was changed."))
    return "\n".join([say(f"{base.get(cid).label if now is not None else skill.label(cid)}별 결과입니다.", "Here they are side by side."),
                      *lines])


class _NoAnswer(Exception):
    """Why a limit cannot be given, as a sentence."""


def _limit(text: str, job: Job, say: _Words) -> Optional[str]:
    t, skill = text.lower(), job.skill
    if isinstance(skill, lists.ListSkill):
        t = skill._clear(t).lower()
    if not isinstance(skill, SpecSkill) or not _HOW_FAR.search(t) or not _asks(t):
        return None
    base = _finish(skill, job.state.copy())
    said = _spoken(t, skill, base)
    results = [s for s in said if s.cid in skill.produces and _number(base.get(s.cid).value)]
    numbers = [n for n in _tokens(t) if n.value is not None and not any(s.start <= n.start < s.end for s in said)]
    if not results or len(numbers) != 1:
        return None
    n = numbers[0]
    before = [s for s in said if s.end <= n.start]
    if not before and supposes(t) and re.match(r"\s?[가-힣%]{0,3}?(?:이라면|라면|이면|면)(?:은|요)?[\s,]", t[n.end:]) and skill.interpret(_premise(text), "probe", job.state, 0):
        return None  # "20년이면 월 상환액이 얼마야?": a condition is supposed, and the result asked for comes after it
    if before and before[-1].cid not in skill.produces:
        return None  # "수량이 30이면 합계가 얼마야?": the amount is said of the input
    out = before[-1].cid if before and before[-1] in results else results[0].cid
    # what the amount is and which way it bounds: the words right around it
    near = t[max(0, n.start - 24):n.end + 24]
    up = bool(_AT_LEAST.search(near)) and not _AT_MOST.search(near)
    exact = not up and not _AT_MOST.search(near) and not re.search(r"최대|최소|까지|\b(?:max|most|least|highest|lowest|largest|smallest)", t)
    if not up and not _AT_MOST.search(near) and not (_GOAL.search(t) or _IF_KO.search(t) or re.search(r"맞추|맞춰|\bto (?:get|make|have|be)\b", t)):
        return None
    left = t[:n.start] + " " * (n.end - n.start) + t[n.end:]
    left = re.sub(r"(?<=\s)(?:원|won\b)", " ", left) if left[n.end:n.end + 1] == "원" else left
    asked = [s.cid for s in said if s.cid in skill._items]
    if not asked:
        for h in sorted(_unit_hits(skill, left, n.end)):
            asked.append(h[1])
    if not asked:
        asked = _part_named(skill, base, left, out)
    numeric = [c for c in dict.fromkeys(asked) if skill._items[c]["parse"] == "number"]
    label = base.get(out).label or out
    if len(numeric) != 1:
        names = ", ".join(skill.label(c) for c in skill._items if skill._items[c]["parse"] == "number"
                          and out in base.dependents([c]))
        return say(f"{i18n.josa(label, '을/를')} 맞추려고 바꿀 항목을 알려 주세요: {names}.",
                   f"Tell me which value to change for the {label}: {names}.")
    cid = numeric[0]
    try:
        return _exactly(skill, base, cid, out, n.value, say) if exact else _furthest(skill, base, cid, out, n.value, up, say)
    except _NoAnswer as e:
        return str(e)


def _unit_hits(skill: SpecSkill, t: str, start: int) -> List[Tuple[int, str]]:
    """Inputs named only by what is counted: "몇 명까지", "how many units"."""
    out = []
    for m in re.finditer(r"(?:몇|얼마)\s?([^\s?]+)|how (?:many|much|long) ([a-z ]+)", t):
        words = m.group(1) or m.group(2)
        for cid, keys in skill._num_keywords:
            if any(words.startswith(k) and k != "원" for k in keys):
                out.append((m.start(), cid))
    return out


def _furthest(skill: SpecSkill, base: State, cid: str, out: str, goal: Any, up: bool, say: _Words) -> str:
    """The furthest value of the input `cid` that keeps the result `out` at or below `goal` (`up`: at or above),
    found by halving its range. The result must move one way only over the range; if not, no limit is claimed."""
    label, name = skill.label(cid), base.get(out).label or out
    if out not in base.dependents([cid]):
        raise _NoAnswer(say(f"{i18n.josa(label, '은/는')} {name}에 영향을 주지 않습니다.", f"The {label} does not change the {name}."))
    curve = seek.Curve(skill, base, cid, out)
    try:
        return _bound(curve, label, name, goal, up, say)
    except seek.TooMany:
        raise _NoAnswer(say("계산 횟수가 한도를 넘어 답을 찾지 못했습니다.", "I stopped looking: it takes too many computations."))


def _bound(curve: "seek.Curve", label: str, name: str, goal: Any, up: bool, say: _Words) -> str:
    skill, cid, seen, at, result = curve.skill, curve.cid, curve.seen, curve.at, curve.result
    ks = curve.points()
    if len(ks) < 2:
        raise _NoAnswer(say(f"{i18n.josa(name, '을/를')} 계산할 수 있는 {label} 값이 없습니다.", f"No {label} gives a usable {name}."))
    rises, falls = curve.moves(ks)
    if rises and falls:
        raise _NoAnswer(say(f"{label}에 따라 {i18n.josa(name, '이/가')} 늘기도 줄기도 해서 한도를 하나로 정할 수 없습니다.",
                            f"The {name} goes both up and down with the {label}, so there is no single limit."))
    ok = (lambda k: result(k) is not None and result(k) >= goal) if up else (lambda k: result(k) is not None and result(k) <= goal)
    good, bad = (ks[-1], ks[0]) if rises == up else (ks[0], ks[-1])  # the end of the range that meets the goal, if any
    show = lambda k: say.value(skill, cid, at(k))  # noqa: E731
    shown = i18n.number(goal)
    bound = say(f"{shown} {'이상' if up else '이하'}", f"{'at least' if up else 'at most'} {shown}")
    if not ok(good):
        raise _NoAnswer(say(f"{i18n.josa(label, '을/를')} {show(good)}까지 바꿔도 {i18n.josa(name, '은/는')} {i18n.number(seen[good])}라서 {bound}로 맞출 수 없습니다.",
                            f"Even with {label} {show(good)} the {name} is {i18n.number(seen[good])}, so it cannot be {bound}."))
    if ok(bad):
        raise _NoAnswer(say(f"{i18n.josa(label, '이/가')} {show(ks[0])}부터 {show(ks[-1])}까지 어떤 값이어도 {i18n.josa(name, '은/는')} {bound}입니다.",
                            f"The {name} is {bound} whatever the {label} is, from {show(ks[0])} to {show(ks[-1])}."))
    first_bad = bad
    good, bad = curve.edge(good, bad, lambda v: v is not None and (v >= goal if up else v <= goal))
    _log.info("limit of %s for %s %s %s: %s after %d computations", cid, curve.out, ">=" if up else "<=", goal, at(good), len(seen))
    offers.put(skill.name, "", [(cid, at(good))])
    most = first_bad > good
    next_value = result(bad)
    text = say(f"{i18n.josa(name, '이/가')} {i18n.josa(bound, '이/가')} 되는 {label}의 {'최댓값' if most else '최솟값'}은 {show(good)}입니다. 이때 {i18n.josa(name, '은/는')} {i18n.number(seen[good])}",
               f"The {'highest' if most else 'lowest'} {label} that keeps the {name} {bound} is {show(good)}: the {name} is then {i18n.number(seen[good])}")
    if next_value is not None:
        text += say(f"이고, {show(bad)}이면 {i18n.number(next_value)}입니다.", f", and {i18n.number(next_value)} with {show(bad)}.")
    else:
        text += say("입니다.", ".")
    return text + " " + say("저장된 값은 바꾸지 않았습니다.", "Nothing stored was changed.")


def _exactly(skill: SpecSkill, base: State, cid: str, out: str, goal: Any, say: _Words) -> str:
    """Every value of the input `cid` that makes the result `out` exactly `goal`, else the nearest one."""
    label, name = skill.label(cid), base.get(out).label or out
    if out not in base.dependents([cid]):
        raise _NoAnswer(say(f"{i18n.josa(label, '은/는')} {name}에 영향을 주지 않습니다.", f"The {label} does not change the {name}."))
    curve = seek.Curve(skill, base, cid, out)
    spans, near = curve.equal(goal)
    show = lambda k: say.value(skill, cid, curve.at(k))  # noqa: E731
    shown, kept = say.exact(skill, out, goal), say("저장된 값은 그대로입니다.", "Nothing stored was changed.")
    for k in [a for a, _ in spans[:MAX_ROWS]] or ([near] if near is not None else []):
        offers.put(skill.name, "", [(cid, curve.at(k))])
    if spans:
        rows = [show(a) if a == b else say(f"{show(a)}부터 {show(b)}까지", f"{show(a)} to {show(b)}") for a, b in spans[:MAX_ROWS]]
        more = say(f" 등 {len(spans)}가지", f" and {len(spans) - MAX_ROWS} more") if len(spans) > MAX_ROWS else ""
        return " ".join([say(f"{i18n.josa(label, '이/가')} {' 또는 '.join(rows)}{more}이면 {i18n.josa(name, '이/가')} {shown}입니다.",
                             f"With the {label} at {' or '.join(rows)}{more}, the {name} is {shown}."), kept])
    if near is None:
        raise _NoAnswer(say(f"{i18n.josa(name, '을/를')} 계산할 수 있는 {label} 값이 없습니다.", f"No {label} gives a usable {name}."))
    return " ".join([say(f"{i18n.josa(name, '을/를')} 정확히 {i18n.josa(shown, '으로/로')} 만드는 {label} 값은 없습니다. 가장 가까운 값은 {show(near)}이고, 이때 {i18n.josa(name, '은/는')} {say.exact(skill, out, curve.seen[near])}입니다.",
                         f"No {label} makes the {name} exactly {shown}. The nearest is {show(near)}: the {name} is then {say.exact(skill, out, curve.seen[near])}."), kept])


def _part_named(skill: SpecSkill, base: State, t: str, out: str) -> List[str]:
    """The numeric inputs behind `out` that one word of `t` starts the name of: "할인" for "할인율"."""
    words = [re.sub(r"(?:을|를|은|는|이|가)$", "", w) or w for w in re.findall(r"[^\W\d_]{2,}", t)]
    found = [i["id"] for i in skill.inputs if i["parse"] == "number" and out in base.dependents([i["id"]])
             and any(n.startswith(w) and len(w) > 1 for x in skill.names(i["id"]) for n in x.lower().split() for w in words if w not in ("what", "how"))]
    return found if len(found) == 1 else []


def _is_it(text: str, job: Job, say: _Words) -> Optional[str]:
    """"수량이 30개야?": what it is, never a change."""
    t, skill = text.lower(), job.skill
    if not isinstance(skill, SpecSkill) or not _IS_IT.search(t) or settled.CHANGE.search(t) or _ORDER.search(t):
        return None
    said = {s.cid for s in _spoken(t, skill, job.state)}
    claims = [c for c in skill.interpret(text, "probe", job.state, 0) if c.id in said and job.state.get(c.id) is not None]
    if not claims:
        return None
    out = []
    for c in claims:
        old = job.state.get(c.id)
        same, value = same_value(old.value, c.value), say.exact(skill, c.id, old.value)
        out.append(say(f"{'네, ' if same else '아니요, '}{i18n.josa(old.label or c.id, '은/는')} {value}입니다.",
                       f"{'Yes' if same else 'No'}, the {old.label or c.id} is {value}."))
    return " ".join(out)


def _held(text: str, job: Job, say: _Words) -> Optional[str]:
    """The one value a question comes down to (see `explain.plainly`), with what VAT makes of it."""
    skill, state = job.skill, _finish(job.skill, job.state.copy())
    said = [s for s in _spoken(text.lower(), skill, state) if state.get(s.cid).status == CONFIRMED]
    if len({s.cid for s in said}) != 1 or not _only_about(text.lower(), said, skill, state):
        return None
    c = state.get(said[0].cid)
    unit = "%" if getattr(skill, "_items", {}).get(c.id, {}).get("unit") == "%" else ""
    source = _source(c, skill, say)
    more = explain.beside(skill, c.id, state, say.ko)
    if not more and source:
        more = say(" 말씀하지 않으셔서 쓴 기본값입니다." if c.source_ref == DEFAULT else f" {source}에서 정한 값입니다.",
                   " You did not set it, so it is the default." if c.source_ref == DEFAULT else f" It was set in {source}.")
    value = say.exact(skill, c.id, c.value) + unit
    return say(f"{i18n.josa(c.label or c.id, '은/는')} {value}입니다.{more}", f"The {c.label or c.id} is {value}.{more}")


def _value_of(text: str, job: Job, say: _Words) -> Optional[str]:
    """"견적 합계 얼마야?": a value the work holds, called by one word of its name."""
    t, skill = text.lower(), job.skill
    if not isinstance(skill, SpecSkill) or settled.CHANGE.search(t) or _ORDER.search(t) or settled.another(t, skill):
        return None
    if job.ref == "main" and settled.asked_values(text, [skill], job.state):
        return None  # said by its full name: `Agent._tell_values` answers, with the request it came from
    said = [s for s in _spoken(t, skill, job.state) if job.state.get(s.cid).status == CONFIRMED]
    if not said or not _only_about(t, said, skill, job.state):
        return None
    rows = [job.state.get(cid) for cid in dict.fromkeys(s.cid for s in said)]
    out = " ".join(say(f"{i18n.josa(c.label or c.id, '은/는')} {say.exact(skill, c.id, c.value)}입니다.",
                       f"The {c.label or c.id} is {say.exact(skill, c.id, c.value)}.") for c in rows)
    early = getattr(job.state, "early", set())
    left = [job.state.get(cid).label or cid for cid in skill.produces if cid in early]
    if left and not early.intersection(c.id for c in rows) and any(c.type in (FINDING, DECISION) for c in rows):   # settled, and the rest is not
        out += say(f" {i18n.josa(', '.join(left[:3]), '은/는')} 아직 진행 중입니다.", f" The {i18n.join(left[:3], 'en')} {'is' if len(left) == 1 else 'are'} still in progress.")
    return out


# --- the past ---------------------------------------------------------------------------------------------------------------
def _lines(repo: Repo, ref: str, ids: Iterable[str], enough: Optional[Callable[[Dict[str, List[Claim]]], bool]] = None) -> Dict[str, List[Claim]]:
    """Claim id -> its confirmed values on the way to `ref`, oldest first, a value that stayed the same once.

    Read from the newest commit back, and no further than `enough` says: why a value moved last is in the last few commits
    of a long conversation. A run of one value is told by the claim that began it."""
    ids, back = set(ids), {}   # newest first
    for sha, _ in repo.first_parents(ref, MAX_COMMITS):
        state, moved = repo.read_state(sha, shared=True), False
        for cid in ids:
            c = state.get(cid)
            if c is None or c.status != CONFIRMED:
                continue
            runs = back.setdefault(cid, [])
            if runs and (runs[-1] is c or same_value(runs[-1].value, c.value)):
                runs[-1] = c
            else:
                runs.append(c)
                moved = moved or len(runs) > 1
        if moved and enough is not None and enough({k: v[::-1] for k, v in back.items()}):
            break
    return {k: [c.clone() for c in reversed(v)] for k, v in back.items()}


def _owned_ids(job: Job) -> List[str]:
    return [c.id for c in job.state if c.type not in (REQUEST, PROGRESS) and "#" not in c.id and job.skill.names(c.id)]


def _changes(text: str, job: Job, say: _Words, repo: Repo) -> Optional[str]:
    """"지금까지 뭐가 바뀌었어?": each value that is not what it was first, inputs before results."""
    t, skill = text.lower(), job.skill
    if not _CHANGED.search(t) or _ORDER.search(t) or undo_asked(t):
        return None
    lines = _lines(repo, job.ref, _owned_ids(job))
    moved = [cid for cid in lines if len(lines[cid]) > 1]
    title = skill.title_on("", job.state)
    if not moved:
        return say(f"{title}에서 바뀐 값이 없습니다.", f"Nothing has changed in the {title}.")

    def row(cid: str) -> str:
        values = lines[cid]
        shown = values if len(values) <= 4 else [values[0], *values[-3:]]
        path = " → ".join(say.value(skill, cid, c.value) for c in shown)
        nth = say.nth(values[-1].from_)
        return f"{values[-1].label or cid} {path}" + ((f"({nth})" if say.ko else f" ({nth})") if nth else "")

    inputs = [c for c in _owned_ids(job) if c in moved and c not in skill.produces]
    results = _rows(skill, [c for c in skill.produces if c in moved], job.state)
    parts = []
    if inputs:
        parts.append(say("바뀐 조건: ", "Changed: ") + ", ".join(map(row, inputs)) + ".")
    if results:
        parts.append(say("달라진 결과: ", "Results: ") + ", ".join(map(row, results)) + ".")
    return " ".join(parts)


def _original(text: str, job: Job, say: _Words, repo: Repo) -> Optional[str]:
    """"원래 수량이 몇 개였어?": what the value was, and how it came to what it is."""
    t, skill = text.lower(), job.skill
    if not _WAS.search(t) or not _asks(t) or _ORDER.search(t) or settled.CHANGE.search(t):
        return None
    said = _spoken(t, skill, job.state)
    if not _WAS.search(_bare(t, said, skill)):
        return None
    if not said or not _only_about(t, said, skill, job.state):
        return None
    lines = _lines(repo, job.ref, {s.cid for s in said})
    out = []
    for cid in dict.fromkeys(s.cid for s in said):
        values = lines.get(cid) or []
        if not values:
            continue
        label = values[-1].label or cid
        if len(values) == 1:
            out.append(say(f"{i18n.josa(label, '은/는')} 처음부터 {say.value(skill, cid, values[0].value)}입니다. 바뀐 적이 없습니다.",
                           f"The {label} has always been {say.value(skill, cid, values[0].value)}."))
            continue
        path = " → ".join(say.value(skill, cid, c.value) + (f"({say.nth(c.from_)})" if say.ko else f" ({say.nth(c.from_)})")
                          for c in values)
        out.append(say(f"{i18n.josa(label, '은/는')} 처음에 {say.value(skill, cid, values[0].value)}이었습니다. {path} 순으로 바뀌었습니다.",
                       f"The {label} was {say.value(skill, cid, values[0].value)} at first: {path}."))
    return " ".join(out) or None


class Piece(NamedTuple):
    """One time a piece of work was done from its start, corrections of it included."""
    request: str
    state: State


def _pieces(repo: Repo, skill: Skill) -> List[Piece]:
    """Every time `skill`'s work was started and merged into main, oldest first, each with its last state."""
    starts: List[Tuple[str, str]] = []   # (request, main before it)
    for sha, parent in reversed(repo.first_parents("main", MAX_COMMITS)):
        opened = _opening(repo, sha, parent)
        if opened is None or opened[1].get("Corrects") or opened[1].get("Chooses") or opened[1].get("Keeps"):
            continue
        request = opened[1].get("Request", "")
        c = repo.read_state(sha, shared=True).get(request)   # looked at only: a long conversation has many
        if c is not None and (c.source_ref == "starts:" + skill.name if c.source_ref.startswith("starts:") else skill.owns(reading(str(c.value or "")))):
            starts.append((request, parent or sha))
    ends = [parent for _, parent in starts[1:]] + ["main"]
    gone = {c.id for c in repo.read_state("main", shared=True).of(REQUEST) if c.source_ref.startswith("deleted:")}   # see goa.removal
    return [Piece(req, repo.read_state(end)) for (req, _), end in zip(starts, ends) if req not in gone]


def _opening(repo: Repo, sha: str, parent: Optional[str]) -> Optional[Tuple[str, Dict[str, str]]]:
    """(sha, trailers) of the first commit of the branch the merge `sha` brought in; None when it is no merge."""
    second = [p for p in repo.parents(sha) if p != parent]
    if not second or not parent:
        return None
    commits = repo.log(f"{parent}..{second[0]}", n=MAX_COMMITS)
    return (commits[-1][0], trailers(commits[-1][1])) if commits else None


def trailers(body: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in body.splitlines()[1:]:
        k, sep, v = line.partition(": ")
        if sep and k and not k[0].isspace():
            out[k.strip()] = v.strip()
    return out


def _nth_piece(text: str, job: Job, say: _Words, repo: Repo) -> Optional[str]:
    """"첫 번째 견적서 합계가 얼마였지?": a value of that piece of work, not of the one main holds now."""
    t, skill = text.lower(), job.skill
    if not _NTH.search(t) or not _asks(t) or settled.CHANGE.search(t) or not skill.owns(text):
        return None
    first = _NTH.search(t)
    rest = t[first.end():].lstrip()
    for name in sorted({skill.title_on("", job.state).lower(), *getattr(skill, "triggers", ())}, key=len, reverse=True):
        if rest.startswith(name):  # the name of the work says no value of it: "페인트 작업" is no "작업 일수"
            at = len(t) - len(rest)
            size = len(name) + len(re.match(r"[가-힣]{0,3}(?=\s|$)|", rest[len(name):]).group())  # "견적서의"
            t = t[:at] + " " * size + t[at + size:]
            break
    said = _spoken(t, skill, job.state)
    m = _NTH.search(_bare(t, said, skill))
    if m is None:
        return None
    if not said or not _only_about(t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():], said, skill, job.state):
        return None
    pieces = _pieces(repo, skill)
    g = m.groupdict()
    n = _ORDINAL_KO.get(g["ko"] or "") or _ORDINAL_EN.get(g["en"] or "") or int(g["n"] or 0) or (1 if g["start"] else len(pieces) - 1)
    title = skill.title_on("", job.state)
    if not 1 <= n <= len(pieces):
        return say(f"끝난 {title} 작업은 {len(pieces)}건이라 말씀하신 작업이 없습니다.",
                   f"There are {len(pieces)} finished pieces of that work ({title}), so I can't find the one you mean.")
    piece = pieces[n - 1]
    main = repo.read_state("main")
    if n < len(pieces) and any(c.endswith(f"@{_num(piece.request)}") for c in main.claims):  # as it is now, corrections included
        held = State()
        for c in main:
            if c.id.endswith(f"@{_num(piece.request)}"):
                c = c.clone()
                c.id = c.id.partition("@")[0]
                held.put(c)
        piece = Piece(piece.request, held)
    rows = [say.named(skill, piece.state, cid, piece.state.get(cid).value) for cid in dict.fromkeys(s.cid for s in said)
            if piece.state.get(cid) is not None]
    nth = i18n.ordinal(n, "ko" if say.ko else "en")
    return say(f"{nth} {title}: {', '.join(rows)}입니다({say.nth(piece.request)}).",
               f"The {nth} {title}: {', '.join(rows)} (from {say.nth(piece.request)}).") if rows else None


def _names_input(t: str, skill: Skill) -> bool:
    """Whether `t` says a name of an input of `skill` that is no unit."""
    return any(settled._at(n.lower(), t) for i in getattr(skill, "inputs", ()) for n in skill.names(i["id"]) if len(n) > 1)


# --- the door ---------------------------------------------------------------------------------------------------------------
def answer(text: str, jobs: Sequence[Job], skills: Sequence[Skill], repo: Repo, lang: str) -> Optional[Reply]:
    """The answer to a question about `jobs` (open work first, then what main holds), or None when `text` is
    something else: a request, a change, or a question about something they do not hold."""
    asked_as, text = text, explain.plainly(text, [j.skill for j in jobs])
    t = text.lower()
    if not jobs or not (_asks(t) or _CHANGED.search(t) or explain.asked(t)):
        return None
    if text != asked_as.strip():  # "부가세율이 몇 퍼센트로 계산된 거야?": about work there is, whatever its words name besides
        for j in jobs:
            said = _held(text, j, _Words(lang))
            if said:
                return Reply("value", said, j.ref)
    own = {s.name for s in settled.owners(skills, text)}
    among = [j for j in jobs if j.skill.name in own] if own else list(jobs)
    if own and not among:
        theirs_ = {s.name for s in settled.about_held(text, [(j.skill, j.state) for j in jobs])}
        if theirs_:
            among, own = [j for j in jobs if j.skill.name in theirs_], set()
    if own and supposes(t):  # "만약 택시가 1만원이면 견적 합계는?": the premise is about a value of the other work
        said = _premise(text).lower()
        theirs = [j for j in jobs if j not in among and _names_input(said, j.skill)]
        if theirs and not any(_names_input(said, j.skill) for j in among):
            among, own = theirs, set()
    among = among or [j for j in jobs if isinstance(j.skill, lists.ListSkill) and j.skill.owns(text)]
    if not among or any(settled.another(text, j.skill) for j in among if j.skill.name in own):
        return None  # work of its own, which none of these is
    if not own:
        among = [j for j in among if settled.named(text, [j.skill], j.state)] or among
    say = _Words(lang)
    for kind, read in (("history", lambda j: _nth_piece(text, j, say, repo)), ("why", lambda j: _why_moved(text, j, say, repo)), ("history", lambda j: _changes(text, j, say, repo)),
                       ("history", lambda j: _original(text, j, say, repo)), ("why", lambda j: _why(text, j, say)),
                       ("limit", lambda j: _limit(text, j, say)), ("compare", lambda j: _compare(text, j, say)),
                       ("what-if", lambda j: _what_if(text, j, say)), ("check", lambda j: _is_it(text, j, say)),
                       ("value", lambda j: _value_of(text, j, say))):
        found = [(j, said) for j, said in ((j, read(j)) for j in among) if said]
        if found:
            _log.info("%s question about %s", kind, [j.skill.name for j, _ in found])
            if len({said for _, said in found}) == 1:  # a formula built on two jobs is answered by both alike
                return Reply(kind, found[0][1], found[0][0].ref)
            return Reply(kind, "\n".join(f"{j.skill.title_on('', j.state)}: {said}" for j, said in found[:MAX_JOBS]), found[0][0].ref)
    return None


# --- taking back a correction --------------------------------------------------------------------------------------------------
class Correction(NamedTuple):
    request: str
    branch: str                                 # the open branch it is on, or "main"
    skill: Skill
    before: List[Tuple[str, Optional[Claim]]]   # (claim id, the claim before it; None: the correction added it)
    past: List[str]                             # ids of the superseded claims the state held before it


def last_correction(text: str, repo: Repo, open_: Sequence[Tuple[str, str, Skill]], skills: Sequence[Skill], whole_work: bool = False) -> Optional[Correction]:
    """The latest correction that is still in effect, on an open branch (`open_`: branch, base, skill) or on main; of
    the inputs `text` names, when it names some (`whole_work`: of the works `skills` are, whatever of them was changed). One already taken back is passed over, and so is one of work that
    was started again since: its values are not the ones main holds."""
    t = text.lower()
    undone: set = set()
    named = set() if whole_work else {cid for s in skills if s.settled for cid in _names_in(t, s)}

    def read(sha: str, body: str, opening: bool) -> Optional[Tuple[str, List[Tuple[str, Optional[Claim]]], List[str]]]:
        tr = trailers(body)
        req = tr.get("Request", "")
        if tr.get("Undoes"):
            undone.update(x.strip() for x in tr["Undoes"].split(","))
            return None
        if not req or req in undone or opening and not tr.get("Corrects"):
            return None
        new, old = repo.read_state(sha), repo.read_state(f"{sha}^")
        rows = [(c.id, old.get(c.id)) for c in new
                if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and c.from_ == req and not _readable_alias(c.id)
                and not links.computed(new, c) and (old.get(c.id) is None or not same_value(old.get(c.id).value, c.value))]
        rows = [(cid, c) for cid, c in rows if not named or cid in named]
        return (req, rows, [c.id for c in old if "#" in c.id]) if rows else None

    def owner(rows: List[Tuple[str, Optional[Claim]]]) -> Optional[Skill]:
        return next((s for s in skills if s.settled and s.names(rows[0][0])), None)

    found: List[Correction] = []
    commits = [(sha, body, i == len(log_) - 1, branch, skill) for branch, base, skill in open_
               for log_ in [repo.log(f"{base}..refs/heads/{branch}", n=MAX_COMMITS)] for i, (sha, body) in enumerate(log_)]
    for sha, body, opening, branch, skill in sorted(commits, key=lambda c: -_num(trailers(c[1]).get("Request", ""))):
        hit = read(sha, body, opening)
        if hit:
            found.append(Correction(hit[0], branch, skill, *hit[1:]))
            break

    def merged() -> Iterator[Correction]:
        restarted: set = set()
        for sha, parent in repo.first_parents("main", MAX_COMMITS):
            second = [p for p in repo.parents(sha) if p != parent]
            if not parent or not second:
                continue
            branch = repo.log(f"{parent}..{second[0]}", n=MAX_COMMITS)
            for i, (c, body) in enumerate(branch):
                hit = read(c, body, i == len(branch) - 1)
                skill = owner(hit[1]) if hit else None
                if skill is not None and skill.name not in restarted:
                    yield Correction(hit[0], "main", skill, *hit[1:])
            tr = trailers(branch[-1][1]) if branch else {}
            if not tr.get("Corrects") and not tr.get("Chooses"):
                c = repo.read_state(sha).get(tr.get("Request", ""))
                words = reading(str(c.value or "")) if c is not None else ""
                restarted |= {s.name for s in settled.owners(skills, words)}

    last = next(merged(), None)
    if last is not None:
        found.append(last)
    return max(found, key=lambda c: _num(c.request)) if found else None


def _names_in(t: str, skill: Skill) -> List[str]:
    ids = [i["id"] for i in skill.inputs] if isinstance(skill, SpecSkill) else []
    return [cid for cid in ids if any(settled._at(n.lower(), t) for n in skill.names(cid))]


def _num(req: str) -> int:
    tail = req.rpartition(".")[2]
    return int(tail) if tail.isdigit() else 0
