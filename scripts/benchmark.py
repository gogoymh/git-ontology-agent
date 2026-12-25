#!/usr/bin/env python3
"""Headless core performance benchmark and regression comparator for git-ontology-agent.

Measures four core dimensions on a fixed task suite (`benchmarks/tasks.json`) with no
network access and no UI/terminal focus:
  1. Relation classification accuracy (k1..k5, multi-open target selection, clarify)
  2. Dependency invalidation accuracy (exact match, precision/recall/F1, preserved claims)
  3. 3-way claim merge accuracy (type rules, conflict resolution, git merge invariants)
  4. End-to-end scenario pass rate & request processing latency (submit ack, tick,
     full scenario, and headless `goa serve` JSON-lines round-trip)

Latency is recorded on two clocks. The wall clock (`*_p50_ms`) is what a user waits, but it
grows whenever other work keeps the machine busy. CPU time (`*_cpu_p50_ms`: this process plus
the git child processes it waited for) barely moves with machine load, so a latency regression
is judged on CPU time; the wall clock is reported next to it and judged only for results
recorded before CPU time existed.

Usage:
  python3 scripts/benchmark.py                                      # run and print summary
  python3 scripts/benchmark.py --json --output result.json          # write machine-readable JSON
  python3 scripts/benchmark.py --write-baseline                     # record benchmarks/baseline.json
  python3 scripts/benchmark.py --compare benchmarks/baseline.json   # run and compare (exit 1 on regression)
  python3 scripts/benchmark.py --compare-files base.json curr.json  # compare two JSON files
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import io
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

try:
    import resource
except ImportError:  # Windows: no rusage, so only this process's own CPU time is counted
    resource = None  # type: ignore[assignment]
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from goa import Agent, mock, oauth, recent, tuning  # noqa: E402
from goa.decision import LocalDecision  # noqa: E402
from goa.ontology import CONFLICT, INVALID, SUPERSEDED, Claim, State, merge3  # noqa: E402
from goa.serve import Server  # noqa: E402

SCHEMA_VERSION = 1
DEFAULT_TASKS_PATH = ROOT / "benchmarks" / "tasks.json"
DEFAULT_BASELINE_PATH = ROOT / "benchmarks" / "baseline.json"
ALL_SUITES = ("relation", "invalidation", "merge", "scenarios")
LATENCY_METRICS = ("submit_ack", "tick", "scenario_total", "serve_roundtrip")

SUSPECT_MODULES = {
    "relation_accuracy": ["goa/decision.py", "goa/agent.py", "goa/skills.py"],
    "invalidation_exact_match": ["goa/ontology.py", "goa/agent.py", "goa/skills.py"],
    "invalidation_f1": ["goa/ontology.py", "goa/agent.py"],
    "merge_accuracy": ["goa/ontology.py", "goa/agent.py", "goa/gitstore.py"],
    "scenario_pass_rate": ["goa/agent.py", "goa/skills.py", "goa/respond.py", "goa/mock.py", "goa/serve.py", "goa/worktree.py"],
    "overall_accuracy": ["goa/agent.py", "goa/ontology.py", "goa/decision.py"],
    "submit_ack_p50_ms": ["goa/agent.py", "goa/decision.py", "goa/gitstore.py", "goa/respond.py"],
    "tick_p50_ms": ["goa/agent.py", "goa/gitstore.py", "goa/skills.py"],
    "scenario_total_p50_ms": ["goa/agent.py", "goa/gitstore.py", "goa/ontology.py", "goa/mock.py"],
    "serve_roundtrip_p50_ms": ["goa/serve.py", "goa/agent.py", "goa/gitstore.py"],
}
for _name in LATENCY_METRICS:  # the CPU-time twin of a latency metric points at the same code
    SUSPECT_MODULES[f"{_name}_cpu_p50_ms"] = SUSPECT_MODULES[f"{_name}_p50_ms"]


def _block_network(*_args: Any, **_kwargs: Any) -> None:
    raise RuntimeError("network access is blocked during headless benchmark execution")


@contextlib.contextmanager
def _isolated_env() -> Any:
    """Block network calls and strip GOA_/provider env vars so local .env never affects runs. Git settings a parent
    shell injects (GIT_CONFIG_COUNT/KEY_n/VALUE_n, GIT_CONFIG_PARAMETERS: a hooks path that runs on every commit)
    and the system and global git config are left out too, so latency measures GOA's own cost."""
    orig_urlopen = urllib.request.urlopen
    orig_env = dict(os.environ)
    clean = {
        k: v for k, v in orig_env.items()
        if k not in mock.FAKE_KEYS and not k.startswith("GOA_")
        and k not in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
        and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))
    }
    clean["GIT_CONFIG_NOSYSTEM"] = "1"
    clean["GIT_CONFIG_GLOBAL"] = os.devnull
    clean["GOA_ENV_FILE"] = os.devnull
    clean["NO_COLOR"] = "1"
    os.environ.clear()
    os.environ.update(clean)
    urllib.request.urlopen = _block_network  # type: ignore[assignment]
    try:
        yield
    finally:
        urllib.request.urlopen = orig_urlopen  # type: ignore[assignment]
        os.environ.clear()
        os.environ.update(orig_env)


def _git_output(*args: str) -> str:
    try:
        res = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    except OSError:
        return ""


def _work_branch() -> str:
    """The branch missions merge into, as Preconquer names it; "" where the app never set one up."""
    return os.environ.get("PRECONQUER_WORK_BRANCH") or _git_output("config", "--get", "preconquer.workBranch")


def _git_metadata(base_branch: str = "") -> Dict[str, Any]:
    # One git call gives all three (every call costs 3-4.5 ms CPU on a Mac whose git is an Xcode shim); `rev-parse
    # --short` cannot share a call, it takes a single revision. %D starts with "HEAD -> <branch>" unless detached.
    head = _git_output("log", "-1", "--no-show-signature", "--format=%H%n%h%n%D", "HEAD").split("\n")
    commit, short_commit = (head[0], head[1]) if len(head) >= 2 else ("", "")
    attached = [r[len("HEAD -> "):] for r in (head[2].split(", ") if len(head) >= 3 else []) if r.startswith("HEAD -> ")]
    branch = attached[0] if attached else ("HEAD" if commit else "")
    base_commit = ""
    named = (f"{base_branch}^{{commit}}", f"origin/{base_branch}^{{commit}}") if base_branch else ()
    for ref in (*named, "HEAD"):
        base_commit = _git_output("rev-parse", "--verify", ref)
        if base_commit:
            break
    dirty = bool(_git_output("status", "--porcelain"))
    return {
        "commit": commit,
        "short_commit": short_commit,
        "branch": branch,
        "base_branch": base_branch,
        "base_commit": base_commit,
        "dirty": dirty,
    }


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return round(ordered[lo], 3)
    frac = idx - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 3)


def _latency_stats(samples: Sequence[float]) -> Dict[str, Any]:
    if not samples:
        return {"count": 0, "min": 0.0, "p50": 0.0, "p95": 0.0, "mean": 0.0, "max": 0.0}
    return {
        "count": len(samples),
        "min": round(min(samples), 3),
        "p50": _percentile(samples, 50.0),
        "p95": _percentile(samples, 95.0),
        "mean": round(statistics.mean(samples), 3),
        "max": round(max(samples), 3),
    }


def _cpu_seconds() -> float:
    """CPU time used so far by this process and by the child processes it has waited for.

    A scenario spends most of its time in short git child processes, so time.process_time()
    alone would miss the bulk of the work. Time spent waiting for a busy machine is not CPU
    time, which is why this clock is steadier under load than the wall clock.
    """
    cpu = time.process_time()
    if resource is not None:
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu += ru.ru_utime + ru.ru_stime
    return cpu


class _Stopwatch:
    """Milliseconds since it was started, on the wall clock and in CPU time."""

    def __init__(self) -> None:
        self._wall = time.perf_counter()
        self._cpu = _cpu_seconds()

    def stop(self) -> Tuple[float, float]:
        return (time.perf_counter() - self._wall) * 1000.0, (_cpu_seconds() - self._cpu) * 1000.0


def _build_state(raw_claims: Sequence[Dict[str, Any]]) -> State:
    return State(Claim.from_dict(c) for c in raw_claims)


# --- Suite 1: Relation Classification ----------------------------------------

def run_relation_suite(cases: Sequence[Dict[str, Any]], case_filter: Optional[str] = None) -> Dict[str, Any]:
    selected = [c for c in cases if not case_filter or c["id"] == case_filter]
    results: List[Dict[str, Any]] = []
    by_rel: Dict[str, Dict[str, int]] = {}

    for case in selected:
        tmp = tempfile.mkdtemp(prefix="goa-bench-rel-")
        try:
            agent = Agent(tmp, llm="offline", decision="local", lang=case["lang"])
            for turn in case["setup"]:
                agent.submit(turn["message"])
                for _ in range(turn.get("ticks", 0)):
                    agent.tick()

            t0 = time.perf_counter()
            answers = agent.submit(case["followup"])
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

            ans = answers[0] if answers else None
            actual_rel = "clarify" if agent.pending is not None else (ans.relation if ans else "")
            actual_target = ""
            if ans and ans.source:
                actual_target = ans.source.split("@", 1)[0]
                if actual_target.startswith("cancelled/"):
                    actual_target = actual_target[len("cancelled/"):]

            passed = actual_rel == case["expected_relation"]
            details: Dict[str, Any] = {
                "expected_relation": case["expected_relation"],
                "actual_relation": actual_rel,
            }

            if "expected_target_branch" in case:
                details["expected_target_branch"] = case["expected_target_branch"]
                details["actual_target_branch"] = actual_target
                passed = passed and (actual_target == case["expected_target_branch"])

            if case["expected_relation"] == "clarify" and "clarify_reply" in case:
                post_answers = agent.submit(case["clarify_reply"])
                post_rel = post_answers[0].relation if post_answers else ""
                details["expected_post_clarify_relation"] = case["expected_post_clarify_relation"]
                details["actual_post_clarify_relation"] = post_rel
                passed = passed and (post_rel == case["expected_post_clarify_relation"])

            exp = case["expected_relation"]
            bucket = by_rel.setdefault(exp, {"total": 0, "passed": 0})
            bucket["total"] += 1
            if passed:
                bucket["passed"] += 1

            results.append({
                "id": case["id"],
                "passed": passed,
                "elapsed_ms": elapsed_ms,
                **details,
            })
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    passed_n = sum(1 for r in results if r["passed"])
    total = len(results)
    by_rel_summary = {
        k: {
            "total": v["total"],
            "passed": v["passed"],
            "accuracy": round(v["passed"] / v["total"], 4) if v["total"] else 0.0,
        }
        for k, v in sorted(by_rel.items())
    }
    return {
        "total": total,
        "passed": passed_n,
        "accuracy": round(passed_n / total, 4) if total else 0.0,
        "by_relation": by_rel_summary,
        "cases": results,
    }


# --- Suite 2: Dependency Invalidation ----------------------------------------

def run_invalidation_suite(cases: Sequence[Dict[str, Any]], case_filter: Optional[str] = None) -> Dict[str, Any]:
    selected = [c for c in cases if not case_filter or c["id"] == case_filter]
    results: List[Dict[str, Any]] = []
    tp_total = fp_total = fn_total = 0

    for case in selected:
        mode = case["mode"]
        t0 = time.perf_counter()
        extra_ok = True
        extra_errors: List[str] = []

        if mode == "state_invalidate":
            state = _build_state(case["initial_claims"])
            for raw in case.get("add_claims", []):
                state.put(Claim.from_dict(raw))
            actual_invalid = state.invalidate(case["changed_ids"])
            actual_confirmed = [c.id for c in state if c.status == "confirmed"]
        elif mode == "state_correct":
            state = _build_state(case["initial_claims"])
            # `corrections` is one request that corrects several claims, in the order they arrive;
            # `correction` and the prev/corrects expectations are about the first (or only) one.
            fixes = [Claim.from_dict(raw) for raw in case.get("corrections") or [case["correction"]]]
            olds, actual_invalid = state.correct_all(fixes)
            old = olds[0]
            actual_confirmed = [c.id for c in state if c.status == "confirmed"]
            sup_ids = case.get("expected_superseded_ids") or [i for i in [case.get("expected_superseded_id")] if i]
            for sup_id in sup_ids:
                sup = state.get(sup_id)
                if sup is None or sup.status != SUPERSEDED:
                    extra_ok = False
                    extra_errors.append(f"expected {sup_id} to be superseded")
            for cid, value in (case.get("expected_values") or {}).items():
                cl = state.get(cid)
                if cl is None or cl.value != value:
                    extra_ok = False
                    extra_errors.append(f"expected {cid} == {value!r}, got {cl.value if cl else None!r}")
            updated = state.get(fixes[0].id)
            if "expected_prev" in case and (updated is None or updated.prev != case["expected_prev"]):
                extra_ok = False
                extra_errors.append(f"expected prev={case['expected_prev']!r}, got {updated.prev if updated else None!r}")
            if "expected_corrects" in case and (updated is None or updated.corrects != case["expected_corrects"]):
                extra_ok = False
                extra_errors.append(
                    f"expected corrects={case['expected_corrects']!r}, got {updated.corrects if updated else None!r}"
                )
            if old is None and "expected_prev" in case:
                extra_ok = False
                extra_errors.append("expected old claim to be returned by correct()")
        elif mode == "agent_flow":
            tmp = tempfile.mkdtemp(prefix="goa-bench-inv-")
            try:
                agent = Agent(tmp, llm="offline", decision="local", lang=case["lang"])
                for turn in case["setup"]:
                    agent.submit(turn["message"])
                    for _ in range(turn.get("ticks", 0)):
                        agent.tick()
                agent.submit(case["followup"])
                st = agent.repo.read_state(case["branch"])
                actual_invalid = [c.id for c in st if c.status == INVALID]
                actual_confirmed = [c.id for c in st if c.status == "confirmed"]

                sup_id = case.get("expected_superseded_id")
                if sup_id:
                    sup = st.get(sup_id)
                    if sup is None or sup.status != SUPERSEDED:
                        extra_ok = False
                        extra_errors.append(f"expected {sup_id} to be superseded on {case['branch']}")

                agent.run()
                main = agent.repo.read_state("main")
                still_invalid = [c.id for c in main if c.status == INVALID]
                if still_invalid:
                    extra_ok = False
                    extra_errors.append(f"invalid claims remained on main after run: {still_invalid}")
                for cid in case.get("expected_after_run_confirmed", []):
                    cl = main.get(cid)
                    if cl is None or cl.status != "confirmed":
                        extra_ok = False
                        extra_errors.append(f"expected {cid} confirmed on main after run")
                for cid, exp_from in (case.get("expected_preserved_from") or {}).items():
                    cl = main.get(cid)
                    if cl is None or cl.from_ != exp_from:
                        extra_ok = False
                        extra_errors.append(
                            f"expected {cid}.from == {exp_from!r}, got {cl.from_ if cl else None!r}"
                        )
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        else:
            raise ValueError(f"unknown invalidation mode: {mode!r}")

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        exp_inv = set(case["expected_invalid"])
        act_inv = set(actual_invalid)
        tp = len(exp_inv & act_inv)
        fp = len(act_inv - exp_inv)
        fn = len(exp_inv - act_inv)
        tp_total += tp
        fp_total += fp
        fn_total += fn

        exp_conf = set(case.get("expected_confirmed", []))
        act_conf = set(actual_confirmed)
        missing_confirmed = sorted(exp_conf - act_conf)
        if missing_confirmed:
            extra_ok = False
            extra_errors.append(f"expected confirmed missing: {missing_confirmed}")

        exact = (act_inv == exp_inv) and extra_ok
        results.append({
            "id": case["id"],
            "mode": mode,
            "passed": exact,
            "elapsed_ms": elapsed_ms,
            "expected_invalid": sorted(exp_inv),
            "actual_invalid": sorted(act_inv),
            "errors": extra_errors,
        })

    passed_n = sum(1 for r in results if r["passed"])
    total = len(results)
    precision = round(tp_total / (tp_total + fp_total), 4) if (tp_total + fp_total) else 1.0
    recall = round(tp_total / (tp_total + fn_total), 4) if (tp_total + fn_total) else 1.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) else 0.0
    return {
        "total": total,
        "passed": passed_n,
        "exact_match_rate": round(passed_n / total, 4) if total else 0.0,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "cases": results,
    }


# --- Suite 3: 3-Way Claim Merge ----------------------------------------------

def run_merge_suite(cases: Sequence[Dict[str, Any]], case_filter: Optional[str] = None) -> Dict[str, Any]:
    selected = [c for c in cases if not case_filter or c["id"] == case_filter]
    results: List[Dict[str, Any]] = []

    for case in selected:
        base = _build_state(case["base"])
        ours = _build_state(case["ours"])
        theirs = _build_state(case["theirs"])
        judge = None
        if "judge_score" in case:
            score = float(case["judge_score"])
            judge = lambda _e, _l, s=score: s  # noqa: E731
        threshold = float(case.get("threshold", 0.7))

        t0 = time.perf_counter()
        merged, conflicts = merge3(base, ours, theirs, judge=judge, threshold=threshold)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        errors: List[str] = []
        for cid, expect in case["expected_claims"].items():
            actual = merged.get(cid)
            if actual is None:
                errors.append(f"missing expected claim {cid}")
                continue
            for field, exp_val in expect.items():
                act_val = actual.from_ if field == "from" else getattr(actual, field)
                if act_val != exp_val:
                    errors.append(f"{cid}.{field}: expected {exp_val!r}, got {act_val!r}")

        for cid in case.get("expected_absent", []):
            if merged.get(cid) is not None:
                errors.append(f"claim {cid} should be absent after merge")

        if len(conflicts) != case["expected_conflict_count"]:
            errors.append(f"conflicts: expected {case['expected_conflict_count']}, got {len(conflicts)}")

        unresolved = sum(1 for c in conflicts if not c.resolved)
        if unresolved != case["expected_unresolved_count"]:
            errors.append(f"unresolved conflicts: expected {case['expected_unresolved_count']}, got {unresolved}")

        results.append({
            "id": case["id"],
            "passed": not errors,
            "elapsed_ms": elapsed_ms,
            "conflicts": len(conflicts),
            "unresolved": unresolved,
            "errors": errors,
        })

    passed_n = sum(1 for r in results if r["passed"])
    total = len(results)
    return {
        "total": total,
        "passed": passed_n,
        "accuracy": round(passed_n / total, 4) if total else 0.0,
        "cases": results,
    }


# --- Suite 4: End-to-End Scenarios & Request Processing Latency --------------

def _run_agent_scenario_once(case: Dict[str, Any]) -> Tuple[bool, List[str], Dict[str, Any]]:
    tmp = tempfile.mkdtemp(prefix="goa-bench-e2e-")
    submit_samples: List[Tuple[float, float]] = []  # (wall ms, CPU ms) per call
    tick_samples: List[Tuple[float, float]] = []
    errors: List[str] = []
    try:
        ctx = mock.session() if case.get("mock") else contextlib.nullcontext(None)
        total = _Stopwatch()
        with ctx:
            agent = Agent(tmp, llm=case["llm"], decision=case["decision"], lang=case["lang"])
            answers = []
            rel_answers = []
            for turn in case["turns"]:
                watch = _Stopwatch()
                got = agent.submit(turn["message"])
                answers += got
                rel_answers += got
                submit_samples.append(watch.stop())

                ticks = turn.get("ticks")
                if ticks is None:
                    while agent.open_tasks():
                        watch = _Stopwatch()
                        got = agent.tick()
                        answers += got
                        rel_answers += [a for a in got if a.kind == "final" or a.relation]
                        tick_samples.append(watch.stop())
                else:
                    for _ in range(ticks):
                        watch = _Stopwatch()
                        got = agent.tick()
                        answers += got
                        rel_answers += [a for a in got if a.kind == "final" or a.relation]
                        tick_samples.append(watch.stop())
        total_ms, total_cpu_ms = total.stop()

        actual_rels = [a.relation for a in rel_answers]
        if actual_rels != case["expected_relations"]:
            errors.append(f"relations: expected {case['expected_relations']}, got {actual_rels}")

        last_text = answers[-1].text if answers else ""
        for sub in case["expected_final_substrings"]:
            if sub not in last_text:
                errors.append(f"missing substring in final answer: {sub!r}")

        merges_raw = agent.repo.git("log", "--merges", "--format=%s", "main").splitlines()
        merges = [m for m in merges_raw if m.strip()]
        if len(merges) != case["expected_merges"]:
            errors.append(f"merge commits: expected {case['expected_merges']}, got {len(merges)}")

        cancelled = sorted(agent.repo.branches("cancelled/"))
        if cancelled != sorted(case.get("expected_cancelled_branches", [])):
            errors.append(
                f"cancelled branches: expected {case.get('expected_cancelled_branches', [])}, got {cancelled}"
            )

        main_state = agent.repo.read_state("main")
        inv_on_main = [c.id for c in main_state if c.status == INVALID]
        if inv_on_main:
            errors.append(f"invalid claims on main: {inv_on_main}")

        return not errors, errors, {
            "submit_ms": [w for w, _ in submit_samples],
            "submit_cpu_ms": [c for _, c in submit_samples],
            "tick_ms": [w for w, _ in tick_samples],
            "tick_cpu_ms": [c for _, c in tick_samples],
            "total_ms": total_ms,
            "total_cpu_ms": total_cpu_ms,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_serve_scenario_once(case: Dict[str, Any]) -> Tuple[bool, List[str], Dict[str, Any]]:
    tmp = tempfile.mkdtemp(prefix="goa-bench-serve-")
    repo_dir = os.path.join(tmp, "repo")
    old_conv = os.environ.get("GOA_CONVERSATIONS")
    old_settings = os.environ.get("GOA_SETTINGS")
    old_cfg = os.environ.get("GOA_CONFIG")
    os.environ["GOA_CONVERSATIONS"] = os.path.join(tmp, "conversations.json")
    os.environ["GOA_SETTINGS"] = os.path.join(tmp, "goa-settings.json")
    os.environ["GOA_CONFIG"] = os.path.join(tmp, "config", "env")
    errors: List[str] = []
    try:
        cmds = list(case["commands"]) if "commands" in case else [
            {"type": "submit", "text": m} for m in case.get("messages", [])
        ]
        lines = "\n".join(json.dumps(c, ensure_ascii=False) for c in cmds) + "\n"
        inp = io.StringIO(lines)
        out = io.StringIO()
        ctx = mock.session() if case.get("mock") else contextlib.nullcontext(None)

        total = _Stopwatch()
        with ctx:
            server = Server(
                lambda on_answer, on_step: Agent(
                    repo_dir,
                    llm=case["llm"],
                    decision=case["decision"],
                    lang=case["lang"],
                    on_answer=on_answer,
                    on_step=on_step,
                ),
                inp,
                out,
            )
            rc = server.run()

        if rc != 0:
            errors.append(f"serve exit code {rc}")
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        types = [e.get("type") for e in events]
        if not types or types[0] != "ready":
            errors.append("missing initial ready event")
        if not types or types[-1] != "done":
            errors.append("missing final done event")
        if "error" in types:
            errors.append(f"serve emitted error event: {[e for e in events if e.get('type') == 'error']}")

        if "expected_tunes" in case:
            tune_events = [e for e in events if e.get("type") == "tune"]
            exp_tunes = case["expected_tunes"]
            if len(tune_events) != len(exp_tunes):
                errors.append(f"tune events: expected {len(exp_tunes)}, got {len(tune_events)}")
            else:
                for idx, (act, exp) in enumerate(zip(tune_events, exp_tunes)):
                    for key, val in exp.items():
                        if key == "error_contains":
                            if val not in str(act.get("error", "")):
                                errors.append(f"tune[{idx}].error: expected substring {val!r}, got {act.get('error')!r}")
                        elif act.get(key) != val:
                            errors.append(f"tune[{idx}].{key}: expected {val!r}, got {act.get(key)!r}")

        if "expected_saved_settings" in case:
            settings_file = tuning.path(server.agent.repo)
            if not os.path.isfile(settings_file):
                errors.append(f"missing saved settings file: {settings_file}")
            else:
                with open(settings_file, encoding="utf-8") as sf:
                    saved = json.load(sf)
                for engine, exp_entry in case["expected_saved_settings"].items():
                    if saved.get(engine) != exp_entry:
                        errors.append(f"saved settings[{engine}]: expected {exp_entry!r}, got {saved.get(engine)!r}")

        archived_dir = ""
        if "expected_cleared" in case:
            cleared_events = [e for e in events if e.get("type") == "cleared"]
            if len(cleared_events) != case["expected_cleared"]:
                errors.append(f"cleared events: expected {case['expected_cleared']}, got {len(cleared_events)}")
            else:
                if case.get("expect_archived"):
                    for idx, ev in enumerate(cleared_events):
                        arch = ev.get("archived", "")
                        if not arch or not os.path.isdir(arch):
                            errors.append(f"cleared[{idx}].archived missing or not a dir: {arch!r}")
                        else:
                            archived_dir = arch
                if "expected_post_clear_user_n" in case and cleared_events:
                    clear_idx = max(i for i, e in enumerate(events) if e.get("type") == "cleared")
                    after_users = [e for e in events[clear_idx + 1:] if e.get("type") == "user"]
                    if not after_users:
                        errors.append("missing user event after clear")
                    elif after_users[0].get("n") != case["expected_post_clear_user_n"]:
                        errors.append(
                            f"post-clear user.n: expected {case['expected_post_clear_user_n']!r}, got {after_users[0].get('n')!r}"
                        )

        if case.get("expect_resumable"):
            rows = recent.conversations(exclude=repo_dir)
            if not archived_dir or not any(r.get("repo") == os.path.abspath(archived_dir) for r in rows):
                errors.append(f"archived repo {archived_dir!r} not registered in recent.conversations(): {rows!r}")

        final_events = events
        final_server = server
        final_cmds = cmds
        if "resume_commands" in case:
            if not archived_dir or not os.path.isdir(archived_dir):
                errors.append("cannot run resume_commands without an archived conversation directory")
            else:
                resume_cmds = list(case["resume_commands"])
                resume_lines = "\n".join(json.dumps(c, ensure_ascii=False) for c in resume_cmds) + "\n"
                out2 = io.StringIO()
                with ctx:
                    server2 = Server(
                        lambda on_answer, on_step: Agent(
                            archived_dir,
                            llm=case["llm"],
                            decision=case["decision"],
                            lang=case["lang"],
                            on_answer=on_answer,
                            on_step=on_step,
                        ),
                        io.StringIO(resume_lines),
                        out2,
                    )
                    rc2 = server2.run()
                if rc2 != 0:
                    errors.append(f"resumed serve exit code {rc2}")
                events2 = [json.loads(line) for line in out2.getvalue().splitlines() if line.strip()]
                types2 = [e.get("type") for e in events2]
                if not types2 or types2[0] != "ready":
                    errors.append("resumed serve missing initial ready event")
                if not types2 or types2[-1] != "done":
                    errors.append("resumed serve missing final done event")
                if "error" in types2:
                    errors.append(f"resumed serve emitted error event: {[e for e in events2 if e.get('type') == 'error']}")
                if "expected_resume_pending_n" in case and events2:
                    pend = events2[0].get("pending")
                    if not isinstance(pend, dict) or pend.get("n") != case["expected_resume_pending_n"] or not pend.get("question"):
                        errors.append(f"resumed ready.pending: expected n={case['expected_resume_pending_n']!r}, got {pend!r}")
                if case.get("expect_resume_history"):
                    hist_events = [e for e in events2 if e.get("type") == "history"]
                    if not hist_events or not hist_events[0].get("items"):
                        errors.append(f"resumed serve missing replayed history items: {hist_events!r}")
                if "expected_resume_relation" in case:
                    ans2 = [e for e in events2 if e.get("type") == "answer"]
                    if not any(e.get("relation") == case["expected_resume_relation"] for e in ans2):
                        errors.append(
                            f"resumed serve missing answer with relation {case['expected_resume_relation']!r}: {ans2!r}"
                        )
                final_events = events2
                final_server = server2
                final_cmds = resume_cmds

        total_ms, total_cpu_ms = total.stop()

        expected_subs = case.get("expected_final_substrings") or []
        if expected_subs:
            answers = [e for e in final_events if e.get("type") == "answer"]
            final_answers = [e for e in answers if e.get("kind") == "final"]
            if not final_answers:
                errors.append("missing final answer event")
            else:
                last_text = final_answers[-1].get("text", "")
                for sub in expected_subs:
                    if sub not in last_text:
                        errors.append(f"missing substring in serve final answer: {sub!r}")

        task_events = [e for e in final_events if e.get("type") == "tasks"]
        if task_events and (task_events[-1].get("open") != [] or task_events[-1].get("pending") is not None):
            errors.append(f"serve did not reach idle tasks state: {task_events[-1]!r}")
        elif any(c.get("type") == "submit" for c in final_cmds) and not task_events:
            errors.append("serve emitted no tasks events after submit")

        merges_raw = final_server.agent.repo.git("log", "--merges", "--format=%s", "main").splitlines()
        merges = [m for m in merges_raw if m.strip()]
        if len(merges) != case["expected_merges"]:
            errors.append(f"serve merge commits: expected {case['expected_merges']}, got {len(merges)}")

        return not errors, errors, {"serve_ms": total_ms, "serve_cpu_ms": total_cpu_ms}
    finally:
        if old_conv is None:
            os.environ.pop("GOA_CONVERSATIONS", None)
        else:
            os.environ["GOA_CONVERSATIONS"] = old_conv
        if old_settings is None:
            os.environ.pop("GOA_SETTINGS", None)
        else:
            os.environ["GOA_SETTINGS"] = old_settings
        if old_cfg is None:
            os.environ.pop("GOA_CONFIG", None)
        else:
            os.environ["GOA_CONFIG"] = old_cfg
        shutil.rmtree(tmp, ignore_errors=True)


class _WorkspaceBenchmarkDecision(LocalDecision):
    """Routes parallel workspace requests as independent (k3) while keeping real LocalDecision for conflict picks."""
    name = "bench-workspace"

    def _decide(self, state, questions):
        st = state if isinstance(state, dict) else {"new": str(state)}
        out = super()._decide(state, questions)
        if "relation" in questions and st.get("in_progress"):
            out["relation"] = {"choice": "k3", "confidence": 0.99}
        if "target" in questions:
            out["target"] = {"choice": "k1", "confidence": 0.99}
        return out


def _ws_git(cwd: str, *args: str) -> str:
    res = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(res.stderr or res.stdout).strip()}")
    return res.stdout.strip()


def _run_workspace_scenario_once(case: Dict[str, Any]) -> Tuple[bool, List[str], Dict[str, Any]]:
    tmp = tempfile.mkdtemp(prefix="goa-bench-ws-")
    ws = os.path.join(tmp, "project")
    os.makedirs(ws, exist_ok=True)
    repo_dir = os.path.join(ws, ".goa")
    errors: List[str] = []
    orig_env = dict(os.environ)
    orig_runner = oauth.runner
    try:
        _ws_git(ws, "init", "-q", "--template=", "-b", "main")
        # The identity goes straight into the new repository's config instead of two more `git config` calls.
        with open(os.path.join(ws, ".git", "config"), "a", encoding="utf-8") as fh:
            fh.write("[user]\n\tname = Bench User\n\temail = bench@example.com\n")
        for rel_path, content in (case.get("initial_files") or {}).items():
            full = os.path.join(ws, rel_path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(content)
        _ws_git(ws, "add", "-A")
        _ws_git(ws, "commit", "-m", "initial")

        workers = case.get("workers") or []
        step_lock = threading.Lock()
        step_counts: Dict[str, int] = {w["match"]: 0 for w in workers}
        worker_calls = [0]

        def _claude_reply(body: Dict[str, Any]) -> Tuple[int, str, str]:
            return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""

        def fake_runner(argv: Sequence[str], stdin: str, timeout: Any, cwd: str, env: Any) -> Tuple[int, str, str]:
            system = argv[argv.index("--system-prompt") + 1]
            if system.startswith("You are the worker") and "\nNew message: " in stdin:
                return _claude_reply({"claims": []})
            if system.startswith("You are the worker"):
                req_section = stdin.split("Requests:", 1)[-1].split("Current claims:", 1)[0]
                with step_lock:
                    worker_calls[0] += 1
                    chosen_step: Dict[str, Any] = {"done": True, "remaining": [], "claims": []}
                    for rule in workers:
                        if rule["match"] in req_section:
                            idx = step_counts[rule["match"]]
                            step_counts[rule["match"]] = idx + 1
                            steps = rule.get("steps") or []
                            if steps:
                                chosen_step = steps[min(idx, len(steps) - 1)]
                            break
                for rel_path, content in (chosen_step.get("writes") or {}).items():
                    full = os.path.join(cwd, rel_path)
                    os.makedirs(os.path.dirname(full), exist_ok=True)
                    with open(full, "w", encoding="utf-8") as fh:
                        fh.write(content)
                return _claude_reply({
                    "done": bool(chosen_step.get("done", True)),
                    "remaining": list(chosen_step.get("remaining") or []),
                    "claims": list(chosen_step.get("claims") or []),
                })
            return 0, json.dumps({"is_error": False, "result": ""}), ""

        os.environ["GOA_WORKSPACE"] = ws
        os.environ["GOA_CONFIG"] = os.path.join(tmp, "cfg")
        os.environ["GOA_CLAUDE_BIN"] = "goa-bench-claude"
        os.environ["GOA_CODEX_BIN"] = "goa-bench-codex"
        os.environ["GOA_ENV_FILE"] = os.devnull
        oauth.runner = fake_runner

        total = _Stopwatch()
        agent = Agent(repo_dir, llm=case.get("llm", "claude-code"),
                      decision=_WorkspaceBenchmarkDecision(), lang=case["lang"])
        phase1_answers = []
        for msg in case.get("setup_messages") or []:
            phase1_answers += agent.submit(msg)
        phase1_answers += agent.run()

        phase1_text = "\n".join(a.text for a in phase1_answers)
        for sub in case.get("expected_conflict_substrings") or []:
            if sub not in phase1_text:
                errors.append(f"missing conflict substring in phase 1 answers: {sub!r}")
        final_p1 = [a for a in phase1_answers if a.kind == "final"]
        if case.get("expected_conflict_final_substrings"):
            if not final_p1:
                errors.append("missing final answer after phase 1")
            else:
                for sub in case["expected_conflict_final_substrings"]:
                    if sub not in final_p1[-1].text:
                        errors.append(f"missing conflict substring in phase 1 final answer: {sub!r}")

        main_p1 = agent.repo.read_state("main")
        conf_cid = case.get("expected_conflict_claim")
        if conf_cid:
            cc = main_p1.get(conf_cid)
            if cc is None or cc.status != CONFLICT:
                errors.append(f"expected {conf_cid} status={CONFLICT!r} after phase 1, got {cc.status if cc else None!r}")

        branches_p1 = [b.strip() for b in _ws_git(ws, "branch", "--format=%(refname:short)").splitlines() if b.strip()]
        for br in case.get("expected_conflict_branches") or []:
            if br not in branches_p1:
                errors.append(f"expected preserved conflict branch {br!r} after phase 1, got {branches_p1}")

        calls_after_p1 = worker_calls[0]
        resolve_msg = case.get("resolve_message", "")
        if resolve_msg:
            agent.submit(resolve_msg)
            agent.run()
        calls_after_settle = worker_calls[0]

        if case.get("verify_readonly"):
            os.environ["GOA_WRITE"] = "0"
            try:
                ro_agent = Agent(os.path.join(ws, ".goa-ro"), llm=case.get("llm", "claude-code"),
                                 decision=_WorkspaceBenchmarkDecision(), lang=case["lang"])
                ro_agent.submit("readonly check")
                ro_open = ro_agent.open_tasks()
                if not ro_open or ro_open[0].worktree is not None:
                    errors.append("GOA_WRITE=0 should not create a worktree")
                ro_agent.run()
            finally:
                os.environ.pop("GOA_WRITE", None)

        total_ms, total_cpu_ms = total.stop()

        if case.get("expected_no_extra_worker_calls") and calls_after_settle != calls_after_p1:
            errors.append(f"expected no extra worker calls during settle, got {calls_after_settle - calls_after_p1}")

        for rel_path, exp_content in (case.get("expected_files") or {}).items():
            full = os.path.join(ws, rel_path)
            if not os.path.isfile(full):
                errors.append(f"missing expected workspace file: {rel_path}")
            else:
                with open(full, encoding="utf-8") as fh:
                    actual_content = fh.read()
                if actual_content != exp_content:
                    errors.append(f"file {rel_path}: expected {exp_content!r}, got {actual_content!r}")

        branches_p2 = [b.strip() for b in _ws_git(ws, "branch", "--format=%(refname:short)").splitlines() if b.strip()]
        for br in case.get("expected_absent_branches") or []:
            if br in branches_p2:
                errors.append(f"conflict branch {br!r} should be deleted after resolution, still in {branches_p2}")

        main_p2 = agent.repo.read_state("main")
        for cid, expect in (case.get("expected_main_claims") or {}).items():
            cl = main_p2.get(cid)
            if cl is None:
                errors.append(f"missing expected main claim: {cid}")
                continue
            for field, exp_val in expect.items():
                act_val = cl.from_ if field == "from" else getattr(cl, field)
                if act_val != exp_val:
                    errors.append(f"main.{cid}.{field}: expected {exp_val!r}, got {act_val!r}")

        leftover = [c.id for c in main_p2 if c.status in (INVALID, CONFLICT)]
        if leftover:
            errors.append(f"unresolved/invalid claims remained on main: {leftover}")

        return not errors, errors, {"total_ms": total_ms, "total_cpu_ms": total_cpu_ms}
    finally:
        oauth.runner = orig_runner
        os.environ.clear()
        os.environ.update(orig_env)
        shutil.rmtree(tmp, ignore_errors=True)


def run_scenarios_and_latency(
    cases: Sequence[Dict[str, Any]],
    iterations: int = 3,
    case_filter: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    selected = [c for c in cases if not case_filter or c["id"] == case_filter]
    # Samples per latency metric, wall clock and CPU time side by side.
    wall: Dict[str, List[float]] = {name: [] for name in LATENCY_METRICS}
    cpu: Dict[str, List[float]] = {name: [] for name in LATENCY_METRICS}
    by_scenario: Dict[str, Dict[str, Any]] = {}
    by_scenario_cpu: Dict[str, Dict[str, Any]] = {}
    case_results: List[Dict[str, Any]] = []

    iters = max(1, iterations)
    for case in selected:
        if case["mode"] == "serve":
            runner = _run_serve_scenario_once
        elif case["mode"] == "workspace":
            runner = _run_workspace_scenario_once
        else:
            runner = _run_agent_scenario_once
        # Single warmup run when taking multiple measured samples
        all_ok = True
        first_errors: List[str] = []
        if iters >= 2:
            ok_warm, err_warm, _ = runner(case)
            all_ok = ok_warm
            first_errors = list(err_warm)

        per_case_totals: List[float] = []
        per_case_cpu: List[float] = []
        for _ in range(iters):
            ok, errs, timing = runner(case)
            if not ok:
                all_ok = False
                if not first_errors:
                    first_errors = errs
            if case["mode"] == "serve":
                wall["serve_roundtrip"].append(timing["serve_ms"])
                cpu["serve_roundtrip"].append(timing["serve_cpu_ms"])
                per_case_totals.append(timing["serve_ms"])
                per_case_cpu.append(timing["serve_cpu_ms"])
            elif case["mode"] == "workspace":
                per_case_totals.append(timing["total_ms"])
                per_case_cpu.append(timing["total_cpu_ms"])
            else:
                wall["submit_ack"].extend(timing["submit_ms"])
                cpu["submit_ack"].extend(timing["submit_cpu_ms"])
                wall["tick"].extend(timing["tick_ms"])
                cpu["tick"].extend(timing["tick_cpu_ms"])
                wall["scenario_total"].append(timing["total_ms"])
                cpu["scenario_total"].append(timing["total_cpu_ms"])
                per_case_totals.append(timing["total_ms"])
                per_case_cpu.append(timing["total_cpu_ms"])

        stats = _latency_stats(per_case_totals)
        cpu_stats = _latency_stats(per_case_cpu)
        by_scenario[case["id"]] = stats
        by_scenario_cpu[case["id"]] = cpu_stats
        case_results.append({
            "id": case["id"],
            "mode": case["mode"],
            "passed": all_ok,
            "p50_ms": stats["p50"],
            "p95_ms": stats["p95"],
            "mean_ms": stats["mean"],
            "cpu_p50_ms": cpu_stats["p50"],
            "errors": first_errors,
        })

    passed_n = sum(1 for r in case_results if r["passed"])
    total = len(case_results)
    suite_report = {
        "total": total,
        "passed": passed_n,
        "pass_rate": round(passed_n / total, 4) if total else 0.0,
        "cases": case_results,
    }
    return suite_report, _latency_report(iters, wall, cpu, by_scenario, by_scenario_cpu)


def _latency_report(
    iterations: int,
    wall: Optional[Dict[str, List[float]]] = None,
    cpu: Optional[Dict[str, List[float]]] = None,
    by_scenario: Optional[Dict[str, Any]] = None,
    by_scenario_cpu: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    report: Dict[str, Any] = {"iterations": iterations}
    for name in LATENCY_METRICS:
        report[f"{name}_ms"] = _latency_stats((wall or {}).get(name, []))
    for name in LATENCY_METRICS:
        report[f"{name}_cpu_ms"] = _latency_stats((cpu or {}).get(name, []))
    report["by_scenario_ms"] = by_scenario or {}
    report["by_scenario_cpu_ms"] = by_scenario_cpu or {}
    return report


# --- Runner & Comparator -----------------------------------------------------

def run_benchmark(
    tasks_path: Path = DEFAULT_TASKS_PATH,
    suites: Sequence[str] = ALL_SUITES,
    iterations: int = 3,
    case_filter: Optional[str] = None,
    base_branch: str = "",  # default: the work branch
) -> Dict[str, Any]:
    with open(tasks_path, "r", encoding="utf-8") as f:
        tasks = json.load(f)

    suite_set = set(suites)
    work_branch = _work_branch()  # read before the environment is isolated
    suite_reports: Dict[str, Any] = {}
    latency_report = _latency_report(iterations)

    with _isolated_env():
        if "relation" in suite_set:
            suite_reports["relation"] = run_relation_suite(tasks["relation_cases"], case_filter)
        if "invalidation" in suite_set:
            suite_reports["invalidation"] = run_invalidation_suite(tasks["invalidation_cases"], case_filter)
        if "merge" in suite_set:
            suite_reports["merge"] = run_merge_suite(tasks["merge_cases"], case_filter)
        if "scenarios" in suite_set:
            sc_rep, latency_report = run_scenarios_and_latency(
                tasks["scenario_cases"], iterations=iterations, case_filter=case_filter
            )
            suite_reports["scenarios"] = sc_rep

    total_cases = sum(s["total"] for s in suite_reports.values())
    passed_cases = sum(s["passed"] for s in suite_reports.values())
    overall_acc = round(passed_cases / total_cases, 4) if total_cases else 0.0

    summary: Dict[str, Any] = {
        "overall_accuracy": overall_acc,
        "total_cases": total_cases,
        "passed_cases": passed_cases,
    }
    if "relation" in suite_reports:
        summary["relation_accuracy"] = suite_reports["relation"]["accuracy"]
    if "invalidation" in suite_reports:
        summary["invalidation_exact_match"] = suite_reports["invalidation"]["exact_match_rate"]
        summary["invalidation_f1"] = suite_reports["invalidation"]["f1"]
    if "merge" in suite_reports:
        summary["merge_accuracy"] = suite_reports["merge"]["accuracy"]
    if "scenarios" in suite_reports:
        summary["scenario_pass_rate"] = suite_reports["scenarios"]["pass_rate"]
        for name in LATENCY_METRICS:
            summary[f"{name}_p50_ms"] = latency_report[f"{name}_ms"]["p50"]
        for name in LATENCY_METRICS:
            summary[f"{name}_cpu_p50_ms"] = latency_report[f"{name}_cpu_ms"]["p50"]

    return {
        "schema_version": SCHEMA_VERSION,
        "benchmark_name": tasks["name"],
        "recorded_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git": _git_metadata(base_branch=base_branch or work_branch),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "iterations": iterations,
            "cpu_clock": "process+children" if resource is not None else "process",
        },
        "summary": summary,
        "suites": suite_reports,
        "latency": latency_report,
    }


def _regressed_cases_for_suite(base_res: Dict[str, Any], curr_res: Dict[str, Any], suite_name: str) -> List[str]:
    base_cases = {c["id"]: c.get("passed", False) for c in base_res.get("suites", {}).get(suite_name, {}).get("cases", [])}
    curr_cases = curr_res.get("suites", {}).get(suite_name, {}).get("cases", [])
    regressed = [c["id"] for c in curr_cases if not c.get("passed", False) and base_cases.get(c["id"], True)]
    if not regressed:
        regressed = [c["id"] for c in curr_cases if not c.get("passed", False)]
    return regressed


def compare_results(
    baseline: Dict[str, Any],
    current: Dict[str, Any],
    accuracy_tol: float = 0.0,
    latency_tol_pct: float = 50.0,
    latency_tol_ms: float = 50.0,
    baseline_path: str = "",
) -> Dict[str, Any]:
    base_sum = baseline.get("summary", {})
    curr_sum = current.get("summary", {})

    accuracy_metrics = [
        ("relation_accuracy", "relation"),
        ("invalidation_exact_match", "invalidation"),
        ("invalidation_f1", "invalidation"),
        ("merge_accuracy", "merge"),
        ("scenario_pass_rate", "scenarios"),
        ("overall_accuracy", None),
    ]
    deltas: Dict[str, Any] = {}
    regressions: List[Dict[str, Any]] = []

    for metric, suite_name in accuracy_metrics:
        if metric not in base_sum or metric not in curr_sum:
            continue
        b_val = float(base_sum[metric])
        c_val = float(curr_sum[metric])
        delta = round(c_val - b_val, 4)
        regressed = c_val < (b_val - accuracy_tol)
        deltas[metric] = {
            "baseline": b_val,
            "current": c_val,
            "delta": delta,
            "status": "regression" if regressed else ("improved" if delta > 0 else "ok"),
        }
        if regressed:
            bad_cases = _regressed_cases_for_suite(baseline, current, suite_name) if suite_name else []
            repro = (
                f"python3 scripts/benchmark.py --suite {suite_name} --case {bad_cases[0]}"
                if suite_name and bad_cases
                else (f"python3 scripts/benchmark.py --suite {suite_name}" if suite_name else "python3 scripts/benchmark.py")
            )
            regressions.append({
                "metric": metric,
                "kind": "accuracy",
                "baseline": b_val,
                "current": c_val,
                "delta": delta,
                "regressed_cases": bad_cases,
                "suspect_modules": SUSPECT_MODULES.get(metric, ["goa/agent.py"]),
                "reproduce": repro,
            })

    for name in LATENCY_METRICS:
        wall_metric, cpu_metric = f"{name}_p50_ms", f"{name}_cpu_p50_ms"
        # CPU time is the judge whenever both results have it: the wall clock grows with machine
        # load. Results recorded before CPU time existed can only be judged on the wall clock.
        judged_metric = cpu_metric if (cpu_metric in base_sum and cpu_metric in curr_sum) else wall_metric
        for metric in (wall_metric, cpu_metric):
            if metric not in base_sum or metric not in curr_sum:
                continue
            b_val = float(base_sum[metric])
            c_val = float(curr_sum[metric])
            delta_ms = round(c_val - b_val, 3)
            pct = round((delta_ms / b_val) * 100.0, 2) if b_val > 0 else 0.0
            over = (delta_ms > latency_tol_ms) and (pct > latency_tol_pct)
            judged = metric == judged_metric
            if over:
                status = "regression" if judged else "slower"  # slower on the wall clock alone is not a verdict
            else:
                status = "improved" if delta_ms < -latency_tol_ms else "ok"
            clock = "cpu" if metric == cpu_metric else "wall"
            deltas[metric] = {
                "baseline_ms": b_val,
                "current_ms": c_val,
                "delta_ms": delta_ms,
                "delta_pct": pct,
                "clock": clock,
                "judged": judged,
                "status": status,
            }
            if over and judged:
                regressions.append({
                    "metric": metric,
                    "kind": "latency",
                    "clock": clock,
                    "baseline_ms": b_val,
                    "current_ms": c_val,
                    "delta_ms": delta_ms,
                    "delta_pct": pct,
                    "suspect_modules": SUSPECT_MODULES.get(metric, ["goa/agent.py"]),
                    "reproduce": "python3 scripts/benchmark.py --suite scenarios --iterations 5",
                })

    return {
        "passed": not regressions,
        "baseline": {
            "path": baseline_path,
            "commit": baseline.get("git", {}).get("short_commit", ""),
            "recorded_at": baseline.get("recorded_at", ""),
        },
        "current": {
            "commit": current.get("git", {}).get("short_commit", ""),
            "recorded_at": current.get("recorded_at", ""),
        },
        "tolerances": {
            "accuracy_tol": accuracy_tol,
            "latency_tol_pct": latency_tol_pct,
            "latency_tol_ms": latency_tol_ms,
        },
        "deltas": deltas,
        "regressions": regressions,
    }


def _format_run_summary(report: Dict[str, Any]) -> str:
    s = report["summary"]
    g = report["git"]
    lines = [
        f"GOA Benchmark ({g.get('short_commit') or 'unknown'} @ {g.get('branch') or 'unknown'})",
        f"  overall_accuracy        : {s['overall_accuracy']:.4f} ({s['passed_cases']}/{s['total_cases']})",
    ]
    if "relation_accuracy" in s:
        r = report["suites"]["relation"]
        lines.append(f"  relation_accuracy       : {s['relation_accuracy']:.4f} ({r['passed']}/{r['total']})")
    if "invalidation_exact_match" in s:
        inv = report["suites"]["invalidation"]
        lines.append(
            f"  invalidation_exact_match: {s['invalidation_exact_match']:.4f} "
            f"(F1 {s['invalidation_f1']:.4f}, {inv['passed']}/{inv['total']})"
        )
    if "merge_accuracy" in s:
        m = report["suites"]["merge"]
        lines.append(f"  merge_accuracy          : {s['merge_accuracy']:.4f} ({m['passed']}/{m['total']})")
    if "scenario_pass_rate" in s:
        sc = report["suites"]["scenarios"]
        lines.append(f"  scenario_pass_rate      : {s['scenario_pass_rate']:.4f} ({sc['passed']}/{sc['total']})")
        lines.append(
            f"  latency p50 (ms)        : submit_ack={s['submit_ack_p50_ms']:.2f} "
            f"tick={s['tick_p50_ms']:.2f} scenario={s['scenario_total_p50_ms']:.2f} "
            f"serve={s['serve_roundtrip_p50_ms']:.2f}"
        )
        lines.append(
            f"  CPU time p50 (ms)       : submit_ack={s['submit_ack_cpu_p50_ms']:.2f} "
            f"tick={s['tick_cpu_p50_ms']:.2f} scenario={s['scenario_total_cpu_p50_ms']:.2f} "
            f"serve={s['serve_roundtrip_cpu_p50_ms']:.2f}"
        )
    return "\n".join(lines)


def _format_comparison(cmp: Dict[str, Any]) -> str:
    status = "PASS" if cmp["passed"] else "REGRESSION"
    lines = [
        f"Benchmark Comparison: {status} "
        f"(baseline {cmp['baseline'].get('commit') or '?'} -> current {cmp['current'].get('commit') or '?'})"
    ]
    for metric, info in cmp["deltas"].items():
        if "baseline_ms" in info:
            note = "" if info.get("judged", True) else ", wall clock: not judged"
            lines.append(
                f"  {metric:<24}: {info['baseline_ms']:.2f}ms -> {info['current_ms']:.2f}ms "
                f"({info['delta_ms']:+.2f}ms / {info['delta_pct']:+.1f}%) [{info['status']}{note}]"
            )
        else:
            lines.append(
                f"  {metric:<24}: {info['baseline']:.4f} -> {info['current']:.4f} "
                f"({info['delta']:+.4f}) [{info['status']}]"
            )
    if cmp["regressions"]:
        lines.append("Regressions detected:")
        for reg in cmp["regressions"]:
            cases_note = f" cases={reg['regressed_cases']}" if reg.get("regressed_cases") else ""
            lines.append(f"  - {reg['metric']}{cases_note}")
            lines.append(f"    suspect_modules: {', '.join(reg['suspect_modules'])}")
            lines.append(f"    reproduce      : {reg['reproduce']}")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run headless git-ontology-agent core benchmarks and compare against baseline results."
    )
    parser.add_argument("--tasks", type=Path, default=DEFAULT_TASKS_PATH, help="path to fixed benchmark tasks JSON")
    parser.add_argument(
        "--suite",
        choices=("all", *ALL_SUITES),
        default="all",
        help="benchmark suite to run (default: all)",
    )
    parser.add_argument("--case", default=None, help="run only a single case id within the selected suite(s)")
    parser.add_argument("--iterations", type=int, default=3, help="measured iterations per latency scenario (default: 3)")
    parser.add_argument("--output", type=Path, default=None, help="write full benchmark result JSON to this path")
    parser.add_argument("--json", action="store_true", help="print JSON output to stdout")
    parser.add_argument(
        "--write-baseline",
        nargs="?",
        const=str(DEFAULT_BASELINE_PATH),
        default=None,
        metavar="PATH",
        help="record benchmark result as baseline JSON (default: benchmarks/baseline.json)",
    )
    parser.add_argument(
        "--compare",
        nargs="?",
        const=str(DEFAULT_BASELINE_PATH),
        default=None,
        metavar="BASELINE_JSON",
        help="run benchmark and compare against a baseline/previous result JSON",
    )
    parser.add_argument(
        "--compare-files",
        nargs=2,
        metavar=("BASELINE_JSON", "CURRENT_JSON"),
        default=None,
        help="compare two existing JSON result files without running benchmarks",
    )
    parser.add_argument("--accuracy-tol", type=float, default=0.0, help="allowed accuracy drop before failing (default: 0.0)")
    parser.add_argument(
        "--latency-tol-pct",
        type=float,
        default=50.0,
        help="allowed relative p50 latency increase in percent, judged on CPU time (default: 50.0)",
    )
    parser.add_argument(
        "--latency-tol-ms",
        type=float,
        default=50.0,
        help="allowed absolute p50 latency increase in ms, judged on CPU time (default: 50.0)",
    )
    args = parser.parse_args(argv)

    if args.compare_files:
        base_path, curr_path = Path(args.compare_files[0]), Path(args.compare_files[1])
        baseline = json.loads(base_path.read_text(encoding="utf-8"))
        current = json.loads(curr_path.read_text(encoding="utf-8"))
        cmp = compare_results(
            baseline,
            current,
            accuracy_tol=args.accuracy_tol,
            latency_tol_pct=args.latency_tol_pct,
            latency_tol_ms=args.latency_tol_ms,
            baseline_path=str(base_path),
        )
        print(json.dumps(cmp, indent=2, ensure_ascii=False) if args.json else _format_comparison(cmp))
        return 0 if cmp["passed"] else 1

    suites = ALL_SUITES if args.suite == "all" else (args.suite,)
    report = run_benchmark(
        tasks_path=args.tasks,
        suites=suites,
        iterations=args.iterations,
        case_filter=args.case,
    )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.write_baseline:
        out_path = Path(args.write_baseline)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.compare:
        base_path = Path(args.compare)
        baseline = json.loads(base_path.read_text(encoding="utf-8"))
        cmp = compare_results(
            baseline,
            report,
            accuracy_tol=args.accuracy_tol,
            latency_tol_pct=args.latency_tol_pct,
            latency_tol_ms=args.latency_tol_ms,
            baseline_path=str(base_path),
        )
        if args.json:
            print(json.dumps({"result": report, "comparison": cmp}, indent=2, ensure_ascii=False))
        else:
            print(_format_run_summary(report))
            print()
            print(_format_comparison(cmp))
        return 0 if cmp["passed"] else 1

    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else _format_run_summary(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
