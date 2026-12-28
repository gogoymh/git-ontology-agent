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

# The conversations of the tests are thrown away, so nothing waits for the disk to hold them: about 20,000 fsyncs a
# heavy module, a tenth of its CPU. That goa asks for them, and before a branch moves, is in tests/test_repair.py.
os.fsync = lambda fd: None

# Deleting a test's folders (a conversation is hundreds of small files) took about a sixth of the suite's time.
# A folder under the temp dir is renamed into a trash folder (one rename: the path is gone at once) and removed
# when this process exits. Deleting on a thread during the next test still counted: os.times() adds every thread,
# and that CPU is what a module's budget measures. tests.test_rules_and_rounding then crossed its 5s budget
# (5.54s with the deleter running, 4.66s without it). Anything outside the temp dir, or a rename that fails,
# goes to the real rmtree.
import atexit as _atexit
import shutil as _shutil_rm

_real_rmtree = _shutil_rm.rmtree
_TEMP = os.path.realpath(tempfile.gettempdir()) + os.sep
_TRASH = os.path.join(_TEMP, f"goa-tests-trash-{os.getpid()}")  # made on first use
_trashed = [0]


def _rmtree(path, ignore_errors=False, onerror=None, **kw):
    try:
        real = os.path.realpath(path)
        if (onerror is None and not kw and real.startswith(_TEMP) and not real.startswith(_TRASH)
                and not os.path.islink(path) and os.path.isdir(path)):
            if not _trashed[0]:
                os.makedirs(_TRASH, exist_ok=True)
            _trashed[0] += 1
            os.rename(path, os.path.join(_TRASH, str(_trashed[0])))
            return
    except (OSError, TypeError, ValueError):
        pass
    return _real_rmtree(path, ignore_errors, onerror, **kw)


def _empty_trash():
    if _trashed[0]:
        _real_rmtree(_TRASH, ignore_errors=True)


_shutil_rm.rmtree = _rmtree
_atexit.register(_empty_trash)
