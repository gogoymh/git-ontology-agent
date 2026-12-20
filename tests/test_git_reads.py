"""Reopening a conversation reads branch heads, history, merge bases and states without starting git: refs come
from the refs folder and packed-refs, loose objects are read by Python, and objects git packed (after `git gc`)
are read from the .idx/.pack files by Python too. Only a pack Python does not read goes to one shared
`git cat-file --batch`. Every value must be the one git itself gives."""
import io
import os
import random
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa import packfile
from goa.gitstore import Repo, _batch_entry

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


_BUILT = []  # the folder conversation() was built in once for this module; each test gets a copy of it


def conversation_copy(path):
    """The conversations conversation() makes, built once for the module and copied byte for byte (refs, objects,
    reflogs) to `path` and `path`-cancel: every test reads the same history without making it again."""
    if not _BUILT:
        folder = tempfile.mkdtemp(prefix="goa-reads-fixture-")
        unittest.addModuleCleanup(shutil.rmtree, folder, True)
        conversation(os.path.join(folder, "conv"))
        _BUILT.append(folder)
    for suffix in ("", "-cancel"):
        shutil.copytree(os.path.join(_BUILT[0], "conv" + suffix), path + suffix, symlinks=True)


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-reads-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "conv")
        conversation_copy(self.path)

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

    def test_reopening_a_packed_repository_starts_no_git_process(self):
        before = Agent(self.path, lang="en")
        expect = ([(t.branch, t.requests, t.title) for t in before.open_tasks()], before.n, before.clock,
                  before.history())
        self.pack(self.path)
        agent, started = self.reopen(self.path)
        self.assertEqual(started, [])
        self.assertIsNone(agent.repo._cat)
        self.assertIsNone(agent.repo._packs)  # the packs are unmapped when reopening is done
        got, started = git_processes(lambda: ([(t.branch, t.requests, t.title) for t in agent.open_tasks()],
                                              agent.n, agent.clock, agent.history()))
        self.assertEqual(started, [])
        self.assertEqual(got, expect)
        self.assertEqual(agent.run()[-1].kind, "final")


_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t"}


def git(path, *args, **kw):
    return subprocess.run(["git", "-C", path, *args], check=True, capture_output=True, env=_ENV, **kw).stdout


def every_object(path):
    """{sha: (type, content)} of every object in the repository, as `git cat-file --batch` gives it."""
    shas = git(path, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
    stream = io.BytesIO(git(path, "cat-file", "--batch", input=b"\n".join(shas) + b"\n"))
    return {sha.decode(): _batch_entry(stream) for sha in shas}


def delta_kinds(path):
    """The entry types (1-4 whole, 6 OFS_DELTA, 7 REF_DELTA) stored in each pack."""
    kinds = []
    for idx in sorted(glob_packs(path)):
        pack = packfile._Pack(idx)
        try:
            shas = [pack.idx[pack._shas + i * 20:pack._shas + i * 20 + 20] for i in range(pack.count)]
            kinds.append({pack.entry(pack.find(sha))[0] for sha in shas})
        finally:
            pack.close()
    return kinds


def glob_packs(path):
    folder = os.path.join(path, ".git", "objects", "pack")
    return [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".idx")]


class PackShapes(unittest.TestCase):
    """Repositories whose packs hold OFS and REF deltas, several packs, and blobs over 64 KiB (delta copies of
    0x10000 bytes and multi-byte sizes): every object Python reads is the one git gives, and git never starts."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-packs-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def history(self, path, commits, seed):
        os.makedirs(path)
        git(path, "init", "-q", "-b", "main")
        rnd = random.Random(seed)
        big = bytearray(rnd.getrandbits(8) for _ in range(150_000))
        lines = ["line %d %s" % (i, "x" * (i % 37)) for i in range(400)]
        for n in range(commits):
            for _ in range(5):
                big[rnd.randrange(len(big))] = rnd.getrandbits(8)
            lines[rnd.randrange(len(lines))] = "changed %d" % n
            lines.insert(rnd.randrange(len(lines)), "added %d" % n)
            with open(os.path.join(path, "big.bin"), "wb") as f:
                f.write(big)
            with open(os.path.join(path, "notes.txt"), "w") as f:
                f.write("\n".join(lines) + "\n")
            os.makedirs(os.path.join(path, "dir"), exist_ok=True)
            with open(os.path.join(path, "dir", "f%d.txt" % (n % 3)), "w") as f:
                f.write("\n".join(lines[n:]) + "\n")
            git(path, "add", "-A")
            git(path, "commit", "-q", "-m", "commit %d\n\nbody %d" % (n, n))

    def assert_python_reads_like_git(self, path):
        expect = every_object(path)
        self.assertGreater(len(expect), 20)
        repo = Repo(path)
        loose = [d for d in os.listdir(os.path.join(path, ".git", "objects")) if len(d) == 2]
        self.assertEqual(loose, [])
        got, started = git_processes(lambda: self._read_all(repo, expect))
        self.assertEqual(started, [])
        self.assertIsNone(repo._cat)
        self.assertEqual(got, expect)
        return expect

    @staticmethod
    def _read_all(repo, shas):
        with repo.reading():
            return {sha: repo._object(sha) for sha in shas}

    def test_ofs_deltas(self):
        path = os.path.join(self.dir, "ofs")
        self.history(path, 12, 1)
        git(path, "repack", "-adfq", "--depth=50")
        self.assertIn(6, set().union(*delta_kinds(path)))
        self.assert_python_reads_like_git(path)

    def test_ref_deltas(self):
        path = os.path.join(self.dir, "ref")
        self.history(path, 12, 2)
        git(path, "-c", "repack.useDeltaBaseOffset=false", "repack", "-adfq")
        kinds = set().union(*delta_kinds(path))
        self.assertIn(7, kinds)
        self.assertNotIn(6, kinds)
        self.assert_python_reads_like_git(path)

    def test_several_packs(self):
        path = os.path.join(self.dir, "multi")
        self.history(path, 6, 3)
        git(path, "repack", "-adq")
        self.history_more(path, 6)
        self.assertEqual(len(glob_packs(path)), 2)
        self.assert_python_reads_like_git(path)

    def history_more(self, path, commits):
        with open(os.path.join(path, "big.bin"), "rb") as f:
            big = bytearray(f.read())
        for n in range(commits):
            big[n * 1000] ^= 0xFF
            with open(os.path.join(path, "big.bin"), "wb") as f:
                f.write(big)
            git(path, "commit", "-qam", "more %d" % n)
        git(path, "repack", "-dq")  # a second pack next to the first

    def test_new_pack_after_gc_is_found(self):
        path = os.path.join(self.dir, "regc")
        self.history(path, 4, 4)
        git(path, "repack", "-adq")
        repo = Repo(path)
        with repo.reading():
            head = repo.rev("main")
            repo._object(head)
            self.history_more(path, 2)
            git(path, "repack", "-adq")  # the pack mapped above is gone, a new one holds everything
            self.assertEqual(repo.rev("main"), head)  # the block keeps the refs it read once (GOA-97)
            moved = git(path, "rev-parse", "refs/heads/main").decode().strip()
            got, started = git_processes(lambda: repo._object(moved))
        self.assertEqual(started, [])
        self.assertEqual(repo.rev("main"), moved)  # outside the block the ref is read from the disk again
        self.assertNotEqual(moved, head)
        self.assertEqual(got, every_object(path)[moved])

    def test_branches_and_status_info_reuse_reading_context(self):
        import time
        from goa.ontology import DECISION, FINDING, REQUEST, Claim, State

        path = os.path.join(self.dir, "packed120")
        agent = Agent(path, llm="offline", decision="local", lang="en")
        agent.repo.commit_state("main", State([
            Claim("req.0", REQUEST, "seed", "req.0"),
            Claim("d.seed", DECISION, "v0", "req.0"),
        ]), "seed main", {"Request": "req.0"})
        for i in range(1, 121):
            st = State([
                Claim(f"req.{i}", REQUEST, f"task {i}", f"req.{i}"),
                Claim(f"f.{i}", FINDING, f"val {i}", f"req.{i}"),
            ])
            agent.repo.commit_state(f"cancelled/req/{i}", st, f"req.{i}: cancel", {"Request": f"req.{i}"})
        agent.repo.branch("req/121", "main")
        agent.repo.commit_state("req/121", State([
            Claim("req.121", REQUEST, "open task", "req.121"),
            Claim("d.open", DECISION, "v121", "req.121"),
        ]), "req.121: open (open task)", {"Request": "req.121", "Branch": "req/121"})

        git(path, "gc", "-q", "--prune=now")
        git(path, "pack-refs", "--all")

        reopened = Agent(path, llm="offline", decision="local", lang="en")

        orig_pack_init = packfile._Pack.__init__
        pack_opens = []

        def tracked_pack_init(pack_self, idx_path):
            pack_opens.append(idx_path)
            return orig_pack_init(pack_self, idx_path)

        def measure_calls():
            best_cpu_ms = 1e9
            b_info = None
            for idx in range(3):
                reopened.repo._commits.clear()
                reopened.repo._states.clear()
                if idx == 0:
                    pack_opens.clear()
                    with mock.patch.object(packfile._Pack, "__init__", tracked_pack_init):
                        t0 = time.process_time()
                        b_info = reopened.branches_info()
                        best_cpu_ms = min(best_cpu_ms, (time.process_time() - t0) * 1000)
                    first_opens = len(pack_opens)
                else:
                    t0 = time.process_time()
                    b_info = reopened.branches_info()
                    best_cpu_ms = min(best_cpu_ms, (time.process_time() - t0) * 1000)
            s_info = reopened.status_info()
            d_open = reopened.diff_ref("req/121")
            d_main = reopened.diff_ref("main")
            return best_cpu_ms, first_opens, b_info, s_info, d_open, d_main

        (dt_ms, first_opens, b_info, s_info, d_open, d_main), started = git_processes(measure_calls)
        self.assertEqual(started, [], f"expected 0 git subprocesses, got {started}")
        self.assertEqual(first_opens, 1, f"expected 1 pack open in reading() block, got {first_opens}")
        self.assertEqual(len(b_info["cancelled"]), 120)
        self.assertEqual([o["branch"] for o in b_info["open"]], ["req/121"])
        self.assertEqual(len(s_info["cancelled"]), 120)
        self.assertEqual(d_open["ref"], "req/121")
        self.assertTrue(any(c["id"] == "d.open" for c in d_open["added"]))
        self.assertEqual(d_main["ref"], "main")
        self.assertTrue(any(c["id"] == "d.seed" for c in d_main["added"]))
        self.assertLessEqual(dt_ms, 50.0, f"120 packed branches_info() took {dt_ms:.2f} ms (> 50 ms)")


class Fallback(Case):
    """A pack Python does not read (an index version 1, or any read that fails) is handed to git."""

    def setUp(self):
        super().setUp()
        if len(_BUILT) < 2:  # gc once for the module: every Fallback test starts from the same packed copy
            packed = os.path.join(_BUILT[0], "packed")
            shutil.copytree(self.path, packed, symlinks=True)
            Packed.pack(self, packed)
            _BUILT.append(packed)
        shutil.rmtree(self.path)
        shutil.copytree(_BUILT[1], self.path, symlinks=True)

    def test_index_version_1_goes_to_git(self):
        for idx in glob_packs(self.path):
            os.chmod(idx, 0o644)
            v1 = os.path.join(self.dir, "v1.idx")
            git(self.path, "index-pack", "--index-version=1", "-o", v1, idx[:-4] + ".pack")
            os.replace(v1, idx)
            with open(idx, "rb") as f:
                self.assertNotEqual(f.read(4), b"\377tOc")
        ours, started = git_processes(lambda: self.assert_same_as_git(self.path))
        self.assertIn(["cat-file", "--batch"], started)
        self.assertIsNone(ours._cat)
        agent, started = self.reopen(self.path)
        self.assertEqual(started, [["cat-file", "--batch"]])
        self.assertEqual([(t.branch, t.requests) for t in agent.open_tasks()], [("req/2", ["req.2", "req.3"])])

    def test_failing_pack_read_goes_to_git(self):
        expect = every_object(self.path)
        boom = mock.patch.object(packfile._Pack, "inflate", side_effect=packfile.PackError("broken"))
        with boom:
            repo = Repo(self.path)
            got, started = git_processes(lambda: PackShapes._read_all(repo, expect))
            self.assertEqual(started, [["cat-file", "--batch"]])
            self.assertEqual(got, expect)
            agent, started = self.reopen(self.path)
            self.assertEqual(started, [["cat-file", "--batch"]])
            self.assertEqual(agent.n, 3)

    def test_corrupt_object_data_goes_to_git(self):
        expect = every_object(self.path)
        real = packfile._Pack.inflate
        zeros = lambda pack, pos, size: b"\0" * size if size else real(pack, pos, size)
        with mock.patch.object(packfile._Pack, "inflate", zeros):
            repo = Repo(self.path)
            got, started = git_processes(lambda: PackShapes._read_all(repo, expect))
        self.assertEqual(started, [["cat-file", "--batch"]])  # every read fails its hash check
        self.assertEqual(got, expect)


if __name__ == "__main__":
    unittest.main()
