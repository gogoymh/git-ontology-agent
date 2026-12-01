"""Reopening a conversation reads branch heads, history, merge bases and states without starting git: refs come
from the refs folder and packed-refs, loose objects are read by Python, and objects git packed (after `git gc`)
come from one shared `git cat-file --batch`. Every value must be the one git itself gives."""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.gitstore import Repo

_REAL_POPEN = subprocess.Popen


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


def conversation(path):
    """A conversation with a merged request, an open one, a cancelled one and answers."""
    a = Agent(path, lang="en")
    a.submit("What time is tomorrow's meeting?")
    a.submit("Can you plan my Busan business trip next week?")   # k3: req/2 next to req/1
    a.tick()
    a.tick()                                                    # req/1 merged, req/2 still open
    a.submit("Oh, keep the budget under 500,000 won")           # k1 on req/2
    b = Agent(os.path.join(path + "-cancel"), lang="en")
    b.submit("Plan my Busan business trip next week")
    b.tick()
    b.submit("The trip got cancelled, you can stop")
    return a


def _outcome(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except RuntimeError:
        return "fails"


def plain_git(path):
    """The same repository read only through git commands."""
    repo = Repo(path)
    repo._gitdir = None
    return repo


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-reads-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "conv")
        conversation(self.path)

    def assert_same_as_git(self, path):
        ours, theirs = Repo(path), plain_git(path)
        with ours.reading():
            for prefix in ("", "req/", "req", "cancelled/", "answers", "nothing/"):
                self.assertEqual(ours.branches(prefix), theirs.branches(prefix), prefix)
            heads = [b for b in ours.branches() if b != "answers"]  # answers shares no commit with main
            self.assertTrue(heads)
            merges = ours.merges("main")
            self.assertEqual(merges, theirs.merges("main"))
            pairs = [(p1, p2) for _, p1, p2 in merges] + [("main", b) for b in heads] + [(b, "main") for b in heads]
            for a, b in pairs:
                self.assertEqual(ours.merge_base(a, b), theirs.merge_base(a, b), (a, b))
                self.assertEqual(ours.is_ancestor(a, b), theirs.is_ancestor(a, b), (a, b))
            revs = ["answers", "main"] + [b for b in heads if b != "main"]
            revs += [f"{theirs.merge_base('main', b)}..refs/heads/{b}" for b in heads]
            revs += [f"{sha}^" for sha, _ in theirs.log("answers", n=3)]
            for rev in revs:
                for n in (1, 3, 500):
                    self.assertEqual(_outcome(ours.log, rev, n=n), _outcome(theirs.log, rev, n=n), (rev, n))
            shas = [sha for b in heads for sha, _ in theirs.log(b, n=500)]
            for ref in heads + shas:
                self.assertEqual(ours.read_state(ref).to_yaml(), theirs.read_state(ref).to_yaml(), ref)
            specs = [f"{sha}:{name}" for sha, _ in theirs.log("answers", n=500)
                     for name in ("answer.txt", "user.txt", "nothing.txt")]
            self.assertEqual(ours.read_blobs(specs), theirs.read_blobs(specs))
            self.assertEqual(ours.show("main", "policy.yaml"), theirs.show("main", "policy.yaml"))
        return ours

    def reopen(self, path):
        agent, started = git_processes(lambda: Agent(path, lang="en"))
        return agent, started


class SameAsGit(Case):
    def test_reads_match_git_commands(self):
        for path in (self.path, self.path + "-cancel"):
            with self.subTest(path=os.path.basename(path)):
                ours, _ = git_processes(lambda: self.assert_same_as_git(path))
                self.assertIsNone(ours._cat)

    def test_python_reads_start_no_git_on_loose_objects(self):
        repo = Repo(self.path)
        _, started = git_processes(lambda: (repo.branches(), repo.merges("main"), repo.log("answers", n=500),
                                            repo.merge_base("main", "req/2"), repo.read_state("req/2"),
                                            repo.is_ancestor("req/1", "main")))
        self.assertEqual(started, [])

    def test_missing_revisions_fail_like_git(self):
        repo = Repo(self.path)
        first = repo.log("answers", n=500)[-1][0]
        with self.assertRaises(RuntimeError):
            repo.log(f"{first}^")
        with self.assertRaises(RuntimeError):
            repo.log("req/99")
        self.assertEqual(repo.read_state("req/99").to_yaml(), Repo(self.path).read_state("nothing").to_yaml())
        self.assertIsNone(repo.resolve(f"{first}^"))
        self.assertEqual(repo.resolve("main"), repo.rev("main"))


class Reopen(Case):
    def test_reopening_starts_at_most_one_git_process(self):
        agent, started = self.reopen(self.path)
        self.assertLessEqual(len(started), 1, started)
        self.assertEqual([(t.branch, t.requests) for t in agent.open_tasks()], [("req/2", ["req.2", "req.3"])])
        self.assertEqual(agent.n, 3)
        history, started = git_processes(agent.history)
        self.assertLessEqual(len(started), 1, started)
        self.assertEqual([h["type"] for h in history][:2], ["user", "answer"])
        cancelled, started = self.reopen(self.path + "-cancel")
        self.assertLessEqual(len(started), 1, started)
        self.assertEqual((cancelled.open_tasks(), cancelled.n), ([], 2))


class Packed(Case):
    def pack(self, path):
        subprocess.run(["git", "-C", path, "gc", "-q", "--prune=now"], check=True, capture_output=True)
        subprocess.run(["git", "-C", path, "pack-refs", "--all"], check=True, capture_output=True)
        loose = [f for d in os.listdir(os.path.join(path, ".git", "objects")) if len(d) == 2
                 for f in os.listdir(os.path.join(path, ".git", "objects", d))]
        self.assertEqual(loose, [])
        self.assertEqual([f for _, _, files in os.walk(os.path.join(path, ".git", "refs", "heads")) for f in files], [])

    def test_packed_repository_reads_match_git(self):
        self.pack(self.path)
        self.assert_same_as_git(self.path)

    def test_reopening_a_packed_repository_starts_one_git_process(self):
        before = Agent(self.path, lang="en")
        expect = ([(t.branch, t.requests, t.title) for t in before.open_tasks()], before.n, before.clock,
                  before.history())
        self.pack(self.path)
        agent, started = self.reopen(self.path)
        self.assertEqual(started, [["cat-file", "--batch"]])
        self.assertIsNone(agent.repo._cat)
        self.assertEqual(([(t.branch, t.requests, t.title) for t in agent.open_tasks()], agent.n, agent.clock,
                          agent.history()), expect)
        self.assertEqual(agent.run()[-1].kind, "final")


if __name__ == "__main__":
    unittest.main()
