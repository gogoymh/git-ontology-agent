"""`--mock`: the online path (real request builders, reply parsers, LLMSkill, Responder) against
simulated provider APIs, with no key and no network."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, http, mock
from goa.cli import SCENARIOS, main
from goa.llm import DEFAULT_MODELS
from goa.respond import RULES

LLMS = sorted(DEFAULT_MODELS)
DECISION_SPECS = ["typesafe", "openai", "gemini", "cloudflare", "openrouter", "aimlapi", "opengateway", "llm:anthropic", "local"]
EXPECT = {  # scenario -> phrases the last answer must carry (same as the offline spec output)
    "budget": ["Hotel A (2 nights, ₩180,000)", "total ₩460,000 (within the ₩500,000 budget)",
               "came from your second request"],
    "correction": ["Tue 08:30 KTX (Seoul→Dongdaegu)", "Hotel B (2 nights, ₩160,000)",
                   "changed to Daegu in your second request"],
    "cancel": ["Stopped the Busan trip plan", "stays in history only"],
}


def _no_network(*a, **k):
    raise AssertionError("network used in mock mode")


class MockBase(unittest.TestCase):
    def setUp(self):
        self.dirs = []
        env = {k: v for k, v in os.environ.items() if k not in mock.FAKE_KEYS and not k.startswith("GOA_")}
        env["GOA_ENV_FILE"] = os.devnull   # a developer's local .env must not change the scenario
        self.env = um.patch.dict(os.environ, env, clear=True)
        self.env.start()
        self.net = um.patch("urllib.request.urlopen", _no_network)
        self.net.start()

    def tearDown(self):
        self.net.stop()
        self.env.stop()
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def play(self, scenario, llm, decision):
        d = tempfile.mkdtemp(prefix="goa-mock-")
        self.dirs.append(d)
        with mock.session() as sim:
            agent = Agent(d, llm=llm, decision=decision, lang="en")
            answers = []
            for msg, ticks in SCENARIOS[scenario]["en"]:
                answers += agent.submit(msg)
                answers += agent.run() if ticks is None else [a for _ in range(ticks) for a in agent.tick()]
        return agent, answers, sim


class EveryProvider(MockBase):
    def test_every_llm_and_decision_model(self):
        # every LLM and every decision model at least once, every scenario with each; pairs rotate to stay fast
        scenarios = list(EXPECT)
        pairs = [(LLMS[i % len(LLMS)], d, scenarios[i % len(scenarios)]) for i, d in enumerate(DECISION_SPECS)]
        pairs += [("anthropic", "typesafe", s) for s in scenarios]
        self.assertEqual({p[0] for p in pairs}, set(LLMS))
        for llm, decision, scenario in pairs:
            with self.subTest(scenario=scenario, llm=llm, decision=decision):
                agent, answers, sim = self.play(scenario, llm, decision)
                self.assertFalse(agent.llm.offline)
                self.assertEqual(type(agent.skills[0]).__name__, "LLMSkill")
                for p in EXPECT[scenario]:
                    self.assertIn(p, answers[-1].text)
                used = {c[0] for c in sim.calls}
                self.assertIn(llm, used)
                if decision != "local":
                    self.assertIn(decision.split(":")[-1], used)

    def test_relations_and_sources_match_offline(self):
        _, answers, _ = self.play("budget", "anthropic", "typesafe")
        self.assertEqual(answers[0].kind, "interim")
        rel_answers = [a for a in answers if a.relation or a.kind == "final"]
        self.assertEqual([(a.kind, a.relation) for a in rel_answers],
                         [("interim", "k1"), ("interim", "k3"), ("interim", "k3"), ("final", "")])
        k1 = rel_answers[0]
        k3_done = rel_answers[2]
        final = rel_answers[3]
        self.assertIn("redoing the hotel candidates. Still working on the hotel and total.", k1.text)
        self.assertIn("Still working on the Busan trip plan", k3_done.text)
        self.assertTrue(k1.source.startswith("req/1@"))
        self.assertTrue(final.source.startswith("main@"))

    def test_session_restores_transport_and_keys(self):
        orig = http.transport
        with mock.session():
            self.assertIsNot(http.transport, orig)
            self.assertTrue(os.environ.get("ANTHROPIC_API_KEY"))
        self.assertIs(http.transport, orig)
        self.assertNotIn("ANTHROPIC_API_KEY", os.environ)

    def test_unknown_endpoint_is_an_error(self):
        with mock.session():
            with self.assertRaises(http.HTTPError), self.assertLogs("goa.http", "WARNING"):
                http.post_json("https://example.com/v1/x", {"Authorization": "Bearer k"}, {}, retries=0)


class NotedSupplement(MockBase):
    """Online path: words no claim was read from reach the LLM as `noted`, under a rule to only note them."""
    CASES = {"en": ("Plan my Busan business trip next week", "keep it quiet", "yes, apply it", "Noted “keep it quiet”."),
             "ko": ("다음 주 부산 출장 일정 짜줘", "조용한 곳으로", "응 반영해줘", "말씀하신 ‘조용한 곳으로’ 요청은 메모해 두었습니다.")}

    FINALS = {"en": "I noted “keep it quiet” but could not apply it.",
              "ko": "말씀하신 ‘조용한 곳으로’ 요청은 메모만 해 두었고 반영하지 못했습니다."}

    def supplement(self, lang, finish=False):
        """Returns the reply to the confirmed follow-up and the (system, facts) the LLM got for it;
        with `finish`, the final answer and what the LLM got for that instead."""
        first, again, yes, _ = self.CASES[lang]
        d = tempfile.mkdtemp(prefix="goa-mock-")
        self.dirs.append(d)
        seen = []
        with mock.session() as sim:
            think = sim.think
            sim.think = lambda system, prompt: seen.append((system, prompt)) or think(system, prompt)
            agent = Agent(d, llm="anthropic", decision="typesafe", lang=lang)
            agent.submit(first)
            for _ in range(2):
                agent.tick()
            agent.submit(again)                 # too unsure to guess: it asks first
            seen.clear()
            [got] = agent.submit(yes)
            self.assertEqual((got.kind, got.relation), ("interim", "k1"))
            if finish:
                seen.clear()
                got = agent.run()[-1]
                self.assertEqual(got.kind, "final")
        want_kind = "final" if finish else "supplement"
        [(system, prompt)] = [
            (s, p) for s, p in seen
            if s.startswith("Write a short chat answer") and json.loads(p).get("kind") == want_kind
        ]
        return got.text, system, json.loads(prompt)

    def test_prompt_carries_the_words(self):
        for lang, (_, again, _, _) in self.CASES.items():
            with self.subTest(lang=lang):
                facts = self.supplement(lang)[2]
                self.assertEqual((facts["kind"], facts["new"], facts["noted"]), ("supplement", [], [again]))

    def test_prompt_carries_the_rule(self):
        system = self.supplement("en")[1]
        self.assertEqual(system, RULES.format(lang="en"))
        self.assertIn("Words listed as noted were only written down: quote them and say you noted them, "
                      "never that they were applied.", system)

    def test_final_prompt_carries_the_words(self):
        for lang, (_, again, _, _) in self.CASES.items():
            with self.subTest(lang=lang):
                text, system, facts = self.supplement(lang, finish=True)
                self.assertEqual((facts["kind"], facts["noted"]), ("final", [again]))
                self.assertEqual(system, RULES.format(lang=lang))          # the same rule covers the final answer
                self.assertIn("Words listed as noted were only written down", system)
                self.assertIn(self.FINALS[lang], text)

    def test_independent_prompt_carries_the_words(self):
        asides = {"en": "By the way, what time is tomorrow's meeting?", "ko": "그런데 내일 회의 몇 시야?"}
        for lang, (first, again, yes, _) in self.CASES.items():
            with self.subTest(lang=lang):
                d = tempfile.mkdtemp(prefix="goa-mock-")
                self.dirs.append(d)
                seen = []
                with mock.session() as sim:
                    think = sim.think
                    sim.think = lambda system, prompt: seen.append((system, prompt)) or think(system, prompt)
                    agent = Agent(d, llm="anthropic", decision="typesafe", lang=lang)
                    agent.submit(first)
                    agent.tick()
                    agent.submit(asides[lang])          # independent: its own branch
                    agent.submit(again)
                    [got] = agent.submit(yes)
                    self.assertEqual((got.relation, got.source.split("@")[0]), ("k1", "req/2"))
                    seen.clear()
                    reply = next(a for a in agent.run() if a.relation == "k3")
                    self.assertEqual((reply.kind, reply.relation), ("interim", "k3"))
                answers = [(s, json.loads(p)) for s, p in seen if s.startswith("Write a short chat answer")]
                [(system, facts)] = [(s, f) for s, f in answers if f["kind"] == "independent"]
                self.assertEqual(facts["noted"], [again])
                self.assertEqual(system, RULES.format(lang=lang))
                self.assertIn(self.FINALS[lang], reply.text)

    def test_reply_only_notes(self):
        for lang, (_, _, _, note) in self.CASES.items():
            with self.subTest(lang=lang):
                text = self.supplement(lang)[0]
                self.assertIn(note, text)
                for applied in ("Applying", "반영"):
                    self.assertNotIn(applied, text)


class DemoCommand(MockBase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["demo", "--mock", "--lang", "en", *argv]), 0)
        return out.getvalue()

    def test_demo_mock_prints_simulated_calls(self):
        text = self.run_cli()
        self.assertIn("anthropic/claude-sonnet-5-5 (simulated)", text)
        self.assertIn("typesafe/jev-1.14 (simulated)", text)
        self.assertIn("  api              anthropic ×", text)
        self.assertRegex(text, r"\d+ simulated API calls \(anthropic ×\d+ · typesafe ×\d+\), 0 network requests")
        for p in EXPECT["budget"]:
            self.assertIn(p, text)

    def test_demo_mock_with_other_providers(self):
        text = self.run_cli("--llm", "gemini", "--decision", "openai", "--scenario", "correction")
        self.assertIn("gemini ×", text)
        self.assertIn("openai ×", text)
        for p in EXPECT["correction"]:
            self.assertIn(p, text)


if __name__ == "__main__":
    unittest.main()
