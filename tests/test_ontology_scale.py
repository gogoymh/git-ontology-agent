"""Offline graph and stale-result regressions."""
import random
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from goa.agent import Agent
from tests.test_restated_supplement import QuotaSkill
from goa.ontology import Claim, State, FINDING, DECISION, INVALID
from goa.safety import detect_semantic_conflicts


def chain(size):
    return State(Claim(f"c{i}", FINDING, depends_on=[f"c{i-1}"] if i else [])
                 for i in reversed(range(size)))


class GraphTests(unittest.TestCase):
    def test_held_matches_per_candidate_search_after_mutation(self):
        rng = random.Random(8)
        ids = ["z.b", "a", "z.a", "z.a.n", "last"]
        state = State(Claim(cid, DECISION) for cid in ids)
        for _ in range(500):
            for c in state:
                c.depends_on[:] = rng.sample(ids + ["z.*", "z.a.*", "missing"], rng.randrange(4))
                c.status = rng.choice(["conflict", "conflict", "confirmed"])
                c.alternatives[:] = [1, 2][:rng.choice([1, 2, 2])]
            candidates = [c.id for c in state if c.status == "conflict" and len(c.alternatives) >= 2]
            roots = [cid for cid in candidates if not state.bases([cid], set(candidates) - {cid})]
            self.assertEqual([c.id for c in state.held()], roots or candidates)

    def test_resolved_edges_and_diagnostic_order(self):
        state = State([Claim("out", DECISION, depends_on=["src.*", "meter", "src.b", "absent"]),
                       Claim("src.b", FINDING, depends_on=["src.a", "meter"]),
                       Claim("src.a", FINDING), Claim("meter", "Progress", depends_on=["out"])])
        self.assertEqual(state.audit_dependencies(), dict(
            ok=False, missing=[("out", "absent")], cycles=[],
            redundant=[("out", "src.a"), ("out", "meter")]))

    def test_shared_patterns_preserve_cycle_paths_and_missing_order(self):
        state = State([Claim("root", FINDING, depends_on=["src.*", "src.sub.*"]),
                       Claim("src.sub.a", FINDING, depends_on=["src.*", "root"]),
                       Claim("src.b", FINDING, depends_on=["src.sub.*", "src.sub.a"]),
                       Claim("only.one", FINDING, depends_on=["only.*", "lost"])])
        self.assertEqual(state.audit_dependencies(include_redundant=False), dict(
            ok=False, missing=[("only.one", "only.*"), ("only.one", "lost")],
            cycles=[["src.sub.a", "src.b", "src.sub.a"], ["root", "src.sub.a", "root"]]))

    def test_reverse_chain(self):
        self.assertEqual(chain(1050).audit_dependencies(),
                         dict(ok=True, missing=[], redundant=[], cycles=[]))

    def test_wildcard_status(self):
        for pattern in ("source.item", "source.*"):
            state = State([Claim("source.item", FINDING, status=INVALID),
                           Claim("result", DECISION, depends_on=[pattern])])
            self.assertEqual([c["dependency"] for c in detect_semantic_conflicts(state)],
                             ["source.item"])

    def test_mutable_patterns_and_archived_paths(self):
        state = State([Claim("out", DECISION, depends_on=["items.*", "optional.*"])])
        self.assertEqual(state.dependents(["other.a"]), [])
        state.put(Claim("items.new", FINDING, status=INVALID))
        self.assertEqual(state.bases(["out"], ["items.new"]), ["items.new"])
        state.get("out").depends_on[:] = ["other.*"]
        self.assertEqual(state.dependents(["items.new"]), [])
        state.get("items.new").status = "superseded"
        state.get("out").depends_on[:] = ["items.*", "optional.*"]
        self.assertEqual(state.invalidate_stale_results(), [])

    def test_agent_rejects_stale_step_and_merge(self):
        for stage, status, pattern, typ in (
            ("step", "conflict", "source.*", FINDING),
            ("step", INVALID, "source.item", DECISION),
            ("step", "in_progress", "source.item", FINDING),
            ("merge", "in_progress", "source.*", DECISION),
            ("merge", INVALID, "source.*", DECISION),
        ):
            with self.subTest(stage=stage, status=status), TemporaryDirectory() as path:
                skill = QuotaSkill(())
                agent = Agent(path, lang="en", skills=[skill])
                agent.submit("start")
                source = Claim("source.item", FINDING, "input", "req.1", status)
                result = Claim("answer", typ, "obsolete value", "req.1", depends_on=[pattern])
                claims = [source, result] if stage == "step" else [result]
                with patch.object(skill, "next_step", side_effect=[claims, None]), \
                     patch.object(skill, "pending", return_value=[]):
                    replies = agent.tick()
                    if stage == "merge":
                        main = agent.repo.read_state("main")
                        main.put(source)
                        agent.repo.commit_state("main", main, "source changed independently", {})
                        replies = agent.tick()
                self.assertEqual(agent.tasks[0].outcome, "stalled")
                self.assertFalse(agent.tasks[0].conversation_merged)
                self.assertTrue(replies)
                self.assertTrue(all("obsolete value" not in a.text for a in replies))
                self.assertIsNone(agent.repo.read_state("main").get("answer"))

    def test_audit_preserves_diagnostics_in_deep_graph(self):
        for reverse in (True, False):
            nodes = list(chain(1050))
            if not reverse:
                nodes.reverse()
            state = State(nodes)
            state.get("c0").depends_on = ["c1", "absent.*"]
            state.get("c1049").depends_on.append("c1047")
            report = state.audit_dependencies()
            self.assertEqual(report["missing"], [("c0", "absent.*")])
            self.assertEqual(report["redundant"], [("c1049", "c1047")])
            self.assertEqual(report["cycles"], [["c1", "c0", "c1"]] if reverse else
                             [["c0", "c1", "c0"]])
            self.assertFalse(report["ok"])

    def test_keep_multiple_roots_metadata_and_cycle(self):
        state = State([Claim("req", "Request", depends_on=["items.*"]),
                       Claim("meter", "Progress", depends_on=["req"]),
                       Claim("a", FINDING, depends_on=["meter", "b"]),
                       Claim("b", FINDING, depends_on=["a", "root"]),
                       Claim("kept", FINDING, depends_on=["items.a"]),
                       Claim("untouched", DECISION, depends_on=["kept"])])
        self.assertEqual(state.invalidate(["items.a", "root"], keep=["kept"]), ["a", "b"])
        self.assertEqual([c.id for c in state if c.status == "confirmed"],
                         ["req", "meter", "kept", "untouched"])

    def test_agent_recomputes_source_and_result_in_one_step(self):
        with TemporaryDirectory() as path:
            skill = QuotaSkill(())
            agent = Agent(path, lang="en", skills=[skill])
            agent.submit("start")
            state = agent.repo.read_state("req/1")
            state.put(Claim("source.item", FINDING, status=INVALID))
            state.put(Claim("answer", DECISION, "old answer", status=INVALID))
            agent.repo.commit_state("req/1", state, "invalidate old result", {})
            batch = [Claim("answer", DECISION, "fresh answer", "req.1",
                           depends_on=["source.*", "optional.*"]),
                     Claim("source.item", FINDING, "fresh source", "req.1")]
            with patch.object(skill, "next_step", side_effect=[batch, None]), \
                 patch.object(skill, "pending", return_value=[]):
                final = agent.run()[-1]
            self.assertEqual(final.kind, "final")
            self.assertIn("fresh answer", final.text)
            self.assertEqual(agent.repo.read_state("main").get("answer").status, "confirmed")
