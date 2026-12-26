"""A long conversation's loose objects are bundled into a pack by Python (goa/packfile.py: pack_loose), with no
`git gc`. git must take the pack and its index for its own (`git verify-pack`, `git index-pack`, `git fsck`),
and every object must read the same before and after (`git cat-file`)."""
import glob
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
import zlib
from unittest import mock

from goa import packfile
from goa.agent import Agent
from goa.gitstore import Repo
from tests.test_git_reads import delta_kinds, every_object, git, git_processes, plain_git

QUESTIONS = ("What time is tomorrow's meeting?", "Can you plan my Busan business trip next week?")
_LONG = {}


def talk(path, turns, open_one=False):
    """`turns` finished requests in the conversation at `path` (and one more still open), every object loose."""
    with mock.patch.object(packfile, "LOOSE_LIMIT", 0):
        agent = Agent(path, lang="en")
        for i in range(turns):
            agent.submit(QUESTIONS[i % 2])
            agent.run()
        if open_one:
            agent.submit(QUESTIONS[1])
            agent.tick()
    return agent


def snapshot(agent):
    """What a user sees of a conversation: its open requests, the request counter and the history."""
    return [[[t.branch, t.requests, t.title] for t in agent.open_tasks()], agent.n, agent.history()]


def loose(path):
    objects = os.path.join(path, ".git", "objects")
    return sorted(d + f for d in os.listdir(objects) if len(d) == 2 for f in os.listdir(os.path.join(objects, d)))


def indexes(path):
    return sorted(glob.glob(os.path.join(path, ".git", "objects", "pack", "*.idx")))


def packed(path):
    """The shas each pack holds, read from its index, smallest pack first."""
    shas = []
    for idx in indexes(path):
        pack = packfile._Pack(idx)
        shas.append([pack.idx[pack._shas + i * 20:pack._shas + i * 20 + 20].hex() for i in range(pack.count)])
        pack.close()
    return sorted(shas, key=len)


def packs(path):
    """How many objects each pack holds, smallest first."""
    return [len(shas) for shas in packed(path)]


def blobs(repo, first, n):
    """`n` loose blobs with fixed content: their shas, and the folders they land in, are the same on every run."""
    return [repo._write_object("blob", b"object %d\n" % i) for i in range(first, first + n)]


def fsck(path):
    res = subprocess.run(["git", "-C", path, "fsck", "--full", "--strict"], capture_output=True, text=True,
                         env={**os.environ, "LC_ALL": "C"})
    out = res.stdout + res.stderr
    return res.returncode == 0 and not any(word in out for word in ("missing", "error", "corrupt", "fatal")), out


def setUpModule():
    _LONG["dir"] = tempfile.mkdtemp(prefix="goa-pack-long-")
    _LONG["short"] = os.path.join(_LONG["dir"], "short")
    talk(_LONG["short"], 2, open_one=True)
    _LONG["path"] = os.path.join(_LONG["dir"], "conv")
    shutil.copytree(_LONG["short"], _LONG["path"])
    # Keep merged and open requests, then cross the real packing threshold with unique blobs.
    blobs(Repo(_LONG["path"]), 0, packfile.LOOSE_LIMIT + 1 - len(loose(_LONG["path"])))


def tearDownModule():
    shutil.rmtree(_LONG["dir"], ignore_errors=True)


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-pack-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def long(self):
        """A conversation with more loose objects than the limit and one request still open."""
        path = os.path.join(self.dir, "long")
        shutil.copytree(_LONG["path"], path)
        self.assertGreater(len(loose(path)), packfile.LOOSE_LIMIT)
        return path

    def fixed(self, n):
        """A repository of `n` fixed loose blobs: (repo, path, git directory, shas)."""
        path = os.path.join(self.dir, "fixed")
        repo = Repo(path)
        return repo, path, os.path.join(path, ".git"), blobs(repo, 0, n)

    def assert_fsck(self, path):
        ok, out = fsck(path)
        self.assertTrue(ok, out)


class Threshold(Case):
    """Over 256 loose objects a conversation is packed when it is opened; at 256 or under nothing moves."""

    def test_opening_a_long_conversation_packs_every_loose_object(self):
        self.assertEqual(packfile.LOOSE_LIMIT, 256)
        path = self.long()
        before = loose(path)
        Agent(path, lang="en")
        self.assertEqual(loose(path), [])
        objects = os.path.join(path, ".git", "objects")
        self.assertEqual(sorted(os.listdir(objects)), ["info", "pack"])  # the emptied fan-out folders are gone
        self.assertEqual([os.path.splitext(f)[1] for f in sorted(os.listdir(os.path.join(objects, "pack")))],
                         [".idx", ".pack"])
        self.assertEqual(packs(path), [len(before)])
        counts = dict(line.split(": ") for line in git(path, "count-objects", "-v").decode().splitlines())
        self.assertEqual([counts[k] for k in ("count", "in-pack", "packs", "garbage")],
                         ["0", str(len(before)), "1", "0"])

    def test_a_short_conversation_stays_loose(self):
        path = os.path.join(self.dir, "short")
        talk(path, 5)
        before = loose(path)
        self.assertTrue(0 < len(before) <= packfile.LOOSE_LIMIT, len(before))
        _, started = git_processes(lambda: Agent(path, lang="en"))
        self.assertEqual((loose(path), packs(path), started), (before, [], []))

    def test_exactly_the_limit_stays_and_one_more_packs(self):
        repo, path, _, _ = self.fixed(256)
        self.assertEqual(Repo(path).pack_loose(opening=True), 0)
        self.assertEqual((len(loose(path)), packs(path)), (256, []))
        blobs(repo, 256, 1)
        self.assertEqual(Repo(path).pack_loose(opening=True), 257)
        self.assertEqual((loose(path), packs(path)), ([], [257]))

    def test_a_running_agent_packs_what_it_wrote_itself(self):
        path = os.path.join(self.dir, "running")
        with mock.patch.object(packfile, "LOOSE_LIMIT", 60):
            agent = Agent(path, lang="en")
            for i in range(8):
                agent.submit(QUESTIONS[i % 2])
                agent.run()
            self.assertTrue(packs(path))
            # an object written again after it was packed (policy.yaml in every commit) is loose once more
            self.assertEqual(set(loose(path)).union(*packed(path)), set(every_object(path)))
            self.assertLess(len(loose(path)), 2 * 60)
            self.assertEqual(snapshot(Agent(path, lang="en")), snapshot(agent))
        self.assert_fsck(path)

    def test_only_opening_looks_at_the_disk(self):
        repo, path, _, _ = self.fixed(300)
        self.assertEqual(Repo(path).pack_loose(), 0)  # this process wrote none of them
        self.assertEqual(repo.pack_loose(), 300)      # this one wrote them all
        with mock.patch.object(packfile, "LOOSE_LIMIT", 0):
            blobs(repo, 300, 5)
            self.assertEqual(Repo(path).pack_loose(opening=True), 0)  # 0 never packs
        self.assertEqual(len(loose(path)), 5)


class GitAccepts(Case):
    """git takes the pack and the index Python wrote for its own."""

    def conversation(self):
        path = os.path.join(self.dir, "conv")
        shutil.copytree(_LONG["short"], path)
        return path

    def packed(self):
        path = self.conversation()
        self.listed = git(path, "cat-file", "--batch-all-objects", "--batch-check").decode().splitlines()
        self.assertEqual(packfile.pack_loose(os.path.join(path, ".git"), 0), len(self.listed))
        (idx,) = indexes(path)
        return path, idx

    def assert_index_pack_writes_the_same(self, path, idx):
        copy = os.path.join(self.dir, "copy-%d.pack" % len(os.listdir(self.dir)))
        shutil.copy(idx[:-4] + ".pack", copy)
        checksum = git(path, "index-pack", "-o", copy[:-5] + ".idx", copy).decode().strip()
        self.assertEqual(os.path.basename(idx), "pack-%s.idx" % checksum)
        with open(idx, "rb") as ours, open(copy[:-5] + ".idx", "rb") as theirs:
            self.assertEqual(ours.read(), theirs.read())

    def test_verify_pack_passes_and_lists_every_object(self):
        path, idx = self.packed()
        out = git(path, "verify-pack", "-v", idx).decode().splitlines()
        rows = [line.split() for line in out if len(line) > 40 and line[40] == " "]
        self.assertEqual(sorted(" ".join(row[:2]) for row in rows), sorted(x.rpartition(" ")[0] for x in self.listed))  # sha, type
        whole = [row for row in rows if len(row) == 5]
        self.assertTrue({" ".join(row[:3]) for row in whole} <= set(self.listed))   # with the size it has
        self.assertTrue(all(row[1] == "blob" for row in rows if len(row) != 5), "only versions of a file are deltas")
        self.assertIn("non delta: %d objects" % len(whole), out)
        self.assertTrue(out[-1].endswith(".pack: ok"), out[-1])

    def test_index_is_byte_for_byte_what_git_index_pack_writes(self):
        path, idx = self.packed()
        self.assert_index_pack_writes_the_same(path, idx)

    def test_pack_is_named_after_its_checksum_and_read_only(self):
        path, idx = self.packed()
        pack = idx[:-4] + ".pack"
        with open(pack, "rb") as f:
            data = f.read()
        self.assertEqual(data[:12], b"PACK\0\0\0\2" + len(self.listed).to_bytes(4, "big"))
        self.assertEqual(hashlib.sha1(data[:-20]).digest(), data[-20:])
        self.assertEqual(os.path.basename(pack), "pack-%s.pack" % data[-20:].hex())
        for name in (pack, idx):
            self.assertEqual(stat.S_IMODE(os.stat(name).st_mode), 0o444)
        self.assertEqual(sorted(os.listdir(os.path.dirname(pack))), [os.path.basename(idx), os.path.basename(pack)])
        self.assertFalse(os.path.exists(os.path.join(path, ".git", "gc.pid")))

    def test_every_kind_and_size_of_object(self):
        path = os.path.join(self.dir, "kinds")
        repo = talk(path, 1).repo
        for size in (0, 1, 15, 16, 2047, 2048, 70000, 300000):  # the size header grows a byte at 16 and at 2048
            repo._write_object("blob", (b"%d bytes of content\n" % size * (size // 10 + 1))[:size])
        git(path, "tag", "-a", "v1", "-m", "a tag object", repo.rev("main"))
        before = every_object(path)
        self.assertEqual({kind for kind, _ in before.values()}, {"commit", "tree", "blob", "tag"})
        self.assertEqual(packfile.pack_loose(os.path.join(path, ".git"), 0), len(before))
        (idx,) = indexes(path)
        git(path, "verify-pack", idx)
        self.assert_index_pack_writes_the_same(path, idx)
        self.assertEqual((loose(path), every_object(path)), ([], before))
        self.assert_fsck(path)

    def test_git_gc_holds_off_while_python_holds_gc_pid(self):
        path = self.conversation()
        lock = packfile._gc_lock(os.path.join(path, ".git"))
        self.assertIsNone(packfile._gc_lock(os.path.join(path, ".git")))  # a second Python packer holds off too
        res = subprocess.run(["git", "-C", path, "gc", "-q"], capture_output=True, text=True,
                             env={**os.environ, "LC_ALL": "C"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("already running", res.stderr)
        os.unlink(lock)
        git(path, "gc", "-q")


class SameObjects(Case):
    """Nothing a conversation holds changes when it is packed."""

    def test_git_cat_file_gives_every_object_as_before(self):
        path = self.long()
        before, refs = every_object(path), git(path, "for-each-ref")
        Agent(path, lang="en")
        self.assertEqual(loose(path), [])
        self.assertEqual(every_object(path), before)
        self.assertEqual(git(path, "for-each-ref"), refs)

    def test_git_fsck_passes(self):
        path = self.long()
        Agent(path, lang="en")
        self.assertEqual(loose(path), [])
        self.assert_fsck(path)

    def test_python_reads_what_git_reads_and_starts_no_git(self):
        path = self.long()
        Agent(path, lang="en")
        ours, theirs = Repo(path), plain_git(path)

        def read(repo):  # what Python reads itself: git still orders the log of a merged history
            with repo.reading():
                heads = [b for b in repo.branches() if b != "answers"]
                answers = repo.log("answers", n=500)
                return (heads, repo.merges("main"), answers, [repo.read_state(b).to_yaml() for b in heads],
                        [repo.merge_base("main", b) for b in heads], repo.show("main", "policy.yaml"),
                        repo.read_blobs(["%s:%s" % (sha, name) for sha, _ in answers
                                         for name in ("answer.txt", "user.txt")]))
        got, started = git_processes(lambda: read(ours))
        self.assertEqual(started, [])
        self.assertEqual(got, read(theirs))

    def test_conversation_reads_the_same_and_goes_on(self):
        path = self.long()
        with mock.patch.object(packfile, "LOOSE_LIMIT", 0):
            expect = snapshot(Agent(path, lang="en"))
            self.assertTrue(loose(path))
        agent = Agent(path, lang="en")
        self.assertEqual((loose(path), snapshot(agent)), ([], expect))
        self.assertEqual(agent.run()[-1].kind, "final")  # the request left open is finished on top of the pack
        agent.submit(QUESTIONS[0])
        agent.run()
        self.assertEqual(snapshot(Agent(path, lang="en")), snapshot(agent))
        self.assert_fsck(path)

    def test_git_gc_afterwards_keeps_the_conversation(self):
        path = self.long()
        expect = snapshot(Agent(path, lang="en"))
        git(path, "gc", "-q", "--prune=now")
        self.assertEqual(snapshot(Agent(path, lang="en")), expect)
        self.assert_fsck(path)


class Folding(Case):
    """Packing again folds small earlier packs into the new one, so the packs do not pile up instead."""

    def test_small_earlier_packs_fold_into_the_new_one(self):
        path = os.path.join(self.dir, "fold")
        repo, gitdir, at = Repo(path), os.path.join(path, ".git"), 0
        # a pack is folded when it holds under twice the objects being packed (the new ones and those folded so far)
        for add, expect in ((40, [40]), (30, [70]), (10, [10, 70]), (10, [20, 70]), (40, [130])):
            blobs(repo, at, add)
            at += add
            self.assertEqual(packfile.pack_loose(gitdir, 0), add)
            self.assertEqual((loose(path), packs(path)), ([], expect))
            for idx in indexes(path):
                git(path, "verify-pack", idx)
        self.assertEqual(sorted(every_object(path).values()), sorted(("blob", b"object %d\n" % i) for i in range(130)))
        self.assert_fsck(path)

    def test_packs_git_made_with_deltas_or_keep_stay(self):
        repo, path, gitdir, kept = self.fixed(5)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 5)
        open(indexes(path)[0][:-4] + ".keep", "w").close()
        lines = ["line %d of a text that grows" % i for i in range(300)]
        similar = [repo._write_object("blob", "\n".join(lines[:200 + i]).encode()) for i in range(12)]
        git(path, "pack-objects", "-q", os.path.join(gitdir, "objects", "pack", "pack"),
            input="\n".join(similar).encode() + b"\n")
        git(path, "prune-packed")
        self.assertTrue({6, 7} & set().union(*delta_kinds(path)))
        before = every_object(path)
        blobs(repo, 100, 50)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 50)
        self.assertEqual(packs(path), [5, 12, 50])
        self.assertEqual({sha: got for sha, got in every_object(path).items() if sha in before}, before)

    def test_loose_object_a_pack_already_holds_is_only_removed(self):
        repo, path, gitdir, first = self.fixed(20)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 20)
        self.assertEqual(blobs(repo, 0, 23)[:20], first)  # written loose again, and three new ones
        self.assertEqual(len(loose(path)), 23)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 23)
        self.assertEqual((loose(path), packs(path)), ([], [3, 20]))
        blobs(repo, 0, 23)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 23)  # nothing new: no pack is written
        self.assertEqual((loose(path), packs(path)), ([], [3, 20]))

    def test_packs_a_multi_pack_index_names_stay(self):
        repo, path, gitdir, _ = self.fixed(20)
        packfile.pack_loose(gitdir, 0)
        git(path, "multi-pack-index", "write")
        blobs(repo, 20, 30)
        self.assertEqual(packfile.pack_loose(gitdir, 0), 30)
        self.assertEqual(packs(path), [20, 30])
        git(path, "multi-pack-index", "verify")
        self.assertEqual(len(every_object(path)), 50)


class Safety(Case):
    """Packing only saves files and time: whatever goes wrong, every object is still there."""

    def setUp(self):
        super().setUp()
        self.repo, self.path, self.gitdir, self.shas = self.fixed(30)
        limit = mock.patch.object(packfile, "LOOSE_LIMIT", 10)
        limit.start()
        self.addCleanup(limit.stop)

    def assert_untouched(self):
        self.assertEqual(loose(self.path), sorted(self.shas))
        self.assertEqual(os.listdir(os.path.join(self.gitdir, "objects", "pack")), [])
        self.assertFalse(os.path.exists(os.path.join(self.gitdir, "gc.pid")))

    def test_failure_while_writing_leaves_every_object_loose(self):
        with mock.patch.object(packfile.os, "replace", side_effect=OSError("disk full")), \
                self.assertLogs("goa.git", "WARNING"):
            self.assertEqual(self.repo.pack_loose(opening=True), 0)
        self.assert_untouched()

    def test_pack_that_does_not_read_back_is_removed(self):
        with mock.patch.object(packfile._Pack, "inflate", lambda pack, pos, size: b"\0" * size), \
                self.assertLogs("goa.git", "WARNING"):
            self.assertEqual(self.repo.pack_loose(opening=True), 0)
        self.assert_untouched()

    def test_file_that_is_not_the_object_it_is_named_after_is_left_alone(self):
        wrong, junk = "ab" + "c" * 38, "cd" + "e" * 38
        for sha, data in ((wrong, zlib.compress(b"blob 5\0hello")), (junk, b"not zlib")):
            os.makedirs(os.path.join(self.gitdir, "objects", sha[:2]), exist_ok=True)
            with open(os.path.join(self.gitdir, "objects", sha[:2], sha[2:]), "wb") as f:
                f.write(data)
        with self.assertLogs("goa.pack", "WARNING"):
            self.assertEqual(self.repo.pack_loose(opening=True), 30)
        self.assertEqual((loose(self.path), packs(self.path)), (sorted([wrong, junk]), [30]))

    def test_gc_pid_someone_holds_keeps_objects_loose_until_it_is_stale(self):
        pid = os.path.join(self.gitdir, "gc.pid")
        with open(pid, "w") as f:
            f.write("1 elsewhere")
        self.assertEqual(self.repo.pack_loose(opening=True), 0)
        self.assertEqual(loose(self.path), sorted(self.shas))
        self.assertTrue(os.path.exists(pid))
        old = time.time() - 13 * 3600
        os.utime(pid, (old, old))
        self.assertEqual(self.repo.pack_loose(opening=True), 30)
        self.assertFalse(os.path.exists(pid))

    def test_object_written_while_packing_stays_loose(self):
        folders = {sha[:2] for sha in self.shas}
        late = next(b"late %d\n" % i for i in range(10000)
                    if hashlib.sha1(b"blob %d\0late %d\n" % (len(b"late %d\n" % i), i)).hexdigest()[:2] in folders)
        real, wrote = packfile.write_pack, []

        def meanwhile(*args):
            wrote.append(Repo(self.path)._write_object("blob", late))  # into a folder that is being emptied
            return real(*args)
        with mock.patch.object(packfile, "write_pack", meanwhile):
            self.assertEqual(self.repo.pack_loose(opening=True), 30)
        self.assertEqual((loose(self.path), packs(self.path)), (wrote, [30]))
        self.assertEqual(every_object(self.path)[wrote[0]], ("blob", late))

    def test_repository_git_must_handle_is_not_packed(self):
        self.repo._gitdir = None
        self.assertEqual(self.repo.pack_loose(opening=True), 0)
        self.assertEqual(loose(self.path), sorted(self.shas))

    def test_reader_with_packs_mapped_finds_objects_packed_meanwhile(self):
        self.assertEqual(packfile.pack_loose(self.gitdir, 0), 30)
        late = blobs(self.repo, 30, 40)
        reader = Repo(self.path)

        def read():
            with reader.reading():
                got = [reader._object(self.shas[0])]  # maps the first pack
                self.assertEqual(packfile.pack_loose(self.gitdir, 0), 40)  # folds it into a new one, removes it
                return got + [reader._object(sha) for sha in self.shas + late]
        got, started = git_processes(read)
        self.assertEqual(started, [])
        self.assertEqual(packs(self.path), [70])
        self.assertEqual(got[1:], [("blob", b"object %d\n" % i) for i in range(70)])


if __name__ == "__main__":
    unittest.main()
