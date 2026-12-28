"""Read-only counterfactuals through the public CLI, serve, MCP and Agent interfaces."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from goa.agent import Agent
from goa.ontology import ASSUMPTION, FINDING, Claim, State
from tests.test_mcp import handshake, tool

ROOT = Path(__file__).resolve().parents[1]


class SimulationBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "conversation"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=str(self.repo.parent / "config"),
                        GOA_LOG="error", PYTHONPATH=str(ROOT))
        with patch.dict(os.environ, self.env, clear=True):
            self.agent = Agent(str(self.repo), llm="offline", decision="local")
        self.store("main", Claim("budget", ASSUMPTION, 10),
                   Claim("total", FINDING, 12, depends_on=["budget"]))
        self.alternatives = [
            {"name": f"budget-{i}", "changes": [{"id": "budget", "value": i}]}
            for i in range(20, 40)
        ]

    def store(self, branch, *claims):
        self.agent.repo.commit_state(branch, State(claims), "Simulation fixture", {})

    def command(self, command, *args, stdin=""):
        return subprocess.run([sys.executable, "-m", "goa", command, "--repo", str(self.repo), *args],
                              input=stdin, text=True, capture_output=True, cwd=self.repo.parent,
                              env=self.env, timeout=20)

    def test_unsafe_merge(self):
        invalid = [
            ({"id": "bad", "value": 1, "depends_on": ["absent"]}, [["bad", "absent"]], []),
            ({"id": "loop", "value": 1, "depends_on": ["loop"]}, [], [["loop", "loop"]]),
        ]
        for change, missing, cycles in invalid:
            with self.subTest(change=change):
                result = self.agent.simulate([change], merge_into="main")
                self.assertFalse(result["dependencies"]["ok"])
                preview = result["merge_preview"]
                self.assertFalse(preview["ready_to_merge"])
                self.assertEqual(preview["dependencies"], {"missing": missing, "cycles": cycles, "ok": False})

        repo = self.agent.repo
        repo.branch("target")
        self.store("target", Claim("bad", ASSUMPTION, 1, depends_on=["absent"]))
        result = self.agent.simulate([{"id": "extra", "value": 1}], merge_into="target")
        self.assertTrue(result["dependencies"]["ok"])
        self.assertFalse(result["merge_preview"]["ready_to_merge"])
        self.assertEqual(result["merge_preview"]["dependencies"]["missing"], [["bad", "absent"]])

        self.store("main", Claim("a", ASSUMPTION, 1), Claim("b", ASSUMPTION, 2))
        repo.branch("other")
        self.store("other", Claim("a", ASSUMPTION, 1, depends_on=["b"]), Claim("b", ASSUMPTION, 2))
        result = self.agent.simulate([{"id": "b", "value": 3, "depends_on": ["a"]}], merge_into="other")
        self.assertTrue(result["dependencies"]["ok"])
        self.assertFalse(result["merge_preview"]["ready_to_merge"])
        self.assertEqual(result["merge_preview"]["dependencies"]["cycles"], [["a", "b", "a"]])

        # The target deletes a claim that the simulated branch has just started using.
        repo.branch("deleted")
        self.store("deleted", Claim("b", ASSUMPTION, 2))
        result = self.agent.simulate([{"id": "extra", "value": 1, "depends_on": ["a"]}], merge_into="deleted")
        self.assertTrue(result["dependencies"]["ok"])
        self.assertFalse(result["merge_preview"]["ready_to_merge"])
        self.assertEqual(result["merge_preview"]["dependencies"]["missing"], [["extra", "a"]])

        refs = repo.git("show-ref")
        valid = self.agent.simulate([{"id": "extra", "value": 1, "depends_on": ["a"]}], merge_into="other")
        self.assertTrue(valid["merge_preview"]["ready_to_merge"])
        self.assertEqual(repo.rev("main"), valid["sha"])
        self.assertEqual(repo.git("show-ref"), refs)

    def test_public_batch(self):
        refs = self.agent.repo.git("show-ref")
        options = {"ref": "main", "mode": "supplement", "merge_into": "main"}
        cli_options = ("--ref", "main", "--mode", "supplement", "--merge-into", "main", "--json")
        # The corrected total and budget must apply together in this alternative only.
        self.alternatives[0]["changes"].append({"id": "total", "value": 22})
        bad = {"name": "invalid", "changes": [{"id": "budget"}]}
        alternatives = self.alternatives[:10] + [bad] + self.alternatives[10:]
        expected = {
            item["name"]: self.agent.simulate(item["changes"], **options) for item in self.alternatives
        }
        self.assertTrue(expected["budget-20"]["merge_preview"]["ready_to_merge"])
        self.assertEqual(expected["budget-20"]["invalidated"], [])
        self.assertEqual(expected["budget-21"]["applied"][0]["old_value"], 10)
        self.assertEqual(expected["budget-21"]["invalidated"], ["total"])

        cli = self.command("state", "--simulate-batch", json.dumps(alternatives), *cli_options)
        self.assertEqual(cli.returncode, 0, cli.stderr)
        serve = self.command("serve", "--llm", "offline", "--decision", "local", stdin="\n".join([
            json.dumps({"type": "simulate", "alternatives": alternatives, **options}),
            json.dumps({"type": "quit"}), "",
        ]))
        self.assertEqual(serve.returncode, 0, serve.stderr)
        event = next(item for item in map(json.loads, serve.stdout.splitlines()) if item["type"] == "simulate")
        del event["type"]

        mcp = self.command("mcp", "--llm", "offline", "--decision", "local", stdin="\n".join([
            *map(json.dumps, [*handshake(), tool(1, "goa_simulate", alternatives=alternatives, **options)]), "",
        ]))
        self.assertEqual(mcp.returncode, 0, mcp.stderr)
        reply = next(item["result"] for item in map(json.loads, mcp.stdout.splitlines()) if item["id"] == 1)
        self.assertFalse(reply.get("isError"), reply)
        results = [json.loads(cli.stdout), event, reply["structuredContent"]]
        for result in results:
            self.assertEqual(result, results[0])
            self.assertEqual(result["sha"], self.agent.repo.rev("main"))
            rows = result["results"]
            self.assertEqual([row["name"] for row in rows], [item["name"] for item in alternatives])
            self.assertEqual({row["name"]: row["result"] for row in rows if row["name"] != "invalid"}, expected)
            self.assertIn("requires 'id' and 'value'", rows[10]["error"])
        single = self.command("state", "--simulate", "budget=21", *cli_options)
        self.assertEqual(json.loads(single.stdout), expected["budget-21"])
        self.assertEqual(self.agent.repo.git("show-ref"), refs)

    def test_snapshot_reads(self):
        repo = self.agent.repo
        self.assert_snapshot_reads("main", "main", 1)

        repo.branch("source")
        base = repo.rev("main")
        opening_state = list(repo.read_state(base))
        self.store("source", *opening_state, Claim("source-only", ASSUMPTION, 1))
        self.store("main", *opening_state, Claim("target-only", ASSUMPTION, 2))
        self.assert_snapshot_reads("source", "main", 3)

    def assert_snapshot_reads(self, ref, target, unique_reads):
        repo = self.agent.repo
        kwargs = {"ref": ref, "merge_into": target}
        refs = repo.git("show-ref")
        with patch.object(repo, "read_state", wraps=repo.read_state) as reads:
            singles = [self.agent.simulate(row["changes"], **kwargs) for row in self.alternatives]
            single_reads = reads.call_count
            reads.reset_mock()
            with patch.object(self.agent, "simulate", side_effect=AssertionError("batch called simulate")):
                batch = self.agent.simulate_batch(self.alternatives, **kwargs)
            batch_reads = [call.args[0] for call in reads.call_args_list]
        expected_shas = {repo.rev(ref), repo.rev(target), repo.merge_base(ref, target)}
        self.assertEqual(len(batch_reads), unique_reads)
        self.assertEqual(set(batch_reads), expected_shas)
        self.assertEqual(single_reads, 20 * unique_reads)
        self.assertLessEqual(len(batch_reads), single_reads // 10)
        self.assertEqual([row["result"] for row in batch["results"]], singles)
        self.assertTrue(all(result["invalidated"] == ["total"] for result in singles))
        self.assertEqual(repo.git("show-ref"), refs)

    def test_batch_input_limits(self):
        alternative = self.alternatives[0]
        malformed = (
            ("[", "invalid --simulate-batch JSON"),
            ("[NaN]", "invalid --simulate-batch JSON"),
            ("[]", "1 to 100"),
            ("{}", "1 to 100"),
            (json.dumps([alternative] * 101), "1 to 100"),
        )
        for raw, message in malformed:
            with self.subTest(raw=raw[:30]):
                cli = self.command("state", f"--simulate-batch={raw}")
                self.assertEqual(cli.returncode, 1, cli.stderr)
                self.assertIn(message, cli.stderr)
                self.assertEqual(cli.stdout, "")
        rows = self.agent.simulate_batch([
            {"name": "too-many-changes", "changes": alternative["changes"] * 101},
            None, alternative, alternative, self.alternatives[1],
        ])["results"]
        self.assertIn("1 to 100", rows[0]["error"])
        self.assertIsNone(rows[1]["name"])
        self.assertIn("nonblank name", rows[1]["error"])
        self.assertIn("result", rows[2])
        self.assertIn("duplicate alternative name", rows[3]["error"])
        self.assertIn("result", rows[4])
