"""What an answer worked out and did not store: the values of a what-if, of a comparison, of "what would it take".

They are written in the trailer of the answer (`Offers`), so a later "그걸로 하자" can take them up (see goa.adopt), after a
restart too. Until then they are nowhere in the state: a value nobody accepted is no value of the work."""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, List, Sequence, Tuple

_now = threading.local()
MAX_SETS = 12


def clear() -> None:
    _now.held = []


def put(skill: str, ref: str, values: Sequence[Tuple[str, Any]]) -> None:
    """One set of values the answer being made works out with."""
    held: List[Dict[str, Any]] = getattr(_now, "held", None) or []
    row = {"skill": skill, "ref": ref, "values": [[cid, v] for cid, v in values]}
    if len(held) < MAX_SETS and row not in held and all(v is None or isinstance(v, (int, float, str, bool)) for _, v in values):
        held.append(row)
    _now.held = held


def take(sha: str, rev: Callable[[str], Any]) -> str:
    """The trailer for the answer that is being recorded; "" when it offers nothing. `sha` is the state it was
    worked out on when the work has no branch of its own to ask `rev` for: main says nothing about work that runs."""
    held, _now.held = getattr(_now, "held", None) or [], []
    sha = next((at for r in held[:1] if r["ref"] for at in [rev(r["ref"])] if at), sha)
    return json.dumps({"at": sha, "sets": held}, ensure_ascii=False, separators=(",", ":")) if held else ""


__all__ = ["clear", "put", "take"]
