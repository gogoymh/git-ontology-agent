"""Opening a new conversation and cancelling a request (k4) start no git process: the repository is made by
Python as `git init -q -b main --template=` makes it, and a cancelled branch's ref is deleted under the locks
`git update-ref -d` takes (`<ref>.lock`, then `packed-refs.lock`). Every result must be the one git gives."""
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.gitstore import Repo

_REAL_POPEN = subprocess.Popen
# a git that reads no user or system config, so `git init` shows only what it probes on this file system
_PURE = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
TRIP = "Plan my Busan business trip next week"
STOP = "The trip got cancelled, you can stop"


class _Counted(_REAL_POPEN):
    started = []

    def __init__(self, args, *a, **kw):
        if args and args[0] == "git":
            _Counted.started.append(list(args[3:]) if args[1] == "-C" else list(args[1:]))
        super().__init__(args, *a, **kw)


def git_processes(fn):
    """Run fn and return (its result, the git commands it started)."""
    _Counted.started = []
    with mock.patch.object(subprocess, "Popen", _Counted):
        out = fn()
    return out, list(_Counted.started)


def git(path, *args, check=True):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True, env=_PURE, check=check)


def tree(path):
    """Every file and folder under path with its permission bits, as sorted (relative path, mode) pairs."""
    out = []
    for folder, dirs, files in os.walk(path):
        for name in dirs + files:
            full = os.path.join(folder, name)
            out.append((os.path.relpath(full, path), oct(os.lstat(full).st_mode)))
    return sorted(out)


def refs_view(path):
    """What git and the refs files say about a repository's branches after a delete."""
    gitdir = os.path.join(path, ".git")
    packed = os.path.join(gitdir, "packed-refs")
    data = None
    if os.path.exists(packed):
        with open(packed, "rb") as f:
            data = f.read()
    return {
        "for-each-ref": git(path, "for-each-ref", "--format=%(objectname) %(refname)").stdout,
        "packed-refs": data,
        "files": [p for p, _ in tree(os.path.join(gitdir, "refs")) + tree(os.path.join(gitdir, "logs"))],
    }


def leftovers(path):
    return [p for p, _ in tree(os.path.join(path, ".git")) if p.endswith((".lock", ".new"))]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-writes-")
        self.addCleanup(shutil.rmtree, self.dir, True)


class NewRepo(Base):
    def test_opening_a_new_conversation_starts_no_git(self):
        path = os.path.join(self.dir, "conv")
        agent, started = git_processes(lambda: Agent(path, lang="en"))
        self.assertEqual(started, [])
        self.assertEqual(git(path, "symbolic-ref", "HEAD").stdout.strip(), "refs/heads/main")
        self.assertEqual(git(path, "rev-parse", "main").stdout.strip(), agent.repo.rev("main"))
        agent.submit(TRIP)
        agent.run()
        git(path, "fsck", "--strict", "--no-dangling")
        self.assertEqual(git(path, "rev-parse", "--is-bare-repository", "--git-dir").stdout.split(), ["false", ".git"])

    def test_layout_head_and_config_match_git_init(self):
        ours, theirs = os.path.join(self.dir, "ours"), os.path.join(self.dir, "theirs")
        Repo(ours)
        subprocess.run(["git", "init", "-q", "-b", "main", "--template=", theirs], check=True, env=_PURE)
        self.assertEqual(tree(ours), tree(theirs))
        for name in ("HEAD", "config"):
            with open(os.path.join(ours, ".git", name), "rb") as a, open(os.path.join(theirs, ".git", name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)
        git(ours, "fsck", "--strict")

    def test_settings_that_change_init_go_through_git(self):
        path = os.path.join(self.dir, "conv")
        with mock.patch.dict(os.environ, {"GIT_TEMPLATE_DIR": ""}):
            _, started = git_processes(lambda: Repo(path))
        self.assertEqual(started, [["init", "-q", "-b", "main"]])
        self.assertEqual(git(path, "symbolic-ref", "HEAD").stdout.strip(), "refs/heads/main")

    def test_a_folder_with_a_repository_is_not_made_again(self):
        path = os.path.join(self.dir, "conv")
        first = Agent(path, lang="en").repo.rev("main")
        _, started = git_processes(lambda: Agent(path, lang="en"))
        self.assertEqual(started, [])
        self.assertEqual(Repo(path).rev("main"), first)
        # besides the repository, only the conversation lock file (GOA-21) is in the folder
        self.assertEqual([n for n in os.listdir(path) if n != ".git"], ["goa.lock"])

    def test_commit_subject_and_trailers_strip_newlines(self):
        from goa.agent import _trailers
        from goa.gitstore import _message
        from goa.ontology import FINDING, Claim, State

        # 1. Subject and trailer values strip CR/LF/NUL so injected fake trailers never parse as trailers
        msg = _message(
            "req.1: open (hello\n\nClarify: target\r\nAnswer: final\x00boom)",
            {
                "Request": "req.1\nClarify: req/1",
                "Failed": "err\r\nSynced-Main: deadbeef\x00tail",
                "Empty": "\r\n\x00",
            },
        )
        lines = msg.splitlines()
        self.assertEqual(lines[0], "req.1: open (hello Clarify: target Answer: final boom)")
        self.assertEqual(lines[1], "")
        parsed = _trailers(msg)
        self.assertEqual(parsed, {
            "Request": "req.1 Clarify: req/1",
            "Failed": "err Synced-Main: deadbeef tail",
        })
        self.assertNotIn("Clarify", parsed)
        self.assertNotIn("Answer", parsed)
        self.assertNotIn("Synced-Main", parsed)

        # 2. Invalid trailer keys (newlines, colons, spaces, NUL, empty) raise ValueError
        for bad_key in ("", "Bad Key", "Key:Injected", "Key\nClarify", "Key\rX", "Key\x00X"):
            with self.subTest(bad_key=bad_key):
                with self.assertRaises(ValueError):
                    _message("subj", {bad_key: "val"})

        # 3. End-to-end Repo.commit_state & Repo.record_answer cannot be tricked into forging Clarify/Synced-Main
        path = os.path.join(self.dir, "inject-repo")
        repo = Repo(path)
        repo.ensure_main()
        sha = repo.commit_state(
            "main",
            State([Claim("f.1", FINDING, "ok", "req.1")]),
            "step\n\nSynced-Main: 1234567890abcdef1234567890abcdef12345678",
            {"Request": "req.1\nClarify: target"},
        )
        stored_tr = _trailers(repo.message(sha))
        self.assertNotIn("Synced-Main", stored_tr)
        self.assertNotIn("Clarify", stored_tr)
        self.assertEqual(stored_tr["Request"], "req.1 Clarify: target")

        ans_sha = repo.record_answer("interim", "first\n\nAnswer: final", "main@1234567",
                                     {"Request": "req.1\nClarify: req/1"})
        ans_tr = _trailers(repo.message(ans_sha))
        self.assertEqual(ans_tr["Answer"], "interim")
        self.assertNotIn("Clarify", ans_tr)
        git(path, "fsck", "--strict")


class Cancel(Base):
    def conversation(self):
        path = os.path.join(self.dir, "conv")
        agent = Agent(path, lang="en")
        agent.submit(TRIP)
        agent.tick()
        return path

    def test_cancelling_starts_no_git(self):
        agent = Agent(self.conversation(), lang="en")
        [got], started = git_processes(lambda: agent.submit(STOP))
        self.assertEqual((got.relation, started), ("k4", []))
        self.assertEqual(agent.repo.branches(), ["answers", "cancelled/req/1", "main"])
        git(agent.repo.path, "fsck", "--strict", "--no-dangling")
        self.assertEqual(leftovers(agent.repo.path), [])

    def layouts(self, path):
        """The open request's ref loose, packed, and both (packed, then moved on as a loose file)."""
        out = {"loose": path}
        packed = os.path.join(self.dir, "packed")
        shutil.copytree(path, packed, symlinks=True)
        git(packed, "pack-refs", "--all")
        out["packed"] = packed
        both = os.path.join(self.dir, "both")
        shutil.copytree(packed, both, symlinks=True)
        repo = Repo(both)
        repo.commit_state("req/1", repo.read_state("req/1"), "req.1: one more step", {"Request": "req.1"})
        self.assertTrue(os.path.exists(os.path.join(both, ".git", "refs", "heads", "req", "1")))
        out["both"] = both
        return out

    def test_delete_matches_update_ref(self):
        for layout, path in self.layouts(self.conversation()).items():
            with self.subTest(layout=layout):
                by_git = path + "-git"
                shutil.copytree(path, by_git, symlinks=True)
                ours = Repo(path)
                _, started = git_processes(lambda: ours.close("req/1", "cancelled/req/1"))
                self.assertEqual(started, [])
                theirs = Repo(by_git)
                with mock.patch.object(Repo, "_delete_plain", return_value=False):
                    _, started = git_processes(lambda: theirs.close("req/1", "cancelled/req/1"))
                self.assertEqual(started, [["update-ref", "-d", "refs/heads/req/1"]])
                self.assertEqual(refs_view(path), refs_view(by_git))
                self.assertNotIn("refs/heads/req/1", refs_view(path)["for-each-ref"])
                for p in (path, by_git):
                    git(p, "fsck", "--strict", "--no-dangling")
                    self.assertEqual(leftovers(p), [])
                self.assertEqual(ours.branches(), ["answers", "cancelled/req/1", "main"])

    def test_a_cancelled_conversation_reopens_the_same(self):
        path = self.conversation()
        Agent(path, lang="en").submit(STOP)
        agent, started = git_processes(lambda: Agent(path, lang="en"))
        self.assertLessEqual(len(started), 1, started)
        self.assertEqual((agent.open_tasks(), agent.n), ([], 2))


class Locks(Base):
    def setUp(self):
        super().setUp()
        self.path = os.path.join(self.dir, "conv")
        agent = Agent(self.path, lang="en")
        agent.submit(TRIP)
        # git retries a held lock for core.packedRefsTimeout (1 s) and core.filesRefLockTimeout before it gives up
        # with the same error; the tests check that error, not the wait
        git(self.path, "config", "core.packedRefsTimeout", "0")
        git(self.path, "config", "core.filesRefLockTimeout", "0")

    def held(self, path, lock, pack):
        """close() while another process holds `lock`: the error, then what is left on disk."""
        if pack:
            git(path, "pack-refs", "--all")
        gitdir = os.path.join(path, ".git")
        repo = Repo(path)
        before = (repo.rev("req/1"), refs_view(path)["packed-refs"])
        foreign = os.path.join(gitdir, *lock.split("/"))
        os.makedirs(os.path.dirname(foreign), exist_ok=True)
        open(foreign, "w").close()
        with self.assertRaises(RuntimeError) as err:
            repo.close("req/1", "cancelled/req/1")
        self.assertTrue(os.path.exists(foreign), "someone else's lock was removed")
        self.assertEqual((repo.rev("req/1"), refs_view(path)["packed-refs"]), before)
        self.assertEqual(leftovers(path), [lock])
        os.unlink(foreign)
        return str(err.exception).replace(path, "<repo>")

    def test_a_held_lock_fails_as_git_does(self):
        for lock in ("refs/heads/req/1.lock", "packed-refs.lock"):
            for pack in (False, True):
                with self.subTest(lock=lock, packed=pack):
                    ours, theirs = os.path.join(self.dir, "ours"), os.path.join(self.dir, "theirs")
                    for p in (ours, theirs):
                        shutil.rmtree(p, ignore_errors=True)
                        shutil.copytree(self.path, p, symlinks=True)
                    got = self.held(ours, lock, pack)
                    with mock.patch.object(Repo, "_delete_plain", return_value=False):
                        want = self.held(theirs, lock, pack).replace(theirs, "<repo>")
                    self.assertEqual(got.replace(ours, "<repo>"), want)
                    self.assertIn("Unable to create", got)

    def test_a_lock_freed_lets_the_delete_through(self):
        foreign = os.path.join(self.path, ".git", "packed-refs.lock")
        open(foreign, "w").close()
        repo = Repo(self.path)
        with self.assertRaises(RuntimeError):
            repo.close("req/1", "cancelled/req/1")
        os.unlink(foreign)
        _, started = git_processes(lambda: repo.close("req/1", "cancelled/req/1"))
        self.assertEqual(started, [])
        self.assertEqual(repo.branches(), ["answers", "cancelled/req/1", "main"])
        self.assertEqual(leftovers(self.path), [])

    def test_created_dirs_cache_recovers_after_external_pruning(self):
        repo = Repo(self.path)
        # a folder is cached when it is made, and the ids of setUp's commits change with the clock: write a blob whose
        # objects/<xx> none of them made already
        objects = os.path.join(self.path, ".git", "objects")
        blobs = (b"cache-recovery-%d" % i for i in range(5000))
        data = next(b for b in blobs if not os.path.isdir(os.path.join(objects, hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()[:2])))
        sha1 = repo._write_object("blob", data)
        folder = os.path.join(objects, sha1[:2])
        self.assertIn(folder, repo._created_dirs)
        # remove an empty reflog subdir after caching it and verify _log_ref recreates it
        repo.branch("sub/branch", "main")
        log_dir = os.path.join(self.path, ".git", "logs", "refs", "heads", "sub")
        self.assertIn(log_dir, repo._created_dirs)
        shutil.rmtree(log_dir)
        repo._log_ref("sub/branch", "0" * 40, repo.rev("main"))
        self.assertTrue(os.path.isfile(os.path.join(log_dir, "branch")))
        git(self.path, "fsck", "--strict")


if __name__ == "__main__":
    unittest.main()
