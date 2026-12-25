"""What a model writes becomes claims here and nowhere else.

A model may add results and premises of its own. It may not touch a request, what the user said, what GOA worked out, or
GOA's own records, and it cannot hand in an empty value, an id that is no id, or a circle of dependencies. What is refused
is logged with its reason, and the rest is kept."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, log, worked
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, PROGRESS, REQUEST, TYPES, Claim, State, same_value

_log = log.get("admit")

USER = "user"      # the `evidence` of a claim read from what the user wrote; only GOA sets it
MAX_ID = 80
_ID = re.compile(r"[^\W_][\w-]*(?:\.[\w-]+)+")
_PATTERN = re.compile(r"[^\W_][\w-]*(?:\.[\w-]+)*\.\*")
# GOA's own records: requests, progress, what was only heard, limits, names of work, the user's formulas.
RESERVED = ("req.", "progress.", "heard.", "limit.", "name.", "own.", "worktree.")
_EVIDENCE = ("inferred", "observed", "verified")


class Admitted(NamedTuple):
    claims: List[Claim]
    refused: List[Tuple[str, str]]            # (id, an English reason the model can act on)
    kept: List[Tuple[str, Any, Any]]          # (label, what the user said, what the model wanted instead)


def said_by_user(c: Optional[Claim]) -> bool:
    return c is not None and c.type in (CONSTRAINT, ASSUMPTION) and c.evidence == USER


def bad_id(cid: Any) -> str:
    """Why `cid` cannot name a claim of a model, or ""."""
    if not isinstance(cid, str) or not cid.strip():
        return "it has no id"
    if len(cid) > MAX_ID or not _ID.fullmatch(cid):
        return "its id must be a short dotted name like trip.city"
    return "that id is reserved" if cid.lower().startswith(RESERVED) else ""


def _value(raw: Any) -> Any:
    if isinstance(raw, list):
        raw = ", ".join(str(x) for x in raw if x is not None and not isinstance(x, (dict, list)))
    elif isinstance(raw, dict):
        raw = json.dumps(raw, ensure_ascii=False) if raw else ""
    return None if raw is None or isinstance(raw, str) and not raw.strip() else raw


def _deps(raw: Any) -> List[str]:
    items = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return list(dict.fromkeys(x.strip() for x in items if isinstance(x, str) and x.strip()))


def _made(raw: Dict[str, Any], cid: str, req: str, at: int) -> Claim:
    evidence = str(raw.get("evidence") or "").strip().lower()
    label = raw.get("label")
    return Claim(cid, raw["type"], _value(raw.get("value")), req, CONFIRMED, _deps(raw.get("depends_on")),
                 " ".join(str(label).split()) if isinstance(label, (str, int, float)) else "", at,
                 check=str(raw.get("check") or "").strip(), evidence=evidence if evidence in _EVIDENCE else "",
                 source_ref=str(raw.get("source_ref") or "").strip(), formula=str(raw.get("formula") or "").strip())


def _tied(claims: Sequence[Claim], state: State) -> None:
    """Keep only dependencies that lead to no circle, and that are there or can come: "constraint.*", or a condition of work
    there are other claims of ("trip.budget" beside trip.city), so that a condition said later redoes what it touches."""
    trial = State(state)
    want = {c.id: c.depends_on for c in claims}
    for c in claims:
        c.depends_on = []
        trial.put(c)
    is_there = trial.dependency_targets()
    heads = {"constraint", "assumption", *(cid.partition(".")[0] for cid in trial.claims)}

    def can_be(d: str) -> bool:
        return _PATTERN.fullmatch(d) is not None or not bad_id(d) and d.partition(".")[0] in heads

    for c in claims:
        found = [d for d in want[c.id] if d != c.id and not d.startswith("progress.") and (any(x != c.id for x in is_there(d)) or can_be(d))]
        if found:
            after = set(trial.dependents([c.id]))
            c.depends_on = [d for d in found if not any(x in after or x == c.id for x in is_there(d))]
        gone = [d for d in want[c.id] if d not in c.depends_on]
        if gone:
            _log.warning("%s: dependencies left out, unknown or in a circle: %s", c.id, gone[:5])


def _work_out(claims: List[Claim], state: State, refused: List[Tuple[str, str]]) -> List[Claim]:
    """`claims` with every formula computed by GOA; one that gives no value is refused."""
    if not any(c.formula for c in claims):
        return claims
    trial = State(state)
    for c in claims:
        if not c.formula:
            trial.put(c)
        elif trial.get(c.id) is not None:   # a formula that names itself, or one that waits, never reads the old value
            del trial.claims[c.id]
    todo, why = [c for c in claims if c.formula], {}  # type: List[Claim], Dict[str, str]
    while todo:
        done = []
        for c in todo:
            try:
                ids = worked.names(c.formula)
                got = worked.compute(c.formula, trial)
            except worked.Unworked as e:
                why[c.id] = str(e)
                continue
            if not worked.agrees(c.value, got):
                _log.warning("%s: the model wrote %s, its formula %s gives %s, which is used", c.id, str(c.value)[:60], c.formula, got)
            c.value = worked.styled(got, c.value)
            c.depends_on = list(dict.fromkeys([*c.depends_on, *ids]))
            trial.put(c)
            done.append(c)
        if not done:
            break
        todo = [c for c in todo if c not in done]
    refused += [(c.id, f"its formula {c.formula!r} gives no value: {why[c.id]}") for c in todo]
    return [c for c in claims if c not in todo]


def _named(raws: Any, guarded: Callable[[str], bool], types: Sequence[str], state: State, req: str, at: int,
           refused: List[Tuple[str, str]]) -> List[Claim]:
    out: Dict[str, Claim] = {}
    for raw in raws if isinstance(raws, list) else []:
        if not isinstance(raw, dict) or raw.get("type") not in TYPES or raw["type"] in (REQUEST, PROGRESS):
            refused.append((str(raw.get("id") if isinstance(raw, dict) else raw)[:40], "it is no claim of a type a model writes"))
            continue
        cid = raw.get("id")
        if isinstance(cid, str) and state.get(cid) is not None and guarded(cid):
            _log.info("%s: %s is worked out by GOA; what the model wrote for it is left out", req, cid)
            continue
        why = bad_id(cid) or ("GOA works that value out itself" if guarded(cid) else "")
        if why:
            refused.append((str(cid)[:40], why))
            continue
        if raw["type"] not in types:
            continue
        c = _made(raw, cid, req, at)
        if c.value is None and not c.formula:
            refused.append((cid, "it has no value"))
            continue
        out[cid] = c
    return list(out.values())


def _log_refused(req: str, refused: List[Tuple[str, str]]) -> None:
    for cid, why in refused:
        _log.warning("%s: claim %s refused: %s", req, " ".join(cid.split()), why)


def _never(_: str) -> bool:
    return False


def read(raws: Any, state: State, req: str, at: int, guarded: Callable[[str], bool] = _never) -> List[Claim]:
    """The conditions and premises a model read in a message of the user. They are marked as the user's."""
    refused: List[Tuple[str, str]] = []
    claims = _named(raws, guarded, (CONSTRAINT, ASSUMPTION), state, req, at, refused)
    for c in claims:
        c.formula, c.evidence = "", USER
    claims = [c for c in claims if c.value is not None]
    _tied(claims, state)
    _log_refused(req, refused)
    return claims


def work(raws: Any, state: State, req: str, at: int, guarded: Callable[[str], bool] = _never) -> Admitted:
    """The claims of one work step. What the user said stays as it is, and a finished result of another request that is
    replaced remembers the value it had."""
    refused: List[Tuple[str, str]] = []
    kept: List[Tuple[str, Any, Any]] = []
    claims = []
    for c in _named(raws, guarded, [t for t in TYPES if t not in (REQUEST, PROGRESS)], state, req, at, refused):
        old = state.get(c.id)
        if said_by_user(old):
            if c.value is not None and not _same(old.value, c.value):  # type: ignore[union-attr]
                kept.append((old.label or c.id, old.value, c.value))  # type: ignore[union-attr]
                _log.warning("%s: %s stays %s as the user said; the model wanted %s", req, c.id, old.value, str(c.value)[:60])  # type: ignore[union-attr]
            continue
        claims.append(c)
    claims = _work_out(claims, state, refused)
    _tied(claims, state)
    for c in claims:
        old = state.get(c.id)
        if old is not None and old.status == CONFIRMED and old.from_ and not _same(old.value, c.value):
            c.prev = old.value
    _log_refused(req, refused)
    return Admitted(claims, refused, kept)


def told(work_state: State, base: State, merged: State, requests: Any, ko: bool) -> List[str]:
    """What an answer has to say besides its own text: a value of the user the model wanted to change, and a finished result
    of an earlier request that is another one now."""
    def shown(v: Any) -> str:
        text = i18n.number(v) if type(v) in (int, float) else " ".join(str(v).split())
        return text if len(text) <= 60 else text[:59] + "…"

    out: List[str] = []
    try:
        kept = json.loads(str(work_state.get("progress.kept").value))  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        kept = []
    for label, mine, other in kept[:3]:
        out.append(f"{i18n.josa(label, '은/는')} 말씀하신 {i18n.josa(shown(mine), '을/를')} 그대로 두었습니다. 모델이 제안한 값은 {i18n.josa(shown(other), '이었습니다/였습니다')}." if ko else
                   f"The {label} stays {shown(mine)} as you said; the model suggested {shown(other)}.")
    for c in merged:
        old = base.get(c.id)
        if c.from_ in requests and c.prev is not None and not c.corrects and old is not None and old.from_ not in requests and same_value(old.value, c.prev) and len(out) < 4:
            out.append(f"{c.label or c.id} 값이 {shown(old.value)}에서 {i18n.josa(shown(c.value), '으로/로')} 바뀌었습니다." if ko else
                       f"The {c.label or c.id} changed from {shown(old.value)} to {shown(c.value)}.")
    return out


def _same(a: Any, b: Any) -> bool:
    if same_value(a, b) or str(a).strip() == str(b).strip():
        return True
    x, y = worked.number(a), worked.number(b)
    return x is not None and x == y


__all__ = ["Admitted", "USER", "bad_id", "read", "said_by_user", "told", "work"]
