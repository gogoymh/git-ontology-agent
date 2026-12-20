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
        # keep state.yaml short: drop empty optional fields (None, "", [], 0)
        d: dict = {"id": self.id, "type": self.type}
        v = self.value
        if v is not None and v != "" and v != [] and v != 0:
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
        if p is not None and p != "" and p != [] and p != 0:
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
        if self.from_:
            d["from"] = self.from_
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Claim":
        d = dict(d)
        d["from_"] = d.pop("from", "")
        return cls(**d)

    def same(self, other: Optional["Claim"]) -> bool:
        return other is not None and self.to_dict() == other.to_dict()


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
        return State(Claim.from_dict(c.to_dict()) for c in self)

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
        return old is not None and old.status == CONFIRMED and old.value == claim.value and old.check == claim.check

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
        return olds, self.invalidate(changed, keep=unchanged)

    def unresolved_issues(self) -> Dict[str, List[str]]:
        """Return unresolved invalid, in_progress, conflict, and unverified claim IDs."""
        invalid: List[str] = []
        in_progress: List[str] = []
        conflicts: List[str] = []
        unverified: List[str] = []
        for c in self:
            if c.type in (REQUEST, PROGRESS):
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

        # Redundant transitive edges via virtual-hub iterative Tarjan SCC + int bitmask reachability
        real_ids = list(self.claims)
        num_real = len(real_ids)
        idx_of = {cid: i for i, cid in enumerate(real_ids)}
        bit_of = [1 << i for i in range(num_real)]

        pat_uses: Counter = Counter()
        for deps_pats in patterns.values():
            for pat in set(deps_pats):
                if pat.endswith(".*") and len(targets(pat)) >= 4:
                    pat_uses[pat] += 1

        hub_of_pat: Dict[str, int] = {}
        hub_members_list: List[List[int]] = []
        hub_members_mask: List[int] = []
        for pat, count in pat_uses.items():
            if count >= 2:
                h_idx = len(hub_members_list)
                hub_of_pat[pat] = num_real + h_idx
                members = [idx_of[cid] for cid in targets(pat)]
                mask = 0
                for w in members:
                    mask |= bit_of[w]
                hub_members_list.append(members)
                hub_members_mask.append(mask)

        total_nodes = num_real + len(hub_members_list)
        hub_adj: List[List[int]] = [[] for _ in range(total_nodes)]
        for h_idx, members in enumerate(hub_members_list):
            hub_adj[num_real + h_idx] = members

        direct_mask = [0] * num_real
        for cid, deps_pats in patterns.items():
            if not deps_pats:
                continue
            u = idx_of[cid]
            u_bit = bit_of[u]
            u_adj: List[int] = []
            seen_real = 0
            seen_hubs: set = set()
            dm = 0
            for pat in deps_pats:
                hub_node = hub_of_pat.get(pat)
                if hub_node is not None:
                    h_mask = hub_members_mask[hub_node - num_real]
                    if not (u_bit & h_mask):
                        dm |= h_mask
                        if hub_node not in seen_hubs:
                            seen_hubs.add(hub_node)
                            u_adj.append(hub_node)
                        continue
                wildcard = pat.endswith(".*")
                for target_cid in targets(pat):
                    w = idx_of[target_cid]
                    if not (wildcard and w == u):
                        wb = bit_of[w]
                        dm |= wb
                        if not (seen_real & wb):
                            seen_real |= wb
                            u_adj.append(w)
            hub_adj[u] = u_adj
            direct_mask[u] = dm

        # Iterative Tarjan SCC (pop order is reverse topological order)
        t_index = [-1] * total_nodes
        t_low = [0] * total_nodes
        on_stack = bytearray(total_nodes)
        scc_id = [-1] * total_nodes
        sccs: List[List[int]] = []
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
                        comp: List[int] = []
                        while True:
                            w = t_stack.pop()
                            on_stack[w] = 0
                            scc_id[w] = sid
                            comp.append(w)
                            if w == v:
                                break
                        sccs.append(comp)

        num_sccs = len(sccs)
        scc_reach_plus = [0] * num_sccs
        scc_all = [0] * num_sccs
        for sid, comp in enumerate(sccs):
            if len(comp) == 1:
                v = comp[0]
                own = bit_of[v] if v < num_real else 0
                reach = 0
                self_loop = False
                for nxt in hub_adj[v]:
                    if nxt == v:
                        self_loop = True
                    else:
                        reach |= scc_all[scc_id[nxt]]
                if self_loop:
                    reach |= own
                scc_reach_plus[sid] = reach
                scc_all[sid] = own | reach
            else:
                own = 0
                reach = 0
                for v in comp:
                    if v < num_real:
                        own |= bit_of[v]
                    for nxt in hub_adj[v]:
                        nsid = scc_id[nxt]
                        if nsid != sid:
                            reach |= scc_all[nsid]
                reach |= own
                scc_reach_plus[sid] = reach
                scc_all[sid] = reach

        hub_dep_plus: List[Optional[int]] = [None] * len(hub_members_list)
        redundant: List[Tuple[str, str]] = []
        for cid, deps_pats in patterns.items():
            u = idx_of[cid]
            dm = direct_mask[u]
            if not (dm & (dm - 1)):
                continue
            upper_plus = 0
            for v in hub_adj[u]:
                if v < num_real:
                    upper_plus |= scc_reach_plus[scc_id[v]]
                else:
                    hi = v - num_real
                    hp = hub_dep_plus[hi]
                    if hp is None:
                        hp = 0
                        for w in hub_members_list[hi]:
                            hp |= scc_reach_plus[scc_id[w]]
                        hub_dep_plus[hi] = hp
                    upper_plus |= hp
            if not (dm & upper_plus):
                continue
            deps: List[int] = []
            seen_bits = 0
            for pat in deps_pats:
                wildcard = pat.endswith(".*")
                for target_cid in targets(pat):
                    w = idx_of[target_cid]
                    if not (wildcard and w == u):
                        wb = bit_of[w]
                        if not (seen_bits & wb):
                            seen_bits |= wb
                            deps.append(w)
            once = 0
            twice = 0
            for d in deps:
                m = scc_all[scc_id[d]]
                twice |= once & m
                once |= m
            if twice:
                for d in deps:
                    if twice & bit_of[d]:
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

    # --- serialization ----------------------------------------------------
    def to_yaml(self) -> str:
        lines = ["# Git Ontology Agent state: one claim per line"]
        for c in self:
            lines.append("- " + json.dumps(c.to_dict(), ensure_ascii=False, sort_keys=False))
        return "\n".join(lines) + "\n"

    @classmethod
    def from_yaml(cls, text: str, *, strict: bool = False) -> "State":
        state = cls()
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if line.startswith("- "):
                if strict:
                    try:
                        record = _STRICT_JSON.decode(line[2:])
                    except ValueError as exc:
                        raise ValueError(f"invalid JSON on line {number}: {exc}") from exc
                else:
                    record = json.loads(line[2:])
                if strict and not isinstance(record, dict):
                    raise ValueError(f"expected a claim object on line {number}")
                claim = Claim.from_dict(record)
                if strict:
                    if not isinstance(claim.id, str) or not claim.id or claim.id in state.claims:
                        raise ValueError(f"invalid or duplicate claim ID on line {number}")
                    if not isinstance(claim.depends_on, list) or not all(
                            isinstance(dep, str) and dep for dep in claim.depends_on):
                        raise ValueError(f"invalid dependencies on line {number}")
                    for key in ("from", "label", "corrects", "check", "evidence", "source_ref", "verified_at"):
                        if key in record and not isinstance(record[key], str):
                            raise ValueError(f"invalid {key} on line {number}")
                    if (type(claim.at) is not int or type(claim.noted) is not bool
                            or type(claim.confidence) not in (int, float)):
                        raise ValueError(f"invalid claim metadata on line {number}")
                    if not isinstance(claim.alternatives, list):
                        raise ValueError(f"invalid alternatives on line {number}")
                state.put(claim)
            elif strict and line and not line.startswith("#"):
                raise ValueError(f"invalid state record on line {number}")
        if strict and not state and text.strip() != cls().to_yaml().strip():
            raise ValueError("missing serialized state")
        return state


# --- merge ------------------------------------------------------------------
_IMMUTABLE = (str, int, float, bool, type(None))


def _copy_val(v: object) -> object:
    if type(v) in _IMMUTABLE:
        return v
    if type(v) is list:
        return [_copy_val(x) for x in v]
    if type(v) is dict:
        return {k: _copy_val(val) for k, val in v.items()}
    return copy.deepcopy(v)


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
                    if x not in vals:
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
        if o.value == t.value and o.status == t.status == CONFIRMED:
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
        and a.value == b.value
        and a.alternatives == b.alternatives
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
