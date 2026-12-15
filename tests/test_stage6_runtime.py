"""Stage 6 tests: long-task context curation preserving original requirements & constraints,
cache invalidation by content/dep/policy, DAG parallel execution with concurrency limits,
token/cost tracking, and difficulty-based routing strictly honoring user model/agent policy."""
from __future__ import annotations

import threading
import time
import unittest

from goa.ontology import CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, REQUEST, SUPERSEDED, Claim, State
from goa.runtime import (ArtifactCache, ContextCurator, CostTracker, ModelRouter,
                         ParallelScheduler, UserModelPolicy)


class Stage6RuntimeTests(unittest.TestCase):
    def test_context_curator_pins_original_request_and_constraints_and_prunes_noise(self):
        claims = [
            Claim("req.1", REQUEST, "Build CSV exporter with ascending sort", "req.1", at=1),
            Claim("constraint.sort", CONSTRAINT, "keep ascending sort", "req.1", at=2),
            Claim("old.1#req.1", FINDING, "superseded noise", "req.1", status=SUPERSEDED, at=3),
            Claim("target.invalid", DECISION, "needs redo", "req.1", status=INVALID, depends_on=["constraint.sort"], at=4),
        ]
        for i in range(40):
            claims.append(Claim(f"noise.{i}", FINDING, "x" * 200, "req.1", status=CONFIRMED, at=10 + i))
        st = State(claims)
        curated = ContextCurator().curate(st, active_ids=["target.invalid"], max_chars=1500)
        sel = set(curated["selected_ids"])
        self.assertIn("req.1", sel)
        self.assertIn("constraint.sort", sel)
        self.assertIn("target.invalid", sel)
        self.assertNotIn("old.1#req.1", sel)
        self.assertTrue(curated["dropped_ids"])

    def test_artifact_cache_invalidation_by_content_dep_and_policy(self):
        cache = ArtifactCache(policy_version="v1")
        h1 = cache.digest("code_v1")
        cache.put("test.csv", {"ok": True}, content_hash=h1, deps=["pkg/csv.py"])
        hit, val = cache.get("test.csv", content_hash=h1)
        self.assertTrue(hit)
        self.assertEqual(val, {"ok": True})

        # Content hash changed -> miss
        hit2, _ = cache.get("test.csv", content_hash=cache.digest("code_v2"))
        self.assertFalse(hit2)

        # Dependency invalidation
        cache.put("test.csv", {"ok": True}, content_hash=h1, deps=["pkg/csv.py"])
        removed = cache.invalidate_dep("pkg/csv.py")
        self.assertEqual(removed, ["test.csv"])

        # Policy version invalidation
        cache.put("test.csv", {"ok": True}, content_hash=h1, deps=["pkg/csv.py"])
        cleared = cache.set_policy_version("v2")
        self.assertEqual(cleared, 1)

    def test_parallel_scheduler_respects_dag_order_and_concurrency_limit(self):
        nodes = {
            "a": [],
            "b": [],
            "c": [],
            "d": [],
            "e": ["a", "b"],
            "f": ["c", "d", "e"],
        }
        lock = threading.Lock()
        active = {"cur": 0, "peak": 0}
        order = []

        def worker(nid):
            with lock:
                active["cur"] += 1
                active["peak"] = max(active["peak"], active["cur"])
            time.sleep(0.02)
            with lock:
                active["cur"] -= 1
                order.append(nid)
            return f"done:{nid}"

        sched = ParallelScheduler(max_concurrency=2)
        out = sched.run(nodes, worker)
        self.assertLessEqual(active["peak"], 2)
        self.assertEqual(out["waves"][0], ["a", "b", "c", "d"])
        self.assertEqual(out["waves"][1], ["e"])
        self.assertEqual(out["waves"][2], ["f"])
        self.assertLess(order.index("e"), order.index("f"))

    def test_cost_tracker_and_policy_respecting_model_router(self):
        tracker = CostTracker()
        tracker.record("req.1", "default", prompt_tokens=10000, completion_tokens=2000, cached_tokens=4000, wall_ms=120.0)
        tracker.record("req.1", "default", prompt_tokens=2000, completion_tokens=500, is_rework=True, wall_ms=40.0)
        s = tracker.summary("req.1")
        self.assertEqual(s["calls"], 2)
        self.assertEqual(s["total_tokens"], 14500)
        self.assertEqual(s["rework_tokens"], 2500)
        self.assertGreater(s["cost_usd"], 0.0)

        router = ModelRouter()
        diff_low = router.classify_difficulty(subtask_count=1, impacted_files=1)
        diff_high = router.classify_difficulty(subtask_count=6, impacted_files=10, has_conflicts=True, risk_level="high")
        self.assertEqual(diff_low, "low")
        self.assertEqual(diff_high, "critical")

        # Flexible policy selects tier by difficulty
        free = router.select(UserModelPolicy(pinned_agent="codex"), diff_low)
        self.assertEqual(free["effort"], "low")
        self.assertEqual(free["model"], "mini")
        self.assertEqual(free["agent"], "codex")

        # User-pinned model & effort MUST NEVER be overridden
        pinned = router.select(
            UserModelPolicy(pinned_agent="claude-code", pinned_model="sonnet", pinned_effort="medium"),
            diff_high,
        )
        self.assertEqual(pinned["agent"], "claude-code")
        self.assertEqual(pinned["model"], "sonnet")
        self.assertEqual(pinned["effort"], "medium")
        self.assertTrue(pinned["overridden_by_policy"])


if __name__ == "__main__":
    unittest.main()
