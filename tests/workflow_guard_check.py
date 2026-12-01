"""Checks that the Preconquer workflow 'Workflow guard' is registered on this machine (mission criterion; not a unittest).

    python3 tests/workflow_guard_check.py

It must run at least hourly, keep the steps of scripts/workflow-guard.workflow.json, run scripts/workflow_guard.sh
from preconquer-gogoymh on 'Main into preconquer''s definition, and skip cleanly while that branch lacks the script.
'Main into preconquer' guards it back (tests/main_to_work_workflow_check.py), so neither stays lost alone (GOA-89).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

home = Path(os.environ.get("PRECONQUER_REAL_HOME") or Path.home() / ".preconquer")
found = [json.loads(p.read_text(encoding="utf-8")) for p in home.glob("workflows/git-ontology-agent-*/*.json")]
wf = next((w for w in found if isinstance(w, dict) and w.get("name") == "Workflow guard"), None)
if not wf:
    sys.exit("workflow_guard_check: no 'Workflow guard' workflow under %s" % home)

routine = wf.get("routine") or {}
if routine.get("kind") != "every" or not 0 < int(routine.get("minutes", 0)) <= 60:
    sys.exit("workflow_guard_check: routine must run every 60 minutes or less, got %r" % routine)

definition = json.loads((Path(__file__).resolve().parent.parent / "scripts" / "workflow-guard.workflow.json")
                        .read_text(encoding="utf-8"))
keys = ("kind", "command", "engine", "effort", "unless", "prompt")
steps = wf.get("steps") or []
if [{k: s.get(k) for k in keys} for s in steps] != [{k: s.get(k) for k in keys} for s in definition["steps"]]:
    sys.exit("workflow_guard_check: registered steps differ from scripts/workflow-guard.workflow.json")
cmd = steps[0].get("command", "")
if "preconquer-gogoymh:scripts/workflow_guard.sh" not in cmd or "scripts/main-into-preconquer.workflow.json" not in cmd:
    sys.exit("workflow_guard_check: the step must guard scripts/main-into-preconquer.workflow.json with workflow_guard.sh")

with tempfile.TemporaryDirectory(prefix="goa-guard-wf.") as d:
    for args in (["init", "-q", "-b", "preconquer-gogoymh"], ["-c", "user.email=a@b.invalid", "-c", "user.name=a",
                                                              "commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", *args], cwd=d, check=True)
    res = subprocess.run(["/bin/sh", "-c", cmd], cwd=d, capture_output=True, text=True)
    if res.returncode != 0 or "skipping" not in res.stdout:
        sys.exit("workflow_guard_check: the step should skip cleanly before the merge: %r" % (res.stdout + res.stderr))

print("ok workflow %s: every %s min, guards 'Main into preconquer'" % (wf.get("id"), routine["minutes"]))
