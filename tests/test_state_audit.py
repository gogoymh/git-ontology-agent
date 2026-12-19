"""Inspect committed state through the same entry point as goa state."""
import io
import json
import os
import subprocess
import sys
import tempfile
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
