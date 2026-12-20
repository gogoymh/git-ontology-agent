"""Tests never touch the user's list of conversations (goa.recent): every run, and every child it starts, writes
to a list of its own.

Every git the tests start, and every child process, runs without the git settings of the shell or machine they were
started from: a parent that injects a hooks path through GIT_CONFIG_COUNT/KEY_n/VALUE_n (Preconquer's agent shells
do) would run its hooks on each commit, merge and worktree add and double the CPU each test module is budgeted for.
The system and global git config are cut off the same way, so a test costs the same on any machine."""
import os
import tempfile

os.environ["GOA_CONVERSATIONS"] = os.path.join(tempfile.mkdtemp(prefix="goa-tests-recent-"), "conversations.json")
for _k in [k for k in os.environ if k in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
           or k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]:
    del os.environ[_k]
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull

# Apple's /usr/bin/git is a shim that looks up the selected developer tool on every call (about 5 ms each, on
# thousands of git runs); the tests start the real binary once found, as .preconquer/merge-check.sh does.
if os.uname().sysname == "Darwin" if hasattr(os, "uname") else False:
    import shutil as _shutil
    import subprocess as _subprocess
    if _shutil.which("git") == "/usr/bin/git":
        try:
            _git = _subprocess.run(["xcrun", "--find", "git"], capture_output=True, text=True, timeout=10).stdout.strip()
        except (OSError, _subprocess.SubprocessError):
            _git = ""
        if _git and os.path.isfile(_git):
            os.environ["PATH"] = os.path.dirname(_git) + os.pathsep + os.environ.get("PATH", "")
