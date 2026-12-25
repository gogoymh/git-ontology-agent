"""Stage 2 execution engine: task decomposition, adaptive budget allocation,
reproduce-fix-verify repair loop with strategy pivot, and crash/error recovery.

Stdlib-only (Python 3.9+), wired into GOA's Agent and Skill execution path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import log, verify
from .oauth import CancelToken, Cancelled, current_cancel
from .ontology import CONFIRMED, PROGRESS, Claim, State

_log = log.get("execution")

STRATEGIES = ("direct_patch", "expand_context", "isolate_bisect", "alternative_design")

_CLAUSE_SPLIT = re.compile(
    r"(?:\s*(?:;|&&|\n+|그리고|하고|한\s*뒤|한\s*후|다음에|및)\s*"
    r"|\s*,\s*(?=(?:and|then|also|add|fix|keep|exclude|remove|update|verify|test|ensure|preserve)\b)"
    r"|\s+\b(?:and then|and also|then)\b\s+)",
    re.IGNORECASE,
)


@dataclass
class CompletionCriterion:
    id: str
    description: str
    check: str = ""
    satisfied: bool = False
    evidence: str = ""


@dataclass
class Subtask:
    id: str
    title: str
    depends_on: List[str] = field(default_factory=list)
    criteria: List[CompletionCriterion] = field(default_factory=list)
    status: str = "pending"   # pending | in_progress | completed | failed | cancelled
    attempts: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "depends_on": list(self.depends_on),
            "criteria": [asdict(c) for c in self.criteria],
            "status": self.status,
            "attempts": self.attempts,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Subtask":
        return cls(
            id=str(d["id"]),
            title=str(d["title"]),
            depends_on=list(d.get("depends_on") or []),
            criteria=[CompletionCriterion(**c) for c in (d.get("criteria") or [])],
            status=str(d.get("status") or "pending"),
            attempts=int(d.get("attempts") or 0),
        )


@dataclass
class BudgetAllocation:
    max_steps: int = 8
    hard_max_steps: int = 40
    max_tokens: int = 64000
    max_wall_seconds: float = 300.0
    max_cost_usd: float = 2.0
    steps_used: int = 0
    tokens_used: int = 0
    wall_seconds_used: float = 0.0
    cost_usd_used: float = 0.0
    progress_units: int = 0

    def remaining_steps(self) -> int:
        return max(0, self.max_steps - self.steps_used)

    def exhausted_reason(self) -> str:
        if self.steps_used >= self.max_steps:
            return f"step budget exhausted ({self.steps_used}/{self.max_steps})"
        if self.tokens_used >= self.max_tokens:
            return f"token budget exhausted ({self.tokens_used}/{self.max_tokens})"
        if self.wall_seconds_used >= self.max_wall_seconds:
            return f"time budget exhausted ({self.wall_seconds_used:.1f}s/{self.max_wall_seconds:.1f}s)"
        if self.cost_usd_used >= self.max_cost_usd:
            return f"cost budget exhausted (${self.cost_usd_used:.4f}/${self.max_cost_usd:.4f})"
        return ""

    def record_step(self, tokens: int = 0, wall_seconds: float = 0.0, cost_usd: float = 0.0,
                    made_progress: bool = False) -> None:
        self.steps_used += 1
        self.tokens_used += max(0, int(tokens))
        self.wall_seconds_used += max(0.0, float(wall_seconds))
        self.cost_usd_used += max(0.0, float(cost_usd))
        if made_progress:
            self.progress_units += 1
            if self.max_steps < self.hard_max_steps:
                self.max_steps = min(self.hard_max_steps, self.max_steps + 2)


class BudgetManager:
    """Allocates and adapts step/token/time/cost budgets by task scale and real progress."""

    def __init__(self, hard_max_steps: int = 40, max_tokens: int = 128000,
                 max_wall_seconds: float = 600.0, max_cost_usd: float = 5.0):
        self.hard_max_steps = max(4, hard_max_steps)
        self.max_tokens = max(1000, max_tokens)
        self.max_wall_seconds = max(5.0, max_wall_seconds)
        self.max_cost_usd = max(0.05, max_cost_usd)

    def allocate(self, subtasks: Sequence[Subtask], complexity: str = "medium") -> BudgetAllocation:
        scale = max(1, len(subtasks))
        mult = {"low": 2, "medium": 3, "high": 4, "critical": 5}.get(complexity, 3)
        initial_steps = min(self.hard_max_steps, max(6, scale * mult))
        token_budget = min(self.max_tokens, max(16000, scale * 12000))
        wall_budget = min(self.max_wall_seconds, max(60.0, scale * 45.0))
        cost_budget = min(self.max_cost_usd, max(0.5, scale * 0.35))
        return BudgetAllocation(
            max_steps=initial_steps,
            hard_max_steps=self.hard_max_steps,
            max_tokens=token_budget,
            max_wall_seconds=wall_budget,
            max_cost_usd=cost_budget,
        )


class TaskDecomposer:
    """Decomposes a user request into structured subtasks and observable completion criteria."""

    def decompose(self, text: str, req_id: str = "req.1", default_check: str = "") -> List[Subtask]:
        raw_parts = [p.strip(" .,\t\r\n") for p in _CLAUSE_SPLIT.split(text or "") if p and p.strip(" .,\t\r\n")]
        if not raw_parts:
            raw_parts = [(text or "").strip() or "complete request"]
        subtasks: List[Subtask] = []
        prev_id = ""
        for idx, part in enumerate(raw_parts, 1):
            sid = f"{req_id}.sub.{idx}"
            deps = [prev_id] if prev_id and _looks_sequential(part) else []
            crit = CompletionCriterion(
                id=f"{sid}.crit.1",
                description=f"Verify: {part[:100]}",
                check=default_check if idx == len(raw_parts) else "",
            )
            subtasks.append(Subtask(id=sid, title=part, depends_on=deps, criteria=[crit]))
            prev_id = sid
        return subtasks

    def save_to_state(self, state: State, subtasks: Sequence[Subtask], req_id: str, at: int) -> Claim:
        payload = json.dumps([s.to_dict() for s in subtasks], ensure_ascii=False)
        c = Claim("progress.subtasks", PROGRESS, payload, req_id, CONFIRMED, label="subtasks", at=at)
        state.put(c)
        return c

    def load_from_state(self, state: State) -> List[Subtask]:
        c = state.get("progress.subtasks")
        if c is None or not c.value:
            return []
        try:
            raw = json.loads(str(c.value))
            return [Subtask.from_dict(x) for x in raw if isinstance(x, dict)]
        except (ValueError, KeyError, TypeError):
            return []


def _looks_sequential(clause: str) -> bool:
    low = clause.lower()
    return any(tok in low for tok in ("verify", "test", "then", "after", "검증", "테스트", "확인"))


# --- Reproduce -> Fix -> Re-verify Loop -------------------------------------

@dataclass
class ReproRecord:
    command: str
    before_fix: Optional[verify.CheckResult] = None
    after_fix: Optional[verify.CheckResult] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    strategies_used: List[str] = field(default_factory=list)
    status: str = "pending"   # pending | fixed | failed | cancelled | budget_exhausted | repro_did_not_fail

    def verified_fix(self) -> bool:
        return (
            self.before_fix is not None
            and not self.before_fix.ok
            and self.after_fix is not None
            and self.after_fix.ok
        )


def failure_signature(output: str, returncode: int) -> str:
    """Stable hash of the core error line(s) in command output to detect repeated identical failures."""
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip()]
    err_lines = [ln for ln in lines if any(k in ln for k in ("Error", "Exception", "AssertionError", "FAIL", "FAILED", "Traceback"))]
    core = "\n".join((err_lines or lines)[-3:])
    # Strip volatile memory addresses and temp paths
    core = re.sub(r"0x[0-9a-fA-F]+", "0xADDR", core)
    core = re.sub(r"/tmp/[^\s:]+|/var/folders/[^\s:]+", "/TMP", core)
    return hashlib.sha256(f"{returncode}:{core}".encode("utf-8", errors="replace")).hexdigest()[:12]


def analyze_failure_log(output: str, returncode: int) -> Dict[str, Any]:
    """Extract structured error type, file/line hint, and signature from a test/build failure log."""
    sig = failure_signature(output, returncode)
    err_type = ""
    for m in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Failure))\b", output or ""):
        err_type = m.group(1)
    file_hint = ""
    m_file = re.search(r'File "([^"]+)", line (\d+)', output or "")
    if m_file:
        file_hint = f"{m_file.group(1)}:{m_file.group(2)}"
    else:
        m_rel = re.search(r"([A-Za-z0-9_./-]+\.(?:py|rs|ts|tsx|js|go)):(\d+)", output or "")
        if m_rel:
            file_hint = f"{m_rel.group(1)}:{m_rel.group(2)}"
    return {
        "signature": sig,
        "returncode": returncode,
        "error_type": err_type or f"exit_{returncode}",
        "file_hint": file_hint,
        "tail": (output or "").strip()[-400:],
    }


PatchFn = Callable[[int, str, Dict[str, Any]], bool]


class RepairLoop:
    """Automated Reproduce -> Analyze -> Patch -> Re-verify loop with strategy pivot, limits, and cancellation."""

    def __init__(self, checker: verify.Checker = verify.run_check, max_attempts: int = 5,
                 max_seconds: float = 120.0, cwd: str = ""):
        self.checker = checker
        self.max_attempts = max(1, max_attempts)
        self.max_seconds = max(1.0, max_seconds)
        self.cwd = cwd

    def run(self, repro_cmd: str, patch_fn: PatchFn, claim_id: str = "repair.repro",
            require_initial_failure: bool = True, token: Optional[CancelToken] = None) -> ReproRecord:
        tok = token or current_cancel()
        t0 = time.monotonic()
        rec = ReproRecord(command=repro_cmd)

        def _check_cancel() -> None:
            if tok is not None and tok.is_cancelled():
                raise Cancelled(tok.reason or "cancelled")

        try:
            _check_cancel()
            before = self.checker(repro_cmd, self.cwd, min(self.max_seconds, verify.check_timeout()), claim_id)
            rec.before_fix = before
            if before.ok:
                rec.after_fix = before
                rec.status = "repro_did_not_fail" if require_initial_failure else "fixed"
                return rec

            last_sig = ""
            repeat_count = 0
            strat_idx = 0
            cur_res = before

            for attempt in range(1, self.max_attempts + 1):
                _check_cancel()
                if time.monotonic() - t0 >= self.max_seconds:
                    rec.status = "budget_exhausted"
                    return rec
                diag = analyze_failure_log(cur_res.output, cur_res.returncode)
                sig = diag["signature"]
                if sig == last_sig:
                    repeat_count += 1
                    if repeat_count >= 1 and strat_idx < len(STRATEGIES) - 1:
                        strat_idx += 1
                        _log.info("repair loop switching strategy to %s after repeated failure %s",
                                  STRATEGIES[strat_idx], sig)
                else:
                    repeat_count = 0
                last_sig = sig
                strategy = STRATEGIES[strat_idx]
                rec.strategies_used.append(strategy)

                applied = patch_fn(attempt, strategy, diag)
                _check_cancel()
                after = self.checker(repro_cmd, self.cwd, min(self.max_seconds, verify.check_timeout()), claim_id)
                rec.attempts.append({
                    "attempt": attempt,
                    "strategy": strategy,
                    "applied": bool(applied),
                    "signature": sig,
                    "error_type": diag["error_type"],
                    "passed": after.ok,
                    "returncode": after.returncode,
                })
                cur_res = after
                if after.ok:
                    rec.after_fix = after
                    rec.status = "fixed"
                    return rec

            rec.after_fix = cur_res
            rec.status = "failed"
            return rec
        except Cancelled:
            rec.status = "cancelled"
            return rec


# --- Crash / Model Error / Network Outage Recovery ---------------------------

TRANSIENT_ERRORS = (TimeoutError, ConnectionError, OSError)


def is_transient_error(exc: BaseException) -> bool:
    """True for transient network/model errors that should be retried with backoff."""
    if getattr(exc, "spent", False):   # goa.http has tried it again already
        return False
    if isinstance(exc, TRANSIENT_ERRORS) or type(exc).__name__ in ("IncompleteRead", "RemoteDisconnected", "BadStatusLine"):
        return True
    msg = str(exc).lower()
    return any(k in msg for k in (
        "timeout", "timed out", "connection reset", "temporarily unavailable",
        "429", "502", "503", "504", "rate limit", "network", "broken pipe", "eof",
    ))


class ExecutionCheckpoint:
    """Durable atomic checkpoint inside `<goa-repo>/checkpoints/req-<n>.json` for crash/restart recovery."""

    def __init__(self, repo_path: str):
        self.dir = os.path.join(os.path.abspath(repo_path), "checkpoints")

    def path(self, task_n: int) -> str:
        return os.path.join(self.dir, f"req-{task_n}.json")

    def save(self, task_n: int, data: Dict[str, Any]) -> str:
        os.makedirs(self.dir, exist_ok=True)
        p = self.path(task_n)
        tmp = f"{p}.tmp.{os.getpid()}"
        payload = {**data, "task_n": task_n, "saved_at": time.time()}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)
        return p

    def load(self, task_n: int) -> Optional[Dict[str, Any]]:
        p = self.path(task_n)
        if not os.path.isfile(p):
            return None
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def clear(self, task_n: int) -> None:
        p = self.path(task_n)
        try:
            if os.path.exists(p):
                os.unlink(p)
        except OSError:
            pass


def run_with_recovery(fn: Callable[[], Any], max_retries: int = 3, base_delay: float = 0.05,
                      token: Optional[CancelToken] = None,
                      on_retry: Optional[Callable[[int, BaseException], None]] = None) -> Any:
    """Run a step with bounded retry on transient model/network errors, honoring cancellation."""
    tok = token or current_cancel()
    last_exc: Optional[BaseException] = None
    for attempt in range(max_retries + 1):
        if tok is not None and tok.is_cancelled():
            raise Cancelled(tok.reason or "cancelled")
        try:
            return fn()
        except Cancelled:
            raise
        except BaseException as exc:
            last_exc = exc
            if attempt >= max_retries or not is_transient_error(exc):
                raise
            if on_retry is not None:
                on_retry(attempt + 1, exc)
            delay = base_delay * (2 ** attempt)
            if delay > 0:
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc
