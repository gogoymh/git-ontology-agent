"""The ontology: typed claims, the dependency graph, and per-type merge rules.

git knows when, who and what changed. The ontology knows what depends on what
and how to merge it.
"""
from __future__ import annotations

import copy
import json
import math
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from . import log

_log = log.get("ontology")

# Claim types
REQUEST, CONSTRAINT, ASSUMPTION, FINDING, DECISION, PROGRESS = (
    "Request", "Constraint", "Assumption", "Finding", "Decision", "Progress")
TYPES = (REQUEST, CONSTRAINT, ASSUMPTION, FINDING, DECISION, PROGRESS)

# Claim statuses and how an answer phrases them
CONFIRMED, IN_PROGRESS, INVALID, SUPERSEDED, CONFLICT = (
    "confirmed", "in_progress", "invalid", "superseded", "conflict")
STATUSES = (CONFIRMED, IN_PROGRESS, INVALID, SUPERSEDED, CONFLICT)

STATE_FILE = "state.yaml"


_IMMUTABLE = (str, int, float, bool, type(None))


def _copy_val(v: object) -> object:
    if type(v) in _IMMUTABLE:
        return v
    if type(v) is list:
        return [_copy_val(x) for x in v]
    if type(v) is dict:
        return {k: _copy_val(val) for k, val in v.items()}
    return copy.deepcopy(v)


def same_value(a: object, b: object) -> bool:
    """Whether two claim values are the same one: 0, False, "", [] and None are five different values.

    Python has `0 == False`, so a number never equals a boolean here, at any depth; 1 and 1.0 are the same number."""
    if a is b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(map(same_value, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(v, b[k]) for k, v in a.items())
    return a == b


# A state is one claim a line, and most lines of a long conversation are the same in every commit: a line read before is
# copied, not parsed again. Every state gets claims of its own.
_READ: Dict[str, "Claim"] = {}
_READ_MAX = 2048
_TEXTS: List[Tuple[str, Tuple["Claim", ...]]] = []   # the last few states read, line by line: one step reads the same one again
_TEXTS_MAX = 4
_new_claim = object.__new__
# The same the other way: the line a claim that rests on nothing was last written as, by its id, with the fields it had.
_WRITTEN: Dict[str, Tuple[tuple, str]] = {}
_PLAIN = (str, int, bool, type(None))   # values that are equal only when they are written alike


def _line(c: "Claim") -> str:
    """The line of state.yaml for a claim; most claims of a long conversation are as they were in the last commit."""
    plain = not c.depends_on and not c.alternatives and type(c.value) in _PLAIN and type(c.prev) in _PLAIN and not c.confidence and type(c.at) is int
    if plain:   # 1 and True are equal, and are not written alike
        now = (type(c.value), type(c.prev), *c.__dict__.values())
        known = _WRITTEN.get(c.id)
        if known is not None and known[0] == now:
            return known[1]
    line = "- " + (json.dumps(c.to_dict(), ensure_ascii=False, sort_keys=False)
                   .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029").replace("\x85", "\\u0085"))
    if plain:
        if len(_WRITTEN) >= _READ_MAX:
            _WRITTEN.clear()
        _WRITTEN[c.id] = (now, line)
    return line


@dataclass
class Claim:
    id: str
    type: str
    value: object = None
    from_: str = ""
    status: str = CONFIRMED
    depends_on: List[str] = field(default_factory=list)
    label: str = ""
    at: int = 0                      # logical clock: later wins for Findings
    corrects: str = ""               # request whose value this claim corrected
    prev: object = None              # value before the correction
    alternatives: List[object] = field(default_factory=list)
    noted: bool = False              # a Request no claim was read from: its words were only written down
    check: str = ""                  # shell command that must exit 0 before this claim merges into main
    evidence: str = ""               # "" | "inferred" | "observed" | "verified" | "user"
    source_ref: str = ""             # file path, command, or provenance reference for evidence
    confidence: float = 0.0          # optional confidence in (0.0, 1.0] for assumptions/inferences
    verified_at: str = ""            # target fingerprint (tree/commit) where check passed
    formula: str = ""                # how GOA computes the value from other claims ("trip.people * trip.meal")

    def __post_init__(self) -> None:
        if self.type not in TYPES:
            raise ValueError(f"unknown claim type {self.type!r}")
        if self.status not in STATUSES:
            raise ValueError(f"unknown claim status {self.status!r}")

    def is_evidence_confirmed(self) -> bool:
        """True when this claim is backed by direct observation, passing verification, or explicit user input."""
        return self.evidence in ("observed", "verified", "user")

    def is_inferred(self) -> bool:
        """True when this claim is an inference/assumption not yet backed by direct evidence."""
        return self.evidence == "inferred"

    def to_dict(self) -> dict:
        # keep state.yaml short: drop empty optional fields. A value is dropped only when it is None: 0, False, ""
        # and [] are values the user or the work gave (a state written before kept none of them and reads as None)
        d: dict = {"id": self.id, "type": self.type}
        v = self.value
        if v is not None:
            d["value"] = _copy_val(v)
        d["status"] = self.status
        if self.depends_on:
            d["depends_on"] = list(self.depends_on)
        if self.label:
            d["label"] = self.label
        if self.at:
            d["at"] = self.at
        if self.corrects:
            d["corrects"] = self.corrects
        p = self.prev
        if p is not None:
            d["prev"] = _copy_val(p)
        if self.alternatives:
            d["alternatives"] = [_copy_val(x) for x in self.alternatives]
        if self.noted:
            d["noted"] = self.noted
        if self.check:
            d["check"] = self.check
        if self.evidence:
            d["evidence"] = self.evidence
        if self.source_ref:
            d["source_ref"] = self.source_ref
        if self.confidence:
            d["confidence"] = self.confidence
        if self.verified_at:
            d["verified_at"] = self.verified_at
        if self.formula:
            d["formula"] = self.formula
        if self.from_:
            d["from"] = self.from_
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Claim":
        d = dict(d)
        d["from_"] = d.pop("from", "")
        return cls(**d)

    def clone(self) -> "Claim":
        c = _new_claim(Claim)
        c.__dict__ = mine = self.__dict__.copy()
        mine["depends_on"] = list(mine["depends_on"]) if mine["depends_on"] else []
        mine["alternatives"] = [_copy_val(x) for x in mine["alternatives"]] if mine["alternatives"] else []
        if type(mine["value"]) not in _IMMUTABLE:
            mine["value"] = _copy_val(mine["value"])
        if type(mine["prev"]) not in _IMMUTABLE:
            mine["prev"] = _copy_val(mine["prev"])
        return c

    def same(self, other: Optional["Claim"]) -> bool:
        if other is None:
            return False
        if self is other:
            return True
        if (self.id != other.id
                or self.type != other.type
                or self.status != other.status
                or (self.at or 0) != (other.at or 0)
                or (self.from_ or "") != (other.from_ or "")
                or (self.label or "") != (other.label or "")
                or (self.corrects or "") != (other.corrects or "")
                or (self.noted or False) != (other.noted or False)
                or (self.check or "") != (other.check or "")
                or (self.evidence or "") != (other.evidence or "")
                or (self.source_ref or "") != (other.source_ref or "")
                or (self.confidence or 0.0) != (other.confidence or 0.0)
                or (self.verified_at or "") != (other.verified_at or "")
                or (self.formula or "") != (other.formula or "")):
            return False
        s_deps, o_deps = self.depends_on, other.depends_on
        if s_deps or o_deps:
            if type(s_deps) is list and type(o_deps) is list:
                if s_deps != o_deps:
                    return False
            elif list(s_deps or ()) != list(o_deps or ()):
                return False
        s_alts, o_alts = self.alternatives, other.alternatives
        if s_alts or o_alts:
            if not same_value(list(s_alts or ()), list(o_alts or ())):
                return False
        return same_value(self.prev, other.prev) and same_value(self.value, other.value)


def _strict_json_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError("duplicate JSON key")
        record[key] = value
    return record


def _finite_json_number(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


_STRICT_JSON = json.JSONDecoder(object_pairs_hook=_strict_json_object,
                                parse_constant=_finite_json_number, parse_float=_finite_json_number)


def link_id(cid: str) -> str:
    """The id of the claim that says which result the input `cid` takes its value from (see goa.links)."""
    head, at, n = cid.partition("@")
    return f"{head}.link{at}{n}"


# A condition named late bears on claims made before there was one, whose `depends_on` cannot name it: id (without a closing
# number or "@2") -> what it bears on. Once redone, those claims name it themselves.
BEARS_ON: Dict[str, Tuple[str, ...]] = {}

# The quantity input is stored as invoice.qty. It is also readable as invoice.quantity, the English name of that
# input, so a reader can use either id. The second id is added when a state is read and is left out of what is stored.
READ_AS = {"invoice.qty": "invoice.quantity"}
_READ_AS_VALUES = frozenset(READ_AS.values())


def _readable_id(cid: str) -> str:
    """The other id `cid` can be read as, or "" when it has none. A "#req.1" or "@2" suffix is kept."""
    head, mark, rest = cid.partition("#")
    base, at, n = head.partition("@")
    alias = READ_AS.get(base, "")
    if not alias:
        return ""
    return alias + ("@" + n if at else "") + (mark + rest if mark else "")


def _readable_alias(cid: str) -> bool:
    head, _, _ = cid.partition("#")
    base, _, _ = head.partition("@")
    return base in _READ_AS_VALUES


def canonical_id(cid: str) -> str:
    """The stored id of a readable alias, or `cid` when it is already stored. A "#req.1" or "@2" suffix is kept."""
    head, mark, rest = cid.partition("#")
    base, at, n = head.partition("@")
    src = next((stored for stored, alias in READ_AS.items() if alias == base), "")
    if not src:
        return cid
    return src + ("@" + n if at else "") + (mark + rest if mark else "")


def mirror_readable(state: "State") -> None:
    """Give each stored id in READ_AS its readable id, on this state only."""
    claims = state.claims
    extra: List[Claim] = []
    for cid, claim in claims.items():
        alias = _readable_id(cid)
        if alias and alias not in claims:
            copied = claim.clone()
            copied.id = alias
            extra.append(copied)
    for copied in extra:
        claims[copied.id] = copied


def _late(cid: str) -> List[str]:
    name, at, n = cid.partition("@")
    return [x + at + n for x in BEARS_ON.get(name.rstrip("0123456789"), ())]


def _wildcards(cid: str):
    for i, char in enumerate(cid):
        if char == ".":
            yield cid[:i + 1] + "*"


class State:
    """An ordered set of claims. Serialized as YAML whose items are JSON flow maps."""

    def __init__(self, claims: Iterable[Claim] = ()):
        self.claims: Dict[str, Claim] = {}
        for c in claims:
            self.claims[c.id] = c

    # --- access -----------------------------------------------------------
    def get(self, cid: str) -> Optional[Claim]:
        return self.claims.get(cid)

    def put(self, claim: Claim) -> None:
        self.claims[claim.id] = claim

    def __iter__(self):
        return iter(self.claims.values())

    def __len__(self) -> int:
        return len(self.claims)

    def of(self, *types: str) -> List[Claim]:
        return [c for c in self if c.type in types]

    def clock(self) -> int:
        return max((c.at for c in self), default=0)

    def copy(self) -> "State":
        st = State.__new__(State)
        st.claims = {cid: c.clone() for cid, c in self.claims.items()}
        return st

    # --- dependency graph -------------------------------------------------
    def dependents(self, changed: Iterable[str], keep: Iterable[str] = ()) -> List[str]:
        """Every claim that transitively depends on any changed id, in state order.

        The changed ids are never returned, even when a dependency cycle leads back to them:
        a claim that was just set is the new value to build on, not something to recompute.
        `keep` ids are claims the user just confirmed as they are: never returned, and nothing
        is reached through them.
        """
        origins, keep = set(changed), set(keep)
        if not origins:
            return []
        reverse = defaultdict(list)
        for c in self:
            for pattern in c.depends_on:
                reverse[pattern].append(c.id)
        for cid in origins:
            reverse[cid] += [x for x in _late(cid) if x in self.claims]
        frontier, hit = list(origins), set()
        blocked = origins | keep
        while frontier:
            cur = frontier.pop()
            for pattern in (cur, *_wildcards(cur)):
                for cid in reverse.pop(pattern, ()):
                    if cid not in blocked and cid not in hit:
                        hit.add(cid)
                        frontier.append(cid)
        return [c.id for c in self if c.id in hit]

    def dependency_targets(self):
        """Build a lookup for this traversal only; claims can change between calls."""
        groups = defaultdict(list)
        for cid in self.claims:
            for pattern in _wildcards(cid):
                groups[pattern].append(cid)

        def targets(pattern):
            if pattern.endswith(".*"):
                return groups.get(pattern, ())
            return (pattern,) if pattern in self.claims else ()
        return targets

    def stale_results(self) -> List[str]:
        """Find confirmed results downstream of unresolved inputs, excluding archived paths."""
        sources = [c.id for c in self if c.status in (INVALID, CONFLICT)
                   or (c.type == FINDING and c.status == IN_PROGRESS)]
        stale = []
        for cid in self.dependents(sources, keep=(c.id for c in self if c.status == SUPERSEDED)):
            c = self.claims[cid]
            if c.type in (DECISION, FINDING) and c.status == CONFIRMED:
                stale.append(cid)
        return stale

    def invalidate_stale_results(self) -> List[str]:
        stale = self.stale_results()
        for cid in stale:
            self.put(replace(self.claims[cid], status=INVALID))
        return stale

    def bases(self, ids: Iterable[str], origins: Iterable[str]) -> List[str]:
        """The origins the given claims were built on, in state order.

        Each dependency path is followed up to the first origin on it: a corrected claim hides
        the corrected claims above it, because its dependents are redone from its own value.
        """
        targets = self.dependency_targets()
        origins = set(origins)
        frontier, seen, hit = list(ids), set(), set()
        seen_patterns = set()
        while frontier:
            cur = self.claims.get(frontier.pop())
            for pattern in cur.depends_on if cur else ():
                if pattern.endswith(".*"):
                    if pattern in seen_patterns:
                        continue
                    seen_patterns.add(pattern)
                for cid in targets(pattern):
                    if cid in seen:
                        continue
                    seen.add(cid)
                    if cid in origins:
                        hit.add(cid)
                    else:
                        frontier.append(cid)
        return [c.id for c in self if c.id in hit]

    def held(self) -> List[Claim]:
        """Conflicts the user is asked to settle: the ones built on no other conflict.

        A conflict that depends (through any claim) on another one is settled by redoing it once
        that one is picked, so only the roots are asked. With every conflict in a cycle, all are."""
        held = [c for c in self if c.status == CONFLICT and len(c.alternatives) >= 2]
        if len(held) < 2:
            return held
        # Travel from conflicts to dependents. Two distinct origins suffice:
        # at least one of them differs from any candidate's own ID.
        reverse = defaultdict(list)
        for claim in self:
            for pattern in claim.depends_on:
                reverse[pattern].append(claim.id)
        reached = defaultdict(set)
        expanded = defaultdict(set)
        frontier = deque((c.id, c.id) for c in held)

        def first_visit(index, key, origin):
            sources = index[key]
            if len(sources) == 2 or origin in sources:
                return False
            sources.add(origin)
            return True

        while frontier:
            cid, origin = frontier.popleft()
            if first_visit(reached, cid, origin):
                for pattern in (cid, *_wildcards(cid)):
                    if pattern in reverse and first_visit(expanded, pattern, origin):
                        frontier.extend((target, origin) for target in reverse[pattern])
        roots = [c for c in held if reached[c.id] == {c.id}]
        return roots or held

    def invalidate(self, changed: Iterable[str], keep: Iterable[str] = ()) -> List[str]:
        ids = [i for i in self.dependents(changed, keep) if self.claims[i].type not in (REQUEST, PROGRESS)]
        for i in ids:
            self.claims[i].status = INVALID
        _log.info("invalidated %s after change to %s", ids, list(changed))
        return ids

    def restated(self, claim: Claim) -> bool:
        """True when `claim` only says again what is already confirmed with the same value.

        Such a claim is neither put nor an origin of invalidation: the confirmed one stays as it is.
        An invalid or conflicting claim said again is not restated; the value the user said comes back.
        """
        old = self.get(claim.id)
        return old is not None and old.status == CONFIRMED and same_value(old.value, claim.value) and old.check == claim.check

    def correct(self, claim: Claim) -> Tuple[Optional[Claim], List[str]]:
        """Retract the old value of claim.id, commit the new one, invalidate dependents."""
        olds, invalid = self.correct_all([claim])
        return olds[0], invalid

    def correct_all(self, claims: Iterable[Claim]) -> Tuple[List[Optional[Claim]], List[str]]:
        """Correct every claim one request names, then invalidate their dependents in one walk.

        All of them are origins of that walk, so a corrected claim that depends on another
        corrected claim keeps its new value whichever of the two comes first.

        A confirmed claim said again with the same value is not a correction: it stays as it is
        (same `from`, no history entry) and invalidates nothing. An invalid or conflicting one
        is still corrected, so the value the user said comes back.
        """
        claims = list(claims)
        asked, ids = len(claims), {c.id for c in claims}
        for c in claims[:asked]:  # a value said for an input that leans on other work: from now on it is its own
            link = self.get(link_id(c.id))
            if link is not None and link.source_ref and link.id not in ids and not c.depends_on and not self.restated(c):
                claims.append(Claim(link.id, link.type, "", c.from_, label=link.label, at=c.at))
        if any(".rule" in cid for cid in self.claims):
            from . import rules
            beside = {c.id: c for c in claims}
            claims += [x for c in claims[:asked] for x in rules.direct(self, c, beside) if x.id not in ids]
        olds: List[Optional[Claim]] = []
        changed: List[str] = []
        unchanged: List[str] = []
        for claim in claims:
            old = self.get(claim.id)
            if self.restated(claim):
                unchanged.append(claim.id)
                olds.append(old)
                continue
            changed.append(claim.id)
            if old is not None:
                hist = Claim.from_dict(old.to_dict())
                hist.id = f"{old.id}#{old.from_ or 'base'}"
                hist.status = SUPERSEDED
                hist.depends_on = []
                self.put(hist)
                claim.prev = old.value
                claim.corrects = old.from_
            self.put(claim)
            olds.append(old)
        if unchanged:
            _log.info("restated with the same value, not corrected: %s", unchanged)
        return olds[:asked], self.invalidate(changed, keep=unchanged)

    def unresolved_issues(self) -> Dict[str, List[str]]:
        """Return unresolved invalid, in_progress, conflict, and unverified claim IDs."""
        invalid: List[str] = []
        in_progress: List[str] = []
        conflicts: List[str] = []
        unverified: List[str] = []
        for c in self:
            # A file edit that waits for the user's word (goa/filework.py) holds up no other request.
            if c.type in (REQUEST, PROGRESS) or c.id.startswith("worktree.files."):
                continue
            if c.status == INVALID:
                invalid.append(c.id)
            elif c.status == IN_PROGRESS:
                in_progress.append(c.id)
            elif c.status == CONFLICT:
                conflicts.append(c.id)
            if c.check and c.status == CONFIRMED and not c.verified_at:
                unverified.append(c.id)
        return {
            "invalid": invalid,
            "in_progress": in_progress,
            "conflicts": conflicts,
            "unverified": unverified,
        }

    def audit_dependencies(self, *, include_redundant: bool = True) -> Dict[str, Any]:
        """Detect missing dependency targets, circular dependencies, and redundant transitive edges."""
        targets = self.dependency_targets()
        missing: List[Tuple[str, str]] = []
        patterns: Dict[str, List[str]] = {}
        for c in self:
            if c.type == PROGRESS:
                continue
            patterns[c.id] = c.depends_on
            for pat in c.depends_on:
                matches = targets(pat)
                if not matches or (pat.endswith(".*") and len(matches) == 1 and matches[0] == c.id):
                    missing.append((c.id, pat))

        finished_patterns = set()

        def neighbors(node):
            seen = set()
            for pat in patterns[node]:
                wildcard = pat.endswith(".*")
                if wildcard and pat in finished_patterns:
                    continue
                complete = True
                for cid in targets(pat):
                    if not (wildcard and cid == node) and cid not in seen:
                        seen.add(cid)
                        yield cid
                    # After yielding, DFS has finished every newly visited child.
                    # An active ancestor (including self) may still form a later cycle.
                    if wildcard and color.get(cid) == 1:
                        complete = False
                if wildcard and complete:
                    finished_patterns.add(pat)

        # Cycle detection via DFS
        cycles: List[List[str]] = []
        color: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
        for root in patterns:
            if root in color:
                continue
            path = [root]
            edges = [neighbors(root)]
            color[root] = 1
            while edges:
                nxt = next(edges[-1], None)
                if nxt is None:
                    edges.pop()
                    color[path.pop()] = 2
                elif color.get(nxt) == 1:
                    cycles.append(path[path.index(nxt):] + [nxt])
                elif nxt in patterns and nxt not in color:
                    color[nxt] = 1
                    path.append(nxt)
                    edges.append(neighbors(nxt))

        if not include_redundant:
            return dict(missing=missing, cycles=cycles, ok=not missing and not cycles)

        del color, finished_patterns, neighbors

        def _to_mask(indices) -> int:
            m = 0
            for idx in indices:
                m |= 1 << idx
            return m

        def _union_reach(left, right):
            if not left or left is right:
                return right
            if not right:
                return left
            if type(left) is tuple and type(right) is tuple:
                merged = left + tuple(x for x in right if x not in left)
                if len(merged) <= 8:
                    return merged
                return _to_mask(merged)
            if type(left) is tuple:
                m = right
                for x in left:
                    m |= 1 << x
                return m
            if type(right) is tuple:
                m = left
                for x in right:
                    m |= 1 << x
                return m
            return left | right

        def _intersect_reach(left, right):
            if not left or not right:
                return ()
            if left is right:
                return left
            if type(left) is tuple and type(right) is tuple:
                return tuple(x for x in left if x in right)
            if type(left) is tuple:
                return tuple(x for x in left if (right >> x) & 1)
            if type(right) is tuple:
                return tuple(x for x in right if (left >> x) & 1)
            res = left & right
            return res if res else ()

        def _intersects_reach(left, right) -> bool:
            if not left or not right:
                return False
            if type(left) is tuple and type(right) is tuple:
                for x in left:
                    if x in right:
                        return True
                return False
            if type(left) is tuple:
                for x in left:
                    if (right >> x) & 1:
                        return True
                return False
            if type(right) is tuple:
                for x in right:
                    if (left >> x) & 1:
                        return True
                return False
            return bool(left & right)

        def _in_reach(r, idx: int) -> bool:
            if not r:
                return False
            if type(r) is tuple:
                return idx in r
            return bool((r >> idx) & 1)

        # Redundant transitive edges via virtual-hub iterative Tarjan SCC + hybrid tuple/bitmask reachability
        real_ids = list(self.claims)
        num_real = len(real_ids)
        idx_of = {cid: i for i, cid in enumerate(real_ids)}

        pat_uses: Counter = Counter()
        for deps_pats in patterns.values():
            if deps_pats:
                for pat in set(deps_pats):
                    if pat.endswith(".*") and len(targets(pat)) >= 4:
                        pat_uses[pat] += 1

        hub_of_pat: Dict[str, int] = {}
        hub_members_list: List[Tuple[int, ...]] = []
        hub_members_set: List[frozenset] = []
        hub_members_reach: List[Any] = []
        for pat, count in pat_uses.items():
            if count >= 2:
                h_idx = len(hub_members_list)
                hub_of_pat[pat] = num_real + h_idx
                members = tuple(idx_of[cid] for cid in targets(pat))
                hub_members_list.append(members)
                hub_members_set.append(frozenset(members))
                hub_members_reach.append(members if len(members) <= 8 else _to_mask(members))
        del pat_uses

        total_nodes = num_real + len(hub_members_list)
        hub_adj: List[Any] = [()] * total_nodes
        for h_idx, members in enumerate(hub_members_list):
            hub_adj[num_real + h_idx] = members

        candidates: List[Tuple[str, int]] = []
        cand_dm: Dict[int, Any] = {}
        cand_has_hub: set = set()
        for cid, deps_pats in patterns.items():
            if not deps_pats:
                continue
            u = idx_of[cid]
            if len(deps_pats) == 1:
                pat0 = deps_pats[0]
                if not pat0.endswith(".*"):
                    m0 = targets(pat0)
                    if m0:
                        hub_adj[u] = (idx_of[m0[0]],)
                    continue
            u_adj: List[int] = []
            seen_real: set = set()
            seen_hubs: set = set()
            dm: Any = ()
            for pat in deps_pats:
                hub_node = hub_of_pat.get(pat)
                if hub_node is not None:
                    hi = hub_node - num_real
                    if u not in hub_members_set[hi]:
                        dm = _union_reach(dm, hub_members_reach[hi])
                        if hub_node not in seen_hubs:
                            seen_hubs.add(hub_node)
                            u_adj.append(hub_node)
                        continue
                wildcard = pat.endswith(".*")
                for target_cid in targets(pat):
                    w = idx_of[target_cid]
                    if not (wildcard and w == u) and w not in seen_real:
                        seen_real.add(w)
                        u_adj.append(w)
            if not u_adj:
                continue
            hub_adj[u] = tuple(u_adj)
            if seen_hubs:
                if seen_real:
                    real_tuple = tuple(seen_real)
                    dm = _union_reach(dm, real_tuple if len(real_tuple) <= 8 else _to_mask(real_tuple))
                candidates.append((cid, u))
                cand_dm[u] = dm
                cand_has_hub.add(u)
            elif len(seen_real) >= 2:
                candidates.append((cid, u))
                if len(u_adj) > 8:
                    cand_dm[u] = _to_mask(u_adj)
        del hub_members_set, hub_members_reach

        # Iterative Tarjan SCC (pop order is reverse topological order)
        t_index = [-1] * total_nodes
        t_low = [0] * total_nodes
        on_stack = bytearray(total_nodes)
        scc_id = [-1] * total_nodes
        sccs: List[Any] = []
        t_stack: List[int] = []
        next_idx = 0
        for start in range(total_nodes):
            if t_index[start] != -1:
                continue
            t_index[start] = t_low[start] = next_idx
            next_idx += 1
            t_stack.append(start)
            on_stack[start] = 1
            cs_node = [start]
            cs_pos = [0]
            while cs_node:
                v = cs_node[-1]
                pos = cs_pos[-1]
                nbrs = hub_adj[v]
                if pos < len(nbrs):
                    cs_pos[-1] = pos + 1
                    w = nbrs[pos]
                    if t_index[w] == -1:
                        t_index[w] = t_low[w] = next_idx
                        next_idx += 1
                        t_stack.append(w)
                        on_stack[w] = 1
                        cs_node.append(w)
                        cs_pos.append(0)
                    elif on_stack[w] and t_index[w] < t_low[v]:
                        t_low[v] = t_index[w]
                else:
                    cs_node.pop()
                    cs_pos.pop()
                    if cs_node:
                        parent = cs_node[-1]
                        if t_low[v] < t_low[parent]:
                            t_low[parent] = t_low[v]
                    if t_low[v] == t_index[v]:
                        sid = len(sccs)
                        w = t_stack.pop()
                        on_stack[w] = 0
                        scc_id[w] = sid
                        if w == v:
                            sccs.append(w)
                        else:
                            comp = [w]
                            while True:
                                w = t_stack.pop()
                                on_stack[w] = 0
                                scc_id[w] = sid
                                comp.append(w)
                                if w == v:
                                    break
                            sccs.append(tuple(comp))
        del t_index, t_low, on_stack, t_stack

        num_sccs = len(sccs)
        scc_reach_plus: List[Any] = [()] * num_sccs
        scc_all: List[Any] = [()] * num_sccs
        for sid, comp in enumerate(sccs):
            if type(comp) is int:
                v = comp
                own: Any = (v,) if v < num_real else ()
                reach: Any = ()
                self_loop = False
                for nxt in hub_adj[v]:
                    if nxt == v:
                        self_loop = True
                    else:
                        reach = _union_reach(reach, scc_all[scc_id[nxt]])
                if self_loop and own:
                    reach = _union_reach(reach, own)
                scc_reach_plus[sid] = reach
                scc_all[sid] = _union_reach(own, reach) if own else reach
            else:
                real_comp = tuple(v for v in comp if v < num_real)
                own = real_comp if len(real_comp) <= 8 else _to_mask(real_comp)
                reach = own
                for v in comp:
                    for nxt in hub_adj[v]:
                        nsid = scc_id[nxt]
                        if nsid != sid:
                            reach = _union_reach(reach, scc_all[nsid])
                scc_reach_plus[sid] = reach
                scc_all[sid] = reach
        del sccs

        hub_dep_plus: List[Any] = [None] * len(hub_members_list)
        redundant: List[Tuple[str, str]] = []
        for cid, u in candidates:
            dm = cand_dm.get(u, hub_adj[u])
            upper_plus: Any = ()
            for v in hub_adj[u]:
                if v < num_real:
                    upper_plus = _union_reach(upper_plus, scc_reach_plus[scc_id[v]])
                else:
                    hi = v - num_real
                    hp = hub_dep_plus[hi]
                    if hp is None:
                        hp = ()
                        for w in hub_members_list[hi]:
                            hp = _union_reach(hp, scc_reach_plus[scc_id[w]])
                        hub_dep_plus[hi] = hp
                    upper_plus = _union_reach(upper_plus, hp)
            if not _intersects_reach(dm, upper_plus):
                continue
            if u in cand_has_hub:
                deps_list: List[int] = []
                seen_deps: set = set()
                for pat in patterns[cid]:
                    wildcard = pat.endswith(".*")
                    for target_cid in targets(pat):
                        w = idx_of[target_cid]
                        if not (wildcard and w == u) and w not in seen_deps:
                            seen_deps.add(w)
                            deps_list.append(w)
                deps: Any = deps_list
            else:
                deps = hub_adj[u]
            once: Any = ()
            twice: Any = ()
            for d in deps:
                m = scc_all[scc_id[d]]
                twice = _union_reach(twice, _intersect_reach(once, m))
                once = _union_reach(once, m)
            if twice:
                for d in deps:
                    if _in_reach(twice, d):
                        redundant.append((cid, real_ids[d]))

        return {
            "missing": missing,
            "cycles": cycles,
            "redundant": redundant,
            "ok": not missing and not cycles,
        }

    def trace_causes(self, claim_id: str) -> Dict[str, Any]:
        """Trace upstream dependency chain, provenance, and downstream impact of `claim_id`."""
        c = self.get(claim_id)
        if c is None:
            return {"id": claim_id, "found": False, "upstream": [], "downstream": [], "history": []}
        upstream: List[str] = []
        seen = {claim_id}
        seen_patterns = set()
        targets = self.dependency_targets()
        frontier = deque([claim_id])
        while frontier:
            cur = self.get(frontier.popleft())
            if cur is None:
                continue
            for pat in cur.depends_on:
                if pat.endswith(".*"):
                    if pat in seen_patterns:
                        continue
                    seen_patterns.add(pat)
                for cid in targets(pat):
                    if cid not in seen:
                        seen.add(cid)
                        upstream.append(cid)
                        frontier.append(cid)
        downstream = self.dependents([claim_id])
        history = [
            {"id": h.id, "value": h.value, "from": h.from_, "status": h.status}
            for h in self
            if h.status == SUPERSEDED and h.id.startswith(f"{claim_id}#")
        ]
        return {
            "id": claim_id,
            "found": True,
            "type": c.type,
            "value": c.value,
            "status": c.status,
            "from": c.from_,
            "corrects": c.corrects,
            "prev": c.prev,
            "evidence": c.evidence,
            "source_ref": c.source_ref,
            "upstream": upstream,
            "downstream": downstream,
            "history": history,
        }

    def _simulate_with_state(self, changes: Iterable[Dict[str, Any]], *, mode: str = "correct",
                             req: str = "sim") -> Tuple["State", Dict[str, Any]]:
        from .safety import detect_semantic_conflicts

        if not isinstance(mode, str) or mode not in ("correct", "supplement"):
            raise ValueError(f"invalid simulation mode {mode!r}; expected 'correct' or 'supplement'")
        if not isinstance(req, str) or not req.strip() or any(ch in req for ch in "\r\n\0"):
            raise ValueError("req must be a nonblank string")
        req_id = req.strip()
        if not isinstance(changes, (list, tuple)) or not changes:
            raise ValueError("changes must be a non-empty list")

        sim = self.copy()
        clock = sim.clock() + 1
        new_claims: List[Claim] = []
        seen_ids: set = set()
        allowed_keys = {"id", "value", "type", "depends_on", "label"}
        sim_types = (CONSTRAINT, ASSUMPTION, FINDING, DECISION)

        for item in changes:
            if not isinstance(item, dict):
                raise ValueError("each change must be an object")
            extra_keys = set(item.keys()) - allowed_keys
            if extra_keys:
                raise ValueError(f"unknown change field(s): {', '.join(sorted(extra_keys))}")
            if "id" not in item or "value" not in item:
                raise ValueError("each change requires 'id' and 'value'")
            raw_id = item["id"]
            if not isinstance(raw_id, str) or not raw_id.strip() or any(ch in raw_id for ch in "\r\n\0"):
                raise ValueError(f"invalid claim id {raw_id!r}")
            cid = raw_id.strip()
            if cid in seen_ids:
                raise ValueError(f"duplicate change id {cid!r}")
            seen_ids.add(cid)

            old = sim.get(cid)
            raw_type = item.get("type")
            if raw_type is not None:
                if not isinstance(raw_type, str) or raw_type not in sim_types:
                    raise ValueError(f"invalid simulation claim type {raw_type!r}")
                ctype = raw_type
            elif old is not None:
                if old.type not in sim_types:
                    raise ValueError(f"cannot simulate change to {old.type} claim {cid!r}")
                ctype = old.type
            else:
                ctype = CONSTRAINT if cid.startswith("constraint.") else ASSUMPTION

            raw_deps = item.get("depends_on")
            if raw_deps is not None:
                if not isinstance(raw_deps, list) or any(
                        not isinstance(d, str) or not d.strip() or any(ch in d for ch in "\r\n\0") for d in raw_deps):
                    raise ValueError(f"invalid depends_on for {cid!r}")
                deps = [d.strip() for d in raw_deps]
            else:
                deps = list(old.depends_on) if old is not None else []

            raw_label = item.get("label")
            if raw_label is not None:
                if not isinstance(raw_label, str) or any(ch in raw_label for ch in "\r\n\0"):
                    raise ValueError(f"invalid label for {cid!r}")
                label = raw_label
            else:
                label = old.label if old is not None else ""

            check = old.check if old is not None else ""
            new_claims.append(Claim(
                id=cid,
                type=ctype,
                value=_copy_val(item["value"]),
                from_=req_id,
                status=CONFIRMED,
                depends_on=deps,
                label=label,
                at=clock,
                check=check,
            ))

        existing_results = [
            c.id for c in self
            if c.type in (FINDING, DECISION) and c.status == CONFIRMED
        ]
        applied: List[Dict[str, Any]] = []
        modified_ids: set = set()

        if mode == "correct":
            olds, invalidated = sim.correct_all(new_claims)
            for claim, old in zip(new_claims, olds):
                if old is None:
                    action = "added"
                    old_val = None
                    modified_ids.add(claim.id)
                elif sim.get(claim.id) is old:
                    action = "restated"
                    old_val = _copy_val(old.value)
                else:
                    action = "corrected"
                    old_val = _copy_val(old.value)
                    modified_ids.add(claim.id)
                applied.append({
                    "id": claim.id,
                    "type": claim.type,
                    "action": action,
                    "old_value": old_val,
                    "new_value": _copy_val(claim.value),
                })
        else:
            olds_by_id = {c.id: sim.get(c.id) for c in new_claims}
            kept_same = {c.id for c in new_claims if sim.restated(c)}
            to_put = [c for c in new_claims if c.id not in kept_same]
            for c in to_put:
                sim.put(c)
                modified_ids.add(c.id)
            invalidated = sim.invalidate([c.id for c in to_put], keep=kept_same) if to_put else []
            for claim in new_claims:
                old = olds_by_id[claim.id]
                if claim.id in kept_same and old is not None:
                    action = "restated"
                    old_val = _copy_val(old.value)
                elif old is None:
                    action = "added"
                    old_val = None
                else:
                    action = "updated"
                    old_val = _copy_val(old.value)
                applied.append({
                    "id": claim.id,
                    "type": claim.type,
                    "action": action,
                    "old_value": old_val,
                    "new_value": _copy_val(claim.value),
                })

        kept = [
            cid for cid in existing_results
            if cid not in modified_ids
            and (cur := sim.get(cid)) is not None
            and cur.status == CONFIRMED
            and cur.type in (FINDING, DECISION)
        ]
        raw_deps_audit = sim.audit_dependencies(include_redundant=False)
        dependencies = {
            "missing": [list(pair) for pair in raw_deps_audit["missing"]],
            "cycles": raw_deps_audit["cycles"],
            "ok": raw_deps_audit["ok"],
        }
        report = {
            "mode": mode,
            "applied": applied,
            "invalidated": invalidated,
            "kept": kept,
            "semantic_conflicts": detect_semantic_conflicts(sim),
            "dependencies": dependencies,
        }
        return sim, report

    def simulate_changes(self, changes: Iterable[Dict[str, Any]], *, mode: str = "correct",
                         req: str = "sim") -> Dict[str, Any]:
        """Pure in-memory counterfactual simulation of claim additions/corrections without mutating `self`."""
        _, report = self._simulate_with_state(changes, mode=mode, req=req)
        return report

    # --- serialization ----------------------------------------------------
    def to_yaml(self) -> str:
        lines = ["# Git Ontology Agent state: one claim per line"]
        # The readable name is added when a state is read and is not part of what is stored.
        lines += [_line(c) for c in self if not _readable_alias(c.id)]
        return "\n".join(lines) + "\n"

    @classmethod
    def from_yaml(cls, text: str, *, strict: bool = False, shared: bool = False) -> "State":
        """The state `text` holds. `shared`: to be read only, its claims are the ones kept here and not copies of them."""
        state = cls()
        if not strict:
            claims = state.claims
            for seen, kept in _TEXTS:
                if seen == text:
                    state.claims = {c.id: c if shared else c.clone() for c in kept}
                    return state
            kept = {}
            for raw_line in text.split("\n"):
                known = _READ.get(raw_line)
                if known is None:
                    line = raw_line.rstrip("\r").strip(" \t")
                    if not line.startswith("- "):
                        continue
                    known = Claim.from_dict(json.loads(line[2:]))
                    if len(_READ) >= _READ_MAX:
                        _READ.clear()
                    _READ[raw_line] = known
                kept[known.id] = known
                claims[known.id] = known if shared else known.clone()
            _TEXTS.append((text, tuple(kept.values())))
            del _TEXTS[:-_TEXTS_MAX]
            return state
        raw_lines = text.split("\n")
        if raw_lines and raw_lines[-1] == "":
            raw_lines.pop()
        for number, raw_line in enumerate(raw_lines, 1):
            line = raw_line.rstrip("\r").strip(" \t")
            if line.startswith("- "):
                try:
                    record = _STRICT_JSON.decode(line[2:])
                except ValueError as exc:
                    raise ValueError(f"invalid JSON on line {number}: {exc}") from exc
                if not isinstance(record, dict):
                    raise ValueError(f"expected a claim object on line {number}")
                if "from_" in record:
                    raise ValueError(f"invalid claim field 'from_' on line {number}")
                claim = Claim.from_dict(record)
                if not isinstance(claim.id, str) or not claim.id or claim.id in state.claims:
                    raise ValueError(f"invalid or duplicate claim ID on line {number}")
                if not isinstance(claim.depends_on, list) or not all(
                        isinstance(dep, str) and dep for dep in claim.depends_on):
                    raise ValueError(f"invalid dependencies on line {number}")
                for key in ("from", "label", "corrects", "check", "evidence", "source_ref", "verified_at"):
                    if key in record and not isinstance(record[key], str):
                        raise ValueError(f"invalid {key} on line {number}")
                if claim.evidence not in ("", "inferred", "observed", "verified", "user"):
                    raise ValueError(f"invalid evidence {claim.evidence!r} on line {number}")
                if (type(claim.at) is not int or claim.at < 0 or type(claim.noted) is not bool
                        or type(claim.confidence) not in (int, float)
                        or not math.isfinite(claim.confidence)
                        or not (0.0 <= claim.confidence <= 1.0)):
                    raise ValueError(f"invalid claim metadata on line {number}")
                if not isinstance(claim.alternatives, list):
                    raise ValueError(f"invalid alternatives on line {number}")
                state.put(claim)
            elif line and not line.startswith("#"):
                raise ValueError(f"invalid state record on line {number}")
        if not state and text.strip() != cls().to_yaml().strip():
            raise ValueError("missing serialized state")
        return state


# --- merge ------------------------------------------------------------------


@dataclass
class Conflict:
    id: str
    ours: Claim
    theirs: Claim
    resolved: str = ""   # "", "theirs", "ours"
    score: float = 0.0

    def describe(self) -> str:
        return f"{self.id}: {self.ours.value!r} ({self.ours.from_}) vs {self.theirs.value!r} ({self.theirs.from_})"


# A judge answers "does the later request change the intent of the earlier one?" in [0, 1].
Judge = Callable[[Claim, Claim], float]
NOUL_THRESHOLD = 0.7


def merge3(base: State, ours: State, theirs: State, judge: Optional[Judge] = None,
           threshold: float = NOUL_THRESHOLD) -> Tuple[State, List[Conflict]]:
    """Claim-level 3-way merge of `theirs` (a request branch) into `ours` (main).

    One side changed, or both changed alike: take it. Both changed differently:
    apply the merge rule of the claim type. What no rule settles is decided by
    the judge; below the threshold both values stay and the claim is marked
    `conflict` so the final answer asks the user. Two requests that confirmed
    the same value changed alike, whoever said it: main keeps the claim it has.
    """
    out = State()
    conflicts: List[Conflict] = []
    order = list(ours.claims) + [i for i in theirs.claims if i not in ours.claims]
    for cid in order:
        b, o, t = base.get(cid), ours.get(cid), theirs.get(cid)
        if (t is not None and t.type == PROGRESS) or (o is not None and o.type == PROGRESS):
            continue                                   # Progress never leaves its branch
        if o is not None and (t is None and b is None or o.same(t)):
            out.put(o); continue
        if o is None and t is not None:
            if b is None or not b.same(t):
                out.put(t)                             # added (or changed) only on the branch
            continue                                   # deleted on main, untouched on branch
        if t is None:
            if b is None or not b.same(o):
                out.put(o)                             # main changed, branch deleted: keep main
            continue
        if o.same(b):
            out.put(t); continue
        if t.same(b):
            out.put(o); continue
        out.put(_rule(o, t, conflicts, judge, threshold))
    _log.info("merged %d claims, %d conflicts (%d unresolved)", len(out), len(conflicts),
              sum(1 for c in conflicts if not c.resolved))
    return out, conflicts


def _rule(o: Claim, t: Claim, conflicts: List[Conflict], judge: Optional[Judge], threshold: float) -> Claim:
    if o.type == t.type:
        kind = t.type
        if kind == REQUEST:
            return t
        if kind == CONSTRAINT:                             # constraints stack: keep all of them
            vals = []
            for v in (o.value, t.value):
                for x in (v if isinstance(v, list) else [v]):
                    if not any(same_value(x, y) for y in vals):
                        vals.append(x)
            merged = Claim.from_dict(t.to_dict())
            merged.value = vals[0] if len(vals) == 1 else vals
            merged.at = max(o.at, t.at)
            merged.check = t.check or o.check
            return merged
        if kind == FINDING:                                # the later finding wins
            return t if t.at >= o.at else o
        if kind == ASSUMPTION and (o.corrects or t.corrects) and not (o.corrects and t.corrects):
            return t if t.corrects else o                  # the correcting side wins
        if kind == DECISION and (o.status == INVALID or t.status == INVALID):
            if o.status == INVALID and t.status == INVALID:
                return t if t.at >= o.at else o
            return t if o.status == INVALID else o         # recomputed side wins
        if same_value(o.value, t.value) and o.status == t.status == CONFIRMED:
            # two requests reached the same value: nothing competes, so nobody is asked and main's claim stays
            _log.debug("%s: %s and %s agree on %r, kept as it is", t.id, o.from_, t.from_, t.value)
            if t.check and not o.check:
                merged = Claim.from_dict(o.to_dict())
                merged.check = t.check
                return merged
            return o
    # Independent requests changed the same Assumption/Decision (or type) differently.
    later, earlier = (t, o) if t.at >= o.at else (o, t)
    c = Conflict(t.id, o, t)
    c.score = judge(earlier, later) if judge else 0.0
    conflicts.append(c)
    if c.score >= threshold:
        c.resolved = "theirs" if later is t else "ours"
        return later
    held = Claim.from_dict(later.to_dict())
    held.status = CONFLICT
    held.alternatives = [earlier.value, later.value]
    return held


def _is_trackable_claim(c: Optional[Claim]) -> bool:
    return c is not None and c.type not in (REQUEST, PROGRESS) and c.status != SUPERSEDED


def _same_effective_claim(a: Optional[Claim], b: Optional[Claim]) -> bool:
    return (
        a is not None
        and b is not None
        and a.type == b.type
        and a.status == b.status
        and same_value(a.value, b.value)
        and same_value(a.alternatives, b.alternatives)
        and set(a.depends_on) == set(b.depends_on)
    )


def _drift_against_side(side: State, merged: State) -> List[str]:
    out: List[str] = []
    for cid, mc in merged.claims.items():
        if not _is_trackable_claim(mc):
            continue
        sc = side.get(cid)
        if not _is_trackable_claim(sc) or not _same_effective_claim(mc, sc):
            out.append(cid)
    for cid, sc in side.claims.items():
        if cid not in merged.claims and _is_trackable_claim(sc):
            out.append(cid)
    return out


def stale_after_merge(base: State, ours: State, theirs: State, merged: State) -> Dict[str, List[str]]:
    """Detect confirmed Findings and Decisions in `merged` invalidated by cross-branch dependency drift.

    A confirmed Finding or Decision in `merged` is stale when it has lost validity under both sides:
    - `ours` validity: matches `ours` and does not depend on any claim that drifted from `ours` (`drift_for_ours`).
    - `theirs` validity: matches `theirs` and does not depend on any claim that drifted from `theirs` (`drift_for_theirs`).
    """
    _ = base
    drift_for_theirs = _drift_against_side(theirs, merged)
    drift_for_ours = _drift_against_side(ours, merged)
    superseded = [c.id for c in merged if c.status == SUPERSEDED]
    dep_of_ours_drift = set(merged.dependents(drift_for_theirs, keep=superseded))
    dep_of_theirs_drift = set(merged.dependents(drift_for_ours, keep=superseded))

    all_stale: List[str] = []
    branch_stale: List[str] = []
    main_stale: List[str] = []
    for c in merged:
        if c.type not in (FINDING, DECISION) or c.status != CONFIRMED:
            continue
        same_ours = _same_effective_claim(c, ours.get(c.id))
        same_theirs = _same_effective_claim(c, theirs.get(c.id))
        valid_ours = same_ours and c.id not in dep_of_theirs_drift
        valid_theirs = same_theirs and c.id not in dep_of_ours_drift
        if not valid_ours and not valid_theirs:
            all_stale.append(c.id)
            if same_theirs or (not same_ours and c.id in dep_of_ours_drift):
                branch_stale.append(c.id)
            if same_ours or (not same_theirs and c.id in dep_of_theirs_drift):
                main_stale.append(c.id)
    return {"all": all_stale, "branch": branch_stale, "main": main_stale}
