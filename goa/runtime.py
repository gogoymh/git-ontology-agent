"""Stage 6: Context curation for long tasks, dependency-aware artifact cache invalidation,
DAG parallel scheduler with concurrency limits, token/cost tracking, and difficulty-based
effort/model routing that strictly honors user-configured agent/model policies.

Stdlib-only (Python 3.9+).
"""
from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import log
from .ontology import CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, PROGRESS, REQUEST, SUPERSEDED, Claim, State

_log = log.get("runtime")


# --- Context Curation for Long Tasks -----------------------------------------

class ContextCurator:
    """Selects minimal high-signal context for long tasks while pinning original requests and constraints."""

    def curate(
        self,
        state: State,
        active_ids: Iterable[str] = (),
        max_chars: int = 6000,
    ) -> Dict[str, Any]:
        active = set(active_ids)
        pinned: List[Claim] = []
        relevant: List[Claim] = []
        dropped: List[str] = []

        # 1. Always pin original Request(s) and active Constraints
        for c in state:
            if c.type == PROGRESS or c.status == SUPERSEDED:
                dropped.append(c.id)
                continue
            if c.type in (REQUEST, CONSTRAINT):
                pinned.append(c)
            elif c.status == INVALID or c.id in active:
                relevant.append(c)

        # 2. Include upstream dependencies of active/invalid claims
        seed_ids = {c.id for c in relevant}
        needed_upstream: Set[str] = set()
        for cid in seed_ids:
            trace = state.trace_causes(cid)
            needed_upstream.update(trace.get("upstream", ()))

        selected_ids = {c.id for c in pinned} | seed_ids
        for c in state:
            if c.id in selected_ids or c.type == PROGRESS or c.status == SUPERSEDED:
                continue
            if c.id in needed_upstream:
                relevant.append(c)
                selected_ids.add(c.id)

        # 3. Fill remaining budget with newest confirmed Decisions/Findings
        others = [
            c for c in state
            if c.id not in selected_ids and c.type in (DECISION, FINDING) and c.status == CONFIRMED
        ]
        others.sort(key=lambda c: c.at, reverse=True)

        chosen: List[Claim] = list(pinned)
        cur_chars = sum(len(str(c.to_dict())) for c in chosen)
        for c in relevant + others:
            sz = len(str(c.to_dict()))
            if cur_chars + sz > max_chars and c not in relevant:
                dropped.append(c.id)
                continue
            chosen.append(c)
            cur_chars += sz

        curated_state = State(chosen)
        return {
            "state": curated_state,
            "pinned_ids": [c.id for c in pinned],
            "selected_ids": [c.id for c in chosen],
            "dropped_ids": sorted(set(dropped)),
            "chars": cur_chars,
        }


# --- Cache with Dependency & Content Invalidation ----------------------------

@dataclass
class _CacheEntry:
    key: str
    value: Any
    content_hash: str
    deps: Set[str]
    policy_version: str
    created_at: float


class ArtifactCache:
    """In-memory cache with content-hash, dependency-key, and policy-version invalidation."""

    def __init__(self, policy_version: str = "v1") -> None:
        self.policy_version = policy_version
        self._entries: Dict[str, _CacheEntry] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def digest(payload: Any) -> str:
        return hashlib.sha256(repr(payload).encode("utf-8", errors="replace")).hexdigest()[:16]

    def put(self, key: str, value: Any, content_hash: str, deps: Iterable[str] = ()) -> None:
        self._entries[key] = _CacheEntry(
            key=key, value=value, content_hash=content_hash,
            deps=set(deps), policy_version=self.policy_version, created_at=time.monotonic(),
        )

    def get(self, key: str, content_hash: str) -> Tuple[bool, Any]:
        entry = self._entries.get(key)
        if entry is None:
            self.misses += 1
            return False, None
        if entry.content_hash != content_hash or entry.policy_version != self.policy_version:
            self._entries.pop(key, None)
            self.misses += 1
            return False, None
        self.hits += 1
        return True, entry.value

    def invalidate_dep(self, dep: str) -> List[str]:
        removed = [k for k, e in list(self._entries.items()) if dep in e.deps or k == dep]
        for k in removed:
            self._entries.pop(k, None)
        return removed

    def set_policy_version(self, version: str) -> int:
        if version == self.policy_version:
            return 0
        self.policy_version = version
        n = len(self._entries)
        self._entries.clear()
        return n


# --- Dependency-Aware Parallel Scheduler with Concurrency Limit --------------

class ParallelScheduler:
    """Executes DAG nodes in topological waves respecting `depends_on` and `max_concurrency`."""

    def __init__(self, max_concurrency: int = 4) -> None:
        self.max_concurrency = max(1, int(max_concurrency))

    def run(
        self,
        nodes: Dict[str, Sequence[str]],
        worker: Callable[[str], Any],
    ) -> Dict[str, Any]:
        remaining = {k: set(v) & set(nodes) for k, v in nodes.items()}
        results: Dict[str, Any] = {}
        waves: List[List[str]] = []

        while remaining:
            ready = sorted(k for k, deps in remaining.items() if not deps)
            if not ready:
                raise ValueError(f"dependency cycle detected among {sorted(remaining)}")
            waves.append(ready)
            if len(ready) == 1 or self.max_concurrency == 1:
                for nid in ready:
                    results[nid] = worker(nid)
            else:
                workers = min(self.max_concurrency, len(ready))
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="goa-dag") as pool:
                    futs = {nid: pool.submit(worker, nid) for nid in ready}
                    for nid, fut in futs.items():
                        results[nid] = fut.result()
            for nid in ready:
                remaining.pop(nid, None)
            for deps in remaining.values():
                deps.difference_update(ready)

        return {"results": results, "waves": waves, "max_concurrency": self.max_concurrency}


# --- Cost & Token Tracker ----------------------------------------------------

DEFAULT_RATES_PER_1M: Dict[str, Tuple[float, float]] = {
    # (input_usd_per_1m, output_usd_per_1m)
    "default": (3.0, 15.0),
    "low": (0.5, 2.0),
    "medium": (3.0, 15.0),
    "high": (10.0, 30.0),
}


@dataclass
class UsageEvent:
    task_id: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int = 0
    wall_ms: float = 0.0
    cost_usd: float = 0.0
    is_rework: bool = False


class CostTracker:
    """Tracks token, latency, and USD cost per task/model, including rework savings vs full rerun."""

    def __init__(self, rates: Optional[Dict[str, Tuple[float, float]]] = None) -> None:
        self.rates = dict(rates or DEFAULT_RATES_PER_1M)
        self.events: List[UsageEvent] = []

    def record(
        self,
        task_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
        wall_ms: float = 0.0,
        is_rework: bool = False,
        tier: str = "default",
    ) -> UsageEvent:
        in_rate, out_rate = self.rates.get(model, self.rates.get(tier, self.rates["default"]))
        billable_in = max(0, prompt_tokens - cached_tokens)
        cost = (billable_in / 1_000_000.0) * in_rate + (completion_tokens / 1_000_000.0) * out_rate
        ev = UsageEvent(
            task_id=task_id, model=model, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, cached_tokens=cached_tokens,
            wall_ms=wall_ms, cost_usd=round(cost, 6), is_rework=is_rework,
        )
        self.events.append(ev)
        return ev

    def summary(self, task_id: Optional[str] = None) -> Dict[str, Any]:
        evs = [e for e in self.events if task_id is None or e.task_id == task_id]
        prompt = sum(e.prompt_tokens for e in evs)
        comp = sum(e.completion_tokens for e in evs)
        cached = sum(e.cached_tokens for e in evs)
        cost = sum(e.cost_usd for e in evs)
        rework_tokens = sum(e.prompt_tokens + e.completion_tokens for e in evs if e.is_rework)
        return {
            "calls": len(evs),
            "prompt_tokens": prompt,
            "completion_tokens": comp,
            "total_tokens": prompt + comp,
            "cached_tokens": cached,
            "rework_tokens": rework_tokens,
            "wall_ms": round(sum(e.wall_ms for e in evs), 3),
            "cost_usd": round(cost, 6),
        }


# --- Difficulty-Based Effort & Model Router (Strict User Policy) -------------

@dataclass
class UserModelPolicy:
    """User-configured agent/model/effort constraints that routing must never violate."""
    pinned_agent: str = ""          # e.g. "codex", "claude-code", "openai"
    pinned_model: str = ""          # e.g. "gpt-5.4", "sonnet", "opus"
    pinned_effort: str = ""         # e.g. "medium", "high"
    allowed_models: Tuple[str, ...] = ()
    allow_auto_effort: bool = True


class ModelRouter:
    """Selects reasoning effort and model tier by task difficulty while strictly honoring UserModelPolicy."""

    TIER_MAP = {
        "low": ("low", "fast"),
        "medium": ("medium", "standard"),
        "high": ("high", "reasoning"),
        "critical": ("high", "reasoning"),
    }

    def classify_difficulty(
        self,
        subtask_count: int = 1,
        impacted_files: int = 1,
        has_conflicts: bool = False,
        risk_level: str = "low",
    ) -> str:
        score = 0
        if subtask_count >= 5:
            score += 2
        elif subtask_count >= 3:
            score += 1
        if impacted_files >= 8:
            score += 2
        elif impacted_files >= 3:
            score += 1
        if has_conflicts:
            score += 2
        if risk_level == "high":
            score += 2
        if score >= 5:
            return "critical"
        if score >= 3:
            return "high"
        if score >= 1:
            return "medium"
        return "low"

    def select(
        self,
        policy: UserModelPolicy,
        difficulty: str,
        available_models: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Return chosen `{agent, model, effort, difficulty, overridden_by_policy}`."""
        rec_effort, tier = self.TIER_MAP.get(difficulty, ("medium", "standard"))
        tier_models = available_models or {"fast": "mini", "standard": "standard", "reasoning": "pro"}
        chosen_agent = policy.pinned_agent or "default"
        overridden = False

        if policy.pinned_model:
            chosen_model = policy.pinned_model
            overridden = True
        else:
            cand = tier_models.get(tier, tier_models.get("standard", "default"))
            if policy.allowed_models and cand not in policy.allowed_models:
                cand = policy.allowed_models[0]
                overridden = True
            chosen_model = cand

        if policy.pinned_effort:
            chosen_effort = policy.pinned_effort
            overridden = True
        elif not policy.allow_auto_effort:
            chosen_effort = "medium"
            overridden = True
        else:
            chosen_effort = rec_effort

        return {
            "agent": chosen_agent,
            "model": chosen_model,
            "effort": chosen_effort,
            "difficulty": difficulty,
            "overridden_by_policy": overridden,
        }
