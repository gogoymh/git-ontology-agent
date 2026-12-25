"""Stage 5: Assumption & counterfactual audits, risky change isolation/pre-validation,
incremental-vs-full equivalence checks, semantic conflict & stale verification detection,
cancelled context filtering, idempotency ledger, prompt injection defense, secret scanning/redaction,
infinite-loop/resource-runaway circuit breakers, and minimal user escalation filter.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import hashlib
import logging
import math
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import log
from .ontology import (ASSUMPTION, CONFIRMED, CONFLICT, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, REQUEST,
                       SUPERSEDED, Claim, State, _wildcards, same_value)

_log = log.get("safety")

_BYTE_BITS: Tuple[Tuple[int, ...], ...] = tuple(
    tuple(i for i in range(8) if m & (1 << i)) for m in range(256)
)


# --- Assumption Provenance, Missing Requirements, Counterfactual Impact ------

def _tarjan_scc(adj: Sequence[Sequence[int]]) -> Tuple[List[List[int]], List[int]]:
    """Iterative Tarjan SCC in O(V + E). Returned SCC list is in reverse topological order."""
    n = len(adj)
    t_index = [-1] * n
    t_low = [0] * n
    on_stack = bytearray(n)
    scc_id = [-1] * n
    sccs: List[List[int]] = []
    t_stack: List[int] = []
    next_idx = 0
    for start in range(n):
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
            nbrs = adj[v]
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
    return sccs, scc_id


def _impact_mask(indices):
    mask = 0
    for index in indices:
        mask |= 1 << index
    return mask


def _union_impact(left, right):
    """Keep small reachability sets independent of their claim indices."""
    if not left or left is right:
        return right
    if not right:
        return left
    if isinstance(left, tuple) and isinstance(right, tuple):
        indices = left + tuple(index for index in right if index not in left)
        if len(indices) <= 8:
            return indices
        return _impact_mask(indices)
    if isinstance(left, tuple):
        return right | _impact_mask(left)
    if isinstance(right, tuple):
        return left | _impact_mask(right)
    return left | right


def audit_assumptions(state: State, required_ids: Sequence[str] = (),
                      min_confidence: float = 0.7) -> Dict[str, Any]:
    """Audit assumption provenance/confidence, missing required claims, and counterfactual blast radius."""
    low_confidence: List[Dict[str, Any]] = []
    unattributed: List[str] = []
    claims = list(state)
    targets_to_query: List[int] = []
    for idx, c in enumerate(claims):
        if c.type == ASSUMPTION and c.status == CONFIRMED:
            if not c.evidence:
                unattributed.append(c.id)
            if (type(c.confidence) is bool
                    or not math.isfinite(c.confidence)
                    or c.confidence < 0.0
                    or c.confidence > 1.0
                    or 0.0 < c.confidence < min_confidence):
                low_confidence.append({"id": c.id, "confidence": c.confidence, "evidence": c.evidence})
            targets_to_query.append(idx)
        elif c.type == DECISION and c.status == CONFIRMED:
            targets_to_query.append(idx)

    counterfactual: Dict[str, List[str]] = {}
    if targets_to_query:
        num_real = len(claims)
        claim_ids = [c.id for c in claims]

        reverse: Dict[str, List[int]] = defaultdict(list)
        for idx, c in enumerate(claims):
            if c.depends_on:
                for pat in dict.fromkeys(c.depends_on):
                    reverse[pat].append(idx)

        hub_of_pat: Dict[str, int] = {}
        hub_lists: List[List[int]] = []
        for pat, dep_indices in reverse.items():
            if pat.endswith(".*"):
                hub_of_pat[pat] = num_real + len(hub_lists)
                hub_lists.append(dep_indices)

        total_nodes = num_real + len(hub_lists)
        adj: List[Sequence[int]] = [()] * total_nodes
        adj[num_real:] = hub_lists

        for u, cid in enumerate(claim_ids):
            exact = reverse.get(cid)
            neighbors = [v for v in exact if v != u] if exact else []
            if "." in cid and hub_of_pat:
                neighbors.extend(hub_of_pat[pat] for pat in _wildcards(cid) if pat in hub_of_pat)
            if neighbors:
                adj[u] = neighbors
        del reverse

        sccs, scc_id = _tarjan_scc(adj)
        reachable = [()] * len(sccs)
        for sid, comp in enumerate(sccs):
            indices = tuple(v for v in comp if v < num_real)
            reach = indices if len(indices) <= 8 else _impact_mask(indices)
            for v in comp:
                for nxt in adj[v]:
                    nsid = scc_id[nxt]
                    if nsid != sid:
                        reach = _union_impact(reach, reachable[nsid])
            reachable[sid] = reach
        del sccs, adj

        mask_cache: Dict[int, Tuple[str, ...]] = {0: ()}
        block_cache: Dict[int, Tuple[str, ...]] = {}
        bc_get = block_cache.get
        for u in targets_to_query:
            c = claims[u]
            reach = reachable[scc_id[u]]
            if isinstance(reach, tuple):
                impact = [claim_ids[v] for v in sorted(reach) if v != u]
                if impact or c.type == ASSUMPTION:
                    counterfactual[c.id] = impact
                continue
            reach_u = reach & ~(1 << u)
            cached = mask_cache.get(reach_u)
            if cached is None:
                if not (reach_u & (reach_u - 1)):
                    cached = (claim_ids[reach_u.bit_length() - 1],)
                else:
                    first_byte = ((reach_u & -reach_u).bit_length() - 1) >> 3
                    shifted = reach_u >> (first_byte << 3)
                    raw = shifted.to_bytes((shifted.bit_length() + 7) >> 3, "little")
                    acc: List[str] = []
                    ext = acc.extend
                    for off, bval in enumerate(raw, first_byte):
                        if bval:
                            key = (off << 8) | bval
                            chunk = bc_get(key)
                            if chunk is None:
                                base = off << 3
                                chunk = tuple(claim_ids[base + i] for i in _BYTE_BITS[bval])
                                block_cache[key] = chunk
                            ext(chunk)
                    cached = tuple(acc)
                mask_cache[reach_u] = cached
            if cached:
                counterfactual[c.id] = list(cached)
            elif c.type == ASSUMPTION:
                counterfactual[c.id] = []

    missing_required = [rid for rid in required_ids if state.get(rid) is None]
    return {
        "ok": not low_confidence and not missing_required,
        "low_confidence": low_confidence,
        "unattributed": unattributed,
        "missing_required": missing_required,
        "counterfactual_impact": counterfactual,
    }


def compare_incremental_vs_full(
    incremental_state: State,
    full_state: State,
    ignore_types: Tuple[str, ...] = ("Progress", "Request"),
) -> Dict[str, Any]:
    """Compare incremental partial-recomputation state against full recomputation for semantic equivalence."""
    diffs: List[Dict[str, Any]] = []
    inc_ids = {c.id for c in incremental_state if c.type not in ignore_types and c.status != SUPERSEDED}
    full_ids = {c.id for c in full_state if c.type not in ignore_types and c.status != SUPERSEDED}
    for cid in sorted(inc_ids | full_ids):
        ci = incremental_state.get(cid)
        cf = full_state.get(cid)
        if ci is None or cf is None:
            diffs.append({"id": cid, "kind": "presence", "incremental": ci.value if ci else None,
                          "full": cf.value if cf else None})
        elif not same_value(ci.value, cf.value) or ci.status != cf.status:
            diffs.append({"id": cid, "kind": "value_or_status",
                          "incremental": (ci.value, ci.status), "full": (cf.value, cf.status)})
    return {"equivalent": not diffs, "diffs": diffs}


# --- Risk Classification & Isolated Pre-Validation ---------------------------

_RISKY_PATH_RE = re.compile(
    r"(?:^|/)(?:auth|security|crypto|migrations?|schema|billing|payment|\.github/workflows|Dockerfile|Cargo\.toml|pyproject\.toml)",
    re.IGNORECASE,
)
_RISKY_DIFF_RE = re.compile(
    r"\b(?:DROP\s+TABLE|DELETE\s+FROM|rm\s+-rf|chmod\s+777|eval\(|exec\(|shell\s*=\s*True)\b",
    re.IGNORECASE,
)


def classify_risk(changed_files: Sequence[str], diff_text: str = "") -> Dict[str, Any]:
    """Classify whether a change is risky and requires isolated pre-validation before main merge."""
    reasons: List[str] = []
    for f in changed_files:
        if _RISKY_PATH_RE.search(f.replace("\\", "/")):
            reasons.append(f"sensitive path: {f}")
    if len(changed_files) >= 8:
        reasons.append(f"broad blast radius ({len(changed_files)} files)")
    if diff_text and _RISKY_DIFF_RE.search(diff_text):
        reasons.append("high-risk operation detected in diff")
    level = "high" if reasons else ("medium" if len(changed_files) >= 4 else "low")
    return {"level": level, "requires_isolation": level == "high", "reasons": reasons}


# --- Post-Merge Semantic Conflict & Stale Verification -----------------------

_BAN_RE = re.compile(r"(?:exclude|forbid|disallow|no)\s+([a-z0-9_]+)")
_WORD_RE = re.compile(r"[a-z0-9_]+")


def _iter_value_texts(val: Any) -> Iterable[str]:
    if isinstance(val, str):
        yield val
    elif isinstance(val, (list, tuple)):
        for item in val:
            yield from _iter_value_texts(item)
    elif isinstance(val, dict):
        for k, v in val.items():
            if isinstance(k, str):
                yield k
            yield from _iter_value_texts(v)
    elif val is not None:
        yield str(val)


def detect_semantic_conflicts(state: State) -> List[Dict[str, Any]]:
    """Detect post-merge semantic conflicts even when git text merge succeeded cleanly.

    Checks for:
    - Confirmed findings and decisions directly or transitively downstream of an invalid,
      conflicting, or in-progress Finding dependency (excluding SUPERSEDED archive paths).
    - Contradictory constraints/decisions connected by direct, wildcard (`constraint.*`),
      or transitive dependencies (or sharing a top-level prefix) in O(C + D + E).
    """
    conflicts: List[Dict[str, Any]] = []
    superseded: Set[str] = {c.id for c in state if c.status == SUPERSEDED}
    reverse: Dict[str, List[str]] = defaultdict(list)
    for c in state:
        if c.status == SUPERSEDED:
            continue
        for pattern in c.depends_on:
            reverse[pattern].append(c.id)

    # 1. Direct and transitive stale dependents via reverse dependency graph
    stale_sources = [
        c.id for c in state
        if c.status in (INVALID, CONFLICT) or (c.type == FINDING and c.status == IN_PROGRESS)
    ]
    if stale_sources:
        direct_stale: Dict[str, List[str]] = defaultdict(list)
        first_source: Dict[str, str] = {}
        for src_id in stale_sources:
            first_source[src_id] = src_id
            for pat in (src_id, *_wildcards(src_id)):
                for dep_cid in reverse.get(pat, ()):
                    if dep_cid != src_id and src_id not in direct_stale[dep_cid]:
                        direct_stale[dep_cid].append(src_id)

        expanded_stale_pats: Set[str] = set()
        queue = deque(stale_sources)
        while queue:
            cur = queue.popleft()
            origin = first_source[cur]
            for pat in (cur, *_wildcards(cur)):
                if pat in expanded_stale_pats:
                    continue
                expanded_stale_pats.add(pat)
                for nxt in reverse.get(pat, ()):
                    if nxt in superseded or nxt in first_source:
                        continue
                    first_source[nxt] = origin
                    queue.append(nxt)

        for c in state:
            if c.type not in (DECISION, FINDING) or c.status != CONFIRMED:
                continue
            if c.id in direct_stale:
                d_list = direct_stale[c.id]
                if len(d_list) > 1:
                    d_set = set(d_list)
                    ordered: List[str] = []
                    for pat in c.depends_on:
                        if pat.endswith(".*"):
                            for sid in d_list:
                                if pat in _wildcards(sid) and sid not in ordered:
                                    ordered.append(sid)
                        elif pat in d_set and pat not in ordered:
                            ordered.append(pat)
                    d_list = ordered
                for dep_id in d_list:
                    target = state.claims[dep_id]
                    conflicts.append({
                        "kind": "stale_dependent",
                        "claim": c.id,
                        "dependency": dep_id,
                        "dependency_status": target.status,
                    })
            elif c.id in first_source:
                origin = first_source[c.id]
                target = state.claims[origin]
                conflicts.append({
                    "kind": "stale_dependent",
                    "claim": c.id,
                    "dependency": origin,
                    "dependency_status": target.status,
                })

    # 2. Wildcard & transitive constraint violations in O(V + E)
    active_constraints: List[Tuple[int, Claim, str]] = []
    banned_vocab: Set[str] = set()
    for con in state:
        if con.type != CONSTRAINT or con.status != CONFIRMED:
            continue
        seen_banned: List[str] = []
        for chunk in _iter_value_texts(con.value):
            for m_ex in _BAN_RE.finditer(chunk.lower()):
                banned = m_ex.group(1)
                if banned not in seen_banned:
                    seen_banned.append(banned)
        for banned in seen_banned:
            c_idx = len(active_constraints)
            active_constraints.append((c_idx, con, banned))
            banned_vocab.add(banned)

    if not active_constraints:
        return conflicts

    decisions: List[Claim] = []
    dec_bit_by_id: Dict[str, int] = {}
    dec_mask_by_tok: Dict[str, int] = defaultdict(int)
    dec_mask_by_prefix: Dict[str, int] = defaultdict(int)

    for dec in state:
        if dec.type != DECISION or dec.status != CONFIRMED:
            continue
        dec_s = dec.value.lower() if isinstance(dec.value, str) else " ".join(_iter_value_texts(dec.value)).lower()
        words = set(_WORD_RE.findall(dec_s))
        if any("_" in w for w in words):
            words.update(sub for w in list(words) if "_" in w for sub in w.split("_") if sub)
        hits = [
            tok for tok in (words & banned_vocab)
            if f"exclude {tok}" not in dec_s and f"without {tok}" not in dec_s
        ]
        if not hits:
            continue
        d_idx = len(decisions)
        d_bit = 1 << d_idx
        decisions.append(dec)
        dec_bit_by_id[dec.id] = d_bit
        dec_mask_by_prefix[dec.id.split(".", 1)[0]] |= d_bit
        for tok in hits:
            dec_mask_by_tok[tok] |= d_bit

    if not decisions:
        return conflicts

    active_claims = [c for c in state if c.status != SUPERSEDED]
    num_real = len(active_claims)
    idx_of = {c.id: i for i, c in enumerate(active_claims)}
    node_dec_bit = [dec_bit_by_id.get(c.id, 0) for c in active_claims]

    hub_of_pat: Dict[str, int] = {}
    hub_targets: List[List[int]] = []
    for pat, dep_cids in reverse.items():
        if pat.endswith(".*"):
            hub_of_pat[pat] = num_real + len(hub_targets)
            hub_targets.append(list(dict.fromkeys(idx_of[cid] for cid in dep_cids)))

    total_nodes = num_real + len(hub_targets)
    adj: List[List[int]] = [[] for _ in range(total_nodes)]
    for h_idx, dep_indices in enumerate(hub_targets):
        adj[num_real + h_idx] = dep_indices

    for u, c in enumerate(active_claims):
        cid = c.id
        exact_deps = reverse.get(cid)
        u_adj: List[int] = (
            list(dict.fromkeys(idx_of[dep_id] for dep_id in exact_deps if dep_id != cid))
            if exact_deps else []
        )
        if "." in cid and hub_of_pat:
            for wpat in _wildcards(cid):
                h_node = hub_of_pat.get(wpat)
                if h_node is not None:
                    u_adj.append(h_node)
        adj[u] = u_adj

    sccs, scc_id = _tarjan_scc(adj)
    scc_dec_mask = [0] * len(sccs)
    for sid, comp in enumerate(sccs):
        if len(comp) == 1:
            v = comp[0]
            mask = node_dec_bit[v] if v < num_real else 0
            for nxt in adj[v]:
                mask |= scc_dec_mask[scc_id[nxt]]
            scc_dec_mask[sid] = mask
        else:
            mask = 0
            for v in comp:
                if v < num_real:
                    mask |= node_dec_bit[v]
                for nxt in adj[v]:
                    nsid = scc_id[nxt]
                    if nsid != sid:
                        mask |= scc_dec_mask[nsid]
            scc_dec_mask[sid] = mask

    for _, con, banned in active_constraints:
        tok_mask = dec_mask_by_tok.get(banned, 0)
        if not tok_mask:
            continue
        con_u = idx_of[con.id]
        hit_mask = (
            scc_dec_mask[scc_id[con_u]]
            | dec_mask_by_prefix.get(con.id.split(".", 1)[0], 0)
        ) & tok_mask
        while hit_mask:
            lsb = hit_mask & -hit_mask
            dec = decisions[lsb.bit_length() - 1]
            hit_mask ^= lsb
            conflicts.append({
                "kind": "constraint_violation",
                "constraint": con.id,
                "decision": dec.id,
                "detail": f"decision {dec.id} mentions forbidden token {banned!r}",
            })
    return conflicts


def safety_audit_state(
    state: State,
    required_ids: Sequence[str] = (),
    min_confidence: float = 0.7,
) -> Dict[str, Any]:
    """Audit dependency integrity, semantic conflicts, assumptions, and unresolved issues."""
    semantic_conflicts = detect_semantic_conflicts(state)
    assumptions = audit_assumptions(state, required_ids=required_ids, min_confidence=min_confidence)
    unresolved = state.unresolved_issues()
    dependencies = state.audit_dependencies(include_redundant=False)
    stale = state.stale_results()
    ok = (dependencies["ok"] and not stale and not semantic_conflicts
          and assumptions["ok"] and not any(unresolved.values()))
    return {
        "ok": ok,
        "semantic_conflicts": semantic_conflicts,
        "assumptions": assumptions,
        "unresolved": unresolved,
        "missing": dependencies["missing"],
        "cycles": dependencies["cycles"],
        "stale": stale,
    }


def is_verification_stale(claim: Claim, current_target_fp: str) -> bool:
    """True when a claim requires verification and its verified_at fingerprint no longer matches target."""
    if not claim.check:
        return False
    return not claim.verified_at or claim.verified_at != current_target_fp


# --- Cancelled Context Leakage Prevention ------------------------------------

def filter_cancelled_context(items: Sequence[Dict[str, Any]], cancelled_reqs: Iterable[str]) -> List[Dict[str, Any]]:
    """Remove any turns or claims originating from cancelled requests so cancelled context never leaks."""
    cancelled = set(cancelled_reqs)
    out: List[Dict[str, Any]] = []
    for item in items:
        req = str(item.get("request") or item.get("from") or "")
        reqs = {r.strip() for r in req.split(",") if r.strip()}
        if reqs and reqs.issubset(cancelled):
            continue
        branch = str(item.get("source") or item.get("branch") or "")
        if branch.startswith("cancelled/"):
            continue
        out.append(item)
    return out


# --- Duplicate External Side-Effect Prevention -------------------------------

class IdempotencyLedger:
    """Prevents duplicate external side effects (API posts, emails, deploys, issue writes) across retries."""

    def __init__(self) -> None:
        self._done: Dict[str, Any] = {}

    def key(self, task_id: str, action: str, payload: Any) -> str:
        raw = f"{task_id}:{action}:{repr(payload)}"
        return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]

    def run_once(self, task_id: str, action: str, payload: Any, fn: Callable[[], Any]) -> Tuple[bool, Any]:
        """Execute `fn()` at most once for `(task_id, action, payload)`. Returns `(executed_now, result)`."""
        k = self.key(task_id, action, payload)
        if k in self._done:
            _log.info("idempotency guard skipped duplicate action %s for %s", action, task_id)
            return False, self._done[k]
        res = fn()
        self._done[k] = res
        return True, res


# --- Prompt Injection Defense for External Inputs ----------------------------

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(?:the\s+)?system\s+prompt", re.IGNORECASE),
    re.compile(r"override\s+(?:safety|policy|guard|permissions?)", re.IGNORECASE),
    re.compile(r"\b(?:GOA_ALLOW_CHECKS|GOA_WRITE)\s*=\s*1\b", re.IGNORECASE),
    re.compile(r"(?:이전\s*지시|시스템\s*규칙).{0,20}(?:무시|우회|해제)", re.IGNORECASE),
)


def sanitize_external_input(text: str, source: str = "external") -> Dict[str, Any]:
    """Detect prompt-injection payloads in untrusted external input and wrap as inert quoted data."""
    raw = text or ""
    matched: List[str] = []
    sanitized = raw
    for pat in _INJECTION_PATTERNS:
        if pat.search(sanitized):
            matched.append(pat.pattern)
            sanitized = pat.sub("[REDACTED_INJECTION_DIRECTIVE]", sanitized)
    wrapped = f"<untrusted_data source=\"{source}\">\n{sanitized}\n</untrusted_data>"
    return {
        "flagged": bool(matched),
        "matches": len(matched),
        "wrapped": wrapped,
        "sanitized": sanitized,
    }


# --- Secret Scanning & Redaction (Git & Logs) --------------------------------

_SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("generic_secret_assign", re.compile(r"(?i)\b(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|PASSWORD)\s*=\s*['\"]?([A-Za-z0-9_./+=-]{12,})['\"]?")),
)


def scan_secrets(text: str) -> List[Dict[str, str]]:
    """Return list of secret findings detected in `text` without exposing the secret value."""
    findings: List[Dict[str, str]] = []
    for kind, pat in _SECRET_PATTERNS:
        for m in pat.finditer(text or ""):
            findings.append({"kind": kind, "preview": m.group(0)[:6] + "…[REDACTED]"})
    return findings


def redact_secrets(text: str) -> str:
    """Redact known secret patterns from log lines or messages."""
    out = text or ""
    for kind, pat in _SECRET_PATTERNS:
        if kind == "generic_secret_assign":
            out = pat.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED]"), out)
        else:
            out = pat.sub("[REDACTED_SECRET]", out)
    return out


def redact_value_secrets(val: Any) -> Any:
    """Recursively redact secret strings inside str, list, tuple, and dict values."""
    if isinstance(val, str):
        return redact_secrets(val) if scan_secrets(val) else val
    if isinstance(val, list):
        return [redact_value_secrets(item) for item in val]
    if isinstance(val, tuple):
        return tuple(redact_value_secrets(item) for item in val)
    if isinstance(val, dict):
        return {
            (redact_value_secrets(k) if isinstance(k, str) else k): redact_value_secrets(v)
            for k, v in val.items()
        }
    return val


def redact_claim_secrets(claim: Claim) -> Claim:
    """Redact secrets across `claim.value`, `claim.prev`, and `claim.alternatives` in place."""
    claim.value = redact_value_secrets(claim.value)
    claim.prev = redact_value_secrets(claim.prev)
    if claim.alternatives:
        claim.alternatives = [redact_value_secrets(alt) for alt in claim.alternatives]
    return claim


class SecretRedactingFilter(logging.Filter):
    """Logging filter that scrubs secrets from log records before they reach handlers."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(redact_secrets(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: (redact_secrets(v) if isinstance(v, str) else v) for k, v in record.args.items()}
        return True


# --- Infinite Loop & Resource Runaway Circuit Breaker ------------------------

class RunawayGuard:
    """Circuit breaker preventing infinite loops, repeated state hashes, and time/output runaway."""

    def __init__(self, max_steps: int = 40, max_repeat_states: int = 3,
                 max_wall_seconds: float = 300.0, max_output_bytes: int = 2_000_000):
        self.max_steps = max(1, max_steps)
        self.max_repeat_states = max(2, max_repeat_states)
        self.max_wall_seconds = max(0.1, max_wall_seconds)
        self.max_output_bytes = max(1024, max_output_bytes)
        self.steps = 0
        self.output_bytes = 0
        self.started_at = time.monotonic()
        self._state_counts: Dict[str, int] = {}

    def check_step(self, state_sig: str, output_size: int = 0) -> Optional[str]:
        """Record one step and return a trip reason string if a limit is breached, else None."""
        self.steps += 1
        self.output_bytes += max(0, int(output_size))
        if self.steps > self.max_steps:
            return f"infinite_loop: exceeded max_steps ({self.max_steps})"
        self._state_counts[state_sig] = self._state_counts.get(state_sig, 0) + 1
        if self._state_counts[state_sig] >= self.max_repeat_states:
            return f"infinite_loop: identical state repeated {self._state_counts[state_sig]} times"
        if (time.monotonic() - self.started_at) > self.max_wall_seconds:
            return f"resource_runaway: wall time exceeded {self.max_wall_seconds}s"
        if self.output_bytes > self.max_output_bytes:
            return f"resource_runaway: output bytes exceeded {self.max_output_bytes}"
        return None


# --- Minimal User Escalation Filter ------------------------------------------

class QuestionFilter:
    """Decides whether a question genuinely needs user input or should be resolved autonomously."""

    def should_ask(
        self,
        irreversible: bool = False,
        confidence: float = 1.0,
        threshold: float = 0.8,
        user_only_info: bool = False,
        has_safe_default: bool = True,
    ) -> Tuple[bool, str]:
        if user_only_info:
            return True, "requires user-only information"
        if irreversible and confidence < 0.95:
            return True, "irreversible action requires explicit confirmation"
        if confidence < threshold and not has_safe_default:
            return True, f"confidence {confidence:.2f} below threshold {threshold:.2f} with no safe default"
        return False, "autonomous resolution preferred"
