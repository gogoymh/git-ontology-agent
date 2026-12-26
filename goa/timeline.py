"""The point in time a sentence means, read against the history of the work there is.

    두 번째 요청 상태로 / 첫 번째 요청 때 총액은?       by its number in the conversation
    할인 넣기 전 / 수량 바꾼 뒤                      by what was changed there
    총액이 495000원이던 때                          by a value it had
    단가가 제일 높았을 때                            by the highest or lowest value
    before the discount / after my second request / when the total was 495000

A moment is a request that changed an input of the work. Its values are read from the commit the request left, so what is
said of a point in time is what Git holds of it. This is the only place such words are read."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence

from . import arith, history, inquiry
from .ontology import ASSUMPTION, CONSTRAINT, State, same_value
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent


class Change(NamedTuple):
    cid: str
    old: Any       # None: it had none
    new: Any


class Moment:
    """One request that changed the work."""

    def __init__(self, n: int, skill: Any, left: State, changes: List[Change], undo: bool):
        self.n = n                 # the request
        self.changes = changes
        self.undo = undo           # it only took others back
        self._of: Any = (skill, left)
        self._state: Optional[State] = None

    @property
    def state(self) -> State:
        """The work as that request left it, computed to the end when it is asked for."""
        if self._state is None:
            skill, left = self._of
            self._state = inquiry._finish(skill.on(left) if hasattr(skill, "on") else skill, left.copy())
        return self._state


class Point(NamedTuple):
    at: int                # the index of the moment whose values are meant; -1: there is none like that
    target: int            # the moment the words name; its values are `at` unless "before" it is meant
    left: str              # the sentence without the words that say when
    said: str              # those words


def moments(a: "Agent", job: "inquiry.Job") -> List[Moment]:
    """Every request that changed an input of `job` since it began, oldest first; the first of them began it."""
    skill, repo = job.skill, a.repo
    open_ = [(t.branch, t.base, t.skill) for t in a.open_tasks()]
    spans: Dict[int, List[str]] = {}      # request -> its first and its last commit
    trailers: Dict[int, Dict[str, str]] = {}
    top: Dict[str, int] = {}
    for branch, n, sha, tr in reversed(history.rows(repo, open_)):   # oldest first
        if n < top.get(branch, 0):
            continue                      # a step of an earlier request, done after a later one came in
        top[branch] = n
        spans.setdefault(n, [sha, sha])[1] = sha
        trailers.setdefault(n, tr)
    out: List[Moment] = []
    seen: List[Dict[str, Any]] = []       # the inputs each moment left, to tell one that only went back
    for n in sorted(spans):
        first, last_ = spans[n]
        new = repo.read_state(last_)
        old = repo.read_state(f"{first}^")
        changes = _changes(skill, old, new, f"req.{n}")
        if changes:
            held = {c.id: c.value for c in new if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and skill.names(c.id)}
            went_back = held in seen
            seen.append(held)
            out.append(Moment(n, skill, new, changes, went_back or bool(trailers[n].get("Undoes"))))
    began = [k for k, m in enumerate(out) if len(m.changes) > 1 and all(c.old is None for c in m.changes)]
    return out[began[-1]:] if began and not hasattr(skill, "items") else out


def _changes(skill: Any, old: State, new: State, req: str) -> List[Change]:
    out = []
    for c in new:
        if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and c.from_ == req and skill.names(c.id):
            was = old.get(c.id)
            if was is None or not same_value(was.value, c.value):
                out.append(Change(c.id, was.value if was is not None else None, c.value))
    out += [Change(c.id, c.value, None) for c in old if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and skill.names(c.id) and new.get(c.id) is None]
    return out


def inputs_in(t: str, job: "inquiry.Job", state: Optional[State] = None) -> List[str]:
    """The inputs of `job` that `t` names, by their full names or by a word of their own ("할인" for "할인율")."""
    state = state or job.state
    said = [s.cid for s in inquiry._spoken(t, job.skill, state) if s.cid not in job.skill.produces]
    if said:
        return list(dict.fromkeys(said))
    return [s.cid for s in inquiry._by_keyword(t, job.skill, state)]


_NTH = rf"(?P<{{0}}>{'|'.join(inquiry._ORDINAL_KO)}|\d{{{{1,3}}}})\s?번째"
_REQUEST = r"(?:요청|메시지|말씀?|질문|정정|변경|수정|거|것|얘기|명령|지시)"
_BY_NUMBER = lazy(_NTH.format("o") + rf"\s*(?:{_REQUEST}\s*)?(?:을|를|의|으로)?\s*(?:한\s*|보낸\s*|넣은\s*)?(?P<side>직전|이전|전|때|상태|시점|뒤|후|직후|이후|까지)(?:에는|에|의|엔|으로|로)?(?=처럼|만|과|와|보다|였|이|부터|은|는|을|를|[^가-힣]|$)"
                  rf"|{_NTH.format('o2')}\s*{_REQUEST}(?:으로|로)"
                  rf"|\b(?P<sen>before|after|at|as of|to|in|by) (?:my |the |your )?(?P<oen>{'|'.join(inquiry._ORDINAL_EN)}) (?:request|message|change|correction)\b")
_BEFORE = lazy(r"(?:기|\s)\s*(?:이전|전)(?:에는|에|엔|의|까지|으로|로)?(?=\s|$|[,?!.])")
_AFTER = lazy(r"(?:[가-힣]*[은한뀐꾼인린춘]\s*(?:뒤|후|다음|이후|직후|때|상태|시점|걸|것|거)|\s(?:후|뒤|이후))(?:에는|에|엔|의|으로|로)?(?=\s|$|[,?!.])")
_BEFORE_EN = lazy(r"\b(?P<side>before|after|with) (?:(?:i|we|you) \w+ |adding |applying |changing |setting |putting in )?(?:the |my |a )?(?P<what>[a-z][a-z% -]{1,30}?)(?: (?:change|was \w+|were \w+|went \w+))?(?=\W*$|[,?])")
_HAD = lazy(rf"(?P<v>[₩$]?{arith.AMOUNT})\s?(?:%|원|개|명|일|[가-힣]{{1,2}}?)?\s?(?:이던|이었던|였던|던|이었을|였을)\s*(?:때|시점|상태|당시)(?:에는|에|엔|의|으로|로)?|\bwhen (?:the |my )?(?P<what>[a-z][a-z ]{{1,24}}?) (?:was|were) [₩$]?(?P<ven>{arith.AMOUNT})\b", re.IGNORECASE)
_MOST = lazy(r"(?:제일|가장)\s*(?:(?P<up>높|비싸|비쌌|많|컸|크|큰|길)|(?P<down>낮|쌌|싸|적|작|짧))[가-힣]*\s*(?:때|시점|당시)(?:에는|에|엔|의|으로|로)?|\bwhen (?:the |my )?[a-z ]{1,24}? (?:was|were) (?:the |at its )?(?:(?P<upen>highest|largest|biggest|most expensive)|(?P<downen>lowest|smallest|cheapest))\b")
_NOT_POINT = lazy(r"세전|세후|\d\s?(?:일|주|달|개월|년|시간|분)\s?(?:전|후|뒤)|(?:번|단계|회)\s?(?:전|이전)")


MAX_CHARS = 400


def speaks(t: str) -> bool:
    """Whether `t` can mean a point in time at all, before any history is read for it."""
    if len(t) > MAX_CHARS:
        return False
    return bool(_BY_NUMBER.search(t) or _HAD.search(t) or _MOST.search(t) or (_BEFORE_EN.search(t) if t.isascii() else _BEFORE.search(t) or _AFTER.search(t)))


def ordinal(said: str) -> int:
    said = re.sub(r"\s+", "", said)
    return inquiry._ORDINAL_KO.get(said) or inquiry._ORDINAL_EN.get(said) or (int(said) if said.isdigit() else 0)


def _last(ms: Sequence[Moment], ids: Sequence[str]) -> int:
    """The latest moment that changed one of `ids` and was no undo; the one that began the work does not count."""
    return next((k for k in range(len(ms) - 1, 0, -1) if not ms[k].undo and any(c.cid in ids for c in ms[k].changes)), -1)


def read(t: str, job: "inquiry.Job", ms: Sequence[Moment]) -> Optional[Point]:
    """The point in time `t` (lowercased) means in the history `ms` of `job`; None when it says none."""
    if not ms or len(t) > 200:
        return None
    cut = lambda m, start=None: re.sub(r"\s{2,}", " ", t[:m.start() if start is None else start] + " " + t[m.end():]).strip()  # noqa: E731
    m = _BY_NUMBER.search(t)
    if m:
        g = m.groupdict()
        n = ordinal(g["o"] or g["o2"] or g["oen"] or "")
        before = (g["side"] or "") in ("전", "이전", "직전") or g["sen"] == "before"
        known = [k for k, x in enumerate(ms) if x.n <= (n - 1 if before else n)]
        return Point(known[-1] if known and n <= _newest(ms, job) else -1, next((k for k, x in enumerate(ms) if x.n == n), -1), cut(m), m.group().strip())
    m = _HAD.search(t)
    if m:
        return _with_value(t, m, job, ms, cut(m))
    m = _MOST.search(t)
    if m:
        up = bool(m.group("up") or m.group("upen"))
        near = inquiry._spoken(t[:m.start()] if not t.isascii() else t, job.skill, ms[-1].state)
        ids = [s.cid for s in near][-1:] if not t.isascii() else [s.cid for s in near if s.start >= m.start()][:1]
        rows = [(x.state.get(cid).value, k) for cid in ids for k, x in enumerate(ms) if x.state.get(cid) is not None and inquiry._number(x.state.get(cid).value)]
        if not rows:
            return None
        k = (max if up else min)(rows, key=lambda r: r[0])[1]
        return Point(k, k, cut(m, near[-1].start if not t.isascii() else None), t[near[-1].start if not t.isascii() else m.start():m.end()].strip())
    if _NOT_POINT.search(t):
        return None
    m = _BEFORE_EN.search(t) if t.isascii() else None
    if m:
        ids = inputs_in(m.group("what"), job, ms[-1].state)
        k = _last(ms, ids)
        return Point(k - 1 if m.group("side") == "before" else k, k, cut(m), m.group().strip()) if k > 0 else None
    for pat, back in ((_BEFORE, 1), (_AFTER, 0)):
        m = pat.search(t) if not t.isascii() else None
        if not m:
            continue
        start = max(0, m.start() - 14)
        near = t[start:m.start() + 1]
        ids = inputs_in(near, job, ms[-1].state)
        k = _last(ms, ids) if ids else -1
        if k > 0:
            begins = min([start + s.start for s in inquiry._spoken(near, job.skill, ms[-1].state) if s.cid in ids] or [start + s.start for s in inquiry._by_keyword(near, job.skill, ms[-1].state)] or [m.start()])
            return Point(k - back, k, cut(m, begins), t[begins:m.end()].strip())
    return None


def _newest(ms: Sequence[Moment], job: "inquiry.Job") -> int:
    """The highest request number the conversation can have: what `job` was read at."""
    return max([ms[-1].n, *(inquiry._num(c.from_) for c in job.state if c.from_)])


def _with_value(t: str, m: Any, job: "inquiry.Job", ms: Sequence[Moment], left: str) -> Optional[Point]:
    try:
        v = arith.amount(re.sub(r"[₩$]", "", m.group("v") or m.group("ven")))
    except arith.ParseError:
        return None
    before = t[:m.start()] if m.group("v") else m.group("what")
    said = inquiry._spoken(before, job.skill, ms[-1].state)
    ids = [s.cid for s in said][-1:] or [c for c in job.skill.produces] + [c.cid for x in ms for c in x.changes]
    if "총액" in before and not said:
        ids = list(job.skill.produces)
    k = -1
    for i in range(len(ms) - 1, -1, -1):
        for cid in ids:
            c = ms[i].state.get(cid)
            if c is not None and inquiry._number(c.value) and abs(float(c.value) - float(v)) < 0.005:
                k = i
                break
        if k >= 0:
            break
    start = said[-1].start if said and m.group("v") else m.start()
    return Point(k, k, re.sub(r"\s{2,}", " ", t[:start] + " " + t[m.end():]).strip(), t[start:m.end()].strip())


__all__ = ["Change", "Moment", "Point", "inputs_in", "moments", "ordinal", "read", "speaks"]
