"""Going back and forth over corrections: "다시 적용해줘" after an undo, and "처음 상태로 되돌려줘".

Nothing is deleted. Both put values in with a new k2 correction; which ones is read from the commits: an undo names the
correction it took back (`Undoes`), a redo the undo it takes back (`Redoes`)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import inquiry, links, log, settled
from .patterns import lazy
from .inquiry import MAX_COMMITS, Correction, trailers
from .intake import reading
from .ontology import ASSUMPTION, CONSTRAINT, Claim, State, _readable_alias, same_value
from .skills import Skill

_log = log.get("history")

_REDO = lazy(r"(?:다시|도로|재)\s?(?:적용|실행|반영)(?:해|하자|할게|시켜)|(?:되돌린|취소한|물린) ?(?:거|것|걸)(?:를|을)?\s*(?:다시|취소|도로|되돌려)|되돌리기 ?(?:를 )?취소|다시 ?(?:원래|바꾼 ?값)[가-힣]*로 ?(?:해|돌려)"
                   r"|^\W*(?:please )?(?:redo|re-?apply|apply (?:it|that|them) again|do (?:it|that) again|put (?:it|that) back again|undo (?:the|that|your) undo)\b")
_FIRST = lazy(r"(?:맨 ?)?(?:처음|최초|첫|초기) ?(?:상태|값|거|것|걸|조건|버전|[가-힣]{2,5}(?=(?:으로|로)\s*(?:다시 )?(?:되돌|돌아|돌려|복구)))?(?:들)?(?:으로|로|대로)\s*(?:다시 )?(?:되돌려|되돌리자|돌려|돌아가|복구|초기화|해 ?줘|바꿔|가자)"
                    r"|(?:모두|전부|다|싹) ?(?:되돌려|원래대로|초기화)|초기화 ?(?:해|하자)|\b(?:back|return|revert|reset|restore)\b.*\b(?:first|original|initial|start|beginning)\b|\breset (?:it|everything|all)\b|\bundo (?:everything|all)\b")
_NOT = lazy(r"지 ?마|면|\bdon['’]?t\b|\bdo not\b|\bif\b|[?？]\s*$|할 ?수|\bhow\b")


_COUNT_KO = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
_COUNT_EN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "once": 1, "twice": 2}
_N_KO, _N_EN = rf"(?:{'|'.join(_COUNT_KO)}|\d{{1,4}})", rf"(?:{'|'.join(_COUNT_EN)}|\d{{1,4}})"
_BACK = r"(?:되돌|돌아가|돌려|복구|취소|물러|물려|없던|원래대로)"
_TIMES = lazy(rf"(?<![가-힣\d])(?P<a>{_N_KO})\s?(?:번|단계|회)\s?(?:전|이전|앞)(?![가-힣]*\s*(?:값|에는?)\b).*{_BACK}|(?<![가-힣])(?:정정|변경|수정)(?:을|를|한 ?(?:거|것))?\s(?P<f>{_N_KO})\s?(?:개|건|가지)(?!째).*{_BACK}|(?:마지막|최근|직전|방금|지난)(?:에|으로)?\s?(?:바꾼|고친|변경한|수정한|정정한|한)?\s?(?:거|것|정정|변경|수정)?(?:을|를)?\s?(?P<b>{_N_KO})\s?(?:번|개|건|회|가지|단계)(?!째).*{_BACK}"
                    rf"|(?<![가-힣\d])(?P<c>{_N_KO})\s?(?:번|단계)(?!째)\s?(?:만큼\s?)?(?:더\s?)?(?:되돌|취소|물러)"
                    rf"|\b(?:undo|revert|take back|cancel|roll back)\b.*\b(?P<d>{_N_EN})\b(?: \w+)? ?(?:changes?|corrections?|edits?|steps?|times|things?)\b|\b(?:undo|go back|step back|roll back|revert)(?: it| that| by)? (?P<e>twice|{_N_EN})(?: (?:steps?|changes?|times|corrections?|edits?))?\W*$")


def times_asked(text: str) -> int:
    """How many corrections "두 번 전으로 돌아가줘" or "undo the last three changes" takes back; 0 for anything else."""
    t = text.lower()
    m = _TIMES.search(t)
    if not m or _NOT.search(t):
        return 0
    said = next(g for g in m.groups() if g)
    return _COUNT_KO.get(said) or _COUNT_EN.get(said) or int(said)


def redo_asked(text: str) -> bool:
    t = text.lower()
    return bool(_REDO.search(t)) and not _NOT.search(t) and not re.search(r"\d", t)


def first_asked(text: str) -> bool:
    t = text.lower()
    return bool(_FIRST.search(t)) and not _NOT.search(t) and not re.search(r"\d", t)


class Redo(NamedTuple):
    undo: str                # the undo it takes back
    branch: str
    skill: Skill
    values: List[Tuple[str, Optional[Claim]]]   # (claim id, what it held before the undo; None: nothing)


def rows(repo: Any, open_: Sequence[Tuple[str, str, Skill]]) -> List[Tuple[str, int, str, Dict[str, str]]]:
    """(branch, request number, commit, trailers) of every commit of a request, the newest branch and commit first."""
    out = []
    for branch, base, _ in open_:
        out += [(branch, sha, trailers(body)) for sha, body in repo.log(f"{base}..refs/heads/{branch}", n=MAX_COMMITS)]
    for sha, parent in repo.first_parents("main", MAX_COMMITS):
        second = [p for p in repo.parents(sha) if p != parent]
        if parent and second:
            out += [(sha, c, trailers(body)) for c, body in repo.log(f"{parent}..{second[0]}", n=MAX_COMMITS)]
    return [(branch, inquiry._num(tr["Request"].split(",")[-1].strip()), sha, tr) for branch, sha, tr in out if tr.get("Request")]


def _commits(repo: Any, open_: Sequence[Tuple[str, str, Skill]]) -> List[Tuple[int, str, Dict[str, str], str]]:
    """(request number, commit, trailers, "main" or the open branch) of every correction and start, oldest first."""
    out = []
    for branch, base, _ in open_:
        out += [(sha, trailers(body), branch) for sha, body in repo.log(f"{base}..refs/heads/{branch}", n=MAX_COMMITS)]
    for sha, parent in repo.first_parents("main", MAX_COMMITS):
        second = [p for p in repo.parents(sha) if p != parent]
        if parent and second:
            out += [(c, trailers(body), "main") for c, body in repo.log(f"{parent}..{second[0]}", n=MAX_COMMITS)]
    rows = [(inquiry._num(tr.get("Request", "")), sha, tr, where) for sha, tr, where in out if tr.get("Request")]
    return sorted(rows, key=lambda r: r[0])


def _inputs_changed(repo: Any, sha: str, req: str) -> List[Tuple[str, Optional[Claim]]]:
    new, old = repo.read_state(sha), repo.read_state(f"{sha}^")
    rows = [(c.id, old.get(c.id)) for c in new if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and c.from_ == req
            and not _readable_alias(c.id) and not links.computed(new, c)
            and (old.get(c.id) is None or not same_value(old.get(c.id).value, c.value))]
    rows += [(c.id, c) for c in old if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and not _readable_alias(c.id) and new.get(c.id) is None]
    return rows


def last_undone(repo: Any, open_: Sequence[Tuple[str, str, Skill]], skills: Sequence[Skill]) -> Optional[Redo]:
    """The undo a redo takes back: the latest one no correction has come after, and that was not taken back itself."""
    stack: List[Tuple[str, str, str]] = []
    for _, sha, tr, where in _commits(repo, open_):
        req = tr["Request"]
        if tr.get("Undoes"):
            if all(r != req for r, _, _ in stack):
                stack.append((req, sha, where))
        elif tr.get("Redoes"):
            stack = [s for s in stack if s[0] != tr["Redoes"]]
        elif stack and _inputs_changed(repo, sha, req):
            stack = []
    for req, sha, where in reversed(stack):
        rows = [(cid, c) for cid, c in _inputs_changed(repo, sha, req) if c is not None and c.value is not None]
        skill = _owner(rows, skills)
        if skill is not None:
            return Redo(req, where, skill, rows)
    return None


class Taken(NamedTuple):
    """One correction that is still in effect: its request, its commit, where it is, and whose inputs it changed."""
    request: str
    sha: str
    ref: str
    skill: Skill


def in_effect(repo: Any, open_: Sequence[Tuple[str, str, Skill]], skills: Sequence[Skill]) -> List[Taken]:
    """The corrections nothing has taken back, the newest first. One of work that was started again since is passed over:
    its values are not the ones main holds."""
    undone: set = set()
    restarted: set = set()
    out: List[Taken] = []
    rows = _commits(repo, open_)
    openings = set({tr["Request"]: sha for _, sha, tr, _ in rows}.values())  # a branch lists its newest commit first
    for _, sha, tr, where in sorted(rows, key=lambda r: -r[0]):
        req = tr["Request"]
        if tr.get("Undoes"):
            undone.update(x.strip() for x in tr["Undoes"].split(","))
            continue
        if req in undone or tr.get("Keeps") or tr.get("Chooses"):
            continue
        if sha in openings and not tr.get("Corrects") and "k1" not in tr.get("Relation", "") and "k2" not in tr.get("Relation", ""):
            c = repo.read_state(sha).get(req)  # it began a piece of work
            if where == "main" and c is not None:
                began = c.source_ref.partition(":")[2]
                restarted |= {began} if began else {s.name for s in settled.owners(skills, reading(str(c.value or "")))}
            continue
        changed = _inputs_changed(repo, sha, req)
        skill = _owner(changed, skills) if changed else None
        if skill is not None and skill.name not in restarted:
            out.append(Taken(req, sha, where, skill))
    return out


def _owner(rows: Sequence[Tuple[str, Any]], skills: Sequence[Skill]) -> Optional[Skill]:
    from . import earlier  # it reads history with this module's sibling
    for cid, _ in rows:
        base, at, n = cid.partition("@")
        for s in skills:
            if s.settled and s.names(base):
                return earlier.renumbered(s, int(n)) if at else s
    return None


def first_values(repo: Any, skill: Skill, state: State, first: State, ref: str, only: Sequence[str] = (), request: str = "") -> Optional[Correction]:
    """A correction that brings every input of `skill` on `state`, or only the ones in `only`, back to what it is on `first`."""
    rows: List[Tuple[str, Optional[Claim]]] = []
    then = skill.on(first.copy())   # an item taken out since is one of this work too
    mine = lambda cid: bool(skill.names(cid) or then.names(cid))  # noqa: E731
    linked = links.live(first)
    same = {cid for cid, source in links.live(state).items() if linked.get(cid) == source}   # it follows that work, then as now
    for c in state:
        if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and c.id not in same and mine(c.id):
            was = first.get(c.id)
            if was is None or not same_value(was.value, c.value):
                rows.append((c.id, was))
    rows += [(c.id, c) for c in first if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and mine(c.id) and state.get(c.id) is None]
    rows = [r for r in rows if not only or r[0] in only]
    return Correction(request, ref, skill, rows, [c.id for c in first if "#" in c.id]) if rows else None
