"""scripts/workflow_guard.sh registers again a workflow this repository defines when this Mac has lost it (GOA-89).

Each test builds a throwaway project and Preconquer home under a temp folder; nothing of this Mac's is touched.
By default Preconquer-cua is a small stand-in, so the suite needs no app; GOA_GUARD_CUA=real runs the installed
Preconquer-cua (PRECONQUER_HOME is the temp home, where it never calls launchd).

    python3 -m unittest tests.test_workflow_guard -q
    GOA_GUARD_CUA=real python3 -m unittest tests.test_workflow_guard -q
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "workflow_guard.sh"
DEFINITION = "scripts/sample-sync.workflow.json"
# A definition of the test's own, so the suite does not hang on a workflow the repository may drop (GOA-108).
SAMPLE = {"name": "Sample sync", "folder": "release", "routine": {"kind": "every", "minutes": 15},
          "steps": [{"kind": "shell", "command": "echo sync"},
                    {"kind": "agent", "unless": "true", "prompt": "Report the sync."}]}
WORK = "preconquer-someone-abc123"  # no default knows it: it comes from the git config, as in the app
REAL = os.environ.get("GOA_GUARD_CUA") == "real"

# The stand-in answers the three calls the guard makes the way Preconquer-cua does, in the same files.
FAKE = r'''import datetime, json, os, sys
from pathlib import Path
home = Path(os.environ["PRECONQUER_HOME"])
def log(line):
    (home / "logs").mkdir(parents=True, exist_ok=True)
    with open(home / "logs" / "preconquer.log", "a") as f:
        f.write("%s %d %s\n" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), line))
a = sys.argv[1:]
label = Path(a[2] if a[0] == "workflow" else a[a.index("--project") + 1]).name + "-fake0000"
store = home / "workflows" / label
if a[:2] == ["workflow", "refresh"]:
    name = json.loads(Path(a[3]).read_text())["name"]
    found = [p for p in store.glob("*.json") if json.loads(p.read_text()).get("name") == name] if store.is_dir() else []
    print("workflow 1 unchanged: %s" % name if found else "not registered: %s (add it with cua workflow put)" % name)
elif a[:2] == ["workflow", "put"]:
    definition = json.loads(Path(a[3]).read_text())
    try:
        store.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        sys.exit(str(e))
    n = len(list(store.glob("*.json"))) + 1
    (store / ("%d.json" % n)).write_text(json.dumps(dict(definition, id=n)))
    log("workflow: put %d in %s from a file: created" % (n, label))
    print("workflow %d created: %s, routine every %s min" % (n, definition["name"], definition["routine"]["minutes"]))
elif a[:2] == ["issue", "add"]:
    issues = home / "hub" / label / "issues"
    issues.mkdir(parents=True, exist_ok=True)
    n = len(list(issues.glob("*.json"))) + 1
    (issues / ("%d.json" % n)).write_text(json.dumps({"title": a[2], "body": a[a.index("--body") + 1]}))
    print("created #%d: %s" % (n, a[2]))
else:
    sys.exit("unknown call %r" % a)
'''


class WorkflowGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="goa-guard-test.")
        root = Path(self.tmp.name).resolve()
        self.home, self.project = root / "pq", root / "project"
        if REAL:
            cua = shutil.which("Preconquer-cua")
            if not cua:
                self.fail("GOA_GUARD_CUA=real but Preconquer-cua is not on PATH")
        else:
            cua = root / "fake-cua"
            # The interpreter running the tests: a bare python3 shim under a fresh HOME takes seconds to start.
            cua.write_text("#!%s\n%s" % (sys.executable, FAKE))
            cua.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("PRECONQUER_", "GIT_")) and k != "WORK_BRANCH"}
        self.env.update(HOME=str(root), PRECONQUER_HOME=str(self.home), PRECONQUER_CUA=str(cua),
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t.invalid", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t.invalid", GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main", str(self.project), cwd=root)
        (self.project / "scripts").mkdir()
        self.sample = root / "sample.workflow.json"
        self.sample.write_text(json.dumps(SAMPLE))
        shutil.copy(self.sample, self.project / DEFINITION)
        self.git("add", ".")
        self.git("commit", "-q", "-m", "definition")
        self.git("branch", WORK)
        self.git("config", "preconquer.workBranch", WORK)
        # The folder's own copy differs: the guard must take the work branch's.
        (self.project / DEFINITION).write_text('{"name": "Sample sync", "steps": []}')

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.project, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def guard(self, *definitions):
        return subprocess.run(["sh", str(SCRIPT), *(definitions or (DEFINITION,))], cwd=self.project,
                              env=self.env, capture_output=True, text=True)

    def registered(self):
        """The project's workflows by name, as saved in the Preconquer home."""
        found = {}
        for path in sorted(self.home.glob("workflows/project-*/*.json")):
            w = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(w, dict) and "name" in w:
                found[w["name"]] = (path, w)
        return found

    def issues(self):
        return [json.loads(p.read_text(encoding="utf-8")) for p in self.home.glob("hub/project-*/issues/*.json")]

    def test_missing_workflow_is_registered_again(self):
        res = self.guard()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("registered 'Sample sync' again", res.stdout)
        path, w = self.registered()["Sample sync"]
        definition = json.loads(self.sample.read_text(encoding="utf-8"))
        keys = ("kind", "command", "engine", "effort", "unless", "prompt")
        self.assertEqual([{k: s.get(k) for k in keys} for s in w["steps"]],
                         [{k: s.get(k) for k in keys} for s in definition["steps"]])
        self.assertEqual((w["routine"]["kind"], w["routine"]["minutes"]), ("every", 15))
        # A second run finds it and makes nothing more.
        again = self.guard()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("[workflow-guard] registered:", again.stdout)
        self.assertEqual(len(self.registered()), 1)
        self.assertEqual(len(self.issues()), 1)

    def test_registered_workflow_is_left_as_edited(self):
        self.assertEqual(self.guard().returncode, 0)
        path, w = self.registered()["Sample sync"]
        w["routine"] = {"kind": "every", "minutes": 30}
        w["folder"] = "Mine"
        w["steps"][0]["command"] = "echo edited in the app"
        path.write_text(json.dumps(w), encoding="utf-8")
        before = path.read_bytes()
        res = self.guard()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("[workflow-guard] registered:", res.stdout)
        self.assertEqual(path.read_bytes(), before, "an edited workflow was changed")
        self.assertEqual(len(self.issues()), 1, "a registered workflow left a ticket")

    def test_restore_leaves_a_ticket_with_the_log(self):
        # What the log said before the loss, under the store label Preconquer gives this project.
        probe = self.home.parent / "probe"
        if REAL:
            subprocess.run([self.env["PRECONQUER_CUA"], "workflow", "put", str(self.project), str(self.sample)],
                           env=dict(self.env, PRECONQUER_HOME=str(probe)), check=True, capture_output=True)
            label = next(probe.glob("workflows/project-*")).name
        else:
            label = "project-fake0000"
        (self.home / "logs").mkdir(parents=True)
        (self.home / "logs" / "preconquer.1.log").write_text(
            "2026-12-01 11:00:00 1 vault: unrelated\n2026-12-01 11:05:00 2 workflow: removed 3 in %s\n" % label)
        res = self.guard()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        [issue] = self.issues()
        self.assertEqual(issue["title"], "'Sample sync' 워크플로우가 사라져 다시 등록했습니다")
        body = issue["body"]
        self.assertIn(DEFINITION, body)
        self.assertIn("2026-12-01 11:00:00부터", body)
        self.assertIn("workflow: removed 3 in %s" % label, body)
        self.assertIn("from a file: created", body)
        self.assertNotIn("vault: unrelated", body)
        kept = list(Path(self.git("rev-parse", "--absolute-git-dir").strip()).glob("goa-workflow-guard/*.log"))
        self.assertEqual(len(kept), 1)
        self.assertIn(str(kept[0]), body)
        self.assertIn("removed 3 in %s" % label, kept[0].read_text(encoding="utf-8"))

    def test_failed_registration_fails_the_run(self):
        self.home.mkdir()
        (self.home / "workflows").write_text("not a folder")
        res = self.guard()
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("FAILED: could not register 'Sample sync'", res.stdout)
        self.assertEqual(self.issues(), [])

    def test_definition_missing_everywhere_is_skipped(self):
        res = self.guard("scripts/nowhere.workflow.json")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("nothing to do", res.stdout)
        self.assertEqual(self.registered(), {})

    def test_trial_run_registers_nothing(self):
        self.env["PRECONQUER_WORKFLOW_TRIAL"] = "1"
        res = self.guard()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.registered(), {})


if __name__ == "__main__":
    unittest.main()
