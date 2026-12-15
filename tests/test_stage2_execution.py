"""Stage 2 tests: task decomposition, adaptive budget allocation, reproduce-fix-verify loop with
strategy pivot, limits & cancellation, and crash/model-error/network-outage recovery."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from goa.agent import Agent
from goa.execution import (BudgetManager, ExecutionCheckpoint, RepairLoop, STRATEGIES,
                           TaskDecomposer, run_with_recovery)
from goa.llm import LLM
from goa.oauth import CancelToken
from goa.ontology import State
from goa.skills import LLMSkill
from goa import verify


class Stage2ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-stage2-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_task_decomposition_and_state_persistence(self):
        decomp = TaskDecomposer()
        subtasks = decomp.decompose(
            "Exclude email from regular CSV; preserve admin CSV and existing sorting; then run unit tests",
            req_id="req.1",
            default_check="python3 -m unittest -q",
        )
        self.assertGreaterEqual(len(subtasks), 3)
        self.assertTrue(subtasks[-1].depends_on)
        self.assertEqual(subtasks[-1].criteria[0].check, "python3 -m unittest -q")

        st = State()
        decomp.save_to_state(st, subtasks, "req.1", at=1)
        loaded = decomp.load_from_state(st)
        self.assertEqual([s.id for s in loaded], [s.id for s in subtasks])
        self.assertEqual([s.title for s in loaded], [s.title for s in subtasks])

    def test_adaptive_budget_scales_with_size_and_progress(self):
        decomp = TaskDecomposer()
        small = decomp.decompose("Fix typo")
        large = decomp.decompose("Parse config; add cache; update CLI; add migration; run tests")
        mgr = BudgetManager(hard_max_steps=30)
        b_small = mgr.allocate(small, complexity="low")
        b_large = mgr.allocate(large, complexity="high")
        self.assertGreater(b_large.max_steps, b_small.max_steps)
        self.assertGreater(b_large.max_tokens, b_small.max_tokens)

        initial = b_small.max_steps
        b_small.record_step(tokens=500, wall_seconds=1.0, cost_usd=0.01, made_progress=True)
        self.assertGreater(b_small.max_steps, initial)
        # Hard cap enforced
        for _ in range(40):
            b_small.record_step(tokens=100, wall_seconds=0.1, made_progress=True)
        self.assertLessEqual(b_small.max_steps, 30)
        self.assertTrue(b_small.exhausted_reason())

    def test_repair_loop_records_before_fail_pivots_strategy_and_after_pass(self):
        buggy = os.path.join(self.tmp, "calc.py")
        with open(buggy, "w", encoding="utf-8") as f:
            f.write("def add(a, b):\n    return a - b\n")
        repro_cmd = f'{sys.executable} -B -c "import calc; assert calc.add(2, 3) == 5, \'wrong sum\'"'

        def patch_fn(attempt, strategy, diag):
            # Attempts 1 and 2 fail with the same error -> forces strategy pivot!
            if attempt < 3:
                return True
            with open(buggy, "w", encoding="utf-8") as f:
                f.write("def add(a, b):\n    return a + b\n")
            return True

        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            loop = RepairLoop(checker=verify.run_check, max_attempts=5, max_seconds=30.0, cwd=self.tmp)
            rec = loop.run(repro_cmd, patch_fn)

        self.assertEqual(rec.status, "fixed")
        self.assertTrue(rec.verified_fix())
        self.assertFalse(rec.before_fix.ok)
        self.assertTrue(rec.after_fix.ok)
        # Strategy pivoted from direct_patch to expand_context after repeated identical failure
        self.assertEqual(rec.strategies_used[0], STRATEGIES[0])
        self.assertIn(STRATEGIES[1], rec.strategies_used)

    def test_repair_loop_honors_cancel_and_attempt_limit(self):
        token = CancelToken("test")
        token.cancel("user stopped")
        loop = RepairLoop(
            checker=lambda cmd, cwd, timeout, cid: verify.CheckResult(cid, cmd, False, 1, "AssertionError"),
            max_attempts=5,
        )
        rec = loop.run("fake-test", lambda a, s, d: True, token=token)
        self.assertEqual(rec.status, "cancelled")

        # Attempt limit
        rec2 = loop.run("fake-test", lambda a, s, d: True, token=CancelToken("ok"))
        self.assertEqual(rec2.status, "failed")
        self.assertEqual(len(rec2.attempts), 5)

    def test_transient_network_and_model_error_recovery_in_agent(self):
        attempts = {"n": 0}

        class _FlakyLLM(LLM):
            name = "flaky"
            offline = False
            reads = False

            def complete(self, system, prompt, schema=None, max_tokens=1024):
                return "recovered"

            def json(self, system, prompt, schema, max_tokens=1024):
                if "Return only the Constraint or Assumption" in prompt:
                    return {"claims": []}
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise ConnectionError("network reset by peer")
                if attempts["n"] == 2:
                    raise RuntimeError("HTTP 503 temporarily unavailable")
                return {
                    "done": True,
                    "claims": [{"id": "res.1", "type": "Decision", "value": "done after retry",
                                "label": "result", "depends_on": [], "evidence": "observed"}],
                    "remaining": [],
                }

        llm = _FlakyLLM()
        agent = Agent(self.tmp, llm=llm, decision="local", lang="en", skills=[LLMSkill(llm, "en")])
        agent.submit("Run resilient step")
        answers = agent.run(max_ticks=10)
        self.assertEqual(attempts["n"], 3)
        self.assertEqual(agent.tasks[0].outcome, "completed")
        self.assertEqual(answers[-1].kind, "final")

    def test_crash_restart_recovery_resumes_open_task_with_checkpoint(self):
        repo_dir = os.path.join(self.tmp, "conv")
        a1 = Agent(repo_dir, llm="offline", decision="local", lang="en")
        a1.submit("Plan my Busan business trip next week")
        a1.tick()  # step 1 committed + checkpoint saved
        cp = ExecutionCheckpoint(repo_dir).load(1)
        self.assertIsNotNone(cp)
        self.assertEqual(cp["branch"], "req/1")

        # Simulate app crash/restart: open fresh Agent on same repo
        a2 = Agent(repo_dir, llm="offline", decision="local", lang="en")
        self.assertEqual(len(a2.open_tasks()), 1)
        self.assertEqual(a2.open_tasks()[0].branch, "req/1")
        answers = a2.run(max_ticks=20)
        self.assertEqual(answers[-1].kind, "final")
        self.assertIsNone(ExecutionCheckpoint(repo_dir).load(1))


if __name__ == "__main__":
    unittest.main()
