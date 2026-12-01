"""Checks that the Preconquer workflow 'Main into preconquer' is registered on this machine (mission criterion; not a unittest).

    python3 tests/main_to_work_workflow_check.py

It must run often (every 30 minutes or less), run scripts/main_to_work.sh from preconquer-gogoymh,
skip cleanly while that branch lacks the script, and keep the steps of scripts/main-into-preconquer.workflow.json:
an agent step that queues a 'Settle nightly clash' mission only while the clash report exists, and a last step
that registers 'Workflow guard' again if this Mac lost it (GOA-89).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

home = Path(os.environ.get("PRECONQUER_REAL_HOME") or Path.home() / ".preconquer")
found = [json.loads(p.read_text(encoding="utf-8")) for p in home.glob("workflows/git-ontology-agent-*/*.json")]
wf = next((w for w in found if isinstance(w, dict) and w.get("name") == "Main into preconquer"), None)
if not wf:
    sys.exit("main_to_work_workflow_check: no 'Main into preconquer' workflow under %s" % home)

routine = wf.get("routine") or {}
if routine.get("kind") != "every" or not 0 < int(routine.get("minutes", 0)) <= 30:
    sys.exit("main_to_work_workflow_check: routine must run every 30 minutes or less, got %r" % routine)

steps = wf.get("steps") or []
cmd = (steps[0] if steps else {}).get("command", "")
if steps[0].get("kind") != "shell" or "preconquer-gogoymh:scripts/main_to_work.sh" not in cmd \
        or "WORK_BRANCH=preconquer-gogoymh" not in cmd:
    sys.exit("main_to_work_workflow_check: first step must run main_to_work.sh from preconquer-gogoymh")

definition = json.loads((Path(__file__).resolve().parent.parent / "scripts" / "main-into-preconquer.workflow.json")
                        .read_text(encoding="utf-8"))
keys = ("kind", "command", "engine", "effort", "unless", "prompt")
if [{k: s.get(k) for k in keys} for s in steps] != [{k: s.get(k) for k in keys} for s in definition["steps"]]:
    sys.exit("main_to_work_workflow_check: registered steps differ from scripts/main-into-preconquer.workflow.json")
agent = next((s for s in steps[1:] if s.get("kind") == "agent"), {})
if "goa-main-to-work/clash.md" not in agent.get("unless", "") or "Settle nightly clash" not in agent.get("unless", "") \
        or "mission_create" not in agent.get("prompt", ""):
    sys.exit("main_to_work_workflow_check: an agent step must queue 'Settle nightly clash' only on a clash report")
guard = steps[-1]
if guard.get("kind") != "shell" or "preconquer-gogoymh:scripts/workflow_guard.sh" not in guard.get("command", "") \
        or "scripts/workflow-guard.workflow.json" not in guard.get("command", ""):
    sys.exit("main_to_work_workflow_check: the last step must guard 'Workflow guard' with workflow_guard.sh")

with tempfile.TemporaryDirectory(prefix="goa-m2w-wf.") as d:
    for args in (["init", "-q", "-b", "preconquer-gogoymh"], ["-c", "user.email=a@b.invalid", "-c", "user.name=a",
                                                              "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=d, check=True)
    res = subprocess.run(["/bin/sh", "-c", cmd], cwd=d, capture_output=True, text=True)
    if res.returncode != 0 or "skipping" not in res.stdout:
        sys.exit("main_to_work_workflow_check: step 1 should skip cleanly before the merge: %r" % (res.stdout + res.stderr))
    if subprocess.run(["/bin/sh", "-c", agent["unless"]], cwd=d).returncode != 0:
        sys.exit("main_to_work_workflow_check: the agent step would start without a clash report")
    res = subprocess.run(["/bin/sh", "-c", guard["command"]], cwd=d, capture_output=True, text=True)
    if res.returncode != 0 or "skipping" not in res.stdout:
        sys.exit("main_to_work_workflow_check: the guard step should skip cleanly before the merge: %r" % (res.stdout + res.stderr))

print("ok workflow %s: every %s min, %d step(s)" % (wf.get("id"), routine["minutes"], len(steps)))
