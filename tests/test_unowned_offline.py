"""Offline, a request no skill owns is titled with its own words and answered as one that cannot be handled."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa.agent import Agent

ROOT = Path(__file__).resolve().parent.parent
ASK = "cancel my hotel booking"
KO_ASK = "호텔 예약 취소해줘"
SAID = "I can't handle “cancel my hotel booking” offline."
KO_SAID = "‘호텔 예약 취소해줘’ 요청은 오프라인에서는 처리할 수 없습니다."
MEETING = "What time is tomorrow's meeting?"
TRIP = "Plan my Busan business trip next week"
EMPTY = ("Here is the result: .", "결과입니다. .", "tomorrow's meeting", "내일 회의", "2:00 PM", "오후 2시")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def agent(self, lang="en", first=""):
        agent = Agent(self.dir, lang=lang)
        if first:
            agent.submit(first)
            agent.run()
        return agent

    def clean(self, text):
        for wrong in EMPTY:
            self.assertNotIn(wrong, text)


class Start(Base):
    def test_titled_with_the_request(self):
        for lang, text in (("en", ASK), ("ko", KO_ASK)):
            with self.subTest(lang=lang):
                shutil.rmtree(self.dir, ignore_errors=True)
                agent = self.agent(lang)
                [ack] = agent.submit(text)
                self.assertIn(text, ack.text)
                self.clean(ack.text)
                agent.run()
                self.assertIn(f"Merge req/1: {text}", agent.repo.git("log", "--format=%s", "main"))

    def test_long_request_is_cut_at_a_word(self):
        agent = self.agent()
        agent.submit("please renew the parking permit for the blue car\nbefore it runs out at the end of this month")
        title = agent.open_tasks()[0].title
        self.assertEqual(title, "please renew the parking permit for the blue car before it…")


class Final(Base):
    def final(self, agent, text, said):
        agent.submit(text)
        [got] = agent.run()
        self.assertEqual((got.kind, got.text), ("final", said))

    def test_after_a_meeting_was_looked_up(self):
        self.final(self.agent(first=MEETING), ASK, SAID)

    def test_in_a_fresh_conversation(self):
        self.final(self.agent(), ASK, SAID)

    def test_korean(self):
        self.final(self.agent("ko", "내일 회의 몇 시야?"), KO_ASK, KO_SAID)

    def test_after_a_restart(self):
        self.agent().submit(ASK)
        [got] = self.agent().run()
        self.assertEqual(got.text, SAID)

    def test_progress_check_before_it_is_done(self):
        agent = self.agent()
        agent.submit(ASK)
        [got] = agent.submit("how is it going?")
        self.assertEqual((got.relation, got.text), ("k5", SAID))

    def test_cancel_before_it_is_done_names_the_request(self):
        agent = self.agent()
        agent.submit(ASK)
        [got] = agent.submit("Never mind, cancel it")
        self.assertEqual(got.text, "Stopped “cancel my hotel booking”.")


class Independent(Base):
    def test_beside_an_open_trip(self):
        for lang, trip, aside, said, still in (
                ("en", TRIP, "How do I treat a nosebleed?", "I can't handle “How do I treat a nosebleed?” offline.",
                 "Still working on the Busan trip plan."),
                ("ko", "다음 주 부산 출장 일정 짜줘", "그런데 환율 얼마야?", "‘그런데 환율 얼마야?’ 요청은 오프라인에서는 처리할 수 없습니다.",
                 "부산 출장 일정은 계속 짜고 있습니다.")):
            with self.subTest(lang=lang):
                shutil.rmtree(self.dir, ignore_errors=True)
                agent = self.agent(lang)
                agent.submit(trip)
                [ack] = agent.submit(aside)
                self.assertEqual(ack.relation, "k3", ack.text)
                answers = agent.run()
                got = next(a for a in answers if a.relation == "k3")
                self.assertEqual(got.text, f"{said} {still}")
                self.clean(got.text)
                self.assertEqual(answers[-1].kind, "final")
                self.assertNotIn("오프라인" if lang == "ko" else "offline", answers[-1].text)


class Cli(Base):
    def test_ask_prints_that_it_cannot_be_handled(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.dir, "config"), PYTHONPATH=str(ROOT),
                   NO_COLOR="1")
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--lang", "en", "--repo",
                            os.path.join(self.dir, "conv"), "--llm", "offline", "--decision", "local", ASK],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"I've started on “{ASK}”", p.stdout)
        final = next(line for line in p.stdout.splitlines() if "Agent (final)" in line)
        self.assertIn(SAID, final)
        self.clean(p.stdout)


if __name__ == "__main__":
    unittest.main()
