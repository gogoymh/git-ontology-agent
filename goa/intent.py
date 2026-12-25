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


# Every blank here is read from where its run starts, so a message is split in one pass however many blanks it has.
_GAP = r"(?:(?<!\s)\s+)?"
_INTENT_BOUNDARY = re.compile(
    rf"({_GAP};\s*(?:(?:by\s+the\s+way|btw|meanwhile|also|and\s+also),?\s+|(?:그리고\s*별도로|그리고\s*근데|근데|그와\s*별개로|또\s*하나,?|참고로)\s+)?"
    rf"|(?:{_GAP},\s+|(?<!\s)\s+)(?:and\s+also|also,|by\s+the\s+way,?|btw,?|meanwhile,)\s+"
    rf"|{_GAP}(?:,\s*)?(?:그리고\s*별도로|그리고\s*근데|그와\s*별개로|또\s*하나,?)\s+"
    r"|(?:[,.;]\s*|(?<!\s)\s+)(?:근데|참고로)\s+)",
    re.IGNORECASE,
)

_INDEP_BOUNDARY_RE = re.compile(
    r"\b(?:by\s+the\s+way|btw|meanwhile)\b|근데|별도로|별개로|또\s*하나|참고로",
    re.IGNORECASE,
)

_EN_CANCEL = re.compile(r"\b(?:cancel|stop|abort|drop|never\s*mind|forget)\b", re.IGNORECASE)
_EN_PIVOT = re.compile(r"\b(?:and\s+instead|but\s+instead|and\s+then|instead)\b,?\s+(?=\S)", re.IGNORECASE)
_KO_CANCEL_PIVOT = re.compile(
    r"(?P<a>(?:(?:취소|중단)(?:하고|해\s*주고)|그만(?:하고|두고)|멈추고)(?![가-힣]))\s*(?:[,.;]\s*)?대신\s+(?=\S)"
    r"|(?P<b>(?:취소|중단|멈춰|멈추|그만)[^\s,.;]{0,20})\s*[,.;]\s*대신\s+(?=\S)"
)

_EN_QUESTION_PREFIX = re.compile(
    r"^\s*(?:how\s+(?:do|can|should|would|to)|should\s+i|can\s+i|could\s+i|what\s+(?:if|happens|is)|why\s+(?:did|do|does|would))\b",
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(
    r"\b(?:cancel(?:led|ed|ing)?|stop|abort|drop|never\s*mind|forget(?:\s+about)?\s+(?:it|that|this))\b"
    r"|취소|중단|멈춰|멈추"
    r"|(?<![가-힣])그만(?:해(?:도\s*(?:돼요?|됩니다)|라|요|줘요?|주세요)?|하(?:자|고|면|세요)?|둬|두|좀|\s|$|[.!?~])"
    r"|잊어버려|잊어\s*줘|신경\s*쓰지\s*마|필요\s*없",
    re.IGNORECASE,
)
_PRESERVE_RE = re.compile(r"\b(?:keep|preserve|maintain|leave\s+\w+\s+unchanged|don['’]t\s+change)\b|유지|그대로|건드리지", re.IGNORECASE)
_CORRECT_RE = re.compile(r"\b(?:instead|only|exclude|remove|change|switch|replace|not\s+\w+\s+but)\b|말고|만\s+|제외|바꿔|빼", re.IGNORECASE)
_PROGRESS_RE = re.compile(r"\b(?:status|progress|how\s+far)\b|어디까지|진행\s*상황", re.IGNORECASE)
_INDEP_RE = re.compile(r"\b(?:what\s+time|tomorrow['’]s\s+meeting|separately|unrelated|by\s+the\s+way|btw|meanwhile)\b|내일\s*회의|별도로|별개로|근데", re.IGNORECASE)


class IntentSplitter:
    """Splits a single user message containing multiple distinct intents into ordered atomic intents."""

    def split(self, message: str) -> List[SplitIntent]:
        raw = (message or "").strip()
        if not raw:
            return []

        # 1. Split on explicit multi-intent boundaries (semicolons, "by the way", "근데", etc.)
        tokens = _INTENT_BOUNDARY.split(raw)
        clauses: List[Tuple[str, str]] = []
        pending_hint = ""
        for idx, tok in enumerate(tokens):
            if idx % 2 == 1:
                pending_hint = "independent" if tok and _INDEP_BOUNDARY_RE.search(tok) else ""
                continue
            part = tok.strip(" ,.;")
            if part:
                clauses.append((part, pending_hint))
            pending_hint = ""

        # 2. Within each clause, split cancel-then-new-request pivots ("Cancel X and instead do Y", "X 취소하고 대신 Y")
        expanded: List[SplitIntent] = []
        for clause, boundary_hint in clauses:
            pivoted = self._split_cancel_pivot(clause)
            if pivoted is not None:
                expanded.extend(pivoted)
                continue
            hint = self._classify_clause(clause)
            if not hint and boundary_hint:
                hint = boundary_hint
            expanded.append(SplitIntent(clause, hint))

        if len(expanded) > 1:
            if all(p.hint == "cancel" for p in expanded):
                return [SplitIntent(raw, "cancel")]
            return expanded

        # 3. Sentence-level split only when sentences carry distinct actionable intents
        #    (never split a single-intent multi-sentence cancel like "아 출장 취소됐대. 그만해도 돼",
        #    and keep two-sentence city corrections like "부산은 취소해줘. 대구로 잡아줘" intact).
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
        if len(sents) >= 2:
            classified = [SplitIntent(s, self._classify_clause(s)) for s in sents]
            hints = [c.hint for c in classified]
            if all(h == "cancel" for h in hints):
                return [SplitIntent(raw, "cancel")]
            if any(h in ("independent", "progress") for h in hints) and len(set(hints)) > 1:
                return classified

        return [SplitIntent(raw, self._classify_clause(raw))]

    def _split_cancel_pivot(self, clause: str) -> Optional[List[SplitIntent]]:
        if _EN_QUESTION_PREFIX.match(clause):
            return None
        off = _EN_CANCEL.search(clause)
        m = _EN_PIVOT.search(clause, off.end()) if off else None
        if m:
            left, right = clause[:m.start()], clause[m.end():]
        else:
            m_ko = _KO_CANCEL_PIVOT.search(clause)
            if not m_ko:
                return None
            left, right = clause[:m_ko.end("a" if m_ko.group("a") else "b")], clause[m_ko.end():]
        if "\n" in left or "\n" in right:
            return None
        left, right = left.strip(" ,.;"), right.strip(" ,.;")
        if len(left) < 3 or len(right) < 3:
            return None
        if _CANCEL_RE.search(left) and not _CANCEL_RE.search(right):
            return [SplitIntent(left, "cancel"), SplitIntent(right, self._classify_clause(right))]
        return None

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
