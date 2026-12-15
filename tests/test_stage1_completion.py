"""Stage 1 tests: completion integrity, adaptive step budget, _new depends_on, epistemic evidence,
separated merge/code/verification state, real-merged-code check execution, target-change re-verification,
and non-bypassable check permissions."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.llm import LLM
from goa.ontology import CONFIRMED, DECISION, FINDING, INVALID, Claim, State
from goa.skills import LLMSkill, MAX_STEPS, _new
from goa import verify


def _init_git_repo(path: str) -> None:
    subprocess.run(["git", "init", "-q", path], check=True)
    subprocess.run(["git", "-C", path, "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", path, "config", "user.email", "test@local"], check=True)
    with open(os.path.join(path, "app.py"), "w", encoding="utf-8") as f:
        f.write("def value():\n    return 1\n")
    subprocess.run(["git", "-C", path, "add", "-A"], check=True)
    subprocess.run(["git", "-C", path, "commit", "-q", "-m", "init"], check=True)


class _ScriptedLLM(LLM):
    name = "scripted"
    offline = False
    reads = False

    def __init__(self, fn):
        self.fn = fn
        self.calls = 0

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        return "ok"

    def json(self, system, prompt, schema, max_tokens=1024):
        if "Return only the Constraint or Assumption" in prompt:
            return {"claims": []}
        self.calls += 1
        return self.fn(self.calls)


class Stage1CompletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-stage1-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_new_detects_depends_on_only_change(self):
        old = Claim("plan.csv", DECISION, "keep sort", "req.1", CONFIRMED, depends_on=["req.1"])
        updated = Claim("plan.csv", DECISION, "keep sort", "req.1", CONFIRMED, depends_on=["req.1", "constraint.sort"])
        self.assertTrue(_new(updated, old))
        same = Claim("plan.csv", DECISION, "keep sort", "req.1", CONFIRMED, depends_on=["req.1"])
        self.assertFalse(_new(same, old))

    def test_epistemic_separation_inferred_vs_evidence_confirmed(self):
        inferred = Claim("hyp.1", FINDING, "probably port 8080", "req.1", evidence="inferred", confidence=0.5)
        observed = Claim("fact.1", FINDING, "port 9000 in config.yaml", "req.1",
                         evidence="observed", source_ref="config.yaml:4")
        verified = Claim("test.1", FINDING, "pytest passed", "req.1",
                         evidence="verified", source_ref="pytest -q", verified_at="abc123")
        self.assertTrue(inferred.is_inferred())
        self.assertFalse(inferred.is_evidence_confirmed())
        self.assertTrue(observed.is_evidence_confirmed())
        self.assertTrue(verified.is_evidence_confirmed())
        st = State([inferred, observed, verified])
        rt = State.from_yaml(st.to_yaml())
        self.assertEqual(rt.get("hyp.1").evidence, "inferred")
        self.assertEqual(rt.get("fact.1").source_ref, "config.yaml:4")
        self.assertEqual(rt.get("test.1").verified_at, "abc123")

    def test_adaptive_budget_exceeds_8_steps_when_making_progress(self):
        # 10 steps of real progress (remaining shrinks) must NOT be cut off at 8 steps!
        def step_fn(n):
            rem = [f"step_{i}" for i in range(n + 1, 11)]
            return {
                "done": n == 10,
                "claims": [{"id": f"work.{n}", "type": "Finding", "value": f"done {n}",
                            "label": f"work {n}", "depends_on": [], "evidence": "observed"}],
                "remaining": rem,
            }

        llm = _ScriptedLLM(step_fn)
        agent = Agent(self.tmp, llm=llm, decision="local", lang="en", skills=[LLMSkill(llm, "en")])
        agent.submit("Run a 10-step refactor")
        answers = agent.run(max_ticks=30)
        self.assertEqual(llm.calls, 10)
        self.assertEqual(answers[-1].kind, "final")
        self.assertEqual(agent.tasks[0].outcome, "completed")
        self.assertTrue(agent.tasks[0].conversation_merged)

    def test_no_new_claims_with_remaining_stalls_never_completes(self):
        def step_fn(n):
            return {
                "done": False,
                "claims": [{"id": "work.1", "type": "Finding", "value": "same", "label": "w1", "depends_on": []}],
                "remaining": ["still need tests"],
            }

        llm = _ScriptedLLM(step_fn)
        agent = Agent(self.tmp, llm=llm, decision="local", lang="en", skills=[LLMSkill(llm, "en")])
        agent.submit("Fix bug and add tests")
        answers = agent.run(max_ticks=20)
        self.assertEqual(agent.tasks[0].outcome, "stalled")
        self.assertFalse(agent.tasks[0].conversation_merged)
        self.assertNotEqual(answers[-1].kind, "final")
        self.assertIsNone(agent.repo.read_state("main").get("work.1"))

    def test_budget_exhausted_is_distinct_from_completed(self):
        def step_fn(n):
            return {
                "done": False,
                "claims": [{"id": f"work.{n}", "type": "Finding", "value": f"v{n}", "label": f"w{n}", "depends_on": []}],
                "remaining": ["never shrinking"],
            }

        llm = _ScriptedLLM(step_fn)
        agent = Agent(self.tmp, llm=llm, decision="local", lang="en", skills=[LLMSkill(llm, "en")])
        agent.submit("Unbounded task")
        answers = agent.run(max_ticks=30)
        self.assertEqual(llm.calls, MAX_STEPS)
        self.assertEqual(agent.tasks[0].outcome, "budget_exhausted")
        self.assertFalse(agent.tasks[0].conversation_merged)
        self.assertNotEqual(answers[-1].kind, "final")

    def test_real_merged_code_check_and_reverify_on_target_change(self):
        ws = os.path.join(self.tmp, "ws")
        os.makedirs(ws)
        _init_git_repo(ws)
        goa_repo = os.path.join(ws, ".goa")
        os.makedirs(goa_repo)

        check_cwds = []

        def fake_checker(cmd, cwd, timeout, claim_id):
            check_cwds.append(cwd)
            # Verify that main's concurrent change (main_only.txt) AND worktree's change (wt_only.txt) BOTH exist!
            has_main = os.path.isfile(os.path.join(cwd, "main_only.txt"))
            has_wt = os.path.isfile(os.path.join(cwd, "wt_only.txt"))
            return verify.CheckResult(claim_id, cmd, has_main and has_wt, 0 if (has_main and has_wt) else 1,
                                      f"main={has_main} wt={has_wt}")

        class _CodeSkill(LLMSkill):
            uses_workspace = True

            def interpret(self, text, req, state, at):
                return []

            def next_step(self, state, req, at, folder=""):
                if state.get("code.done"):
                    return None
                with open(os.path.join(folder, "wt_only.txt"), "w", encoding="utf-8") as f:
                    f.write("from worktree\n")
                return [Claim("code.done", DECISION, "added wt_only.txt", req, CONFIRMED,
                              label="code", at=at, check="python3 -c 'pass'", evidence="observed")]

        llm = _ScriptedLLM(lambda n: {})
        llm.reads = True
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            agent = Agent(goa_repo, llm=llm, decision="local", lang="en",
                          skills=[_CodeSkill(llm, "en", ws)], checker=fake_checker)
            agent.submit("Add wt_only.txt")
            # Advance main concurrently while worktree is open!
            with open(os.path.join(ws, "main_only.txt"), "w", encoding="utf-8") as f:
                f.write("from main\n")
            subprocess.run(["git", "-C", ws, "add", "main_only.txt"], check=True)
            subprocess.run(["git", "-C", ws, "commit", "-q", "-m", "main moved"], check=True)

            agent.run(max_ticks=10)
            task = agent.tasks[0]
            self.assertEqual(task.outcome, "completed")
            self.assertTrue(task.conversation_merged)
            self.assertEqual(task.code_applied, "clean")
            self.assertEqual(task.verification_status, "passed")
            self.assertTrue(len(check_cwds) >= 1)
            # Check ran in preview worktree, not raw stale worktree
            self.assertNotEqual(os.path.realpath(check_cwds[0]), os.path.realpath(ws))

    def test_check_permissions_never_bypassed(self):
        with mock.patch.dict(os.environ, {"GOA_WRITE": "0", "GOA_ALLOW_CHECKS": "1"}, clear=False):
            res = verify.run_check(f"{sys.executable} -c 'print(1)'", cwd=self.tmp, claim_id="c.1")
            self.assertFalse(res.ok)
            self.assertIn("writes are disabled", res.output)
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "0"}, clear=False):
            res = verify.run_check(f"{sys.executable} -c 'print(1)'", cwd=self.tmp, claim_id="c.1")
            self.assertFalse(res.ok)
            self.assertIn("confirmation required", res.output)


if __name__ == "__main__":
    unittest.main()
