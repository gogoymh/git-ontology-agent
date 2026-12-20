"""Inspect committed state through the same entry point as goa state."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from goa.cli import main
from goa.gitstore import Repo
from goa.ontology import Claim, DECISION, State


class SnapshotAudit(unittest.TestCase):
    def test_batch_audit(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            initial = repo.ensure_main()
            state = State([Claim("src.a", DECISION, status="conflict", alternatives=[1, 2]),
                           Claim("out", DECISION, status="in_progress", depends_on=["src.*", "src.a"])])
            history = [repo.commit_state("req/1", state, f"step {i}", {}) for i in range(10)]
            state.get("out").depends_on += ["out", "lost", "absent.*"]
            defective = repo.commit_state("broken", state, "bad graph", {})
            # Use ordinary Git blobs, including a commit with no state file.
            def snapshot(files):
                entries = []
                for name, content in files.items():
                    blob = repo.git("hash-object", "-w", "--stdin", input=content)
                    entries.append(f"100644 blob {blob}\t{name}\n")
                tree = repo.git("mktree", input="".join(entries))
                return repo.git("commit-tree", tree, "-m", "fixture")

            bad = [snapshot({}), snapshot({"state.yaml": "garbage"}),
                   snapshot({"state.yaml": '- {"id":"x","type":"Finding","depends_on":"src"}'})]
            refs = ["main", "unknown", "bad\nmain", "main", *history[:-1], *bad, "broken", "req/1"]
            original = repo.git("show-ref")

            def audit(refs):
                output = io.StringIO()
                args = [arg for ref in refs for arg in ("--ref", ref)]
                with redirect_stdout(output):
                    status = main(["state", "--repo", path, "--json", "--audit", *args])
                return status, json.loads(output.getvalue())

            status, rows = audit(refs)
            self.assertEqual(status, 1)
            self.assertEqual([r["ref"] for r in rows], refs)
            by_ref = dict(zip(refs, rows))
            self.assertIsNone(by_ref["unknown"]["sha"])
            for ref in ["unknown", "bad\nmain", *bad]:
                self.assertFalse(by_ref[ref]["ok"])
                self.assertTrue(by_ref[ref]["error"])
                self.assertIsNone(by_ref[ref]["cycles"])
            self.assertEqual([by_ref[ref]["sha"] for ref in bad], bad)
            self.assertEqual(by_ref["main"]["sha"], initial)
            self.assertEqual(by_ref["main"]["held"], [])
            self.assertEqual(by_ref["req/1"]["sha"], history[-1])
            for ref in [*history[:-1], "req/1"]:
                self.assertTrue(by_ref[ref]["ok"])
                self.assertEqual(by_ref[ref]["held"], ["src.a"])
            self.assertEqual(by_ref["broken"], dict(ref="broken", sha=defective, ok=False,
                             missing=[["out", "lost"], ["out", "absent.*"]],
                             cycles=[["out", "out"]], held=["src.a"], stale=[]))
            self.assertEqual(audit(["main", *history])[0], 0)
            self.assertEqual(repo.git("show-ref"), original)

    def test_safety_snapshot_batches_and_strict_json_at_public_entry_points(self):
        from tests.test_mcp import handshake, tool

        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            clean = repo.ensure_main()
            snapshots = [clean]
            malformed = {
                1: ('"depends_on":["lost"],"depends_on":[]', "duplicate JSON key"),
                2: ('"confidence":NaN', "non-finite"),
                3: ('"value":{"nested":[Infinity]}', "non-finite"),
                4: ('"value":-1e999', "non-finite"),
                5: ('"value":{"nested":{"x":1,"x":2}}', "duplicate JSON key"),
            }
            for i in range(1, 12):
                fields = malformed.get(i, ('"value":1.25e2,"confidence":0.8', ""))[0]
                record = '- {"id":"a","type":"Assumption",' + fields + '}\n'
                blob = repo.git("hash-object", "-w", "--stdin", input=record)
                tree = repo.git("mktree", input=f"100644 blob {blob}\tstate.yaml\n")
                snapshots.append(repo.git("commit-tree", tree, "-p", snapshots[-1], "-m", str(i)))
            repo.git("update-ref", "refs/heads/audit/history", snapshots[-1])
            before = (repo.git("show-ref"), repo.git("rev-list", "--all"))
            refs = [*snapshots, "unknown", snapshots[1]]

            def cli(*args):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = main(["state", "--repo", path, "--json", *args])
                self.assertEqual(code, 1)
                return json.loads(output.getvalue())

            def check_rows(rows, positions):
                self.assertEqual([r["sha"] for r in rows],
                                 [snapshots[i] if i is not None else None for i in positions])
                for row, i in zip(rows, positions):
                    self.assertEqual(row["ok"], i is not None and i not in malformed)
                    if i in malformed:
                        self.assertIn(malformed[i][1], row["error"])
                        self.assertIn("line 1", row["error"])
                    elif i is None:
                        self.assertIn("unknown ref", row["error"])
                    else:
                        self.assertNotIn("error", row)

            flags = [arg for ref in refs for arg in ("--ref", ref)]
            positions = [*range(len(snapshots)), None, 1]
            check_rows(cli("--audit", *flags), positions)
            rows = cli("--safety", *flags)
            self.assertEqual([row["ref"] for row in rows], refs)
            check_rows(rows, positions)
            self.assertEqual(rows[1], rows[-1])
            check_rows([cli("--safety", "--ref", snapshots[2])], [2])
            newest = list(reversed(range(len(snapshots))))
            check_rows(cli("--safety", "--ref", "audit/history", "--history", "12"), newest)

            def exchange(command, messages):
                env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
                env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(path, "config"))
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "goa", command, "--repo", path,
                     "--llm", "offline", "--decision", "local"],
                    text=True, input="".join(json.dumps(msg) + "\n" for msg in messages),
                    capture_output=True, env=env, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return [json.loads(line) for line in proc.stdout.splitlines()]

            # Required claims apply to every row.
            calls = [dict(refs=refs), dict(ref="audit/history", history=12),
                     dict(ref=snapshots[2]), dict(refs=[snapshots[6]], required_ids=["a"]),
                     dict(refs=[snapshots[6]], required_ids=["absent"], min_confidence=0.9)]
            events = exchange("serve", [dict(type="safety_audit", **call) for call in calls]
                              + [dict(type="quit")])
            serve_results = [event for event in events if event["type"] == "safety_audit"]
            replies = exchange("mcp", handshake() + [
                tool(i, "goa_safety_audit", **call) for i, call in enumerate(calls)
            ])
            mcp_results = [reply["result"]["structuredContent"] for reply in replies[1:]]
            for results in (serve_results, mcp_results):
                batch, history, single, present, absent = results
                self.assertFalse(batch["ok"])
                self.assertEqual([r["ref"] for r in batch["rows"]], refs)
                check_rows(batch["rows"], positions)
                check_rows(history["rows"], newest)
                check_rows([single], [2])
                self.assertTrue(present["ok"])
                self.assertFalse(absent["ok"])
                assumptions = absent["rows"][0]["assumptions"]
                self.assertEqual(assumptions["missing_required"], ["absent"])
                self.assertEqual(assumptions["low_confidence"][0]["confidence"], 0.8)
            self.assertEqual((repo.git("show-ref"), repo.git("rev-list", "--all")), before)

    def test_safety_dependency_diagnostics_at_public_entry_points(self):
        from tests.test_mcp import handshake, tool

        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            cases = [
                ("missing", [Claim("hotel", "Finding", depends_on=["budget"])],
                 [["hotel", "budget"]]),
                ("cycles", [Claim("hotel", "Finding", depends_on=["total"]),
                            Claim("total", DECISION, depends_on=["hotel"])],
                 [["hotel", "total", "hotel"]]),
                ("stale", [Claim("budget", "Constraint", status="invalid"),
                           Claim("hotel", "Finding", depends_on=["budget"]),
                           Claim("total", DECISION, depends_on=["hotel"])],
                 ["hotel", "total"]),
            ]
            reports = []
            for field, claims, expected in cases:
                repo.commit_state("main", State(claims), field, {})
            before = repo.git("show-ref")
            for i, (field, _, expected) in enumerate(cases):
                ref = f"main~{2 - i}"
                args = ["state", "--repo", path, "--safety", "--ref", ref]
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main([*args, "--json"]), 1)
                report = json.loads(output.getvalue())
                self.assertFalse(report["ok"])
                self.assertEqual(report[field], expected)
                reports.append(report)
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(main(args), 1)
                self.assertIn(f"{field}: {json.dumps(expected)}", output.getvalue())

            call = dict(history=4)
            for command, messages in (
                ("serve", [dict(type="safety_audit", **call), dict(type="quit")]),
                ("mcp", handshake() + [tool(1, "goa_safety_audit", **call)]),
            ):
                env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
                env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(path, "config"))
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "goa", command, "--repo", path,
                     "--llm", "offline", "--decision", "local"],
                    text=True, input="".join(json.dumps(msg) + "\n" for msg in messages),
                    capture_output=True, env=env, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                replies = [json.loads(line) for line in proc.stdout.splitlines()]
                batch = (next(event for event in replies if event["type"] == "safety_audit")
                         if command == "serve" else replies[-1]["result"]["structuredContent"])
                self.assertFalse(batch["ok"])
                self.assertEqual(len(batch["rows"]), 4)
                for row, expected in zip(batch["rows"], reversed(reports)):
                    self.assertEqual(row, dict(expected, ref="main"))
                self.assertTrue(batch["rows"][-1]["ok"])
            self.assertEqual(repo.git("show-ref"), before)

    def test_stale_result(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            for kind, source_status in ((DECISION, "invalid"), (DECISION, "conflict"),
                                        ("Finding", "in_progress")):
                state = State([Claim("src.budget", kind, status=source_status),
                               Claim("estimate", "Finding", depends_on=["src.*"]),
                               Claim("plan", DECISION, depends_on=["estimate"]),
                               Claim("archive", DECISION, status="superseded", depends_on=["estimate"]),
                               Claim("independent", DECISION),
                               Claim("behind", DECISION, depends_on=["archive"])])
                repo.commit_state("req/1", state, "stale estimate", {})
                before = repo.git("show-ref")
                args = ["state", "--repo", path, "--audit", "--ref", "req/1"]
                for flags in ([], ["--json"]):
                    output = io.StringIO()
                    with redirect_stdout(output):
                        self.assertEqual(main(args + flags), 1)
                    if flags:
                        row, = json.loads(output.getvalue())
                        self.assertFalse(row["ok"])
                        self.assertCountEqual(row["stale"], ["estimate", "plan"])
                    else:
                        self.assertIn("estimate", output.getvalue())
                        self.assertIn("plan", output.getvalue())
                self.assertEqual(repo.git("show-ref"), before)

    def test_shared_histories(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            base = repo.ensure_main()
            branches = [f"req/{i}" for i in range(10)]
            state = State([Claim("item", DECISION)])
            for ref in branches:
                repo.git("update-ref", f"refs/heads/{ref}", base)
            tips = {ref: repo.commit_state(ref, state, ref, {}) for ref in branches}
            refs = [*branches[:3], "unknown", *branches[3:], branches[0]]
            expected = [(ref, sha) for ref in refs
                        for sha in ([tips[ref], base] if ref in tips else [None])]
            original = repo.git("show-ref")
            output = io.StringIO()
            args = [arg for ref in refs for arg in ("--ref", ref)]
            with patch.object(State, "from_yaml", wraps=State.from_yaml) as parse, redirect_stdout(output):
                code = main(["state", "--repo", path, "--audit", "--history", "2", "--json", *args])
            rows = json.loads(output.getvalue())
            self.assertEqual(code, 1)
            self.assertEqual([(r["ref"], r["sha"]) for r in rows], expected)
            self.assertEqual([r["ref"] for r in rows if not r["ok"]], ["unknown"])
            self.assertEqual(parse.call_count, 2)
            self.assertEqual(repo.git("show-ref"), original)

    def test_history_pins_tip_before_ref_moves(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            initial = repo.ensure_main()
            tip = repo.commit_state("main", State([Claim("확정", DECISION)]), "step", {})
            git = Repo.git

            def move_before_walk(reader, command, *args, **kwargs):
                if command == "rev-list":
                    git(repo, "update-ref", "refs/heads/main", initial, tip)
                return git(reader, command, *args, **kwargs)

            output = io.StringIO()
            with patch.object(Repo, "git", move_before_walk), redirect_stdout(output):
                code = main(["state", "--repo", path, "--audit", "--history", "100", "--json"])
            self.assertEqual(code, 0)
            rows = json.loads(output.getvalue())
            self.assertEqual([r["sha"] for r in rows], [tip, initial])
            self.assertEqual([r["ref"] for r in rows], [tip, initial])
            self.assertEqual(repo.git("rev-parse", "main"), initial)

    def test_invalid_utf8_fails_only_its_snapshot(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            oid = subprocess.check_output(["git", "-C", path, "hash-object", "-w", "--stdin"],
                                          input=b"# bad byte: \xff").decode().strip()
            tree = repo.git("mktree", input=f"100644 blob {oid}\tstate.yaml\n")
            bad = repo.git("commit-tree", tree, "-m", "invalid encoding")
            output = io.StringIO()
            with redirect_stdout(output):
                code = main(["state", "--repo", path, "--audit", "--json",
                             "--history", "1", "--ref", bad, "--ref", "main"])
            self.assertEqual(code, 1)
            failed, passed = json.loads(output.getvalue())
            self.assertFalse(failed["ok"])
            self.assertTrue(failed["error"])
            self.assertTrue(passed["ok"])

    def test_safety_batch_transport_and_process_cleanup(self):
        with tempfile.TemporaryDirectory() as path:
            # Control Git's batch protocol without spawning thousands of fixture commits.
            git = os.path.join(path, "git")
            with open(git, "w", encoding="utf-8") as script:
                script.write(f"#!{sys.executable}\n")
                script.write(textwrap.dedent(r"""
                    import os
                    import sys
                    import time

                    mode = os.environ["SNAPSHOT_TEST_MODE"]
                    command = sys.argv[-1]
                    state = b"# Git Ontology Agent state: one claim per line\n"
                    if command == "--batch-check":
                        for name in sys.stdin:
                            if ":state.yaml" in name:
                                print(name.split(":")[0], "blob", len(state))
                            elif name.startswith("refs/heads/"):
                                print(f"{int(name.split('/')[2].split('^')[0]):064x}", "commit 0")
                            else:
                                print(name.rstrip(), "missing")
                    else:
                        # Fill a conventional stderr pipe before consuming stdin.
                        sys.stderr.write("x" * (256 * 1024) + "\n")
                        sys.stderr.flush()
                        for i, oid in enumerate(sys.stdin.buffer):
                            out = sys.stdout.buffer
                            out.write(oid.strip() + f" blob {len(state)}\n".encode())
                            if mode == "truncated":
                                break
                            out.write(state + b"\n")
                            out.flush()
                            if mode == "exit" and i == 0:
                                sys.exit("simulated Git failure")
                            if mode == "abort":
                                time.sleep(60)
                """))
            os.chmod(git, 0o755)
            harness = textwrap.dedent("""
                import os
                import subprocess
                from types import SimpleNamespace
                from unittest.mock import patch

                from goa.snapshot_audit import safety_snapshots
                from goa.ontology import State

                original = subprocess.Popen
                children = []

                def remember(*args, **kwargs):
                    proc = original(*args, **kwargs)
                    if args[0][-1] == "--batch":
                        children.append(proc)
                    return proc

                mode = os.environ["SNAPSHOT_TEST_MODE"]
                repo = SimpleNamespace(path=os.getcwd(), short=lambda sha: sha[:7])
                refs = [str(i) for i in range(1, 1501)] if mode == "success" else ["1", "2"]
                with patch("subprocess.Popen", side_effect=remember):
                    if mode == "abort":
                        with patch.object(State, "from_yaml", side_effect=RuntimeError("aborted audit")):
                            rows = safety_snapshots(repo, refs)
                    else:
                        rows = safety_snapshots(repo, refs)
                assert len(children) == 1 and children[0].returncode is not None
                assert len(rows) == len(refs)
                assert [row["ref"] for row in rows] == refs
                assert [row["sha"] for row in rows] == [f"{int(ref):064x}" for ref in refs]
                if mode == "success":
                    assert all(row["ok"] for row in rows)
                else:
                    error = {"exit": "simulated Git failure", "abort": "aborted audit",
                             "truncated": "invalid Git blob length"}[mode]
                    assert all(not row["ok"] and row["error"].endswith(error) for row in rows)
                    assert all("semantic_conflicts" not in row for row in rows)
            """)
            for mode in ("success", "exit", "truncated", "abort"):
                with self.subTest(mode=mode):
                    env = dict(os.environ, PATH=path + os.pathsep + os.environ["PATH"],
                               SNAPSHOT_TEST_MODE=mode)
                    run = subprocess.run([sys.executable, "-c", harness], env=env,
                                         capture_output=True, text=True, timeout=30)
                    self.assertEqual(run.returncode, 0, run.stderr)

    def test_history_git_process_budget(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            state = State([Claim("서울", DECISION)])
            history = [repo.commit_state("req/1", state, f"step {i}", {}) for i in range(99)]
            side = repo.commit_state("side", state, "side branch", {})
            tree = repo.git("rev-parse", history[-1] + "^{tree}")
            tip = repo.git("commit-tree", tree, "-p", history[-1], "-p", side, "-m", "merge")
            repo.git("update-ref", "refs/heads/req/1", tip)
            trace = os.path.join(path, "trace")
            run = subprocess.run([sys.executable, "-m", "goa", "state", "--repo", path,
                                  "--audit", "--ref", "req/1", "--history", "100", "--json"],
                                 capture_output=True, env=dict(os.environ, GIT_TRACE2_EVENT=trace))
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = json.loads(run.stdout)
            self.assertEqual([r["sha"] for r in rows], [tip, *reversed(history)])
            with open(trace) as events:
                starts = sum(json.loads(line)["event"] == "start" for line in events)
            self.assertGreater(starts, 0)
            self.assertLessEqual(starts, 20)

    def test_audit_redundant_option_preserves_default_schema(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            state = State([
                Claim("src.a", "Finding"),
                Claim("src.b", "Finding", depends_on=["src.a"]),
                Claim("out", DECISION, depends_on=["src.*", "src.a"]),
            ])
            repo.commit_state("req/1", state, "redundant graph", {})
            before = repo.git("show-ref")

            # Without --redundant: "redundant" is omitted from JSON and plain text
            out_default = io.StringIO()
            with redirect_stdout(out_default):
                self.assertEqual(main(["state", "--repo", path, "--audit", "--ref", "req/1", "--json"]), 0)
            row_default, = json.loads(out_default.getvalue())
            self.assertNotIn("redundant", row_default)
            self.assertTrue(row_default["ok"])

            txt_default = io.StringIO()
            with redirect_stdout(txt_default):
                self.assertEqual(main(["state", "--repo", path, "--audit", "--ref", "req/1"]), 0)
            self.assertNotIn("redundant=", txt_default.getvalue())

            # With --redundant: "redundant" is included in both JSON and plain text
            out_red = io.StringIO()
            with redirect_stdout(out_red):
                self.assertEqual(main(["state", "--repo", path, "--audit", "--redundant", "--ref", "req/1", "--json"]), 0)
            row_red, = json.loads(out_red.getvalue())
            self.assertEqual(row_red["redundant"], [["out", "src.a"]])
            self.assertTrue(row_red["ok"])

            txt_red = io.StringIO()
            with redirect_stdout(txt_red):
                self.assertEqual(main(["state", "--repo", path, "--audit", "--redundant", "--ref", "req/1"]), 0)
            self.assertIn("redundant=[('out', 'src.a')]", txt_red.getvalue())

            # --redundant without --audit fails cleanly
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                self.assertEqual(main(["state", "--repo", path, "--redundant"]), 1)
            self.assertEqual(repo.git("show-ref"), before)

    def test_merge_preview_impact_and_single_branch_scan_are_readonly(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            base = repo.ensure_main()
            base_state = State([
                Claim("trip.city", "Assumption", "Busan", "req.1", at=1),
                Claim("constraint.depart", "Constraint", "morning", "req.1", at=1),
            ])
            base = repo.commit_state("main", base_state, "seed base", {})

            # Branch req/1 from base, then advance main with a correction and stacked constraint
            repo.branch("req/1", "main")
            branch_state = base_state.copy()
            branch_state.put(Claim("constraint.depart", "Constraint", "Monday", "req.1", at=2))
            branch_state.put(Claim("plan.train", DECISION, "Mon 08:00 KTX", "req.1",
                                   depends_on=["trip.city", "constraint.depart"], at=3))
            branch_state.put(Claim("plan.hotel", DECISION, "Hotel C", "req.1",
                                   depends_on=["trip.city", "constraint.*"], at=3))
            repo.commit_state("req/1", branch_state, "trip decisions", {"Branch": "req/1"})

            repo.branch("cancelled/req/2", "main")
            repo.commit_state("cancelled/req/2", branch_state, "archived", {"Branch": "req/2"})

            main_state = base_state.copy()
            main_state.correct(Claim("trip.city", "Assumption", "Daegu", "req.3", at=4))
            main_state.put(Claim("constraint.depart", "Constraint", "before 9", "req.3", at=4))
            main_state.put(Claim("constraint.budget", "Constraint", "exclude luxury", "req.3", at=4))
            main_state.put(Claim("plan.hotel", DECISION, "luxury suite", "req.3",
                                 depends_on=["trip.city", "constraint.*"], at=2))
            repo.commit_state("main", main_state, "main updates", {})

            before = repo.git("show-ref")

            # 1. --merge-preview JSON and plain text on req/1, default open branch, and cancelled/req/2
            for preview_args, expected_branch in (
                (["--merge-preview", "req/1"], "req/1"),
                (["--merge-preview"], "req/1"),
                (["--merge-preview", "cancelled/req/2"], "cancelled/req/2"),
            ):
                out_json = io.StringIO()
                with redirect_stdout(out_json):
                    self.assertEqual(main(["state", "--repo", path, *preview_args, "--json"]), 0)
                preview = json.loads(out_json.getvalue())
                self.assertEqual(preview["branch"], expected_branch)
                self.assertEqual(preview["base"], repo.short(base))
                self.assertFalse(preview["ready_to_merge"])
                self.assertEqual([c["id"] for c in preview["stacked_constraints"]], ["constraint.depart"])
                self.assertEqual([c["id"] for c in preview["conflicts"]], ["plan.hotel"])
                self.assertIn("plan.train", preview["stale_branch"])
                self.assertIn("plan.train", preview["stale"])

                out_txt = io.StringIO()
                with redirect_stdout(out_txt):
                    self.assertEqual(main(["state", "--repo", path, *preview_args]), 0)
                self.assertIn(f"Merge preview {expected_branch}", out_txt.getvalue())

            # Unknown branch exits with status 1
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["state", "--repo", path, "--merge-preview", "req/99"]), 1)

            # 2. --impact JSON and plain text for existing and missing claim IDs
            imp_json = io.StringIO()
            with redirect_stdout(imp_json):
                self.assertEqual(main(["state", "--repo", path, "--impact", "trip.city", "--ref", "main", "--json"]), 0)
            impact = json.loads(imp_json.getvalue())
            self.assertTrue(impact["found"])
            self.assertEqual(impact["value"], "Daegu")
            self.assertEqual(impact["prev"], "Busan")
            self.assertIn("plan.hotel", impact["downstream"])
            self.assertEqual([h["id"] for h in impact["history"]], ["trip.city#req.1"])

            imp_txt = io.StringIO()
            with redirect_stdout(imp_txt):
                self.assertEqual(main(["state", "--repo", path, "--impact", "trip.city", "--ref", "main"]), 0)
            self.assertIn("Impact trip.city@main", imp_txt.getvalue())
            self.assertIn("plan.hotel", imp_txt.getvalue())

            miss_json = io.StringIO()
            with redirect_stdout(miss_json):
                self.assertEqual(main(["state", "--repo", path, "--impact", "no.such.claim", "--json"]), 1)
            self.assertFalse(json.loads(miss_json.getvalue())["found"])

            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["state", "--repo", path, "--impact", "no.such.claim"]), 1)

            # 3. Non-audit state scan calls merged_into once instead of 2N is_ancestor calls
            st_out = io.StringIO()
            with patch.object(Repo, "is_ancestor", side_effect=AssertionError("is_ancestor should not be called")), \
                 redirect_stdout(st_out):
                self.assertEqual(main(["state", "--repo", path, "--json"]), 0)
            st_payload = json.loads(st_out.getvalue())
            self.assertEqual(st_payload["branches"]["open"], ["req/1"])
            self.assertEqual(st_payload["branches"]["cancelled"], ["cancelled/req/2"])

            self.assertEqual(repo.git("show-ref"), before)

    def test_multi_branch_history_audit_uses_constant_git_processes(self):
        from goa.snapshot_audit import audit_snapshots

        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            state = State([Claim("item", DECISION, "ok")])
            for i in range(19):
                repo.commit_state("main", state, f"main step {i}", {})
            refs = ["main"]
            for b in range(1, 26):
                br = f"req/{b}"
                repo.branch(br, "main")
                repo.commit_state(br, state, f"branch {b}", {"Branch": br})
                refs.append(br)
            before = repo.git("show-ref")

            trace = os.path.join(path, "trace-multi")
            ref_args = [arg for r in refs for arg in ("--ref", r)]
            run = subprocess.run(
                [sys.executable, "-m", "goa", "state", "--repo", path,
                 "--audit", "--history", "20", "--json", *ref_args],
                capture_output=True,
                env=dict(os.environ, GIT_TRACE2_EVENT=trace),
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            rows = json.loads(run.stdout)
            self.assertEqual(len(rows), len(refs) * 20)
            self.assertTrue(all(r["ok"] for r in rows))

            # Verify first-parent history matches git rev-list for every branch
            for ref in ("main", "req/1", "req/25"):
                expected_shas = repo.git("rev-list", "--first-parent", "--max-count=20", ref).splitlines()
                got_shas = [r["sha"] for r in rows if r["ref"] == ref]
                self.assertEqual(got_shas, expected_shas)

            with open(trace) as events:
                starts = sum(json.loads(line)["event"] == "start" for line in events)
            # Only 3 cat-file batch processes regardless of 26 branches (instead of 26 + 3 = 29)
            self.assertEqual(starts, 3)

            # Fallback to git rev-list still works cleanly if _commit_info raises
            with patch.object(Repo, "_commit_info", side_effect=RuntimeError("corrupt cache")):
                fallback_rows = audit_snapshots(repo, ["main", "req/1"], 5)
            self.assertEqual(len(fallback_rows), 10)
            self.assertTrue(all(r["ok"] for r in fallback_rows))
            self.assertEqual(repo.git("show-ref"), before)

    def test_git_replace_and_graft_history_overrides_match_rev_list(self):
        from goa.snapshot_audit import _has_history_overrides, audit_snapshots

        # 1. Loose refs/replace and packed refs/replace in multi-branch history audit
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            c0 = repo.ensure_main()
            st = State([Claim("item", DECISION, "ok")])
            c1 = repo.commit_state("main", st, "step 1", {})
            c2 = repo.commit_state("main", st, "step 2", {})
            repo.branch("req/1", "main")
            c3 = repo.commit_state("req/1", st, "branch step", {})
            self.assertFalse(_has_history_overrides(repo._gitdir))

            tree = repo.git("rev-parse", f"{c2}^{{tree}}")
            repl = repo.git("commit-tree", tree, "-p", c0, "-m", "replace c2 parent with c0")
            repo.git("replace", c2, repl)
            self.assertTrue(_has_history_overrides(repo._gitdir))

            expected_main = repo.git("rev-list", "--first-parent", "--max-count=10", "main").splitlines()
            expected_req1 = repo.git("rev-list", "--first-parent", "--max-count=10", "req/1").splitlines()
            self.assertNotIn(c1, expected_main)
            self.assertEqual(expected_main, [c2, c0])
            self.assertEqual(expected_req1, [c3, c2, c0])

            rows = audit_snapshots(repo, ["main", "req/1"], 10)
            self.assertEqual([r["sha"] for r in rows if r["ref"] == "main"], expected_main)
            self.assertEqual([r["sha"] for r in rows if r["ref"] == "req/1"], expected_req1)

            # Pack refs so refs/replace/<c2> moves into packed-refs
            repo.git("pack-refs", "--all")
            self.assertTrue(_has_history_overrides(repo._gitdir))
            rows_packed = audit_snapshots(repo, ["main", "req/1"], 10)
            self.assertEqual([r["sha"] for r in rows_packed if r["ref"] == "main"], expected_main)
            self.assertEqual([r["sha"] for r in rows_packed if r["ref"] == "req/1"], expected_req1)

        # 2. info/grafts, commondir, and GIT_GRAFT_FILE / GIT_REPLACE_REF_BASE detection
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            gitdir = repo._gitdir
            self.assertFalse(_has_history_overrides(gitdir))

            with patch.dict(os.environ, {"GIT_GRAFT_FILE": os.path.join(path, "custom-grafts")}):
                self.assertTrue(_has_history_overrides(gitdir))
            with patch.dict(os.environ, {"GIT_REPLACE_REF_BASE": "refs/custom-replace/"}):
                self.assertTrue(_has_history_overrides(gitdir))

            grafts = os.path.join(gitdir, "info", "grafts")
            os.makedirs(os.path.dirname(grafts), exist_ok=True)
            with open(grafts, "w", encoding="utf-8") as f:
                f.write("")
            self.assertTrue(_has_history_overrides(gitdir))
            os.unlink(grafts)
            self.assertFalse(_has_history_overrides(gitdir))

            wt_gitdir = os.path.join(path, "fake-wt-gitdir")
            os.makedirs(wt_gitdir, exist_ok=True)
            with open(os.path.join(wt_gitdir, "commondir"), "w", encoding="utf-8") as f:
                f.write(gitdir + "\n")
            self.assertFalse(_has_history_overrides(wt_gitdir))
            with open(grafts, "w", encoding="utf-8") as f:
                f.write("")
            self.assertTrue(_has_history_overrides(wt_gitdir))

    def test_cli_state_safety_option(self):
        from goa.ontology import ASSUMPTION, CONSTRAINT

        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            repo.ensure_main()
            clean = State([
                Claim("a.city", ASSUMPTION, "Busan", "req.1", evidence="user", confidence=0.95),
                Claim("d.train", DECISION, "08:00 KTX", "req.1", depends_on=["a.city"]),
            ])
            repo.commit_state("main", clean, "clean state", {})

            unsafe = State([
                Claim("a.low", ASSUMPTION, "guess", "req.2", evidence="inferred", confidence=0.3),
                Claim("c.ban", CONSTRAINT, "exclude luxury", "req.2"),
                Claim("d.hotel", DECISION, "luxury suite", "req.2", depends_on=["a.low", "c.ban"]),
            ])
            repo.commit_state("req/1", unsafe, "unsafe branch", {})
            before = repo.git("show-ref")

            out_ok = io.StringIO()
            with redirect_stdout(out_ok):
                self.assertEqual(main(["state", "--repo", path, "--safety", "--json"]), 0)
            payload_ok = json.loads(out_ok.getvalue())
            self.assertTrue(payload_ok["ok"])
            self.assertEqual(payload_ok["ref"], "main")
            self.assertEqual(payload_ok["assumptions"]["counterfactual_impact"]["a.city"], ["d.train"])

            txt_ok = io.StringIO()
            with redirect_stdout(txt_ok):
                self.assertEqual(main(["state", "--repo", path, "--safety"]), 0)
            self.assertIn("Safety audit main@", txt_ok.getvalue())

            out_bad = io.StringIO()
            with redirect_stdout(out_bad):
                self.assertEqual(main(["state", "--repo", path, "--safety", "--ref", "req/1", "--json"]), 1)
            payload_bad = json.loads(out_bad.getvalue())
            self.assertFalse(payload_bad["ok"])
            self.assertEqual(len(payload_bad["semantic_conflicts"]), 1)
            self.assertEqual(len(payload_bad["assumptions"]["low_confidence"]), 1)

            txt_bad = io.StringIO()
            with redirect_stdout(txt_bad):
                self.assertEqual(main(["state", "--repo", path, "--safety", "--ref", "req/1"]), 1)
            self.assertIn("issues found", txt_bad.getvalue())

            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["state", "--repo", path, "--safety", "--audit"]), 1)
                self.assertEqual(main(["state", "--repo", path, "--safety", "--ref=--bad"]), 1)
                self.assertEqual(main(["state", "--repo", path, "--safety", "--ref", "no/such"]), 1)
            self.assertEqual(repo.git("show-ref"), before)

    def test_ref_validation_and_safety_cli_flags(self):
        from goa.agent import Agent
        from goa.mcp import Server as MCPServer, ToolInputError
        from goa.ontology import ASSUMPTION
        from goa.serve import Server as ServeServer
        from goa.snapshot_audit import safety_request

        with tempfile.TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="en")
            agent.repo.commit_state("main", State([
                Claim("a.city", ASSUMPTION, "Busan", "req.1", evidence="user", confidence=0.8),
                Claim("d.train", DECISION, "08:00 KTX", "req.1", depends_on=["a.city"]),
            ]), "seed main", {})
            before = agent.repo.git("show-ref")

            # 1. safety_request trims valid refs and rejects blank, leading-dash (including whitespace-padded), and control chars
            refs, _, _, batch = safety_request({"refs": ["  main  "]})
            self.assertEqual((refs, batch), (["main"], True))
            for bad_ref in ("", "   ", "--flag", "  --flag", "main\n--evil", "main\rb", "main\x00c"):
                with self.subTest(bad_ref=bad_ref):
                    with self.assertRaises(ValueError):
                        safety_request({"ref": bad_ref})
                    with self.assertRaises(ValueError):
                        safety_request({"refs": ["main", bad_ref]})

            # 2. MCP audit & safety_audit and serve audit & safety_audit enforce identical ref validation on refs arrays
            mcp_srv = MCPServer(lambda: agent)
            self.assertTrue(mcp_srv.audit({"refs": [" main "]})["ok"])
            self.assertTrue(mcp_srv.safety_audit({"refs": [" main "]})["ok"])
            for bad_ref in ("   ", " --bad", "main\nfoo", "main\x00foo"):
                with self.assertRaises(ToolInputError):
                    mcp_srv.audit({"refs": ["main", bad_ref]})
                with self.assertRaises(ToolInputError):
                    mcp_srv.safety_audit({"refs": ["main", bad_ref]})

            bad_serve_cmds = [
                {"type": "audit", "refs": ["main", " --bad"]},
                {"type": "audit", "refs": ["main\nfoo"]},
                {"type": "safety_audit", "refs": ["main", " --bad"]},
                {"type": "safety_audit", "refs": ["main\x00foo"]},
            ]
            srv_in = io.StringIO(
                "".join(json.dumps(c) + "\n" for c in bad_serve_cmds)
                + json.dumps({"type": "audit", "refs": [" main "]}) + "\n"
                + json.dumps({"type": "quit"}) + "\n"
            )
            srv_out = io.StringIO()
            self.assertEqual(ServeServer(lambda on_a, on_s: agent, srv_in, srv_out).run(), 0)
            srv_events = [json.loads(l) for l in srv_out.getvalue().splitlines() if l.strip()]
            self.assertEqual(len([e for e in srv_events if e["type"] == "error"]), len(bad_serve_cmds))
            self.assertTrue(next(e for e in srv_events if e["type"] == "audit")["ok"])

            # 3. CLI --safety --min-confidence and --required flags + unified repeated --ref error message
            out_pass = io.StringIO()
            with redirect_stdout(out_pass):
                self.assertEqual(main([
                    "state", "--repo", path, "--safety",
                    "--min-confidence", "0.75", "--required", "a.city", "--required", "d.train", "--json",
                ]), 0)
            self.assertTrue(json.loads(out_pass.getvalue())["ok"])

            out_fail = io.StringIO()
            with redirect_stdout(out_fail):
                self.assertEqual(main([
                    "state", "--repo", path, "--safety",
                    "--min-confidence", "0.9", "--required", "a.city", "--required", "missing.claim", "--json",
                ]), 1)
            rep_fail = json.loads(out_fail.getvalue())
            self.assertFalse(rep_fail["ok"])
            self.assertEqual(rep_fail["assumptions"]["missing_required"], ["missing.claim"])
            self.assertEqual([x["id"] for x in rep_fail["assumptions"]["low_confidence"]], ["a.city"])

            for bad_args in (
                ["state", "--repo", path, "--safety", "--min-confidence", "-0.1"],
                ["state", "--repo", path, "--safety", "--min-confidence", "1.1"],
                ["state", "--repo", path, "--min-confidence", "0.5"],
                ["state", "--repo", path, "--required", "a.city"],
            ):
                err_io = io.StringIO()
                with contextlib.redirect_stderr(err_io):
                    self.assertEqual(main(bad_args), 1)

            rep_err = io.StringIO()
            with contextlib.redirect_stderr(rep_err):
                self.assertEqual(main(["state", "--repo", path, "--ref", "main", "--ref", "main"]), 1)
            self.assertIn("--audit or --safety", rep_err.getvalue())
            self.assertEqual(agent.repo.git("show-ref"), before)
