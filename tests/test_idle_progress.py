"""With no request open, a progress check is answered at once and opens no req/<n>."""
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.decision import DecisionModel


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def finished(self, lang="en", first="Plan my Busan business trip next week", **kw):
        agent = Agent(self.dir, lang=lang, **kw)
        agent.submit(first)
        agent.run()
        self.assertEqual(agent.open_tasks(), [])
        return agent

    def heads(self, agent):
        return {b: agent.repo.rev(b) for b in agent.repo.branches() if b != "answers"}

    def idle(self, agent, text, said):
        before = self.heads(agent)
        [got] = agent.submit(text)
        self.assertEqual((got.kind, got.relation, got.text), ("interim", "k5", said))
        self.assertTrue(got.source.startswith("main@"), got.source)
        self.assertEqual(self.heads(agent), before)          # no new req/<n>, main untouched
        self.assertEqual((agent.open_tasks(), agent.pending, agent.run()), ([], None, []))
        self.assertEqual([(i["type"], i["text"]) for i in agent.history()[-2:]], [("user", text), ("answer", said)])


class English(Base):
    def test_after_all_requests_finished(self):
        agent = self.finished()
        for text in ("how is it going?", "How's it going?", "any update?", "What's the status?", "Any progress?",
                     "How far along are you?", "How much longer?"):
            with self.subTest(text=text):
                self.idle(agent, text, "Nothing is in progress right now.")
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])

    def test_before_any_request(self):
        agent = Agent(self.dir, lang="en")
        self.idle(agent, "how is it going?", "Nothing is in progress right now.")
        self.assertEqual(agent.repo.branches("req/"), [])


class Korean(Base):
    def test_after_all_requests_finished(self):
        agent = self.finished("ko", "다음 주 부산 출장 일정 짜줘")
        for text in ("어떻게 돼가?", "어디까지 됐어?", "진행 상황 알려줘", "다 됐어?"):
            with self.subTest(text=text):
                self.idle(agent, text, "지금 진행 중인 요청이 없습니다.")
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])


class StillRequests(Base):
    def opens(self, agent, text):
        before = len(agent.repo.branches("req/"))
        [ack] = agent.submit(text)
        self.assertEqual((ack.kind, ack.relation), ("interim", ""), ack.text)
        self.assertEqual(len(agent.repo.branches("req/")), before + 1)
        self.assertEqual(agent.run()[-1].kind, "final")

    def test_requests_that_only_sound_like_a_check(self):
        agent = self.finished()
        for text in ("How is it going to affect the budget?", "Check my flight status", "How far is Busan from Seoul?", "How much longer is the flight?"):
            with self.subTest(text=text):
                self.opens(agent, text)

    def test_a_report_to_write_is_no_check(self):
        agent = self.finished()
        for text in ("Write a status report", "Write a progress report", "프로젝트 진행 상황 보고서 써줘"):
            with self.subTest(text=text):
                [got] = agent.submit(text)                            # offline nothing can write it, and nothing is opened
                self.assertIn("goa login", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])

    def test_request_after_a_check(self):
        agent = self.finished()
        agent.submit("how is it going?")
        self.opens(agent, "What time is tomorrow's meeting?")
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/3"])


class Judge(DecisionModel):
    name = "fake/online"

    def __init__(self, choice, confidence):
        self.answer, self.calls = {"choice": choice, "confidence": confidence}, []

    def _decide(self, state, questions):
        self.calls.append(questions)
        return {q: dict(self.answer) for q in questions}


class Online(Base):
    def ask(self, text, choice, confidence):
        judge = Judge(choice, confidence)
        agent = Agent(self.dir, lang="en", decision=judge)
        [got] = agent.submit(text)
        return agent, judge, got

    def test_ordinary_request_needs_no_model_call(self):
        agent, judge, got = self.ask("Plan my Busan business trip next week", "k5", 0.99)
        self.assertEqual(judge.calls, [])
        self.assertIn("Busan trip plan", got.text)
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])

    def test_model_confirms_the_check(self):
        agent, judge, got = self.ask("how is it going?", "k5", 0.8)
        self.assertEqual((len(judge.calls), got.relation), (1, "k5"))
        self.assertEqual(agent.repo.branches("req/"), [])

    def test_model_says_new_request_or_is_unsure(self):
        for choice, confidence in (("k3", 0.99), ("k5", 0.79)):
            with self.subTest(choice=choice, confidence=confidence):
                shutil.rmtree(self.dir, ignore_errors=True)
                agent, judge, got = self.ask("how is it going?", choice, confidence)
                self.assertEqual((len(judge.calls), got.relation), (1, ""))
                self.assertIn("how is it going?", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                self.assertIsNone(agent.pending)


class Restart(Base):
    def test_numbers_and_history_survive_a_restart(self):
        self.finished().submit("how is it going?")
        agent = Agent(self.dir, lang="en")
        [ack] = agent.submit("What time is tomorrow's meeting?")
        self.assertEqual(ack.request, "req.3")
        said = [i["text"] for i in agent.history() if i["type"] == "user"]
        self.assertEqual(said[-2:], ["how is it going?", "What time is tomorrow's meeting?"])


if __name__ == "__main__":
    unittest.main()
