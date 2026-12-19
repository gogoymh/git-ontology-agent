"""Inspect committed state through the same entry point as goa state."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout

from goa.cli import main
from goa.gitstore import Repo
from goa.ontology import Claim, DECISION, State


class SnapshotAudit(unittest.TestCase):
    def test_batch_audit(self):
        with tempfile.TemporaryDirectory() as path:
            repo = Repo(path)
            initial = repo.ensure_main()
            state = State([Claim("src.a", DECISION, status="conflict", alternatives=[1, 2]),
                           Claim("out", DECISION, depends_on=["src.*", "src.a"])])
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
            refs = ["main", "unknown", *history[:-1], *bad, "broken", "req/1"]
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
            for ref in ["unknown", *bad]:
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
                             cycles=[["out", "out"]], held=["src.a"]))
            self.assertEqual(audit(["main", *history])[0], 0)
            self.assertEqual(repo.git("show-ref"), original)
