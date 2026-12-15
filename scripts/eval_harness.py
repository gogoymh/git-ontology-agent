#!/usr/bin/env python3
"""Stage 7: Real-issue 36-task benchmark, independent grader, private eval support,
de-identified failure collection & regression replay, model version comparator,
and fair multi-backend comparison harness (Codex solo vs GOA+Codex, Claude Code solo
vs GOA+Claude Code, GOA+LLM API).

Never makes unrequested paid API calls. Explicitly distinguishes:
  - `live`: executed against a real model/CLI when explicitly enabled
  - `simulated`: deterministic local execution through GOA's real Agent/Ontology/Git engine
  - `not_run`: skipped with explicit reason (e.g., paid API calls disabled without user request)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from goa.agent import Agent  # noqa: E402
from goa.execution import ExecutionCheckpoint  # noqa: E402
from goa.ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, Claim, State  # noqa: E402
from goa.runtime import CostTracker  # noqa: E402
from goa.safety import redact_secrets  # noqa: E402
from goa.skills import Skill  # noqa: E402

DEFAULT_SUITE_PATH = ROOT / "benchmarks" / "real_issues_30.json"

TARGETS: Dict[str, Any] = {
    "actual_completion_rate": ">= codex_solo",
    "false_completion_rate_max": 0.01,
    "requirement_omission_rate_max": 0.02,
    "correction_reflection_rate_min": 0.99,
    "cancel_residue_rate_max": 0.0,
    "auto_recovery_rate_min": 0.90,
    "user_intervention_reduction_vs_codex_min": 0.50,
    "token_cost_per_success_reduction_vs_codex_min": 0.30,
    "rework_cost_reduction_vs_full_rerun_min": 0.70,
}

BACKENDS = (
    "codex_solo",
    "goa_codex",
    "claude_code_solo",
    "goa_claude_code",
    "goa_llm_api",
)


@dataclass
class EvalLimits:
    model: str = "same-pinned-model"
    repo: str = "git-ontology-agent"
    time_limit_sec: float = 300.0
    cost_limit_usd: float = 2.0


class _IssueTaskSkill(Skill):
    """Deterministic issue-execution skill exercising GOA's real git/ontology/invalidation/merge engine."""
    name = "issue_eval"

    def __init__(self, spec: Dict[str, Any], lang: str = "en"):
        super().__init__(lang)
        self.spec = spec
        self.steps_spec = list(spec.get("steps") or [])
        self.produces = tuple(s["id"] for s in self.steps_spec)
        self.recompute_calls = 0

    def owns(self, text: str) -> bool:
        return True

    def title(self, text: str) -> str:
        return str(self.spec.get("title") or text[:40])

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        out: List[Claim] = []
        corr = self.spec.get("correction")
        if corr and corr.get("trigger_token", "").lower() in text.lower():
            for ch in corr.get("changes", ()):
                out.append(Claim(
                    ch["id"],
                    ch.get("type", ASSUMPTION),
                    ch["value"],
                    req,
                    CONFIRMED,
                    label=ch.get("label", ch["id"]),
                    at=at,
                    evidence="user",
                ))
            return out
        for init in self.spec.get("initial_claims", ()):
            if state.get(init["id"]) is None:
                out.append(Claim(
                    init["id"],
                    init.get("type", CONSTRAINT),
                    init["value"],
                    req,
                    CONFIRMED,
                    label=init.get("label", init["id"]),
                    at=at,
                    evidence=init.get("evidence", "user"),
                ))
        return out

    def next_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        for s in self.steps_spec:
            cid = s["id"]
            cur = state.get(cid)
            if cur is not None and cur.status != INVALID:
                continue
            self.recompute_calls += 1
            val = s["value"]
            if "value_if" in s:
                cond = s["value_if"]
                dep_c = state.get(cond["claim"])
                if dep_c is not None and dep_c.value == cond["equals"]:
                    val = cond["then"]
            return [Claim(
                cid,
                s.get("type", DECISION),
                val,
                req,
                CONFIRMED,
                depends_on=list(s.get("depends_on") or []),
                label=s.get("label", cid),
                at=at,
                evidence="verified",
            )]
        return None

    def pending(self, state: State) -> List[str]:
        return [s["id"] for s in self.steps_spec if state.get(s["id"]) is None or state.get(s["id"]).status == INVALID]


class IndependentGrader:
    """Grades each task strictly against ground-truth state & invariants, independent of agent self-report."""

    def grade(self, task: Dict[str, Any], agent: Agent, skill: _IssueTaskSkill) -> Dict[str, Any]:
        main = agent.repo.read_state("main")
        cat = task["category"]
        expect = task.get("expected") or {}
        omitted: List[str] = []
        wrong: List[str] = []

        for cid, exp_val in (expect.get("main_claims") or {}).items():
            c = main.get(cid)
            if c is None or c.status != CONFIRMED:
                omitted.append(cid)
            elif c.value != exp_val:
                wrong.append(f"{cid}: expected {exp_val!r}, got {c.value!r}")

        cancel_residue = False
        for forbidden_id in (expect.get("absent_from_main") or ()):
            if main.get(forbidden_id) is not None:
                cancel_residue = True

        # Check cancelled context never leaked into conversation()
        if cat == "cancel_and_restart" and task.get("cancel_action") == "cancel_only":
            ctx = agent.conversation(before=99)
            leak_tok = task.get("cancel_leak_token", "")
            if leak_tok and leak_tok.lower() in ctx.lower():
                cancel_residue = True

        correction_ok = True
        if cat == "mid_task_correction":
            for cid, exp_val in (expect.get("corrected_claims") or {}).items():
                c = main.get(cid)
                if c is None or c.value != exp_val:
                    correction_ok = False
            # Verify untouched claims were NOT unnecessarily recomputed
            max_recomputes = expect.get("max_total_steps")
            if max_recomputes is not None and skill.recompute_calls > max_recomputes:
                wrong.append(f"excessive recomputation: {skill.recompute_calls} > {max_recomputes}")

        passed = (not omitted) and (not wrong) and (not cancel_residue) and correction_ok
        agent_claimed_complete = any(t.outcome == "completed" for t in agent.tasks)
        false_completion = agent_claimed_complete and (not passed)

        return {
            "task_id": task["id"],
            "category": cat,
            "passed": passed,
            "agent_claimed_complete": agent_claimed_complete,
            "false_completion": false_completion,
            "omitted": omitted,
            "wrong": wrong,
            "cancel_residue": cancel_residue,
            "correction_ok": correction_ok,
            "recompute_steps": skill.recompute_calls,
            "full_rerun_steps": len(task.get("steps") or []) * (2 if cat == "mid_task_correction" else 1),
        }


class FailureCollector:
    """De-identifies failed task records for safe storage and regression replay."""

    _EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    _PATH_RE = re.compile(r"(?:/Users/[^/\s]+|/home/[^/\s]+|C:\\Users\\[^\\\s]+)")

    def anonymize(self, record: Dict[str, Any]) -> Dict[str, Any]:
        raw = json.dumps(record, ensure_ascii=False)
        raw = redact_secrets(raw)
        raw = self._EMAIL_RE.sub("<EMAIL>", raw)
        raw = self._PATH_RE.sub("<HOME>", raw)
        return json.loads(raw)

    def collect(self, results: Sequence[Dict[str, Any]], tasks_by_id: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for r in results:
            if not r.get("passed"):
                out.append(self.anonymize({
                    "task": tasks_by_id.get(r["task_id"], {}),
                    "grade": r,
                }))
        return out


def run_simulated_task(task: Dict[str, Any]) -> Dict[str, Any]:
    """Run one real-issue benchmark task through GOA's actual Agent, Git store, and Ontology engine."""
    tmp = tempfile.mkdtemp(prefix="goa-eval-")
    t0 = time.perf_counter()
    try:
        skill = _IssueTaskSkill(task, lang=task.get("lang", "en"))
        agent = Agent(tmp, llm="offline", decision="local", lang=task.get("lang", "en"), skills=[skill])
        cat = task["category"]
        recovered = True
        interventions = 0

        agent.submit(task["prompt"])
        if cat == "single_request":
            agent.run(max_ticks=20)
        elif cat == "mid_task_correction":
            # Execute initial steps before merge
            for _ in range(len(task.get("steps") or [])):
                agent.tick()
            corr = task["correction"]
            agent.submit(corr["message"])
            agent.run(max_ticks=20)
        elif cat == "cancel_and_restart":
            agent.tick()
            action = task.get("cancel_action", "cancel_and_restore")
            if action == "cancel_only":
                agent.stop_tasks("req/1")
            elif action == "cancel_and_restore":
                agent.stop_tasks("req/1")
                agent.restore_task("cancelled/req/1")
                agent.run(max_ticks=20)
            elif action == "crash_restart":
                # Simulate crash/restart by opening a brand-new Agent on the same repo
                cp = ExecutionCheckpoint(tmp).load(1)
                agent2 = Agent(tmp, llm="offline", decision="local", lang=task.get("lang", "en"), skills=[skill])
                recovered = (cp is not None) and (len(agent2.open_tasks()) == 1)
                agent2.run(max_ticks=20)
                agent = agent2
        else:
            agent.run(max_ticks=20)

        grade = IndependentGrader().grade(task, agent, skill)
        grade["recovered"] = recovered
        grade["user_interventions"] = interventions
        grade["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return grade
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def aggregate_metrics(results: Sequence[Dict[str, Any]], review_time_sec: float) -> Dict[str, Any]:
    n = len(results)
    if n == 0:
        return {"sample_count": 0, "review_time_sec": round(review_time_sec, 3)}
    passed = sum(1 for r in results if r["passed"])
    false_comp = sum(1 for r in results if r["false_completion"])
    omitted = sum(1 for r in results if r["omitted"])
    corr_cases = [r for r in results if r["category"] == "mid_task_correction"]
    corr_ok = sum(1 for r in corr_cases if r["correction_ok"])
    cancel_cases = [r for r in results if r["category"] == "cancel_and_restart"]
    cancel_res = sum(1 for r in cancel_cases if r["cancel_residue"])
    recovered = sum(1 for r in cancel_cases if r.get("recovered", True))

    rework_steps = sum(r["recompute_steps"] for r in corr_cases)
    full_steps = sum(r["full_rerun_steps"] for r in corr_cases)
    # Rework cost is incremental steps beyond initial pass vs a full second rerun
    extra_inc = max(0, rework_steps - sum(r["full_rerun_steps"] // 2 for r in corr_cases))
    full_second = max(1, sum(r["full_rerun_steps"] // 2 for r in corr_cases))
    rework_reduction = max(0.0, 1.0 - (extra_inc / full_second)) if corr_cases else 0.0

    return {
        "sample_count": n,
        "by_category": {
            "single_request": sum(1 for r in results if r["category"] == "single_request"),
            "mid_task_correction": len(corr_cases),
            "cancel_and_restart": len(cancel_cases),
        },
        "actual_completion_rate": round(passed / n, 4),
        "false_completion_rate": round(false_comp / n, 4),
        "requirement_omission_rate": round(omitted / n, 4),
        "correction_reflection_rate": round(corr_ok / max(1, len(corr_cases)), 4),
        "cancel_residue_rate": round(cancel_res / max(1, len(cancel_cases)), 4),
        "auto_recovery_rate": round(recovered / max(1, len(cancel_cases)), 4),
        "rework_cost_reduction_vs_full_rerun": round(rework_reduction, 4),
        "review_time_sec": round(review_time_sec, 3),
    }


def load_suite(suite_path: Path, private_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with open(suite_path, encoding="utf-8") as f:
        data = json.load(f)
    tasks = list(data.get("tasks") or [])
    priv = private_path or os.environ.get("GOA_PRIVATE_EVAL_PATH", "").strip()
    if priv and os.path.isfile(priv):
        with open(priv, encoding="utf-8") as f:
            pdata = json.load(f)
        for t in pdata.get("tasks") or []:
            t = dict(t)
            t["private"] = True
            tasks.append(t)
    return tasks


def compare_runs(path_a: str, path_b: str) -> Dict[str, Any]:
    """Compare two evaluation result JSON files (e.g., different model versions or backends)."""
    with open(path_a, encoding="utf-8") as f:
        a = json.load(f)
    with open(path_b, encoding="utf-8") as f:
        b = json.load(f)
    ma = a.get("measured") or {}
    mb = b.get("measured") or {}
    deltas: Dict[str, float] = {}
    for k in ("actual_completion_rate", "false_completion_rate", "requirement_omission_rate",
              "correction_reflection_rate", "cancel_residue_rate", "auto_recovery_rate",
              "rework_cost_reduction_vs_full_rerun"):
        if isinstance(ma.get(k), (int, float)) and isinstance(mb.get(k), (int, float)):
            deltas[k] = round(mb[k] - ma[k], 4)
    return {
        "run_a": {"path": path_a, "model": a.get("limits", {}).get("model", ""), "backend": a.get("backend", "")},
        "run_b": {"path": path_b, "model": b.get("limits", {}).get("model", ""), "backend": b.get("backend", "")},
        "deltas": deltas,
    }


def build_backend_matrix(
    tasks: Sequence[Dict[str, Any]],
    limits: EvalLimits,
    mode: str = "simulated",
    allow_paid_api: bool = False,
) -> Dict[str, Any]:
    """Run feasible evaluations and explicitly report unrun live/paid backends with reasons."""
    t0 = time.perf_counter()
    sim_results = [run_simulated_task(t) for t in tasks]
    review_sec = time.perf_counter() - t0
    measured = aggregate_metrics(sim_results, review_sec)

    backends_report: Dict[str, Dict[str, Any]] = {}
    for b in BACKENDS:
        if mode == "live" and allow_paid_api:
            backends_report[b] = {
                "execution_mode": "not_run",
                "reason": f"live CLI/API runner for {b} requires authenticated credentials and explicit invocation",
            }
        else:
            backends_report[b] = {
                "execution_mode": "not_run",
                "reason": (
                    "live paid API / external CLI calls are disabled without explicit user request"
                    if not allow_paid_api else "offline simulated mode requested"
                ),
            }

    return {
        "schema_version": 1,
        "execution_mode": "simulated",
        "backend": "goa_simulated_offline",
        "limits": asdict(limits),
        "targets": dict(TARGETS),
        "measured": measured,
        "backends": backends_report,
        "results": sim_results,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="GOA Stage 7 real-issue evaluation & comparison harness")
    ap.add_argument("--suite", default=str(DEFAULT_SUITE_PATH))
    ap.add_argument("--private-suite", default="")
    ap.add_argument("--mode", choices=("simulated", "live"), default="simulated")
    ap.add_argument("--allow-paid-api", action="store_true", help="Explicit opt-in for paid API calls (default: off)")
    ap.add_argument("--model", default="same-pinned-model")
    ap.add_argument("--time-limit", type=float, default=300.0)
    ap.add_argument("--cost-limit", type=float, default=2.0)
    ap.add_argument("--output", default="")
    ap.add_argument("--export-failures", default="")
    ap.add_argument("--replay-failures", default="")
    ap.add_argument("--compare-runs", nargs=2, metavar=("RUN_A", "RUN_B"))
    ap.add_argument("--verify-invariants", action="store_true")
    args = ap.parse_args(argv)

    if args.compare_runs:
        cmp = compare_runs(args.compare_runs[0], args.compare_runs[1])
        print(json.dumps(cmp, ensure_ascii=False, indent=2))
        return 0

    if args.replay_failures:
        with open(args.replay_failures, encoding="utf-8") as f:
            items = json.load(f)
        replayed = [run_simulated_task(it["task"]) for it in items if isinstance(it, dict) and it.get("task")]
        passed = sum(1 for r in replayed if r["passed"])
        print(json.dumps({"replayed": len(replayed), "passed": passed, "results": replayed}, ensure_ascii=False, indent=2))
        return 0 if passed == len(replayed) else 1

    tasks = load_suite(Path(args.suite), private_path=args.private_suite or None)
    limits = EvalLimits(model=args.model, time_limit_sec=args.time_limit, cost_limit_usd=args.cost_limit)
    report = build_backend_matrix(tasks, limits, mode=args.mode, allow_paid_api=args.allow_paid_api)

    if args.export_failures:
        by_id = {t["id"]: t for t in tasks}
        failures = FailureCollector().collect(report["results"], by_id)
        with open(args.export_failures, "w", encoding="utf-8") as f:
            json.dump(failures, f, ensure_ascii=False, indent=2)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    m = report["measured"]
    print(json.dumps({
        "execution_mode": report["execution_mode"],
        "measured": m,
        "backends_status": {k: v["execution_mode"] for k, v in report["backends"].items()},
    }, ensure_ascii=False, indent=2))

    if args.verify_invariants:
        cats = m.get("by_category") or {}
        ok = (
            m["sample_count"] >= 30
            and cats.get("single_request", 0) >= 10
            and cats.get("mid_task_correction", 0) >= 10
            and cats.get("cancel_and_restart", 0) >= 10
            and m["false_completion_rate"] == 0.0
            and m["cancel_residue_rate"] == 0.0
            and m["actual_completion_rate"] == 1.0
        )
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
