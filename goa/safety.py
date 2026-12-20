"""Stage 5: Assumption & counterfactual audits, risky change isolation/pre-validation,
incremental-vs-full equivalence checks, semantic conflict & stale verification detection,
cancelled context filtering, idempotency ledger, prompt injection defense, secret scanning/redaction,
infinite-loop/resource-runaway circuit breakers, and minimal user escalation filter.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import log
from .ontology import (ASSUMPTION, CONFIRMED, CONFLICT, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, REQUEST,
                       SUPERSEDED, Claim, State, _wildcards)

_log = log.get("safety")


# --- Assumption Provenance, Missing Requirements, Counterfactual Impact ------

def audit_assumptions(state: State, required_ids: Sequence[str] = (),
                      min_confidence: float = 0.7) -> Dict[str, Any]:
    """Audit assumption provenance/confidence, missing required claims, and counterfactual blast radius."""
    low_confidence: List[Dict[str, Any]] = []
    unattributed: List[str] = []
    counterfactual: Dict[str, List[str]] = {}
    for c in state:
        if c.type == ASSUMPTION and c.status == CONFIRMED:
            if not c.evidence:
                unattributed.append(c.id)
            if 0.0 < c.confidence < min_confidence:
                low_confidence.append({"id": c.id, "confidence": c.confidence, "evidence": c.evidence})
            counterfactual[c.id] = state.dependents([c.id])
        elif c.type == DECISION and c.status == CONFIRMED:
            deps = state.dependents([c.id])
            if deps:
                counterfactual[c.id] = deps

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
        elif ci.value != cf.value or ci.status != cf.status:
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

    # 2. Wildcard & transitive constraint violations in O(C + D + E)
    active_constraints: List[Tuple[int, Claim, str]] = []
    banned_vocab: Set[str] = set()
    cons_by_prefix_tok: Dict[str, Dict[str, List[Tuple[int, Claim]]]] = defaultdict(lambda: defaultdict(list))
    for con in state:
        if con.type != CONSTRAINT or con.status != CONFIRMED:
            continue
        m_ex = _BAN_RE.search(str(con.value).lower())
        if not m_ex:
            continue
        banned = m_ex.group(1)
        c_idx = len(active_constraints)
        active_constraints.append((c_idx, con, banned))
        banned_vocab.add(banned)
        cons_by_prefix_tok[con.id.split(".", 1)[0]][banned].append((c_idx, con))

    if not active_constraints:
        return conflicts

    dec_index_by_id: Dict[str, int] = {}
    decisions: List[Claim] = []
    dec_hit_tokens: List[List[str]] = []
    violations: Dict[Tuple[int, int], str] = {}

    for dec in state:
        if dec.type != DECISION or dec.status != CONFIRMED:
            continue
        dec_s = str(dec.value).lower()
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
        dec_index_by_id[dec.id] = d_idx
        decisions.append(dec)
        dec_hit_tokens.append(hits)
        prefix_map = cons_by_prefix_tok.get(dec.id.split(".", 1)[0])
        if prefix_map:
            for tok in hits:
                for c_idx, _ in prefix_map.get(tok, ()):
                    violations[(c_idx, d_idx)] = tok

    if not decisions:
        return conflicts

    hub_cons: Dict[str, Dict[str, List[int]]] = defaultdict(lambda: defaultdict(list))
    for c_idx, con, banned in active_constraints:
        for pat in _wildcards(con.id):
            if pat in reverse:
                hub_cons[pat][banned].append(c_idx)
        if con.id in reverse:
            seen_exact = {con.id}
            exact_q = deque([con.id])
            while exact_q:
                cur = exact_q.popleft()
                for nxt in reverse.get(cur, ()):
                    if nxt in superseded or nxt in seen_exact:
                        continue
                    seen_exact.add(nxt)
                    d_idx = dec_index_by_id.get(nxt)
                    if d_idx is not None and banned in dec_hit_tokens[d_idx]:
                        violations[(c_idx, d_idx)] = banned
                    for wpat in _wildcards(nxt):
                        if wpat in reverse:
                            hub_cons[wpat][banned].append(c_idx)
                    if nxt in reverse:
                        exact_q.append(nxt)

    for hub_pat, tok_map in list(hub_cons.items()):
        seen_nodes: Set[str] = set()
        expanded_pats: Set[str] = {hub_pat}
        hub_q = deque()
        for nxt in reverse.get(hub_pat, ()):
            if nxt not in superseded and nxt not in seen_nodes:
                seen_nodes.add(nxt)
                hub_q.append(nxt)
        while hub_q:
            cur = hub_q.popleft()
            d_idx = dec_index_by_id.get(cur)
            if d_idx is not None:
                for tok in dec_hit_tokens[d_idx]:
                    for c_idx in tok_map.get(tok, ()):
                        violations[(c_idx, d_idx)] = tok
            for pat in (cur, *_wildcards(cur)):
                if pat in expanded_pats:
                    continue
                expanded_pats.add(pat)
                for nxt in reverse.get(pat, ()):
                    if nxt not in superseded and nxt not in seen_nodes:
                        seen_nodes.add(nxt)
                        hub_q.append(nxt)

    for (c_idx, d_idx), banned in sorted(violations.items()):
        con = active_constraints[c_idx][1]
        dec = decisions[d_idx]
        conflicts.append({
            "kind": "constraint_violation",
            "constraint": con.id,
            "decision": dec.id,
            "detail": f"decision {dec.id} mentions forbidden token {banned!r}",
        })
    return conflicts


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
