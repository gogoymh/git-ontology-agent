"""The scenario tests open agents on copies of a template repository (tests/agent_template.py), and the store
writes its blobs and trees and reads its branch heads without starting git. Both must be invisible: an agent on a
copy answers as one built from scratch, copies do not leak into each other, and the objects and refs are the
ones git itself would write and read."""
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.gitstore import Repo
from tests.agent_template import fresh_agent, template
from tests.test_city_question import KO_TRIP, TRIP


def _answers(agent, *messages):
    got = []
    for text in messages:
        got += [(a.kind, a.relation, a.text) for a in agent.submit(text)]
    got += [(a.kind, a.relation, a.text) for a in agent.run()]
    return got


class Template(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def scratch(self, lang, *first):
        path = os.path.join(self.dir, "scratch")
        shutil.rmtree(path, ignore_errors=True)
        agent = Agent(path, lang=lang)
        for text in first:
            agent.submit(text)
        return agent

    def test_a_copy_answers_like_an_agent_built_from_scratch(self):
        for lang, trip, follow in (("en", TRIP, "What is the weather in Daegu?"), ("en", TRIP, "Change it to Daegu"),
                                   ("ko", KO_TRIP, "대구로 바꿔줘"), ("en", TRIP, "Make the budget 500,000 won")):
            with self.subTest(lang=lang, follow=follow):
                copied = fresh_agent(os.path.join(self.dir, "copy"), lang, trip)
                built = self.scratch(lang, trip)
                self.assertEqual(copied.repo.branches(), built.repo.branches())
                self.assertEqual(_answers(copied, follow), _answers(built, follow))
                self.assertEqual(copied.repo.read_state("main").to_yaml(), built.repo.read_state("main").to_yaml())

    def test_copies_do_not_leak_into_each_other_or_the_template(self):
        src = template("en", (TRIP,))
        before = Repo(src).branches()
        first = fresh_agent(os.path.join(self.dir, "a"), "en", TRIP)
        _answers(first, "What is the weather in Daegu?")
        self.assertIn("req/2", first.repo.branches())
        second = fresh_agent(os.path.join(self.dir, "b"), "en", TRIP)
        self.assertEqual(second.repo.branches(), before)
        self.assertEqual(Repo(src).branches(), before)
        self.assertEqual(Repo(src).branches("req/"), ["req/1"])


class PlainObjects(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def test_trees_match_git_mktree_and_pass_fsck(self):
        repo = Repo(self.dir)
        self.assertTrue(repo._gitdir)
        files = {"state.yaml": "claims: []\nnote: 부산 → 대구\n", "policy.yaml": "", "answer.txt": "ok\n"}
        ours = repo._tree(files)
        plain = Repo.__new__(Repo)
        plain.path, plain.policy, plain._gitdir = repo.path, "", None
        self.assertEqual(ours, plain._tree(files))                         # the subprocess path git runs
        self.assertEqual(repo.git("cat-file", "-t", ours), "tree")
        repo.commit_state("main", repo.read_state("main"), "C0", {"Answer": "none"})
        subprocess.run(["git", "-C", self.dir, "fsck", "--strict", "--no-dangling"], check=True,
                       capture_output=True)

    def test_heads_are_read_like_git_reads_them(self):
        repo = Repo(self.dir)
        self.assertIsNone(repo.rev("main"))
        repo.ensure_main("")
        head = repo.git("rev-parse", "refs/heads/main")
        self.assertEqual(repo.rev("main"), head)
        repo.branch("req/1")
        repo.git("pack-refs", "--all")                                     # heads now only in packed-refs
        self.assertEqual((repo.rev("main"), repo.rev("req/1")), (head, head))
        self.assertIsNone(repo.rev("req/2"))
        self.assertIsNone(repo.rev("req"))
        self.assertEqual(repo.rev(head), None)                             # a sha is no branch name

    def test_commits_match_git_commit_tree(self):
        repo = Repo(self.dir)
        tree = repo._tree({"state.yaml": "claims: []\n"})
        message = "C1: 부산 → 대구\n\nRequest: req.2\nRelation: k2 (0.90)\n"
        with mock.patch("goa.gitstore.time.time", return_value=1764547200.0):
            ours = repo._commit(tree, [], message)
            child = repo._commit(tree, [ours], message)
        stamp = repo.git("cat-file", "commit", ours).splitlines()[1].rsplit(">", 1)[1].strip()
        self.assertTrue(stamp.startswith("1764547200 "), stamp)
        env = {**os.environ, "GIT_AUTHOR_NAME": "Git Ontology Agent", "GIT_AUTHOR_EMAIL": "goa@localhost",
               "GIT_COMMITTER_NAME": "Git Ontology Agent", "GIT_COMMITTER_EMAIL": "goa@localhost",
               "GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
        for sha, parents in ((ours, []), (child, ["-p", ours])):
            got = subprocess.run(["git", "-C", self.dir, "commit-tree", tree, *parents, "-F", "-"], input=message,
                                 capture_output=True, text=True, env=env, check=True).stdout.strip()
            self.assertEqual(sha, got)

    def test_heads_move_like_update_ref_and_keep_a_reflog(self):
        repo = Repo(self.dir)
        first = repo.ensure_main("")
        second = repo.commit_state("main", repo.read_state("main"), "C1", {"Answer": "none"})
        self.assertEqual(repo.git("rev-parse", "main"), second)
        self.assertEqual(repo.git("reflog", "--format=%H", "main").split(), [second, first])
        with self.assertRaises(RuntimeError):
            repo._set("main", first, first)                                # main is not at `first` any more
        self.assertEqual(repo.rev("main"), second)
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".git", "refs", "heads", "main.lock")))
        repo.branch("req/1")
        repo.close("req/1", "cancelled/req/1")
        self.assertEqual(repo.branches(), ["cancelled/req/1", "main"])
        subprocess.run(["git", "-C", self.dir, "fsck", "--strict", "--no-dangling"], check=True,
                       capture_output=True)

    def test_a_linked_worktree_goes_through_git(self):
        os.makedirs(os.path.join(self.dir, "w"))
        with open(os.path.join(self.dir, "w", ".git"), "w") as f:
            f.write("gitdir: /nowhere\n")
        self.assertIsNone(_plain(os.path.join(self.dir, "w")))


def _plain(path):
    repo = Repo.__new__(Repo)
    repo.path = path
    return repo._plain_gitdir()


if __name__ == "__main__":
    unittest.main()
