"""Keeping something a message says as a claim of the conversation, in one step: a fact, a to-do, a limit, a plan.

It is the same path as every request: `req/<n>` opens from main, takes the claims in one commit, and is merged into main,
so who said it and when is in Git and an undo or a restart finds it. No work follows it, so nothing is computed again."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import log
from .inquiry import trailers
from .intake import whole
from .ontology import CONFIRMED, REQUEST, SUPERSEDED, Claim, State
from .patterns import later

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("notes")
MAX_BACK = 60   # how many answers are looked through for the last reply
waiting = later("waiting")


def tell(a: "Agent", text: str, n: int, kind: str, said: str, ref: str = "main", **extra: str) -> List["Answer"]:
    """An answer that changes nothing: only `answers` gets a commit."""
    a._incoming = None
    _log.info("req.%d: %s answered, nothing stored", n, kind)
    return [a._record_answer("interim", said, f"req.{n}", "", 1.0, ref, a.repo.rev(ref) or "", user_text=text, extra={"Inquiry": kind, **extra})]


def put(state: State, claims: Iterable[Claim], drop: Sequence[str] = ()) -> None:
    """`claims` on `state`, the value a claim had kept as history; `drop` ids are taken out, kept as history too."""
    for c in claims:
        old = state.get(c.id)
        if old is not None:
            state.put(_past(old))
            c.prev, c.corrects = old.value, old.from_
        state.put(c)
    for cid in drop:
        old = state.claims.pop(cid, None)
        if old is not None:
            state.put(_past(old))


def _past(old: Claim) -> Claim:
    was = old.clone()
    was.id, was.status, was.depends_on = f"{old.id}#{old.from_ or 'base'}", SUPERSEDED, []
    return was


def keep(a: "Agent", text: str, n: int, kind: str, said: str, claims: Sequence[Claim] = (), drop: Sequence[str] = (),
         rewrite: Optional[Callable[[State], None]] = None, snap: Any = False, undoes: str = "") -> List["Answer"]:
    """Commit `claims` on `req/<n>`, merge them into main, and answer `said`; `rewrite` changes how the state is worded.
    With `snap`, an undo puts back exactly what this commit changed (see goa.removal); `undoes` is the request it takes back."""
    if getattr(a._now, "waits", False):
        waiting.stop(a, writes=True)
    req, sha = f"req.{n}", store(a, text, n, kind, claims, drop, rewrite, snap, undoes)
    a._incoming = None
    _log.info("%s keeps %s: %s%s", req, kind, [c.id for c in claims], f", drops {list(drop)}" if drop else "")
    return [a._record_answer("interim", said, req, "", 1.0, "main", sha, user_text=text, extra={"Keeps": kind})]


def on_branch(a: "Agent", task: Any, text: str, n: int, kind: str, said: str, claims: Sequence[Claim],
              rewrite: Optional[Callable[[State], None]] = None) -> List["Answer"]:
    """`keep` for work that still runs: one commit on its branch, which no result has to be found again for."""
    req, state = f"req.{n}", a.repo.read_state(task.branch)
    a.clock += 1
    state.put(Claim(req, REQUEST, whole(text), req, label=" ".join(text.split())[:40], at=a.clock))
    put(state, [_said(c, req, a.clock) for c in claims], ())
    if rewrite is not None:
        rewrite(state)
    task.requests.append(req)
    task.skill = task.skill.on(state)
    subject = f"{req}: keep {kind} ({', '.join(c.id for c in claims)})"
    sha = a.repo.commit_state(task.branch, state, subject, {"Request": req, "Relation": "k2 correction", "Branch": task.branch, "Base": a.repo.short(task.base), "Keeps": kind})
    a._cancel_inflight(task.branch, f"{req} {kind}")
    a._step(task.branch, subject)
    a._incoming = None
    _log.info("%s keeps %s on %s", req, kind, task.branch)
    return [a._record_answer("interim", said, req, "k2", 1.0, task.branch, sha, user_text=text, extra={"Keeps": kind})]


def store(a: "Agent", text: str, n: int, kind: str, claims: Sequence[Claim] = (), drop: Sequence[str] = (),
          rewrite: Optional[Callable[[State], None]] = None, snap: Any = False, undoes: str = "") -> str:
    """The commits of `keep` without an answer; the merge commit."""
    req, branch = f"req.{n}", f"req/{n}"
    base = a.repo.branch(branch, "main")
    state = a.repo.read_state("main")
    a.clock += 1
    state.put(Claim(req, REQUEST, whole(text), req, label=" ".join(text.split())[:40], at=a.clock))
    put(state, [_said(c, req, a.clock) for c in claims], drop)
    if rewrite is not None:
        rewrite(state)
    held = {"Request": req, "Branch": branch, "Base": a.repo.short(base), "Snap": snap if isinstance(snap, str) else "yes" if snap else "", "Undoes": undoes}
    held = {k: v for k, v in held.items() if v}
    a.repo.commit_state(branch, state, f"{req}: keep {kind} ({', '.join([c.id for c in claims] + list(drop))})", {**held, "Relation": "k3 independent", "Keeps": kind})
    sha = a.repo.merge_commit(branch, state, f"Merge {branch}: {kind}", held)
    a._step(branch, f"{req}: keep {kind}")
    return sha


def _said(c: Claim, req: str, at: int) -> Claim:
    c = c.clone()
    c.from_, c.at, c.status = req, at, CONFIRMED
    return c


def kept(state: State, prefix: str) -> List[Claim]:
    """The claims of one kind on `state`, in the order they were said."""
    return [c for c in state if c.id.startswith(prefix) and "#" not in c.id and "@" not in c.id and c.status == CONFIRMED]


def replies(a: "Agent", n: int = 1) -> List[Tuple[str, Dict[str, Any]]]:
    """(commit, trailers) of the newest `n` replies to a message, the newest first. While work runs its steps are reported
    in between, and its result; nobody said anything to get those, so the reply before them is still the last word."""
    look = n
    while True:
        try:
            rows = a.repo.log("answers", n=look)
        except RuntimeError:
            return []
        out = [(sha, tr) for sha, body in rows for tr in [trailers(body)] if not tr.get("Step") and tr.get("Answer") != "final"]
        if len(out) >= n or len(rows) < look or look >= MAX_BACK:
            return out[:n]
        look = min(MAX_BACK, max(8, look * 4))


def last(a: "Agent") -> Dict[str, Any]:
    """The trailers of the newest reply: a question it asked waits for the next message only."""
    return next((tr for _, tr in replies(a)), {})


def request_of(cid_from: str) -> int:
    m = re.search(r"\d+$", cid_from or "")
    return int(m.group()) if m else 0


__all__ = ["keep", "kept", "last", "put", "replies", "request_of", "store", "tell"]
