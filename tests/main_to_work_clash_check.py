"""Checks the clash hand-off of the 'Main into preconquer' workflow (mission criteria; not a unittest).

    python3 tests/main_to_work_clash_check.py quiet|clash|open|settled

Each mode builds its own throwaway remote and project clone, then runs the workflow's steps exactly as
scripts/main-into-preconquer.workflow.json has them: step 1 (the sync) and the agent step's `unless` command,
which decides whether the agent starts. A fake `Preconquer-cua` first on PATH answers `mission open`, so no
agent, app or network is used and modes can run at the same time.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "main_to_work.sh"
DEFINITION = json.loads((ROOT / "scripts" / "main-into-preconquer.workflow.json").read_text(encoding="utf-8"))
SYNC = DEFINITION["steps"][0]["command"]
AGENT = next(s for s in DEFINITION["steps"][1:] if s.get("kind") == "agent")
WORK = "preconquer-gogoymh"


def fail(msg):
    sys.exit("main_to_work_clash_check: " + msg)


class Repo:
    def __init__(self, root, mission_open):
        self.root = root
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "Preconquer-cua"
        # Status 0 only for `mission open "Settle nightly clash"` while a mission is open; logs every call.
        fake.write_text('#!/bin/sh\necho "$*" >>"%s"\n[ "$1 $2 $3" = "mission open Settle nightly clash" ] && [ %d = 1 ] && '
                        '{ echo "open: GOA-99, running: Settle nightly clash: app.py"; exit 0; }\n'
                        'echo "no open mission"; exit 1\n' % (root / "cua.log", 1 if mission_open else 0))
        fake.chmod(0o755)
        self.env = dict(os.environ, HOME=str(root), PRECONQUER_HOME=str(root / "pq"), PATH=f"{bin_dir}:{os.environ['PATH']}",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t.invalid", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t.invalid", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        self.remote, self.project, self.work, self.ext = root / "remote.git", root / "project", root / "work", root / "ext"
        self.git(root, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git(root, "clone", "-q", str(self.remote), str(self.project))
        (self.project / "scripts").mkdir()
        (self.project / "scripts" / "main_to_work.sh").write_text(SCRIPT.read_text())
        self.commit(self.project, "app.py", "a = 1\nb = 2\nc = 3\n", "init", "scripts/main_to_work.sh")
        self.git(self.project, "push", "-q", "origin", "HEAD:main", f"HEAD:{WORK}")
        self.git(self.project, "fetch", "-q")
        self.git(self.project, "branch", "-q", WORK, f"origin/{WORK}")
        self.git(self.project, "worktree", "add", "-q", str(self.work), WORK)
        self.git(root, "clone", "-q", str(self.remote), str(self.ext))

    def git(self, cwd, *args):
        res = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        if res.returncode:
            fail("git %s failed: %s" % (" ".join(args), res.stderr))
        return res.stdout.strip()

    def commit(self, cwd, name, text, msg, *more):
        (Path(cwd) / name).write_text(text)
        self.git(cwd, "add", name, *more)
        self.git(cwd, "commit", "-q", "-m", msg)

    def mission(self, text, msg="[GOA-5] Merge mission 5: edit a"):
        self.commit(self.work, "app.py", text, msg)
        self.git(self.work, "push", "-q", "origin", WORK)

    def external_pr(self, text, number=7):
        self.git(self.ext, "pull", "-q", "origin", "main")
        self.git(self.ext, "checkout", "-q", "-b", f"pr{number}")
        self.commit(self.ext, "app.py", text, f"external change {number}")
        self.git(self.ext, "checkout", "-q", "main")
        self.git(self.ext, "merge", "-q", "--no-ff", f"pr{number}", "-m", f"Merge pull request #{number} from someone/pr{number}")
        self.git(self.ext, "push", "-q", "origin", "main")

    def sync(self):
        res = subprocess.run(["/bin/sh", "-c", SYNC], cwd=self.project, env=self.env, capture_output=True, text=True)
        if res.returncode:
            fail("step 1 failed (%d): %s" % (res.returncode, res.stdout + res.stderr))
        return res.stdout

    def agent_starts(self):
        """True when the agent step would start: its unless command ends with a status other than 0."""
        return subprocess.run(["/bin/sh", "-c", AGENT["unless"]], cwd=self.project, env=self.env,
                              capture_output=True, text=True).returncode != 0

    @property
    def report(self):
        common = Path(self.git(self.project, "rev-parse", "--path-format=absolute", "--git-common-dir"))
        return common / "goa-main-to-work" / "clash.md"


def clash(repo):
    repo.mission("a = 2\nb = 2\nc = 3\n")
    repo.external_pr("a = 99\nb = 2\nc = 3\n")
    out = repo.sync()
    if "clashes" not in out:
        fail("no clash found: %s" % out)


def check_prompt():
    prompt = AGENT.get("prompt", "")
    for word in ("goa-main-to-work/clash.md", "mission_list", "mission_create", "Settle nightly clash", "message_post"):
        if word not in prompt:
            fail("agent prompt lacks %r" % word)


def main(mode):
    if mode not in ("quiet", "clash", "open", "settled"):
        fail("mode must be quiet, clash, open or settled")
    with tempfile.TemporaryDirectory(prefix="goa-m2w-clash.") as d:
        repo = Repo(Path(d).resolve(), mission_open=(mode == "open"))
        if mode == "quiet":
            # Nothing new, then a pull request on another line than the mission's: both sync without a report.
            repo.sync()
            if repo.agent_starts():
                fail("agent starts although main and the work branch are the same")
            repo.mission("a = 1\nb = 2\nc = 30\n")
            repo.external_pr("a = 10\nb = 2\nc = 3\n")
            out = repo.sync()
            if "pushed" not in out or repo.report.exists():
                fail("a clean merge should push and leave no report: %s" % out)
            if repo.agent_starts():
                fail("agent starts without a clash")
        elif mode == "clash":
            check_prompt()
            clash(repo)
            if not repo.report.exists():
                fail("no clash report after a clash")
            text = repo.report.read_text()
            for word in ("app.py", "#7", "external change 7", "Merge mission 5", "5"):
                if word not in text:
                    fail("clash report lacks %r:\n%s" % (word, text))
            if not repo.agent_starts():
                fail("agent does not start on a clash with no open mission")
            if "mission open Settle nightly clash" not in (repo.root / "cua.log").read_text():
                fail("unless did not ask for an open 'Settle nightly clash' mission")
        elif mode == "open":
            clash(repo)
            if not repo.report.exists():
                fail("no clash report after a clash")
            if repo.agent_starts():
                fail("agent starts although a 'Settle nightly clash' mission is open")
        else:
            clash(repo)
            if not repo.report.exists():
                fail("no clash report after a clash")
            # The settle mission merges main into the work branch and is merged locally, as Preconquer does.
            repo.git(repo.work, "fetch", "-q", "origin", "main")
            subprocess.run(["git", "merge", "-q", "origin/main"], cwd=repo.work, env=repo.env, capture_output=True)
            (repo.work / "app.py").write_text("a = 99\nb = 2\nc = 3\n")
            repo.git(repo.work, "add", "app.py")
            repo.git(repo.work, "commit", "-q", "--no-edit")
            out = repo.sync()
            if repo.report.exists():
                fail("clash report left after the clash was settled: %s" % out)
            if repo.agent_starts():
                fail("agent starts again after the clash was settled")
    print("ok %s" % mode)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
