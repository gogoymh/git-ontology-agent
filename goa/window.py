"""What of a conversation a model is sent: small whatever its length, and holding what the work needs.

A short state goes as it is. A long one is cut to the claims that matter, in this order: what has to be done again and
what it stands on, what the message names, the conditions the user set, and then the newest results while there is room.
The model is told how many were left out."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, NamedTuple, Sequence, Set

from . import log
from .admit import said_by_user
from .ontology import ASSUMPTION, CONSTRAINT, INVALID, PROGRESS, REQUEST, SUPERSEDED, Claim, State

_log = log.get("window")

MAX_CHARS = 24000     # of one prompt, the system text included
MIN_CLAIMS = 6000     # claims get at least this much, however long the instructions around them are
SMALL = 6000          # a state of this size goes whole
_LONG = 1500          # characters of one value that is only context
_BASE = 4000          # of one the work stands on


class Window(NamedTuple):
    yaml: str
    left: int                 # claims that were left out
    shown: List[Claim]

    @property
    def note(self) -> str:
        """What the prompt says of the claims it does not show."""
        return f" {self.left} more claims exist and are not shown: never reuse an id you do not see for something else." if self.left else ""


def _clip(v: Any, n: int) -> Any:
    s = v if isinstance(v, str) else None
    return v if s is None or len(s) <= n else f"{s[:n]}… [{len(s) - n} more characters]"


def _line(c: Claim, n: int) -> str:
    d = c.to_dict()
    for k in ("value", "prev"):
        if k in d:
            d[k] = _clip(d[k], n)
    return "- " + json.dumps(d, ensure_ascii=False)


def _named(c: Claim, t: str) -> bool:
    label = (c.label or "").lower().strip()
    if len(label) > 1 and label in t:
        return not label.isascii() or bool(re.search(rf"(?<![a-z0-9]){re.escape(label)}(?![a-z0-9])", t))
    return "." in c.id and c.id.lower() in t


def claims(state: State, text: str, room: int, active: Iterable[str] = ()) -> Window:
    """The claims of `state` for work on `text`, within `room` characters. `active` ids come first."""
    whole = state.to_yaml()
    room = max(room, MIN_CLAIMS)
    if len(whole) <= min(SMALL, room):
        return Window(whole, 0, list(state))
    live = [c for c in state if c.type not in (REQUEST, PROGRESS) and c.status != SUPERSEDED and "#" not in c.id]
    t = text.lower()
    is_there = state.dependency_targets()
    active = set(active)
    order: List[Claim] = []
    seen: Set[str] = set()

    def take(cs: Iterable[Claim]) -> None:
        for c in cs:
            if c.id not in seen and c.type not in (REQUEST, PROGRESS):
                seen.add(c.id)
                order.append(c)

    for c in live:
        if c.status == INVALID or c.id in active:
            take([c, *(state.claims[x] for d in c.depends_on for x in is_there(d))])
    first = len(order)
    take(c for c in live if _named(c, t))
    take(c for c in live if c.type == CONSTRAINT)
    take(c for c in sorted(live, key=lambda c: -c.at) if c.type == ASSUMPTION and said_by_user(c))
    take(sorted(live, key=lambda c: -c.at))
    lines: Dict[str, str] = {}
    used = 0
    for i, c in enumerate(order):
        line = _line(c, _BASE if i < first else _LONG)
        if used + len(line) + 1 > (room * 7 // 10 if i < first else room):   # the conditions of the user keep a place
            continue
        lines[c.id] = line
        used += len(line) + 1
    shown = [c for c in live if c.id in lines]
    left = len(live) - len(shown)
    _log.info("%d of %d claims are sent (%d characters)", len(shown), len(live), used)
    return Window("\n".join(["# Git Ontology Agent state: one claim per line", *(lines[c.id] for c in shown)]) + "\n", left, shown)


def requests(state: State, req: str, shown: Sequence[Claim], room: int = 6000) -> List[str]:
    """One line for each request the work is about: those of this piece of work, and those the shown claims come from."""
    def n(rid: str) -> int:
        tail = rid.rpartition(".")[2]
        return int(tail) if tail.isdigit() else 0

    every = sorted((c for c in state if c.type == REQUEST), key=lambda c: (c.at, n(c.id)))
    if sum(len(str(c.value)) for c in every) <= room and len(every) <= 12:
        return [f"- {c.id}: {c.value}" for c in every]
    newest = every[-1] if every else None
    source = {c.from_ for c in shown}
    out: List[str] = []
    for c in reversed(every):   # the newest first, so that it is there whatever the room is
        if not (n(c.id) >= n(req) or c.id in source):
            continue
        text = str(c.value) if c is newest else " ".join(str(_clip(str(c.value), 1500 if n(c.id) >= n(req) else 200)).split())
        if c is not newest and len(text) > room:
            break
        room -= len(text) + len(c.id) + 5
        out.append(f"- {c.id}: {text}")
    return out[::-1]


def turns(text: str, room: int) -> str:
    """The newest part of the earlier turns that fits."""
    if len(text) <= room:
        return text
    cut = text[-room:]
    return "[earlier turns left out]\n" + cut[cut.find("\n") + 1:]


__all__ = ["MAX_CHARS", "Window", "claims", "requests", "turns"]
