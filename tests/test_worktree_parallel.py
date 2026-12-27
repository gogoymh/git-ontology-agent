"""PRE-2655: Per-request git worktrees for parallel execution, clean rollback on cancel,
and safe conflict handling. Offline, deterministic, no network and no external CLI binaries."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock as um

from goa import Agent, oauth
from goa.decision import DecisionModel, LocalDecision
from goa.ontology import CONFIRMED, CONFLICT
from tests.gitrepo import git, make_repo


def _git(cwd, *args):
    return git(cwd, *args, env=os.environ)


def _init_git_repo(path):
    """A repo on main with base.txt and shared.txt committed, copied from one built once per process."""
    make_repo(path, {"base.txt": "original\n", "shared.txt": "line1\n"})


def _branches(path):
    out = _git(path, "branch", "--format=%(refname:short)")
    return [b.strip() for b in out.splitlines() if b.strip()]


class RoutingDecision(LocalDecision):
    """Deterministic decision model for testing independent (k3), cancel (k4), progress (k5), and conflict picks."""
    name = "test-routing"

    def _decide(self, state, questions):
        st = state if isinstance(state, dict) else {"new": str(state)}
        text = str(st.get("new", "")).lower()
        out = super()._decide(state, questions)
        if "relation" in questions:
            if "cancel" in text or "stop" in text:
                out["relation"] = {"choice": "k4", "confidence": 0.99}
            elif "how is" in text or "progress" in text or "status" in text:
                out["relation"] = {"choice": "k5", "confidence": 0.99}
            else:
                out["relation"] = {"choice": "k3", "confidence": 0.99}
        if "target" in questions:
            out["target"] = {"choice": "k1", "confidence": 0.99}
        return out


class BaseWorktreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-wt-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "cfg"),
                   GOA_CLAUDE_BIN="goa-test-claude", GOA_CODEX_BIN="goa-test-codex")
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.ws = os.path.join(self.tmp, "project")
        os.makedirs(self.ws, exist_ok=True)
        _init_git_repo(self.ws)
        self.repo = os.path.join(self.ws, ".goa")


def _claude_reply(body):
    return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""


def _make_worker_runner(on_work):
    """Build a fake `claude -p` runner that delegates work steps to `on_work(req_text, cwd, tools)`."""
    def runner(argv, stdin, timeout, cwd, env):
        system = argv[argv.index("--system-prompt") + 1]
        tools = argv[argv.index("--tools") + 1].split(",") if argv[argv.index("--tools") + 1] else []
        if system.startswith("You are the worker") and "\nNew message: " in stdin:
            return _claude_reply({"claims": []})
        if system.startswith("You are the worker"):
            req_section = stdin.split("Requests:", 1)[-1].split("Current claims:", 1)[0]
            body = on_work(req_section, cwd, tools)
            return _claude_reply(body)
        return 0, json.dumps({"is_error": False, "result": ""}), ""
    return runner


class WorktreeIsolationAndMerge(BaseWorktreeTest):
    def test_single_request_isolates_edits_until_merge_and_cleans_up(self):
        seen_cwds = []

        def on_work(req_text, cwd, tools):
            seen_cwds.append(cwd)
            with open(os.path.join(cwd, "alpha.txt"), "w", encoding="utf-8") as f:
                f.write("from req 1\n")
            return {"done": True, "remaining": [], "claims": [
                {"id": "files.alpha", "type": "Finding", "value": "alpha.txt", "label": "alpha", "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("create alpha.txt")
            [task] = agent.open_tasks()
            self.assertIsNotNone(task.worktree)
            self.assertEqual(task.worktree.branch, "goa/req/1")
            wt_root = task.worktree.root
            self.assertTrue(os.path.isdir(wt_root))

            # Step 1: file is written in the isolated worktree, NOT in the main workspace yet
            agent.tick()
            self.assertEqual(len(seen_cwds), 1)
            self.assertEqual(os.path.realpath(seen_cwds[0]), os.path.realpath(wt_root))
            self.assertTrue(os.path.isfile(os.path.join(wt_root, "alpha.txt")))
            self.assertFalse(os.path.exists(os.path.join(self.ws, "alpha.txt")))

            # Step 2: task merges -> file lands in main workspace, worktree and branch are cleaned up
            answers = agent.tick()
            self.assertEqual(answers[-1].kind, "final")
            self.assertEqual(agent.open_tasks(), [])
            with open(os.path.join(self.ws, "alpha.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "from req 1\n")
            self.assertFalse(os.path.exists(wt_root))
            self.assertNotIn("goa/req/1", _branches(self.ws))

    def test_two_independent_requests_merge_non_conflicting_files(self):
        def on_work(req_text, cwd, tools):
            if "file-a" in req_text:
                name, content = "a.txt", "content A\n"
            else:
                name, content = "b.txt", "content B\n"
            with open(os.path.join(cwd, name), "w", encoding="utf-8") as f:
                f.write(content)
            return {"done": True, "remaining": [], "claims": [
                {"id": f"files.{name[0]}", "type": "Finding", "value": name, "label": name, "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("create file-a")
            agent.submit("create file-b")
            self.assertEqual(len(agent.open_tasks()), 2)
            t1, t2 = agent.open_tasks()
            self.assertNotEqual(t1.worktree.workdir, t2.worktree.workdir)

            agent.run()

        with open(os.path.join(self.ws, "a.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "content A\n")
        with open(os.path.join(self.ws, "b.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "content B\n")
        self.assertEqual(_branches(self.ws), ["main"])

    def test_subdirectory_workspace_maps_to_worktree_subdir(self):
        sub = os.path.join(self.ws, "pkg")
        os.makedirs(sub, exist_ok=True)
        with open(os.path.join(sub, "init.txt"), "w", encoding="utf-8") as f:
            f.write("pkg\n")
        _git(self.ws, "add", "pkg/init.txt")
        _git(self.ws, "commit", "-m", "add pkg")
        sub_repo = os.path.join(sub, ".goa")

        seen = []

        def on_work(req_text, cwd, tools):
            seen.append(cwd)
            with open(os.path.join(cwd, "nested.txt"), "w", encoding="utf-8") as f:
                f.write("inside pkg\n")
            return {"done": True, "remaining": [], "claims": [
                {"id": "files.nested", "type": "Finding", "value": "nested.txt", "label": "nested", "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(sub_repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("write nested.txt")
            agent.run()

        self.assertTrue(seen[0].endswith(os.path.join("req-1", "pkg")))
        with open(os.path.join(sub, "nested.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "inside pkg\n")

    def test_non_git_workspace_and_disable_flags_fall_back_cleanly(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain, exist_ok=True)
        seen = []

        def on_work(req_text, cwd, tools):
            seen.append(cwd)
            return {"done": True, "remaining": [], "claims": []}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            # 1. Non-git folder
            a1 = Agent(os.path.join(plain, ".goa"), llm="claude-code", decision=RoutingDecision(), lang="en")
            self.assertFalse(a1.worktrees.available)
            a1.submit("check plain")
            root = a1.open_tasks()[0].worktree.root   # a copy to work in, with its versions in GOA's own repository
            a1.run()
            self.assertEqual(os.path.realpath(seen[-1]), os.path.realpath(root))
            self.assertFalse(os.path.exists(root))
            self.assertEqual(os.listdir(plain), [".goa"])

            # 2. GOA_WORKTREE=0 disables worktrees even in a git repo
            with um.patch.dict(os.environ, {"GOA_WORKTREE": "0"}):
                a2 = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
                self.assertFalse(a2.worktrees.available)
                a2.submit("check disabled")
                self.assertIsNone(a2.open_tasks()[0].worktree)
                a2.run()
                self.assertEqual(os.path.realpath(seen[-1]), os.path.realpath(self.ws))

            # 3. GOA_WRITE=0 keeps workspace read-only without creating worktrees
            with um.patch.dict(os.environ, {"GOA_WRITE": "0"}):
                a3 = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
                self.assertTrue(a3.worktrees.available)
                a3.submit("check readonly")
                self.assertIsNone(a3.open_tasks()[0].worktree)
                a3.run()


class ParallelExecution(BaseWorktreeTest):
    def test_two_open_requests_run_concurrently_in_distinct_worktrees(self):
        barrier = threading.Barrier(2, timeout=5.0)
        lock = threading.Lock()
        cwds = []

        def on_work(req_text, cwd, tools):
            with lock:
                cwds.append(cwd)
            # Both open tasks MUST reach the barrier during the same tick(); serial execution would time out.
            barrier.wait()
            name = "p1.txt" if "first-job" in req_text else "p2.txt"
            with open(os.path.join(cwd, name), "w", encoding="utf-8") as f:
                f.write(f"written in {os.path.basename(cwd)}\n")
            return {"done": True, "remaining": [], "claims": [
                {"id": f"files.{name[:2]}", "type": "Finding", "value": name, "label": name, "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("run first-job")
            agent.submit("run second-job")
            agent.tick()  # both work steps run concurrently and pass the barrier
            self.assertEqual(len(cwds), 2)
            self.assertNotEqual(os.path.realpath(cwds[0]), os.path.realpath(cwds[1]))
            agent.run()

        self.assertTrue(os.path.isfile(os.path.join(self.ws, "p1.txt")))
        self.assertTrue(os.path.isfile(os.path.join(self.ws, "p2.txt")))

    def test_submit_responds_immediately_while_tick_is_in_flight(self):
        entered = threading.Event()
        release = threading.Event()

        def on_work(req_text, cwd, tools):
            entered.set()
            release.wait(timeout=5.0)
            return {"done": True, "remaining": [], "claims": [
                {"id": "files.done", "type": "Finding", "value": "done", "label": "done", "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("long running task")

            worker = threading.Thread(target=agent.tick)
            worker.start()
            self.assertTrue(entered.wait(timeout=3.0))

            t0 = time.monotonic()
            answers = agent.submit("how is progress?")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.0)
            self.assertEqual(len(answers), 1)
            self.assertEqual(answers[0].relation, "k5")

            release.set()
            worker.join(timeout=5.0)
            self.assertFalse(worker.is_alive())

    def test_mid_step_cancel_discards_stale_claims_and_cleans_worktree(self):
        entered = threading.Event()
        release = threading.Event()

        def on_work(req_text, cwd, tools):
            with open(os.path.join(cwd, "unwanted.txt"), "w", encoding="utf-8") as f:
                f.write("should be discarded\n")
            entered.set()
            release.wait(timeout=5.0)
            return {"done": True, "remaining": [], "claims": [
                {"id": "files.unwanted", "type": "Finding", "value": "unwanted.txt", "label": "unwanted",
                 "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("write unwanted file")
            wt_root = agent.open_tasks()[0].worktree.root

            worker = threading.Thread(target=agent.tick)
            worker.start()
            self.assertTrue(entered.wait(timeout=3.0))

            # Cancel while the worker is still mid-step
            cancel_ans = agent.submit("cancel it")
            self.assertEqual(cancel_ans[0].relation, "k4")
            self.assertEqual(agent.open_tasks(), [])

            release.set()
            worker.join(timeout=5.0)
            self.assertFalse(worker.is_alive())

        self.assertFalse(os.path.exists(os.path.join(self.ws, "unwanted.txt")))
        self.assertFalse(os.path.exists(wt_root))
        self.assertEqual(_branches(self.ws), ["main"])


class CancelAndConflict(BaseWorktreeTest):
    def test_cancel_reverts_file_edits_and_removes_worktree(self):
        def on_work(req_text, cwd, tools):
            with open(os.path.join(cwd, "base.txt"), "w", encoding="utf-8") as f:
                f.write("modified by cancelled request\n")
            with open(os.path.join(cwd, "draft.txt"), "w", encoding="utf-8") as f:
                f.write("draft\n")
            return {"done": False, "remaining": ["finish"], "claims": [
                {"id": "files.draft", "type": "Finding", "value": "draft.txt", "label": "draft", "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("edit base.txt and add draft.txt")
            wt_root = agent.open_tasks()[0].worktree.root
            agent.tick()
            self.assertTrue(os.path.isfile(os.path.join(wt_root, "draft.txt")))

            answers = agent.submit("cancel the work")
            self.assertEqual(answers[0].relation, "k4")

        with open(os.path.join(self.ws, "base.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "original\n")
        self.assertFalse(os.path.exists(os.path.join(self.ws, "draft.txt")))
        self.assertFalse(os.path.exists(wt_root))
        self.assertEqual(_branches(self.ws), ["main"])

    def test_merge_conflict_keeps_workspace_clean_and_preserves_branch(self):
        step_counts = {"r1": 0, "r2": 0}

        def on_work(req_text, cwd, tools):
            if "version-one" in req_text:
                step_counts["r1"] += 1
                with open(os.path.join(cwd, "shared.txt"), "w", encoding="utf-8") as f:
                    f.write("version one\n")
                return {"done": True, "remaining": [], "claims": [
                    {"id": "files.v1", "type": "Finding", "value": "shared.txt (v1)", "label": "v1", "depends_on": []}]}
            step_counts["r2"] += 1
            if step_counts["r2"] == 1:
                with open(os.path.join(cwd, "shared.txt"), "w", encoding="utf-8") as f:
                    f.write("version two\n")
                return {"done": False, "remaining": ["verify"], "claims": [
                    {"id": "files.v2", "type": "Finding", "value": "shared.txt (v2)", "label": "v2", "depends_on": []}]}
            return {"done": True, "remaining": [], "claims": []}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            agent.submit("update shared.txt to version-one")
            agent.submit("update shared.txt to version-two")
            agent.run()
            main_state = agent.repo.read_state("main")

        # Main workspace cleanly holds req/1's merge with no leftover merge conflict state
        with open(os.path.join(self.ws, "shared.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "version one\n")
        self.assertEqual(_git(self.ws, "status", "--porcelain", "--", "shared.txt"), "")
        # The clashing work is kept under a ref that `git branch` does not list, and main records the conflict
        self.assertEqual(_branches(self.ws), ["main"])
        conflict_claim = main_state.get("worktree.files.2")
        self.assertIsNotNone(conflict_claim)
        self.assertEqual(conflict_claim.status, CONFLICT)
        self.assertIn("shared.txt", str(conflict_claim.value))
        self.assertEqual(_git(self.ws, "show", conflict_claim.value["ref"] + ":shared.txt"), "version two")

    def test_restart_restores_open_worktree_and_clear_cleans_up(self):
        def on_work(req_text, cwd, tools):
            with open(os.path.join(cwd, "wip.txt"), "w", encoding="utf-8") as f:
                f.write("work in progress\n")
            return {"done": False, "remaining": ["more"], "claims": [
                {"id": "files.wip", "type": "Finding", "value": "wip.txt", "label": "wip", "depends_on": []}]}

        with um.patch.object(oauth, "runner", _make_worker_runner(on_work)):
            first = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            first.submit("start wip file")
            wt_root = first.open_tasks()[0].worktree.root
            first.tick()
            self.assertTrue(os.path.isfile(os.path.join(wt_root, "wip.txt")))

            # Simulate restart: a new Agent instance restores the open task and its worktree
            reopened = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang="en")
            [restored] = reopened.open_tasks()
            self.assertIsNotNone(restored.worktree)
            self.assertEqual(os.path.realpath(restored.worktree.root), os.path.realpath(wt_root))
            self.assertTrue(os.path.isfile(os.path.join(restored.worktree.workdir, "wip.txt")))

            # Clearing the conversation discards the worktree and branch cleanly
            reopened.clear()

        self.assertFalse(os.path.exists(wt_root))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "wip.txt")))
        self.assertEqual(_branches(self.ws), ["main"])

    def test_worktree_manager_rejects_invalid_arguments_and_escaping_roots(self):
        from goa.worktree import Worktree, WorktreeManager
        mgr = WorktreeManager(self.repo, self.ws)
        for bad_n in (0, -1, True):
            with self.assertRaises(ValueError):
                mgr.create(bad_n)
        for bad_branch in ("--delete", "-D", "goa/req/1..2", "goa//req/1", "goa/req/1.lock", "bad branch"):
            with self.assertRaises(ValueError):
                mgr.restore(1, branch=bad_branch)
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside, exist_ok=True)
        for bad_root in (outside, os.path.join(self.repo, "worktrees"), os.path.join(self.repo, "worktrees", "..", "x"), "-evil"):
            with self.assertRaises(ValueError):
                mgr.restore(1, root=bad_root)
        for bad_sha in ("--all", "not-a-sha", "abc"):
            with self.assertRaises(ValueError):
                mgr.restore(1, base=bad_sha)
        bad_wt = Worktree(n=1, branch="--delete", root=outside, workdir=outside, base="deadbeef")
        with self.assertRaises(ValueError):
            mgr.merge(bad_wt)
        with self.assertRaises(ValueError):
            mgr.resolve_conflict("--delete", apply=False)
        self.assertTrue(os.path.isdir(outside))

    def _make_conflict_session(self, lang="en"):
        step_counts = {"r1": 0, "r2": 0}
        worker_calls = [0]

        def on_work(req_text, cwd, tools):
            worker_calls[0] += 1
            if "version-one" in req_text:
                step_counts["r1"] += 1
                with open(os.path.join(cwd, "shared.txt"), "w", encoding="utf-8") as f:
                    f.write("version one\n")
                return {"done": True, "remaining": [], "claims": [
                    {"id": "files.v1", "type": "Finding", "value": "shared.txt (v1)", "label": "v1", "depends_on": []}]}
            step_counts["r2"] += 1
            if step_counts["r2"] == 1:
                with open(os.path.join(cwd, "shared.txt"), "w", encoding="utf-8") as f:
                    f.write("version two\n")
                return {"done": False, "remaining": ["verify"], "claims": [
                    {"id": "files.v2", "type": "Finding", "value": "shared.txt (v2)", "label": "v2", "depends_on": []}]}
            return {"done": True, "remaining": [], "claims": []}

        return on_work, worker_calls

    def _clash(self, lang):
        """An agent whose second request clashed with the first, and how often the model was asked."""
        on_work, calls = self._make_conflict_session(lang)
        self.enterPatch(um.patch.object(oauth, "runner", _make_worker_runner(on_work)))
        agent = Agent(self.repo, llm="claude-code", decision=RoutingDecision(), lang=lang)
        for v in ("one", "two"):
            agent.submit(f"update shared.txt to version-{v}" if lang == "en" else f"shared.txt를 version-{v}으로 수정해줘")
        return agent, agent.run(), calls

    def enterPatch(self, patch):
        patch.start()
        self.addCleanup(patch.stop)

    def _shared(self):
        with open(os.path.join(self.ws, "shared.txt"), encoding="utf-8") as f:
            return f.read()

    def test_conflict_shows_both_lines_and_apply_it_resolves_without_extra_llm(self):
        for reply in ("apply it", "apply branch goa/req/2"):
            with self.subTest(reply=reply):
                self.setUp()
                agent, answers, calls = self._clash("en")
                said = next(a.text for a in answers if a.relation == "k3" and a.kind == "interim")
                for part in ("shared.txt", "version one", "version two", "apply it"):
                    self.assertIn(part, said)
                before = calls[0]
                agent.submit(reply)
                self.assertEqual((calls[0], agent.open_tasks(), self._shared()), (before, [], "version two\n"))
                claim = agent.repo.read_state("main").get("worktree.files.2")
                self.assertEqual((claim.status, claim.value["state"]), (CONFIRMED, "applied"))

    def test_conflict_korean_discard_keeps_the_file(self):
        for reply in ("버려줘", "현재 작업 폴더 유지"):
            with self.subTest(reply=reply):
                self.setUp()
                agent, answers, calls = self._clash("ko")
                said = "\n".join(a.text for a in answers)
                self.assertIn("같은 줄", said)
                self.assertNotRegex(said, "keep current|apply branch|merge conflict")
                before = calls[0]
                agent.submit(reply)
                self.assertEqual((calls[0], self._shared()), (before, "version one\n"))
                claim = agent.repo.read_state("main").get("worktree.files.2")
                self.assertEqual((claim.status, claim.value["state"]), (CONFIRMED, "dropped"))

    def test_an_uncommitted_file_of_the_user_stays_when_a_clash_is_settled(self):
        agent, _, _ = self._clash("en")
        with open(os.path.join(self.ws, "base.txt"), "w", encoding="utf-8") as f:
            f.write("uncommitted user edit\n")
        agent.submit("apply it")
        with open(os.path.join(self.ws, "base.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "uncommitted user edit\n")
        self.assertEqual(self._shared(), "version two\n")
        self.assertNotIn("uncommitted", _git(self.ws, "log", "-p", "HEAD"))

    def test_a_clash_branch_of_an_earlier_version_is_applied_or_put_aside(self):
        from goa.worktree import WorktreeManager
        for apply in (True, False):
            _git(self.ws, "checkout", "-q", "-b", "goa/req/5")
            with open(os.path.join(self.ws, "shared.txt"), "w", encoding="utf-8") as f:
                f.write(f"old clash {apply}\n")
            _git(self.ws, "add", "-A")
            _git(self.ws, "commit", "-qm", "kept")
            tip = _git(self.ws, "rev-parse", "HEAD")
            _git(self.ws, "checkout", "-q", "main")
            mgr = WorktreeManager(self.repo, self.ws)
            self.assertEqual(mgr.resolve_conflict("goa/req/5", apply=apply).status, "clean")
            self.assertEqual(self._shared(), "old clash True\n")
            self.assertEqual(_branches(self.ws), ["main"])
            if not apply:
                self.assertIn(tip, _git(self.ws, "for-each-ref", "--format=%(objectname)", "refs/goa"))

    def test_resolve_conflict_noop_when_branch_already_absent(self):
        from goa.worktree import WorktreeManager
        mgr = WorktreeManager(self.repo, self.ws)
        res = mgr.resolve_conflict("goa/req/99", apply=False)
        self.assertEqual(res.status, "noop")
        res_apply = mgr.resolve_conflict("goa/req/99", apply=True)
        self.assertEqual(res_apply.status, "error")


if __name__ == "__main__":
    unittest.main()
