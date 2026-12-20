"""Stage 3 tests: project environment & code graph analysis, change impact & related test discovery,
end-to-end traceability, independent review (omissions, out-of-scope edits, regressions, bad tests),
stdlib-only visual comparison, and CPU/memory/runtime performance delta analysis."""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.codegraph import ProjectAnalyzer, TraceabilityGraph
from goa.ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, REQUEST, Claim, State
from goa.review import IndependentReviewer, PerfAnalyzer, compare_images, write_png


class Stage3AnalysisReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-stage3-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_project_analyzer_symbols_types_calls_and_related_tests(self):
        os.makedirs(os.path.join(self.tmp, "pkg"))
        os.makedirs(os.path.join(self.tmp, "tests"))
        with open(os.path.join(self.tmp, "pyproject.toml"), "w", encoding="utf-8") as f:
            f.write("[project]\nname='demo'\n")
        with open(os.path.join(self.tmp, "pkg", "exporter.py"), "w", encoding="utf-8") as f:
            f.write(
                "def format_row(row: dict, include_email: bool = True) -> list:\n"
                "    return [row['name'], row['email']] if include_email else [row['name']]\n\n"
                "def export_csv(rows: list) -> list:\n"
                "    return [format_row(r) for r in rows]\n"
            )
        with open(os.path.join(self.tmp, "pkg", "service.py"), "w", encoding="utf-8") as f:
            f.write(
                "from pkg.exporter import export_csv\n"
                "def run_export(rows: list) -> list:\n"
                "    return export_csv(rows)\n"
            )
        with open(os.path.join(self.tmp, "tests", "test_exporter.py"), "w", encoding="utf-8") as f:
            f.write(
                "import unittest\n"
                "from pkg.exporter import export_csv\n"
                "class T(unittest.TestCase):\n"
                "    def test_ok(self):\n"
                "        self.assertEqual(export_csv([{'name': 'a', 'email': 'e'}]), [['a', 'e']])\n"
            )

        analyzer = ProjectAnalyzer(self.tmp)
        prof = analyzer.detect_environment()
        self.assertIn("python", prof.languages)
        self.assertIn("pyproject.toml", prof.manifests)
        self.assertTrue(prof.test_commands)

        stats = analyzer.index()
        self.assertGreaterEqual(stats["symbols"], 4)
        self.assertIn("pkg.exporter.format_row", analyzer.symbols)
        self.assertEqual(analyzer.symbols["pkg.exporter.format_row"].return_type, "list")

        impact = analyzer.impact_of_changes(["pkg/exporter.py"])
        self.assertIn("pkg.service.run_export", impact["impacted_symbols"])
        self.assertIn("pkg/service.py", impact["impacted_files"])
        self.assertIn("tests/test_exporter.py", impact["related_tests"])

    def test_traceability_graph_links_request_to_verification(self):
        st = State([
            Claim("req.1", REQUEST, "Fix CSV export", "req.1", at=1),
            Claim("constraint.sort", CONSTRAINT, "keep ascending sort", "req.1", at=2),
            Claim("assumption.fields", ASSUMPTION, "regular CSV excludes email", "req.1", at=3),
            Claim("decision.csv", DECISION, "filter email in regular export", "req.1",
                  depends_on=["constraint.sort", "assumption.fields"], at=4),
            Claim("finding.patch", FINDING, "updated exporter.py", "req.1",
                  depends_on=["decision.csv"], evidence="verified", source_ref="exporter.py",
                  check="python3 -m unittest -q", verified_at="abc123", at=5),
        ])
        graph = TraceabilityGraph().build(st)
        self.assertIn("req.1", graph["requests"])
        self.assertIn("constraint.sort", graph["requests"]["req.1"]["constraints"])
        self.assertIn("decision.csv", graph["requests"]["req.1"]["decisions"])
        self.assertIn("finding.patch", graph["requests"]["req.1"]["verified"])
        self.assertIn(("decision.csv", "finding.patch"), graph["edges"])

    def test_independent_reviewer_catches_omission_scope_regression_and_bad_test(self):
        bad_test = os.path.join(self.tmp, "test_bad.py")
        with open(bad_test, "w", encoding="utf-8") as f:
            f.write(
                "def test_empty():\n    x = 1 + 1\n\n"
                "def test_tautology():\n    assert True\n"
            )
        st = State([
            Claim("req.1", REQUEST, "Fix CSV export and preserve sort", "req.1", at=1),
            Claim("decision.csv", DECISION, "updated csv", "req.1", status=CONFIRMED, at=2),
            Claim("decision.stale", DECISION, "old", "req.1", status=INVALID, at=3),
        ])
        reviewer = IndependentReviewer()
        report = reviewer.review(
            state=st,
            expected_requirements=["preserve audit log"],
            allowed_files=["pkg/exporter.py"],
            changed_files=["pkg/exporter.py", "unrelated/other.py"],
            test_files=["test_bad.py"],
            baseline_passing_tests=["test_sort_preserved"],
            current_passing_tests=[],
            root=self.tmp,
        )
        self.assertFalse(report.ok)
        self.assertTrue(report.by_category("missing_requirement"))
        self.assertTrue(report.by_category("unnecessary_change"))
        self.assertTrue(report.by_category("regression"))
        self.assertEqual(len(report.by_category("bad_test")), 2)

    def test_visual_comparator_png_match_and_diff_bbox(self):
        w, h = 8, 8
        design = os.path.join(self.tmp, "design.png")
        same = os.path.join(self.tmp, "same.png")
        diff = os.path.join(self.tmp, "diff.png")
        base_rgb = bytes([20, 40, 60] * (w * h))
        mod_rgb = bytearray(base_rgb)
        # Change pixel (3, 4)
        idx = (4 * w + 3) * 3
        mod_rgb[idx:idx + 3] = bytes([250, 10, 10])

        write_png(design, w, h, base_rgb)
        write_png(same, w, h, base_rgb)
        write_png(diff, w, h, bytes(mod_rgb))

        r_same = compare_images(design, same)
        self.assertTrue(r_same["ok"])
        self.assertEqual(r_same["diff_pixels"], 0)
        self.assertIsNone(r_same["changed_bbox"])

        r_diff = compare_images(design, diff, max_diff_ratio=0.01)
        self.assertFalse(r_diff["ok"])
        self.assertEqual(r_diff["diff_pixels"], 1)
        self.assertEqual(r_diff["changed_bbox"], [3, 4, 3, 4])

    def test_perf_analyzer_measures_cpu_memory_and_runtime_delta(self):
        pa = PerfAnalyzer()
        before = pa.measure(lambda: sum(range(2000)), iterations=5)
        after_heavy = pa.measure(lambda: [bytearray(4096) for _ in range(32)], iterations=5)
        cmp = pa.compare(before, after_heavy, max_mem_ratio=1.5)
        self.assertGreater(cmp["peak_mem_delta_bytes"], 0)
        self.assertIn("cpu_delta_ms", cmp)
        self.assertIn("wall_delta_ms", cmp)

    def test_traceability_graph_linear_scale_and_equivalence(self):
        import random
        import time
        from goa.ontology import PROGRESS

        def legacy_build(state: State):
            nodes = {}
            edges = []
            for c in state:
                if c.type == "Progress":
                    continue
                nodes[c.id] = {
                    "id": c.id,
                    "type": c.type,
                    "status": c.status,
                    "from": c.from_,
                    "evidence": c.evidence,
                    "source_ref": c.source_ref,
                    "check": c.check,
                    "verified_at": c.verified_at,
                }
                if c.from_ and c.from_ != c.id and state.get(c.from_) is not None:
                    edges.append((c.from_, c.id))
                for dep in c.depends_on:
                    for cand in state:
                        if cand.id != c.id and (
                            dep == cand.id or (dep.endswith(".*") and cand.id.startswith(dep[:-1]))
                        ):
                            edges.append((cand.id, c.id))
            req_links = {}
            for c in state.of(REQUEST):
                downstream = state.dependents([c.id])
                by_from = [x.id for x in state if x.from_ == c.id and x.id != c.id and x.type != "Progress"]
                linked = list(dict.fromkeys(downstream + by_from))
                req_links[c.id] = {
                    "constraints": [i for i in linked if state.get(i) and state.get(i).type == CONSTRAINT],
                    "assumptions": [i for i in linked if state.get(i) and state.get(i).type == ASSUMPTION],
                    "decisions": [i for i in linked if state.get(i) and state.get(i).type == DECISION],
                    "findings": [i for i in linked if state.get(i) and state.get(i).type == FINDING],
                    "verified": [i for i in linked if state.get(i) and state.get(i).verified_at],
                }
            return {"nodes": nodes, "edges": list(dict.fromkeys(edges)), "requests": req_links}

        # 1. 100% output equivalence across randomized graphs with wildcards, Progress, and direct Request deps
        rng = random.Random(20261220)
        ids = ["req.1", "req.2", "c.a", "c.b", "a.sub.1", "a.sub.2", "d.1", "f.1", "p.1"]
        pats = ids + ["req.*", "c.*", "a.*", "a.sub.*", "missing.*"]
        types = [REQUEST, CONSTRAINT, ASSUMPTION, DECISION, FINDING, PROGRESS]
        for trial in range(40):
            claims = []
            for cid in ids:
                typ = REQUEST if cid.startswith("req.") else (PROGRESS if cid.startswith("p.") else rng.choice(types[1:5]))
                frm = rng.choice(["", "req.1", "req.2", "missing.req"])
                deps = rng.sample(pats, rng.randint(0, 3))
                ver = "sha1" if rng.random() < 0.3 else ""
                claims.append(Claim(cid, typ, cid, frm, depends_on=deps, verified_at=ver))
            st = State(claims)
            self.assertEqual(TraceabilityGraph().build(st), legacy_build(st), f"mismatch on trial {trial}")

        # 2. Scale: 800 requests (3,200 claims, 5,600 edges) in < 30 ms (60x+ faster than 1,856.49 ms baseline)
        scale_claims = []
        for r in range(800):
            rid = f"req.{r}"
            cid, aid, did = f"c.{r}", f"a.{r}", f"d.{r}"
            scale_claims.append(Claim(rid, REQUEST, f"request {r}", rid))
            scale_claims.append(Claim(cid, CONSTRAINT, f"constraint {r}", rid))
            scale_claims.append(Claim(aid, ASSUMPTION, f"assumption {r}", rid,
                                      depends_on=[cid, f"c.{(r + 1) % 800}"]))
            scale_claims.append(Claim(did, DECISION, f"decision {r}", rid, depends_on=[cid, aid], verified_at="ok"))
        st_scale = State(scale_claims)
        tg = TraceabilityGraph()
        best_ms = 1e9
        built = None
        for _ in range(3):
            t0 = time.process_time()
            built = tg.build(st_scale)
            best_ms = min(best_ms, (time.process_time() - t0) * 1000)
        self.assertEqual(len(built["nodes"]), 3200)
        self.assertEqual(len(built["edges"]), 5600)
        self.assertEqual(len(built["requests"]), 800)
        self.assertEqual(built["requests"]["req.799"]["verified"], ["d.799"])
        self.assertLess(best_ms, 30.0, f"TraceabilityGraph.build(3200) took {best_ms:.2f} ms (>= 30 ms)")


if __name__ == "__main__":
    unittest.main()
