"""Going back and forth over corrections: "다시 적용해줘" after an undo, and "처음 상태로 되돌려줘".

Nothing is deleted. Both put values in with a new k2 correction; which ones is read from the commits: an undo names the
correction it took back (`Undoes`), a redo the undo it takes back (`Redoes`)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import inquiry, log
from .inquiry import MAX_COMMITS, Correction, trailers
from .ontology import ASSUMPTION, CONSTRAINT, Claim, State, same_value
from .skills import Skill

_log = log.get("history")

_REDO = re.compile(r"(?:다시|도로|재)\s?(?:적용|실행|반영)(?:해|하자|할게|시켜)|(?:되돌린|취소한|물린) ?(?:거|것|걸)(?:를|을)?\s*(?:다시|취소|도로|되돌려)|되돌리기 ?(?:를 )?취소|다시 ?(?:원래|바꾼 ?값)[가-힣]*로 ?(?:해|돌려)"
                   r"|^\W*(?:please )?(?:redo|re-?apply|apply (?:it|that|them) again|do (?:it|that) again|put (?:it|that) back again|undo (?:the|that|your) undo)\b")
_FIRST = re.compile(r"(?:맨 ?)?(?:처음|최초|첫|초기) ?(?:상태|값|거|것|걸|조건|버전)?(?:들)?(?:으로|로|대로)\s*(?:다시 )?(?:되돌려|되돌리자|돌려|돌아가|복구|초기화|해 ?줘|바꿔|가자)"
                    r"|(?:모두|전부|다|싹) ?(?:되돌려|원래대로|초기화)|초기화 ?(?:해|하자)|\b(?:back|return|revert|reset|restore)\b.*\b(?:first|original|initial|start|beginning)\b|\breset (?:it|everything|all)\b|\bundo (?:everything|all)\b")
_NOT = re.compile(r"지 ?마|면|\bdon['’]?t\b|\bdo not\b|\bif\b|[?？]\s*$|할 ?수|\bhow\b")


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
            and (old.get(c.id) is None or not same_value(old.get(c.id).value, c.value))]
    rows += [(c.id, c) for c in old if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and new.get(c.id) is None]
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


def _owner(rows: Sequence[Tuple[str, Any]], skills: Sequence[Skill]) -> Optional[Skill]:
    from . import earlier  # it reads history with this module's sibling
    for cid, _ in rows:
        base, at, n = cid.partition("@")
        for s in skills:
            if s.settled and s.names(base):
                return earlier.renumbered(s, int(n)) if at else s
    return None


def first_values(repo: Any, skill: Skill, state: State, first: State, ref: str) -> Optional[Correction]:
    """A correction that brings every input of `skill` on `state` back to what it is on `first`."""
    rows: List[Tuple[str, Optional[Claim]]] = []
    for c in state:
        if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and skill.names(c.id):
            was = first.get(c.id)
            if was is None or not same_value(was.value, c.value):
                rows.append((c.id, was))
    rows += [(c.id, c) for c in first if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and skill.names(c.id) and state.get(c.id) is None]
    return Correction("", ref, skill, rows, [c.id for c in first if "#" in c.id]) if rows else None
