"""With a request open, only a stop cancels it: a question or a request about something else that merely
uses "stop" or "cancel" leaves it running, and "stop it", "그만해" or "Cancel the Busan trip" still cancel it."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa.agent import Agent

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
KO_TRIP = "다음 주 부산 출장 일정 짜줘"
PLAN = "Here is your plan: Tue 08:00 KTX (Seoul→Busan)"
KO_PLAN = "일정입니다. 화 08:00 KTX(서울→부산)"
STOPPED = "Stopped the Busan trip plan. What I found so far (KTX and hotel candidates) stays in history only."
KO_STOPPED = "부산 출장 일정을 멈췄습니다. 지금까지 찾은 KTX, 숙소 후보는 기록으로만 남겨 두었습니다."
_made = {}  # lang -> a conversation with the trip open, built once and copied for every case


def setUpModule():
    _made["root"] = tempfile.mkdtemp(prefix="goa-test-")


def tearDownModule():
    shutil.rmtree(_made.pop("root"), ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def working(self, lang="en"):
        """A fresh conversation with the trip open and two steps of it done, picked up as after a restart."""
        if lang not in _made:
            _made[lang] = os.path.join(_made["root"], lang)
            agent = Agent(_made[lang], lang=lang)
            agent.submit(KO_TRIP if lang == "ko" else TRIP)
            agent.tick()
            agent.tick()
        shutil.rmtree(self.dir, ignore_errors=True)
        shutil.copytree(_made[lang], self.dir)
        return Agent(self.dir, lang=lang)

    def kept(self, agent, got):
        """The message did not stop the trip: req/1 is open, nothing was moved to cancelled/."""
        self.assertNotEqual(got.relation, "k4", got.text)
        self.assertNotIn("Stopped", got.text)
        self.assertNotIn("멈췄습니다", got.text)
        self.assertIn("req/1", agent.repo.branches("req/"))
        self.assertEqual(agent.repo.branches("cancelled/"), [])
        self.assertEqual(agent.open_tasks()[0].status, "open")

    def cancelled(self, agent, text, said):
        """The message stopped the trip: its branch is kept under cancelled/ and never merged."""
        [got] = agent.submit(text)
        self.assertEqual((got.kind, got.relation, got.text), ("interim", "k4", said))
        self.assertTrue(got.source.startswith("cancelled/req/1@"), got.source)
        self.assertEqual((agent.repo.branches("req/"), agent.repo.branches("cancelled/")), ([], ["cancelled/req/1"]))
        self.assertEqual(agent.run(), [])                                  # nothing to merge: no final answer
        self.assertEqual(agent.repo.git("log", "--merges", "--format=%s", "main"), "")

    def judged(self, agent, text):
        """How the agent reads `text` while the trip is open: nothing is committed, so one agent takes many."""
        target, rel, conf, _ = agent._judge(text, agent.open_tasks())
        return rel, conf >= agent.policy["relation_confidence"], target.branch

    def ask(self, *messages, lang="en"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.dir, "config"), PYTHONPATH=str(ROOT),
                   NO_COLOR="1")
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--lang", lang, "--repo",
                            os.path.join(self.dir, "conv"), "--llm", "offline", "--decision", "local", *messages],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout


class Questions(Base):
    def test_a_question_is_answered_beside_the_trip(self):
        for lang, aside, plan in (("en", "How do I stop a nosebleed?", PLAN), ("ko", "코피는 어떻게 멈춰?", KO_PLAN)):
            with self.subTest(aside=aside):
                agent = self.working(lang)
                [got] = agent.submit(aside)
                self.kept(agent, got)
                self.assertEqual(got.relation, "k3", got.text)
                self.assertEqual(agent.pending, None)                      # judged at once, nothing asked back
                answers = agent.run()
                told = next(a for a in answers if a.relation == "k3")
                self.assertIn(aside, told.text)                            # the question got its own answer
                self.assertEqual(answers[-1].kind, "final")
                self.assertIn(plan, answers[-1].text)                      # and the trip was planned to the end
                self.assertEqual(agent.repo.branches("cancelled/"), [])
                self.assertIn("Merge req/1", agent.repo.git("log", "--merges", "--format=%s", "main"))

    def test_no_question_cancels(self):
        for lang, asides in (
                ("en", ("How do I stop a nosebleed?", "What is the cancellation policy?", "Why did the build stop?",
                        "How do I cancel the trip?", "Should I cancel the trip?", "Can I cancel the Busan trip later?",
                        "What happens if I cancel?", "Is there a non-stop flight?", "Why did you stop?",
                        "Where is the bus stop near the hotel?")),
                ("ko", ("코피는 어떻게 멈춰?", "취소 수수료가 얼마야?", "출장 취소하면 어떻게 돼?",
                        "기차표 취소하면 수수료 얼마야?", "코피 멈추는 법 알려줄래?"))):
            agent = self.working(lang)
            for aside in asides:
                with self.subTest(aside=aside):
                    self.assertNotEqual(self.judged(agent, aside)[0], "k4")

    def test_cli_plans_the_trip_to_the_end(self):
        out = self.ask(TRIP, "How do I stop a nosebleed?")
        self.assertNotIn("Stopped", out)
        self.assertNotIn("k4 cancel", out)
        self.assertIn("I can't handle “How do I stop a nosebleed?” offline.", out)
        final = next(line for line in out.splitlines() if "Agent (final)" in line)
        self.assertIn(PLAN, final)


class OtherTargets(Base):
    def test_a_request_about_something_else_does_not_cancel(self):
        for lang, asides in (
                ("en", ("cancel my hotel booking", "Cancel the meeting with Kim tomorrow", "Stop looking for hotels",
                        "My flight got cancelled, find another one", "Cancel it, book a train instead",
                        "Cancel the hotel in Busan", "Cancel the trip and book a hotel", "Don't stop",
                        "No, don't cancel it", "Never mind the budget, plan a Daegu trip")),
                ("ko", ("호텔 예약 취소해줘", "숙소는 취소해줘", "회의 취소해줘", "그만큼 싼 호텔 찾아줘",
                        "내일 일정 취소해줘", "부산 숙소 취소해줘"))):
            agent = self.working(lang)
            for aside in asides:
                with self.subTest(aside=aside):
                    self.assertNotEqual(self.judged(agent, aside)[0], "k4")

    def test_handled_separately_and_the_trip_finishes(self):
        for lang, aside, reply, said, plan in (
                ("en", "cancel my hotel booking", "separately",
                 "I can't handle “cancel my hotel booking” offline. Still working on the Busan trip plan.", PLAN),
                ("ko", "호텔 예약 취소해줘", "따로 처리해줘",
                 "‘호텔 예약 취소해줘’ 요청은 오프라인에서는 처리할 수 없습니다. 부산 출장 일정은 계속 짜고 있습니다.", KO_PLAN)):
            with self.subTest(lang=lang):
                agent = self.working(lang)
                [asked] = agent.submit(aside)                              # not sure whose it is: asks, cancels nothing
                self.kept(agent, asked)
                self.assertIsNotNone(agent.pending)
                [ack] = agent.submit(reply)
                self.kept(agent, ack)
                self.assertEqual(ack.relation, "k3", ack.text)
                answers = agent.run()
                self.assertEqual(next(a for a in answers if a.relation == "k3").text, said)
                self.assertEqual(answers[-1].kind, "final")
                self.assertIn(plan, answers[-1].text)
                self.assertEqual(agent.repo.branches("cancelled/"), [])

    def test_a_changed_premise_is_a_correction(self):
        agent = self.working()
        [got] = agent.submit("Never mind the budget, plan a Daegu trip")
        self.kept(agent, got)
        self.assertEqual(got.relation, "k2", got.text)
        self.assertEqual(agent.repo.read_state("req/1").get("trip.city").value, "Daegu")

    def test_a_long_message_is_judged_at_once(self):
        # in a child process with a time limit: a pattern that backtracks on repeated words would never return
        code = ("from goa.decision import _stopped\n"
                "names = ['plan my busan business trip next week busan trip plan', '다음 주 부산 출장 일정 짜줘 부산 출장 일정']\n"
                "for text in ('그거 이거 하던 거 일하는 거 ' * 300 + '취소 ' * 300 + '끝',\n"
                "             'cancel ' + 'my the trip my plan the busan ' * 500 + 'zzz',\n"
                "             'ok, so, please ' * 500 + 'stop the the my my ' * 200 + 'x',\n"
                "             '부산 출장 일정 ' * 500 + '취소 ' * 200 + '부산 출장은 ' * 300 + '뭐'):\n"
                "    print(_stopped(text, names))\n")
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), timeout=30,
                           env={**os.environ, "PYTHONPATH": str(ROOT)})
        self.assertEqual((p.returncode, p.stdout.split()), (0, ["None"] * 4), p.stderr)

    def test_an_open_request_said_again_is_not_its_own_cancel(self):
        agent = Agent(self.dir, lang="en")
        agent.submit("cancel my hotel booking")
        [got] = agent.submit("cancel my hotel booking")
        self.kept(agent, got)


class RealCancels(Base):
    def test_stops_and_keeps_the_history(self):
        for lang, said, texts in (("en", STOPPED, ("stop it", "Cancel the Busan trip")),
                                  ("ko", KO_STOPPED, ("그만해", "부산 출장 취소해줘"))):
            for text in texts:
                with self.subTest(text=text):
                    self.cancelled(self.working(lang), text, said)

    def test_every_wording_of_a_stop(self):
        for lang, texts in (
                ("en", ("stop it", "Stop.", "Cancel", "Never mind, cancel it", "The trip got cancelled, you can stop",
                        "stop, it's off", "Please stop working on it", "Forget it", "Let's stop", "I want to cancel",
                        "Cancel the Busan trip", "Stop the Busan trip plan", "Can you stop planning the trip?",
                        "Forget the trip", "Cancel the trip to Busan, please", "Are you done? Never mind, cancel it")),
                ("ko", ("그만해", "취소해줘", "됐어, 취소해", "하던 거 그만해", "멈춰", "아 출장 취소됐대. 그만해도 돼",
                        "아직 멀었어? 그럼 그만해", "부산 출장 취소해줘", "부산 출장은 취소해 주세요",
                        "출장 일정 짜는 거 그만해", "이제 그만 알아봐도 돼"))):
            agent = self.working(lang)
            for text in texts:
                with self.subTest(text=text):
                    self.assertEqual(self.judged(agent, text), ("k4", True, "req/1"))

    def test_the_named_request_is_the_one_stopped(self):
        agent = self.working()
        agent.submit("How do I treat a nosebleed?")                        # req/2 opens beside the trip
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])
        self.assertEqual(self.judged(agent, "stop it"), ("k4", True, "req/2"))   # unnamed: the latest request
        [got] = agent.submit("Cancel the Busan trip")
        self.assertEqual((got.relation, got.text), ("k4", STOPPED))
        self.assertEqual((agent.repo.branches("req/"), agent.repo.branches("cancelled/")),
                         (["req/2"], ["cancelled/req/1"]))
        told = agent.run()[-1]                                               # the other request is still answered
        self.assertEqual(told.text, "I can't handle “How do I treat a nosebleed?” offline.")

    def test_cancelled_trip_stays_cancelled_after_a_restart(self):
        self.cancelled(self.working(), "stop it", STOPPED)
        again = Agent(self.dir, lang="en")
        self.assertEqual((again.open_tasks(), again.run()), ([], []))
        self.assertEqual(again.history()[-1]["relation_name"], "cancel")

    def test_cli_stops_the_trip(self):
        out = self.ask(TRIP, "stop it")
        self.assertIn("Stopped the Busan trip plan.", out)
        self.assertIn("k4 cancel", out)
        self.assertNotIn("Agent (final)", out)

    def test_mixed_language_cancel_classifies_as_k4(self):
        for lang, texts in (
                ("ko", ("cancel Busan trip please", "Cancel the Busan trip", "stop Busan travel",
                        "cancel the Busan itinerary")),
                ("en", ("Busan 출장 취소해줘", "부산 출장 취소해줘", "Busan 여행 그만해",
                        "부산 trip 취소해줘"))):
            agent = self.working(lang)
            for text in texts:
                with self.subTest(lang=lang, text=text):
                    self.assertEqual(self.judged(agent, text), ("k4", True, "req/1"))

    def test_mixed_language_guards_do_not_cancel(self):
        for lang, texts in (
                ("ko", ("cancel my hotel booking", "How do I cancel the trip?",
                        "Cancel the meeting with Kim tomorrow", "Cancel the hotel in Busan")),
                ("en", ("호텔 예약 취소해줘", "회의 취소해줘", "코피는 어떻게 멈춰?",
                        "출장 취소하면 어떻게 돼?", "부산 숙소 취소해줘"))):
            agent = self.working(lang)
            for text in texts:
                with self.subTest(lang=lang, text=text):
                    self.assertNotEqual(self.judged(agent, text)[0], "k4")


if __name__ == "__main__":
    unittest.main()
