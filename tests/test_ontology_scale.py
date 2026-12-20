"""Offline graph and stale-result regressions."""
import random
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from goa.agent import Agent
from tests.test_restated_supplement import QuotaSkill
from goa.ontology import (ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, PROGRESS, REQUEST,
                          SUPERSEDED, Claim, State, merge3, stale_after_merge)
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

    def test_stale_after_merge_cases(self):
        # 1. Unrelated branches (trip on theirs + meeting on ours) -> no stale claims
        base = State()
        ours = State([
            Claim("req.3", REQUEST, "meeting?", "req.3"),
            Claim("meeting.tomorrow", FINDING, "2 PM", "req.3"),
        ])
        theirs = State([
            Claim("req.1", REQUEST, "Busan trip", "req.1"),
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("plan.train", DECISION, "Tue 08:00 KTX", "req.1", depends_on=["trip.city"]),
            Claim("hotel.candidates", FINDING, "C, B, A", "req.1", depends_on=["trip.city", "constraint.*"]),
            Claim("plan.hotel", DECISION, "Hotel C", "req.1", depends_on=["hotel.candidates", "constraint.*"]),
        ])
        merged, _ = merge3(base, ours, theirs)
        self.assertEqual(stale_after_merge(base, ours, theirs, merged),
                         {"all": [], "branch": [], "main": []})

        # 2. Single branch recomputed cause and results together -> no stale claims
        base2 = theirs.copy()
        ours2 = base2.copy()
        theirs2 = base2.copy()
        theirs2.correct(Claim("trip.city", ASSUMPTION, "Daegu", "req.2"))
        theirs2.put(Claim("plan.train", DECISION, "Tue 08:30 KTX", "req.2", depends_on=["trip.city"]))
        theirs2.put(Claim("hotel.candidates", FINDING, "B, F, G", "req.2", depends_on=["trip.city", "constraint.*"]))
        theirs2.put(Claim("plan.hotel", DECISION, "Hotel B", "req.2", depends_on=["hotel.candidates", "constraint.*"]))
        merged2, _ = merge3(base2, ours2, theirs2)
        self.assertEqual(stale_after_merge(base2, ours2, theirs2, merged2),
                         {"all": [], "branch": [], "main": []})

        # 3. Wildcard constraint.* added on main while branch confirmed hotel decisions -> branch stale, train kept
        ours3 = State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("constraint.budget", CONSTRAINT, "500k", "req.2"),
        ])
        merged3, _ = merge3(State([Claim("trip.city", ASSUMPTION, "Busan", "req.1")]), ours3, theirs)
        self.assertEqual(stale_after_merge(base, ours3, theirs, merged3), {
            "all": ["hotel.candidates", "plan.hotel"],
            "branch": ["hotel.candidates", "plan.hotel"],
            "main": [],
        })

        # 4. Stacked constraints invalidate results on both sides (or winning side)
        b4 = State([Claim("trip.city", ASSUMPTION, "Busan", "req.1")])
        o4 = State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("constraint.depart", CONSTRAINT, "morning", "req.2"),
            Claim("plan.train", DECISION, "08:00 KTX", "req.2", depends_on=["trip.city", "constraint.depart"]),
        ])
        t4 = State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("constraint.depart", CONSTRAINT, "Monday", "req.3"),
            Claim("plan.train", DECISION, "08:00 KTX", "req.3", depends_on=["trip.city", "constraint.depart"]),
        ])
        merged4, _ = merge3(b4, o4, t4)
        self.assertEqual(merged4.get("constraint.depart").value, ["morning", "Monday"])
        self.assertEqual(stale_after_merge(b4, o4, t4, merged4), {
            "all": ["plan.train"],
            "branch": ["plan.train"],
            "main": ["plan.train"],
        })

        # 5. Branch adds wildcard constraint while main already holds confirmed dependent result -> main stale
        o5 = State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("plan.hotel", DECISION, "Hotel C", "req.1", depends_on=["trip.city", "constraint.*"]),
            Claim("plan.hotel#old", DECISION, "Hotel X", "req.0", status=SUPERSEDED, depends_on=["constraint.*"]),
            Claim("archived.note", DECISION, "kept", "req.1", depends_on=["plan.hotel#old"]),
        ])
        t5 = State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1"),
            Claim("constraint.lodging", CONSTRAINT, "near station", "req.2"),
        ])
        merged5, _ = merge3(b4, o5, t5)
        self.assertEqual(stale_after_merge(b4, o5, t5, merged5), {
            "all": ["plan.hotel"],
            "branch": [],
            "main": ["plan.hotel"],
        })

    def test_agent_merge_recomputes_only_drifted_claims_with_trip_skill(self):
        with TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="en")
            agent.submit("Plan my Busan business trip next week")
            for _ in range(4):
                agent.tick()  # plan.train, hotel.candidates, plan.hotel (Hotel C), plan.total committed on req/1
            branch_before = agent.repo.read_state("req/1")
            self.assertIn("Hotel C", branch_before.get("plan.hotel").value)
            train_before = branch_before.get("plan.train").to_dict()

            # Independently commit a tight budget constraint onto main before req/1 merges.
            main = agent.repo.read_state("main")
            main.put(Claim("constraint.budget", CONSTRAINT, "₩500,000", "req.99", label="budget", at=99))
            agent.repo.commit_state("main", main, "constraint.budget: add (₩500,000)", {})

            replies = agent.run()
            self.assertEqual(agent.tasks[0].status, "merged")
            self.assertTrue(agent.tasks[0].conversation_merged)
            merged_main = agent.repo.read_state("main")
            self.assertEqual(merged_main.get("plan.train").to_dict(), train_before)
            self.assertIn("Hotel A", merged_main.get("plan.hotel").value)
            self.assertIn("within the ₩500,000 budget", merged_main.get("plan.total").value)
            self.assertTrue(any(r.kind == "final" and "Hotel A" in r.text for r in replies))
            self.assertTrue(all("Hotel C" not in r.text for r in replies if r.kind == "final"))

    def test_agent_merge_stalls_when_skill_cannot_resolve_cross_branch_drift(self):
        # Case 1: skill returns None after drift sync marks dependent INVALID
        with TemporaryDirectory() as path:
            skill = QuotaSkill(())
            agent = Agent(path, lang="en", skills=[skill])
            agent.submit("start")
            batch = [Claim("answer", DECISION, "obsolete value", "req.1", depends_on=["constraint.*"])]
            with patch.object(skill, "next_step", side_effect=[batch, None, None]), \
                 patch.object(skill, "pending", return_value=[]):
                agent.tick()  # commits answer on req/1
                main = agent.repo.read_state("main")
                main.put(Claim("constraint.budget", CONSTRAINT, "500k", "req.2", at=50))
                agent.repo.commit_state("main", main, "budget added on main", {})
                replies = agent.run()
            self.assertEqual(agent.tasks[0].outcome, "stalled")
            self.assertFalse(agent.tasks[0].conversation_merged)
            self.assertTrue(replies)
            self.assertIsNone(agent.repo.read_state("main").get("answer"))

        # Case 2: skill stubbornly drops synced upstream claim so drift remains at the same main_head
        with TemporaryDirectory() as path:
            skill = QuotaSkill(())
            agent = Agent(path, lang="en", skills=[skill])
            agent.submit("start")
            initial = [
                Claim("source.city", ASSUMPTION, "Busan", "req.1"),
                Claim("answer", DECISION, "Busan plan", "req.1", depends_on=["source.city"]),
            ]

            def stubborn_recompute(state, req, at):
                if state.get("answer") and state.get("answer").status == INVALID:
                    state.claims["source.city"] = Claim("source.city", ASSUMPTION, "Busan", "req.1", at=1)
                    return [Claim("answer", DECISION, "stale Busan plan", "req.1", depends_on=["source.city"])]
                return None

            with patch.object(skill, "next_step", side_effect=[
                initial,
                None,
            ]), patch.object(skill, "pending", return_value=[]):
                agent.tick()
            main = agent.repo.read_state("main")
            main.put(Claim("source.city", ASSUMPTION, "Daegu", "req.2", corrects="req.1", at=50))
            agent.repo.commit_state("main", main, "correct city on main", {})
            with patch.object(skill, "next_step", side_effect=stubborn_recompute), \
                 patch.object(skill, "pending", return_value=[]):
                agent.run()
            self.assertEqual(agent.tasks[0].outcome, "stalled")
            self.assertFalse(agent.tasks[0].conversation_merged)
            self.assertIsNone(agent.repo.read_state("main").get("answer"))

    def test_redundant_audit_matches_reference_dfs_and_scales(self):
        import time
        from collections import Counter

        def reference_redundant(st: State):
            targets = st.dependency_targets()
            patterns = {c.id: c.depends_on for c in st if c.type != PROGRESS}

            def nbrs(node):
                seen = set()
                for pat in patterns[node]:
                    wildcard = pat.endswith(".*")
                    for cid in targets(pat):
                        if not (wildcard and cid == node) and cid not in seen:
                            seen.add(cid)
                            yield cid

            adj = {node: list(nbrs(node)) for node in patterns}
            incoming = Counter(dep for deps in adj.values() for dep in deps)
            has_cycles = bool(st.audit_dependencies(include_redundant=False)["cycles"])
            out = []
            for node, deps in adj.items():
                if len(deps) < 2:
                    continue
                for dep in deps:
                    if not has_cycles and incoming[dep] == 1:
                        continue
                    frontier = [d for d in deps if d != dep]
                    seen = set(frontier)
                    found = False
                    while frontier and not found:
                        cur = frontier.pop()
                        for nxt in adj.get(cur, ()):
                            if nxt == dep:
                                found = True
                                break
                            if nxt not in seen:
                                seen.add(nxt)
                                frontier.append(nxt)
                    if found:
                        out.append((node, dep))
            return out

        rng = random.Random(20261220)
        pool_ids = [
            "a.0", "a.1", "a.2", "a.3", "a.4",
            "a.sub.0", "a.sub.1", "a.sub.2", "a.sub.3",
            "b.0", "b.1", "b.2", "b.3",
            "c", "d", "prog.0", "prog.1", "solo.0",
        ]
        wildcards = ["a.*", "a.sub.*", "b.*", "prog.*", "solo.*", "absent.*", "missing.id"]
        for trial in range(240):
            chosen = rng.sample(pool_ids, rng.randint(5, len(pool_ids)))
            claims = []
            for cid in chosen:
                typ = PROGRESS if rng.random() < 0.15 else rng.choice([FINDING, DECISION])
                deps = [rng.choice(chosen + wildcards) for _ in range(rng.randint(0, 6))]
                claims.append(Claim(cid, typ, depends_on=deps))
            st = State(claims)
            rep = st.audit_dependencies(include_redundant=True)
            self.assertEqual(rep["redundant"], reference_redundant(st), f"mismatch on trial {trial}")

        for n, budget_s in ((200, 0.1), (1000, 0.5)):
            st_scale = State(
                [Claim(f"src.{i}", FINDING) for i in range(n)]
                + [Claim(f"mid.{i}", FINDING, depends_on=["src.*"]) for i in range(n)]
                + [Claim(f"out.{i}", DECISION, depends_on=["src.*", "mid.*"]) for i in range(10)]
            )
            t0 = time.process_time()
            rep = st_scale.audit_dependencies(include_redundant=True)
            dt = time.process_time() - t0
            self.assertTrue(rep["ok"])
            self.assertEqual(len(rep["redundant"]), 10 * n)
            self.assertLess(dt, budget_s)
