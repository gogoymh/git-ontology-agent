"""Turn a Harbor job folder into the daily Terminal-Bench summary.json (Python 3.9+ stdlib only).

    python3 summarize.py --jobs <harbor jobs dir> --subset subset.txt --out summary.json \
        --model claude-code --commit <goa sha> [--date YYYY-MM-DD] [--dry-run]

Every trial's result.json under --jobs is read (Harbor 0.28 TrialResult: task_name, verifier_result.rewards,
exception_info, step_results). A task is resolved when its latest trial earned reward >= 1. A failed task is
{name, reason} with reason one of:
    timeout            an agent, setup, environment or verifier timeout
    agent_error        the agent failed (non-zero exit, provider API error, setup failure)
    environment_error  the task container could not be built or started
    verifier_error     the tests could not run or left no reward
    test_failed        the run finished and the task's tests failed
    not_run            no trial result for the task (Harbor stopped early or skipped it)
Only task names, counts and these reasons are written; exception messages, which may echo the
environment, never are.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
DATASET = "terminal-bench@2.0"
KEYS = ("date", "goa_commit", "model", "tasks", "resolved", "accuracy", "failed_tasks")


def read_subset(path) -> List[str]:
    """Task names, one per line; `#` comments and blank lines skipped, duplicates dropped in order."""
    out: List[str] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip()
        if name and name not in out:
            out.append(name)
    return out


def short_name(task_name: str) -> str:
    """`terminal-bench/regex-log` or `org/regex-log@sha` -> `regex-log`."""
    return task_name.rsplit("/", 1)[-1].split("@", 1)[0].strip()


def load_trials(jobs_dir) -> Dict[str, List[Dict[str, Any]]]:
    """Task name -> its trial results, from every result.json that names a task (job-level ones do not)."""
    by_task: Dict[str, List[Dict[str, Any]]] = {}
    root = Path(jobs_dir)
    if not root.is_dir():
        return by_task
    for path in sorted(root.rglob("result.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"summarize: skipped unreadable {path}", file=sys.stderr)
            continue
        if isinstance(data, dict) and isinstance(data.get("task_name"), str):
            by_task.setdefault(short_name(data["task_name"]), []).append(data)
    return by_task


def _exceptions(trial: Dict[str, Any]) -> List[str]:
    found = [trial.get("exception_info")] + [s.get("exception_info") for s in trial.get("step_results") or []
                                             if isinstance(s, dict)]
    return [str(e.get("exception_type") or "") for e in found if isinstance(e, dict)]


def _reward(trial: Dict[str, Any]) -> Optional[float]:
    rewards = (trial.get("verifier_result") or {}).get("rewards")
    if not isinstance(rewards, dict) or not rewards:
        return None
    value = rewards.get("reward", min(rewards.values()))
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify(trial: Dict[str, Any]) -> Tuple[bool, str]:
    """(resolved, reason) of one trial; reason is '' when resolved."""
    reward = _reward(trial)
    if reward is not None and reward >= 1.0:
        return True, ""
    types = _exceptions(trial)
    if any("Timeout" in t for t in types):
        return False, "timeout"
    if any(t.startswith("Verifier") or "Reward" in t for t in types):
        return False, "verifier_error"
    if any(t.startswith(("Environment", "Docker", "Image", "Build")) for t in types):
        return False, "environment_error"
    if types:
        return False, "agent_error"
    return False, "test_failed" if reward is not None else "verifier_error"


def _latest(trials: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    return max(trials, key=lambda t: str(t.get("finished_at") or t.get("started_at") or ""))


def summarize(tasks: List[str], trials: Dict[str, List[Dict[str, Any]]], *, date: str, goa_commit: str,
              model: str, dataset: str = DATASET, dry_run: bool = False) -> Dict[str, Any]:
    resolved, failed = 0, []
    for name in tasks:
        if name not in trials:
            failed.append({"name": name, "reason": "not_run"})
            continue
        ok, reason = classify(_latest(trials[name]))
        if ok:
            resolved += 1
        else:
            failed.append({"name": name, "reason": reason})
    if dry_run:  # nothing ran: every task counts as unresolved, with no failure to report
        resolved, failed = 0, []
    n = len(tasks)
    return {"date": date, "goa_commit": goa_commit, "model": model, "tasks": n, "resolved": resolved,
            "accuracy": round(resolved / n, 4) if n else 0.0, "failed_tasks": failed,
            "dataset": dataset, "dry_run": dry_run}


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Summarize a Harbor Terminal-Bench job into summary.json")
    p.add_argument("--jobs", default="", help="Harbor jobs folder (harbor run -o); empty with --dry-run")
    p.add_argument("--subset", default=str(HERE / "subset.txt"), help="task list (default: subset.txt)")
    p.add_argument("--out", required=True, help="summary.json path to write")
    p.add_argument("--model", default="auto", help="model label (no key values)")
    p.add_argument("--commit", default="unknown", help="git-ontology-agent HEAD sha")
    p.add_argument("--date", default="", help="YYYY-MM-DD (default: today)")
    p.add_argument("--dataset", default=DATASET)
    p.add_argument("--dry-run", action="store_true", help="write the summary of a run that did not happen")
    a = p.parse_args(argv)
    tasks = read_subset(a.subset)
    trials = {} if a.dry_run or not a.jobs else load_trials(a.jobs)
    summary = summarize(tasks, trials, date=a.date or datetime.date.today().isoformat(), goa_commit=a.commit,
                        model=a.model, dataset=a.dataset, dry_run=a.dry_run)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, out)
    print(f"summarize: {summary['resolved']}/{summary['tasks']} resolved (accuracy {summary['accuracy']}) "
          f"-> {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
