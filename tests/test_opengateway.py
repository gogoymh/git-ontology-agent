"""Exercise both OpenGateway endpoints through the production clients without a network."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from goa import bench, cli, connect, env, http
from goa.decision import make_decision
from goa.llm import make_llm
from tests.test_providers import Recorder, RELATION

BASE = "https://apis.opengateway.ai/v1"
KEY = "test-only-gateway-key"


class GatewayTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        variables = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        for _, _, key in connect.API_KEYS:
            variables.pop(key, None)
        variables.update(OPENGATEWAY_API_KEY=KEY, GOA_CONFIG=str(self.root / "config"))
        settings = patch.dict(os.environ, variables, clear=True)
        settings.start()
        self.addCleanup(settings.stop)
        network = patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network request"))
        network.start()
        self.addCleanup(network.stop)

    def run_cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(list(args)), 0)
        return output.getvalue()


class Chat(GatewayTest):
    def test_completion(self):
        self.assertEqual(make_llm("opengateway").model, "openai/gpt-4o")
        os.environ["GOA_MODEL"] = "global"
        self.assertEqual(make_llm("opengateway").model, "global")
        os.environ["GOA_OPENGATEWAY_MODEL"] = "gateway/chat"
        self.assertEqual(make_llm("opengateway").model, "gateway/chat")
        llm = make_llm("opengateway:vendor/chat")
        rec = Recorder({"choices": [{"message": {"content": "hello"}}]})
        schema = {"type": "object"}
        with patch.object(http, "transport", rec):
            self.assertEqual(llm.complete("system", "user", schema, 57), "hello")
        url, headers, body = rec.calls[0]
        self.assertEqual((url, headers["Authorization"]), (BASE + "/chat/completions", "Bearer " + KEY))
        self.assertEqual(body, {"model": "vendor/chat", "max_completion_tokens": 57,
                                "messages": [{"role": "system", "content": "system"},
                                             {"role": "user", "content": "user"}],
                                "response_format": {"type": "json_schema",
                                                    "json_schema": {"name": "goa", "schema": schema}}})
        self.assertNotIn("response_format", llm.request("s", "p")[2])

    def test_bench_tools(self):
        relay = bench.Bench(bench.make_upstream("opengateway:vendor/chat"), str(self.root))
        tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
        rec = Recorder({"choices": [{"message": {"content": "done"}}]})
        with patch.object(http, "transport", rec):
            relay.complete({"messages": [{"role": "user", "content": "check"}], "tools": tools, "max_tokens": 80})
        url, headers, body = rec.calls[0]
        self.assertEqual((url, headers["Authorization"]), (BASE + "/chat/completions", "Bearer " + KEY))
        self.assertEqual((body["model"], body["tools"], body["max_completion_tokens"]), ("vendor/chat", tools, 80))


class Decisions(GatewayTest):
    def test_choice_noul_and_refusal(self):
        self.assertEqual(make_decision("opengateway").model, "sionic-ai/decider-4b")
        os.environ["GOA_OPENGATEWAY_DECISION_MODEL"] = "vendor/default"
        self.assertEqual(make_decision("opengateway").model, "vendor/default")
        judge = make_decision("opengateway:vendor/judge")
        rec = Recorder({"answers": {"relation": {"choice": "k2", "probabilities": {"k2": 0.94}},
                                    "intent": {"noul": 0.83}}})
        with patch.object(http, "transport", rec):
            answers = judge.decide("state", RELATION)
            self.assertEqual(rec.calls[0], (BASE + "/decisions", {"Authorization": "Bearer " + KEY},
                                            {"state": "state", "model": "vendor/judge", "questions": RELATION}))
            self.assertEqual((answers["relation"]["choice"], answers["relation"]["confidence"],
                              answers["intent"]["noul"]), ("k2", 0.94, 0.83))
            rec.reply = {"answers": {"relation": {"type": "refusal", "confidence": 1}}}
            self.assertEqual(judge.decide("state", RELATION)["relation"]["confidence"], 0)


class Connection(GatewayTest):
    def test_auth_and_selection(self):
        with patch("goa.oauth.status", return_value={}):
            raw = self.run_cli("auth", "--json")
            self.assertNotIn(KEY, raw)
            data = json.loads(raw)
            self.assertEqual(data["default"]["llm"], "opengateway")
            self.assertEqual(data["default"]["decision"], "opengateway")
            self.assertTrue(next(c for c in data["connections"] if c["id"] == "opengateway")["ready"])
            os.environ["LLAMA_API_KEY"] = "other"
            self.assertEqual(connect.resolve()[0], "meta")
        spec = "opengateway:vendor/model"
        self.assertEqual(connect.resolve(spec), (spec, "opengateway"))
        os.environ["GOA_DECISION"] = "openai"
        self.assertEqual(connect.resolve(spec), (spec, "openai"))
        self.assertEqual(connect.resolve(spec, "local"), (spec, "local"))


class Demo(GatewayTest):
    def test_documented_configuration_and_mock(self):
        root = Path(__file__).resolve().parents[1]
        for key in ("OPENGATEWAY_API_KEY", "GOA_OPENGATEWAY_MODEL", "GOA_OPENGATEWAY_DECISION_MODEL"):
            self.assertIn(key, env.ALLOWED_KEYS)
            self.assertIn(key, (root / "README.md").read_text())
            self.assertIn(key + "=", (root / ".env.example").read_text())
        del os.environ["OPENGATEWAY_API_KEY"]
        output = self.run_cli("demo", "--mock", "--repo", str(self.root), "--llm", "opengateway", "--lang", "en")
        self.assertIn("decision opengateway/sionic-ai/decider-4b (simulated)", output)
        self.assertRegex(output, r"simulated API calls \(opengateway ×\d+\), 0 network requests")
        self.assertIn("total ₩460,000", output)
