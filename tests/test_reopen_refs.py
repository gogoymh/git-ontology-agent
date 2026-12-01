"""Reopening reads the refs folder and packed-refs once and reuses the branch names and shas it found, and asks
the mapped packs for an object before trying a loose file (GOA-97). What a reopened conversation shows is what
reading ref by ref and loose file first showed, and a ref written inside a reading() block is seen at once."""
import contextlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from goa import gitstore, packfile
from goa.agent import Agent
from goa.gitstore import Repo
from goa.ontology import State

TRIP = "Plan my Busan business trip next week"
MEETING = "What time is tomorrow's meeting?"
PREFIXES = ("", "req/", "req", "cancelled/", "cancelled/req/", "main", "answers", "re", "nope/")
_made = {}


def setUpModule():
    root = tempfile.mkdtemp(prefix="goa-reopen-refs-")
    _made["root"] = root
    path = os.path.join(root, "conv")
    agent = Agent(path, lang="en")
    for text in (TRIP, MEETING, TRIP):  # merged
        agent.submit(text)
        agent.run()
    agent.submit(TRIP)
    agent.tick()
    agent.submit("Stop it")  # cancelled: moved to cancelled/req/<n>
    agent.submit(TRIP)
    agent.tick()
    agent.tick()  # open
    _made["path"] = path


def tearDownModule():
    shutil.rmtree(_made.pop("root"), ignore_errors=True)


def git(path, *args):
    res = subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 else None


def as_before():
    """Read as before GOA-97: every ref lookup opens that ref's file, and an object is tried as a loose file
    before the packs are asked."""
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(Repo, "_heads", lambda self: None))
    stack.enter_context(mock.patch.object(
        Repo, "_object", lambda self, sha: self._loose(sha) or self._from_pack(sha) or self._packed(sha)))
    return stack


def snapshot(agent):
    return json.loads(json.dumps([[[t.branch, t.status, t.requests, t.title] for t in agent.tasks], agent.n,
                                  agent.clock, agent.history()]))


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-reopen-refs-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "conv")
        shutil.copytree(_made["path"], self.path)

    def pack_refs(self):
        self.assertIsNotNone(git(self.path, "pack-refs", "--all"))
        self.assertFalse([f for _, _, files in os.walk(os.path.join(self.path, ".git", "refs", "heads")) for f in files])

    def one_more_turn(self):
        agent = Agent(self.path, lang="en")
        agent.run()
        agent.submit(MEETING)
        agent.run()
        agent.submit(TRIP)
        agent.tick()


class SameAsBefore(Case):
    """The conversation a reopen shows, and every branch and sha, with loose refs, packed refs and both."""

    def same(self):
        with as_before():
            before = snapshot(Agent(self.path, lang="en"))
        after = snapshot(Agent(self.path, lang="en"))
        self.assertEqual(after, before)
        self.assertEqual(len([t for t in after[0] if t[1] == "open"]), 1)
        self.assertGreater(len(after[3]), 4)
        repo = Repo(self.path)
        names = git(self.path, "for-each-ref", "--format=%(refname:short)", "refs/heads/").splitlines()
        with repo.reading():
            for prefix in PREFIXES:
                want = git(self.path, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}").splitlines()
                self.assertEqual(repo.branches(prefix), sorted(want), prefix)
            for name in names:
                self.assertEqual(repo.rev(name), git(self.path, "rev-parse", f"refs/heads/{name}"), name)
            self.assertIsNone(repo.rev("req/999"))
            self.assertEqual(repo.merged_into("main", [n for n in names if n.startswith("req/")]),
                             {n for n in names if n.startswith("req/") and repo.is_ancestor(n, "main")})
        with as_before():
            for prefix in PREFIXES:
                self.assertEqual(Repo(self.path).branches(prefix), repo.branches(prefix), prefix)
        return after

    def test_loose_refs(self):
        self.assertTrue(self.same()[0])
        self.assertFalse(os.path.exists(os.path.join(self.path, ".git", "packed-refs")))

    def test_refs_packed_by_git(self):
        loose = self.same()
        self.pack_refs()
        self.assertEqual(self.same(), loose)

    def test_packed_and_loose_refs_mixed(self):
        self.pack_refs()
        self.one_more_turn()  # main, answers and the new requests are loose files over packed-refs
        self.assertTrue(os.path.exists(os.path.join(self.path, ".git", "refs", "heads", "main")))
        self.same()

    def test_packed_objects(self):
        loose = self.same()
        with mock.patch.object(packfile, "LOOSE_LIMIT", 1):
            Agent(self.path, lang="en")  # packs every loose object
        self.assertTrue(os.listdir(os.path.join(self.path, ".git", "objects", "pack")))
        self.assertEqual(self.same(), loose)
        self.one_more_turn()  # new loose objects next to the pack
        self.same()

    def test_reopening_reads_the_refs_once(self):
        scans, real = [], gitstore._scan_heads
        with mock.patch.object(gitstore, "_scan_heads", lambda gitdir: scans.append(gitdir) or real(gitdir)):
            agent = Agent(self.path, lang="en")
        self.assertEqual(len(scans), 1)
        self.assertIsNone(agent.repo._refs)  # nothing is kept past the block
        self.assertEqual(agent.repo._depth, 0)

    def test_packed_objects_are_not_tried_as_loose_files(self):
        with mock.patch.object(packfile, "LOOSE_LIMIT", 1):
            Agent(self.path, lang="en")  # packs every loose object
        missed, real = [], Repo._loose

        def loose(repo, sha):
            got = real(repo, sha)
            if got is None:
                missed.append(sha)
            return got

        with mock.patch.object(Repo, "_loose", loose):
            Agent(self.path, lang="en")
            self.assertEqual(missed, [])
            with as_before():
                Agent(self.path, lang="en")
            self.assertTrue(missed)  # before, every packed object was first looked for as a loose file

    def test_odd_files_in_the_refs_folder(self):
        heads = os.path.join(self.path, ".git", "refs", "heads")
        self.assertIsNotNone(git(self.path, "symbolic-ref", "refs/heads/alias", "refs/heads/main"))
        for name, text in (("broken", "not a sha\n"), ("empty", ""), ("main.lock", "0" * 40 + "\n")):
            with open(os.path.join(heads, name), "w", encoding="ascii") as f:
                f.write(text)
        repo = Repo(self.path)

        def seen():
            return ([repo.branches(p) for p in PREFIXES],
                    {n: repo.rev(n) for n in ("alias", "broken", "empty", "main.lock", "req", "main/x", "Main ", "main")},
                    {n: repo._read_ref(n) for n in ("alias", "broken", "empty", "main.lock", "main/x", "../x", "main")})

        outside = seen()
        with repo.reading():
            inside = seen()
        self.assertEqual(inside, outside)
        self.assertIn("alias", outside[0][0])
        self.assertNotIn("broken", outside[0][0])
        self.assertEqual(outside[1]["alias"], outside[1]["main"])
        self.assertEqual(outside[2]["alias"], "")  # git resolves a symbolic ref
        self.assertEqual(outside[2]["broken"], "")
        self.assertIsNone(outside[1]["broken"])
        self.pack_refs_keeping(heads)
        with repo.reading():
            self.assertEqual(seen(), outside)  # the same branches once git packed them

    def pack_refs_keeping(self, heads):
        for name in ("broken", "empty", "main.lock"):
            os.unlink(os.path.join(heads, name))
        self.assertIsNotNone(git(self.path, "pack-refs", "--all"))
        for name, text in (("broken", "not a sha\n"), ("empty", ""), ("main.lock", "0" * 40 + "\n")):
            with open(os.path.join(heads, name), "w", encoding="ascii") as f:
                f.write(text)

    def test_unreadable_packed_refs_falls_back_to_one_ref_at_a_time(self):
        self.pack_refs()
        self.one_more_turn()
        repo = Repo(self.path)
        want = repo.rev("main")
        with mock.patch.object(gitstore, "_scan_heads", side_effect=PermissionError("packed-refs")):
            with repo.reading():
                self.assertIsNone(repo._heads())
                self.assertEqual(repo.rev("main"), want)
                self.assertEqual(repo.rev("req/1"), git(self.path, "rev-parse", "refs/heads/req/1"))


class WritesInBlock(Case):
    """A reading() block goes on with the refs this process writes, and never trusts its copy when it writes."""

    def write_and_read(self, repo):
        main = repo.rev("main")
        with repo.reading():
            before = repo.branches()  # the refs are read here, once
            self.assertNotIn("req/90", before)
            self.assertIsNone(repo.rev("req/90"))
            self.assertEqual(repo.branch("req/90"), main)  # made
            self.assertEqual(repo.rev("req/90"), main)
            self.assertIn("req/90", repo.branches("req/"))
            sha = repo.commit_state("req/90", State(), "W1: work", {"Request": "req.90"})  # moved
            self.assertNotEqual(sha, main)
            self.assertEqual(repo.rev("req/90"), sha)
            self.assertEqual(repo.resolve("req/90^"), main)
            self.assertFalse(repo.merged_into("main", ["req/90"]))
            merge = repo.merge_commit("req/90", State(), "M: merge req/90", {"Request": "req.90"})
            self.assertEqual(repo.rev("main"), merge)
            self.assertEqual(repo.merged_into("main", ["req/90"]), {"req/90"})
            repo.branch("req/91")
            repo.close("req/91", "cancelled/req/91")  # closed
            self.assertIsNone(repo.rev("req/91"))
            self.assertNotIn("req/91", repo.branches("req/"))
            self.assertIn("cancelled/req/91", repo.branches("cancelled/"))
            self.assertEqual(repo.rev("cancelled/req/91"), merge)
            inside = (repo.branches(), {b: repo.rev(b) for b in repo.branches()})
        self.assertIsNone(repo._refs)
        on_disk = git(self.path, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads/").splitlines()
        self.assertEqual(inside[1], dict(line.split() for line in on_disk))
        self.assertEqual(inside, (repo.branches(), {b: repo.rev(b) for b in repo.branches()}))
        self.assertEqual(sorted(set(inside[0]) - set(before)), ["cancelled/req/91", "req/90"])

    def test_written_by_python(self):
        self.write_and_read(Repo(self.path))

    def test_written_through_git(self):
        with mock.patch.object(Repo, "_set_loose", return_value=False), \
                mock.patch.object(Repo, "_delete_plain", return_value=False):
            self.write_and_read(Repo(self.path))

    def test_written_over_packed_refs(self):
        self.pack_refs()
        self.write_and_read(Repo(self.path))

    def test_a_new_conversation_gets_its_main_inside_the_block(self):
        repo = Repo(os.path.join(self.dir, "new"))
        with repo.reading():
            self.assertEqual(repo.branches(), [])
            self.assertIsNone(repo.rev("main"))
            sha = repo.ensure_main("relation_confidence: 0.8\n")
            self.assertEqual(repo.rev("main"), sha)
            self.assertEqual(repo.branches(), ["main"])
        agent = Agent(os.path.join(self.dir, "newer"), lang="en")
        agent.submit(MEETING)
        agent.run()
        self.assertEqual(Agent(agent.repo.path, lang="en").n, 1)

    def test_a_writer_checks_the_file_not_its_copy(self):
        repo = Repo(self.path)
        with repo.reading():
            old = repo.rev("req/6")
            elsewhere = repo.rev("main")
            self.assertIsNotNone(git(self.path, "update-ref", "refs/heads/req/6", elsewhere))  # another process
            self.assertEqual(repo.rev("req/6"), old)  # the block still reads its one copy
            with self.assertRaises(RuntimeError):
                repo.commit_state("req/6", State(), "W: late", {"Request": "req.6"})  # the old value is checked
            self.assertEqual(git(self.path, "rev-parse", "refs/heads/req/6"), elsewhere)  # nothing overwritten
            self.assertEqual(repo.rev("req/6"), elsewhere)  # and the refs are read again after the clash

    def test_the_next_block_sees_what_another_process_wrote(self):
        repo = Repo(self.path)
        with repo.reading():
            with repo.reading():
                old = repo.rev("req/6")
            self.assertIsNotNone(repo._refs)  # kept until the outermost block ends
            self.assertIsNotNone(git(self.path, "update-ref", "refs/heads/req/7", old))
            self.assertIsNotNone(git(self.path, "update-ref", "-d", "refs/heads/req/6"))
            self.assertEqual(repo.rev("req/6"), old)
        self.assertIsNone(repo.rev("req/6"))  # outside a block every read looks at the disk
        with repo.reading():
            self.assertIsNone(repo.rev("req/6"))
            self.assertEqual(repo.rev("req/7"), old)
            self.assertIn("req/7", repo.branches("req/"))


if __name__ == "__main__":
    unittest.main()
