"""Offline graph and stale-result regressions."""
import json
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

    def test_dependency_rebase_cross_branch_drift_and_order_independence(self):
        # Order-only depends_on change must NOT trigger false drift
        b_ord = State([
            Claim("a", FINDING, "1", "req.1"),
            Claim("b", FINDING, "2", "req.1"),
            Claim("out", DECISION, "ok", "req.1", depends_on=["a", "b"]),
        ])
        o_ord = b_ord.copy()
        t_ord = b_ord.copy()
        t_ord.put(Claim("out", DECISION, "ok", "req.2", depends_on=["b", "a"]))
        m_ord, _ = merge3(b_ord, o_ord, t_ord)
        self.assertEqual(stale_after_merge(b_ord, o_ord, t_ord, m_ord),
                         {"all": [], "branch": [], "main": []})

        # GOA-14 #1 forward: branch rebases booking depends_on from feed.legacy to feed.live (same value "open")
        # while main changed feed.live to "closed"
        base = State([
            Claim("feed.legacy", FINDING, "open", "req.0", at=1),
            Claim("feed.live", FINDING, "open", "req.0", at=1),
            Claim("booking", DECISION, "open", "req.0", depends_on=["feed.legacy"], at=1),
        ])
        ours_fwd = base.copy()
        ours_fwd.put(Claim("feed.live", FINDING, "closed", "req.2", at=2))
        theirs_fwd = base.copy()
        theirs_fwd.put(Claim("booking", DECISION, "open", "req.1", depends_on=["feed.live"], at=3))
        merged_fwd, _ = merge3(base, ours_fwd, theirs_fwd)
        self.assertEqual(stale_after_merge(base, ours_fwd, theirs_fwd, merged_fwd), {
            "all": ["booking"],
            "branch": ["booking"],
            "main": [],
        })

        # GOA-14 #1 symmetric: main rebases booking depends_on to feed.live while branch changes feed.live to "closed"
        ours_sym = base.copy()
        ours_sym.put(Claim("booking", DECISION, "open", "req.2", depends_on=["feed.live"], at=2))
        theirs_sym = base.copy()
        theirs_sym.put(Claim("feed.live", FINDING, "closed", "req.1", at=3))
        merged_sym, _ = merge3(base, ours_sym, theirs_sym)
        self.assertEqual(stale_after_merge(base, ours_sym, theirs_sym, merged_sym), {
            "all": ["booking"],
            "branch": [],
            "main": ["booking"],
        })

        # End-to-end Agent._merge: both recompute and stalled paths prevent merging obsolete "open" booking
        for direction in ("branch_rebased", "main_rebased"):
            for can_recompute in (True, False):
                with self.subTest(direction=direction, can_recompute=can_recompute), TemporaryDirectory() as path:
                    skill = QuotaSkill(())
                    agent = Agent(path, lang="en", skills=[skill])
                    seed = State([
                        Claim("feed.legacy", FINDING, "open", "req.0", at=1),
                        Claim("feed.live", FINDING, "open", "req.0", at=1),
                        Claim("booking", FINDING, "open", "req.0", depends_on=["feed.legacy"], at=1),
                    ])
                    agent.repo.commit_state("main", seed, "seed feeds", {})
                    agent.submit("update booking")

                    first_step = (
                        [Claim("booking", FINDING, "open", "req.1", depends_on=["feed.live"])]
                        if direction == "branch_rebased"
                        else [Claim("feed.live", FINDING, "closed", "req.1")]
                    )

                    def recompute_step(st, req, at):
                        bk = st.get("booking")
                        if bk is not None and bk.status == INVALID:
                            if not can_recompute:
                                return None
                            dep_id = bk.depends_on[0]
                            return [Claim("booking", FINDING, st.get(dep_id).value, req, depends_on=list(bk.depends_on))]
                        return None

                    with patch.object(skill, "next_step", side_effect=[first_step]), \
                         patch.object(skill, "pending", return_value=[]):
                        agent.tick()

                    main_st = agent.repo.read_state("main")
                    if direction == "branch_rebased":
                        main_st.put(Claim("feed.live", FINDING, "closed", "req.99", at=50))
                    else:
                        main_st.put(Claim("booking", FINDING, "open", "req.99", depends_on=["feed.live"], at=50))
                    agent.repo.commit_state("main", main_st, "concurrent main update", {})

                    with patch.object(skill, "next_step", side_effect=recompute_step), \
                         patch.object(skill, "pending", return_value=[]):
                        agent.run()

                    final_main = agent.repo.read_state("main")
                    if can_recompute:
                        self.assertEqual(agent.tasks[0].status, "merged")
                        self.assertEqual(final_main.get("booking").value, "closed")
                        self.assertEqual(final_main.get("booking").status, CONFIRMED)
                    else:
                        self.assertEqual(agent.tasks[0].outcome, "stalled")
                        self.assertFalse(agent.tasks[0].conversation_merged)

    def test_synced_main_trailer_restored_across_restart_prevents_resync_loop(self):
        with TemporaryDirectory() as path:
            skill = QuotaSkill(())
            agent = Agent(path, lang="en", skills=[skill])
            agent.submit("start")
            initial = [
                Claim("source.city", ASSUMPTION, "Busan", "req.1"),
                Claim("answer", DECISION, "Busan plan", "req.1", depends_on=["source.city"]),
            ]
            with patch.object(skill, "next_step", side_effect=[initial]), \
                 patch.object(skill, "pending", return_value=[]):
                agent.tick()

            main = agent.repo.read_state("main")
            main.put(Claim("source.city", ASSUMPTION, "Daegu", "req.2", corrects="req.1", at=50))
            main_head = agent.repo.commit_state("main", main, "correct city on main", {})

            # Tick 1 triggers drift sync commit with Synced-Main trailer
            with patch.object(skill, "next_step", return_value=None), \
                 patch.object(skill, "pending", return_value=[]):
                agent.tick()
            self.assertEqual(agent.tasks[0].synced_main_head, main_head)
            self.assertIn(f"Synced-Main: {main_head}", agent.repo.message("req/1"))

            # Restart Agent and have stubborn skill keep producing stale drift at the same main_head
            def stubborn_recompute(state, req, at):
                if state.get("answer") and state.get("answer").status == INVALID:
                    state.claims["source.city"] = Claim("source.city", ASSUMPTION, "Busan", "req.1", at=1)
                    return [Claim("answer", DECISION, "stale Busan plan", "req.1", depends_on=["source.city"])]
                return None

            reopened = Agent(path, lang="en", skills=[skill])
            self.assertEqual(reopened.tasks[0].synced_main_head, main_head)
            commits_before = len(reopened.repo.log("req/1", n=50))
            with patch.object(skill, "next_step", side_effect=stubborn_recompute), \
                 patch.object(skill, "pending", return_value=[]):
                reopened.run(max_ticks=10)
            self.assertEqual(reopened.tasks[0].outcome, "stalled")
            self.assertFalse(reopened.tasks[0].conversation_merged)
            # Only 1 recompute commit happened after restart, no repeated sync main commit
            self.assertEqual(len(reopened.repo.log("req/1", n=50)), commits_before + 1)

    def test_shared_wildcard_trace_causes_bases_and_drift_sync_scale(self):
        import time
        from goa.agent import _sync_drift_to_branch

        # Exact order and semantic equivalence on mixed direct + shared wildcard graph
        small = State([
            Claim("src.0", FINDING, "a"),
            Claim("src.1", FINDING, "b"),
            Claim("mid.0", FINDING, "m0", depends_on=["src.*", "src.1"]),
            Claim("mid.1", FINDING, "m1", depends_on=["src.*"]),
            Claim("out.0", DECISION, "o0", depends_on=["mid.*", "src.0"]),
        ])
        trace = small.trace_causes("out.0")
        self.assertEqual(trace["upstream"], ["mid.0", "mid.1", "src.0", "src.1"])
        self.assertEqual(small.bases(["out.0"], ["src.1", "mid.0"]), ["src.1", "mid.0"])

        # Scale benchmark at n=2000 shared wildcard fan-in/fan-out
        n = 2000
        large = State(
            [Claim(f"src.{i}", FINDING, i) for i in range(n)]
            + [Claim(f"mid.{i}", FINDING, i, depends_on=["src.*"]) for i in range(n)]
            + [Claim("out.0", DECISION, 0, depends_on=["mid.*"])]
        )
        t0 = time.process_time()
        tc = large.trace_causes("out.0")
        dt_trace = time.process_time() - t0
        self.assertEqual(len(tc["upstream"]), 2 * n)
        self.assertEqual(tc["upstream"][:3], ["mid.0", "mid.1", "mid.2"])
        self.assertEqual(tc["upstream"][n:n + 3], ["src.0", "src.1", "src.2"])
        self.assertLess(dt_trace, 0.05)

        t0 = time.process_time()
        bs = large.bases(["out.0"], ["src.0", f"src.{n - 1}"])
        dt_bases = time.process_time() - t0
        self.assertEqual(bs, ["src.0", f"src.{n - 1}"])
        self.assertLess(dt_bases, 0.05)

        branch_copy = large.copy()
        merged_copy = large.copy()
        merged_copy.put(Claim("src.0", FINDING, 999))
        t0 = time.process_time()
        synced = _sync_drift_to_branch(branch_copy, merged_copy, ["out.0"])
        dt_sync = time.process_time() - t0
        self.assertEqual(synced, ["src.0"])
        self.assertEqual(branch_copy.get("out.0").status, INVALID)
        self.assertLess(dt_sync, 0.08)

    def test_safety_audit_state_shared_dependency_paths_scale_linearly(self):
        import time
        from goa.safety import safety_audit_state

        n = 400
        claims = [Claim(f"c.{i}", CONSTRAINT, f"exclude tok{i}", "req.1") for i in range(n)]
        claims += [Claim(f"a.{i}", ASSUMPTION, f"v{i}", "req.1", evidence="user", confidence=0.9) for i in range(n)]
        for i in range(n):
            deps = ([f"c.{j}" for j in range(n)] + ["a.*"]) if i == 0 else [f"hub.{i - 1}"]
            claims.append(Claim(f"hub.{i}", DECISION, f"step {i}", "req.1", depends_on=deps))
        claims.append(Claim("out.0", DECISION, "use tok0", "req.1", depends_on=[f"hub.{n - 1}"]))
        st = State(claims)

        t0 = time.process_time()
        rep = safety_audit_state(st)
        dt = time.process_time() - t0
        self.assertFalse(rep["ok"])
        self.assertEqual(len(rep["semantic_conflicts"]), 1)
        self.assertEqual(rep["semantic_conflicts"][0]["constraint"], "c.0")
        self.assertEqual(len(rep["assumptions"]["counterfactual_impact"]["a.0"]), n + 1)
        self.assertLess(dt, 0.15)

    def test_merge3_claim_same_and_sparse_redundant_audit_scale(self):
        import time
        import tracemalloc

        # 1. Exact Claim.same equivalence across empty optional fields, mutables, and distinct values
        empties = [None, "", [], 0, False]
        for v1 in empties + [{}, {"k": [1, 2]}, [1, 2], "Busan", 1, True]:
            for v2 in empties + [{}, {"k": [1, 2]}, [1, 3], "Busan", 1, True]:
                c1 = Claim("x.1", FINDING, value=v1, prev=v1, from_="req.1", depends_on=["a"], at=2)
                c2 = Claim("x.1", FINDING, value=v2, prev=v2, from_="req.1", depends_on=["a"], at=2)
                # as stored: Python calls 0 and False equal, state.yaml does not
                self.assertEqual(c1.same(c2), json.dumps(c1.to_dict()) == json.dumps(c2.to_dict()), (v1, v2))
        c_self = Claim("x.self", DECISION, {"items": [1, 2, 3]})
        self.assertTrue(c_self.same(c_self))
        self.assertFalse(c_self.same(None))

        # 2. 3,000-claim 3-way merge3 at least 2x faster than writing the same claims as JSON, which merge3 did for
        #    every comparison before GOA-20. Both are timed in turn: a loaded machine slows CPU time itself, so a
        #    limit in milliseconds (15 ms) failed there with nothing wrong in merge3.
        base = State(
            Claim(f"c.{i}", FINDING, {"items": list(range(40)), "i": i}, "req.1", at=1)
            for i in range(3000)
        )
        ours = base.copy()
        theirs = base.copy()
        # Mutating copy does not mutate base
        ours.get("c.0").value["items"].append(999)
        self.assertEqual(len(base.get("c.0").value["items"]), 40)
        ours.get("c.0").value["items"].pop()

        for i in range(0, 3000, 2):
            ours.put(Claim(f"c.{i}", FINDING, {"items": list(range(40)), "i": i + 10000}, "req.2", at=2))
        for i in range(1, 3000, 2):
            theirs.put(Claim(f"c.{i}", FINDING, {"items": list(range(40)), "i": i + 20000}, "req.3", at=3))

        def cpu_ms(work):
            t0 = time.process_time()
            work()
            return (time.process_time() - t0) * 1000

        def write_claims():
            for state in (base, ours, theirs):
                for claim in state:
                    json.dumps(claim.to_dict())

        times = [(cpu_ms(lambda: merge3(base, ours, theirs)), cpu_ms(write_claims)) for _ in range(5)]
        best_ms, written_ms = (min(column) for column in zip(*times))
        merged, conflicts = merge3(base, ours, theirs)
        self.assertEqual(conflicts, [])
        self.assertEqual(len(merged), 3000)
        self.assertEqual(merged.get("c.0").value["i"], 10000)
        self.assertEqual(merged.get("c.1").value["i"], 20001)
        self.assertLessEqual(best_ms * 2, written_ms,
                             f"3000-claim merge3 took {best_ms:.2f} ms, writing the claims {written_ms:.2f} ms")

        # 3. 27,000 sparse diamond claims (9,000 redundant edges) peak tracemalloc < 20 MiB (vs 172.10 MiB baseline)
        diamonds = []
        expected_redundant = []
        for g in range(9000):
            a, b, c = f"g{g}.a", f"g{g}.b", f"g{g}.c"
            diamonds.append(Claim(a, FINDING, g))
            diamonds.append(Claim(b, FINDING, g, depends_on=[a]))
            diamonds.append(Claim(c, DECISION, g, depends_on=[a, b]))
            expected_redundant.append((c, a))
        st_sparse = State(diamonds)
        tracemalloc.start()
        try:
            rep = st_sparse.audit_dependencies(include_redundant=True)
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        peak_mib = peak_bytes / (1024 * 1024)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["redundant"], expected_redundant)
        self.assertLess(peak_mib, 20.0, f"27k sparse audit peak memory {peak_mib:.2f} MiB >= 20 MiB")

        # 4. Hybrid tuple->bitmask promotion equivalence on dense wildcard hub + cycle + self-loop
        dense_claims = [Claim(f"hub.{i}", FINDING, i) for i in range(16)]
        dense_claims.append(Claim("cyc.1", FINDING, 1, depends_on=["cyc.2", "hub.*"]))
        dense_claims.append(Claim("cyc.2", FINDING, 2, depends_on=["cyc.1", "hub.0"]))
        dense_claims.append(Claim("self.loop", FINDING, 3, depends_on=["self.loop"]))
        dense_claims.append(Claim("top", DECISION, 4, depends_on=["cyc.1", "hub.3", "self.loop"]))
        rep_dense = State(dense_claims).audit_dependencies(include_redundant=True)
        self.assertFalse(rep_dense["ok"])
        self.assertEqual(len(rep_dense["cycles"]), 2)
        self.assertIn(("cyc.2", "hub.0"), rep_dense["redundant"])
        self.assertIn(("top", "hub.3"), rep_dense["redundant"])
        self.assertNotIn(("top", "self.loop"), rep_dense["redundant"])
