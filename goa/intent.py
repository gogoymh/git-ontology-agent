"""Stage 4: Multi-intent splitting, selective cancel/restore helpers, user-edit preservation,
cause/impact tracing, and evidence-driven verification scope widening.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import log
from .ontology import Claim, State

_log = log.get("intent")


@dataclass
class SplitIntent:
    text: str
    hint: str = ""    # "" | "cancel" | "correction" | "preserve" | "independent" | "progress"


_INTENT_BOUNDARY = re.compile(
    r"(?:\s*;\s*"
    r"|\s+(?:and also|also,|by the way,|btw,|meanwhile,)\s+"
    r"|\s*(?:그리고\s*별도로|그리고\s*근데|근데\s+|그와\s*별개로|또\s*하나,?|참고로\s+)\s*"
    r"|\s*(?:하고\s*대신|취소하고\s*대신|취소하고)\s+)",
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(r"\b(?:cancel|stop|abort|drop)\b|취소|중단|멈춰", re.IGNORECASE)
_PRESERVE_RE = re.compile(r"\b(?:keep|preserve|maintain|leave\s+\w+\s+unchanged|don['’]t\s+change)\b|유지|그대로|건드리지", re.IGNORECASE)
_CORRECT_RE = re.compile(r"\b(?:instead|only|exclude|remove|change|switch|replace|not\s+\w+\s+but)\b|말고|만\s+|제외|바꿔|빼", re.IGNORECASE)
_PROGRESS_RE = re.compile(r"\b(?:status|progress|how\s+far)\b|어디까지|진행\s*상황", re.IGNORECASE)
_INDEP_RE = re.compile(r"\b(?:what\s+time|tomorrow['’]s\s+meeting|separately|unrelated|by\s+the\s+way)\b|내일\s*회의|별도로|별개로|근데", re.IGNORECASE)


class IntentSplitter:
    """Splits a single user message containing multiple distinct intents into ordered atomic intents."""

    def split(self, message: str) -> List[SplitIntent]:
        raw = (message or "").strip()
        if not raw:
            return []
        # Handle "cancel X and instead do Y" / "X 취소하고 Y 해줘"
        m_cancel = re.match(
            r"^(.*?(?:\b(?:cancel|stop|drop)\b[^.;,]*|취소(?:하고|해\s*줘)?))\s*(?:[,.;]|\band\b|\binstead\b|대신)?\s*(.+)$",
            raw,
            re.IGNORECASE,
        )
        if m_cancel and len(m_cancel.group(1).strip()) >= 3 and len(m_cancel.group(2).strip()) >= 3:
            left, right = m_cancel.group(1).strip(" ,.;"), m_cancel.group(2).strip(" ,.;")
            if _CANCEL_RE.search(left) and not _CANCEL_RE.search(right):
                return [SplitIntent(left, "cancel"), SplitIntent(right, self._classify_clause(right))]

        # Split on explicit multi-intent boundaries
        parts = [p.strip(" ,.;") for p in _INTENT_BOUNDARY.split(raw) if p and p.strip(" ,.;")]
        if len(parts) <= 1:
            # Also split when a sentence ends with a question/period and a second independent sentence follows
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
            if len(sents) >= 2 and any(_INDEP_RE.search(s) or _CANCEL_RE.search(s) or _PROGRESS_RE.search(s) for s in sents):
                parts = sents
            else:
                return [SplitIntent(raw, self._classify_clause(raw))]

        out: List[SplitIntent] = []
        for p in parts:
            out.append(SplitIntent(p, self._classify_clause(p)))
        return out

    def _classify_clause(self, clause: str) -> str:
        if _CANCEL_RE.search(clause):
            return "cancel"
        if _PROGRESS_RE.search(clause):
            return "progress"
        if _INDEP_RE.search(clause):
            return "independent"
        if _CORRECT_RE.search(clause):
            return "correction"
        if _PRESERVE_RE.search(clause):
            return "preserve"
        return ""


class UserEditTracker:
    """Snapshots file hashes before agent work to detect and preserve concurrent user edits."""

    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        self.baseline: Dict[str, str] = {}

    def snapshot(self, relpaths: Iterable[str]) -> Dict[str, str]:
        snap: Dict[str, str] = {}
        for rel in relpaths:
            full = os.path.join(self.root, rel)
            if os.path.isfile(full):
                try:
                    with open(full, "rb") as f:
                        snap[rel] = hashlib.sha256(f.read()).hexdigest()
                except OSError:
                    pass
        self.baseline = snap
        return dict(snap)

    def user_edited_files(self, agent_touched: Iterable[str] = ()) -> List[str]:
        """Files whose content changed since snapshot outside `agent_touched`."""
        touched = set(agent_touched)
        edited: List[str] = []
        for rel, old_hash in self.baseline.items():
            if rel in touched:
                continue
            full = os.path.join(self.root, rel)
            if not os.path.isfile(full):
                edited.append(rel)
                continue
            try:
                with open(full, "rb") as f:
                    cur_hash = hashlib.sha256(f.read()).hexdigest()
                if cur_hash != old_hash:
                    edited.append(rel)
            except OSError:
                pass
        return sorted(edited)


@dataclass
class VerificationScope:
    level: str                 # targeted | module | full
    tests: List[str] = field(default_factory=list)
    widened: bool = False
    reasons: List[str] = field(default_factory=list)


class ScopeWidener:
    """Widens verification scope when evidence, confidence, or dependency coverage is insufficient."""

    def choose_scope(
        self,
        state: State,
        changed_files: Sequence[str],
        related_tests: Sequence[str],
        all_tests: Sequence[str],
        min_confidence: float = 0.75,
    ) -> VerificationScope:
        reasons: List[str] = []
        audit = state.audit_dependencies()
        if audit["missing"] or audit["cycles"]:
            reasons.append("dependency graph has missing or circular edges")

        low_conf = [
            c.id for c in state
            if c.type not in ("Request", "Progress") and 0.0 < c.confidence < min_confidence
        ]
        if low_conf:
            reasons.append(f"low-confidence claims: {', '.join(low_conf[:3])}")

        inferred_only = [
            c.id for c in state
            if c.type == "Decision" and c.is_inferred()
        ]
        if inferred_only:
            reasons.append(f"inferred decisions without direct evidence: {', '.join(inferred_only[:3])}")

        if not related_tests and changed_files:
            reasons.append("no targeted tests matched changed files")

        if len(reasons) >= 2 or (not related_tests and all_tests):
            return VerificationScope(level="full", tests=list(all_tests), widened=True, reasons=reasons)
        if reasons:
            # Widen to module-level tests (same directory / package)
            dirs = {os.path.dirname(f) for f in changed_files}
            mod_tests = [
                t for t in all_tests
                if t in related_tests or os.path.dirname(t) in dirs
            ] or list(all_tests)
            return VerificationScope(level="module", tests=mod_tests, widened=True, reasons=reasons)
        return VerificationScope(level="targeted", tests=list(related_tests), widened=False, reasons=[])
