"""With no request open, a cancel is answered at once and opens no req/<n>; a request that only uses the word still opens one."""
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.decision import DecisionModel

EN = "Nothing is in progress, so there is nothing to stop."
KO = "진행 중인 요청이 없어 멈출 것이 없습니다."


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def finished(self, lang="en", first="What time is tomorrow's meeting?", **kw):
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
        self.assertEqual((got.kind, got.relation, got.text), ("interim", "k4", said))
        self.assertTrue(got.source.startswith("main@"), got.source)
        self.assertEqual(self.heads(agent), before)          # no new req/<n>, nothing moved to cancelled/, main untouched
        self.assertEqual((agent.open_tasks(), agent.pending, agent.run()), ([], None, []))
        self.assertEqual([(i["type"], i["text"]) for i in agent.history()[-2:]], [("user", text), ("answer", said)])


class English(Base):
    def test_after_all_requests_finished(self):
        agent = self.finished()
        for text in ("Never mind, cancel it", "never mind", "Cancel", "Stop.", "Please stop", "Forget it",
                     "OK, cancel that please", "Can you stop working on it?", "The trip got cancelled, you can stop",
                     "stop, it's off"):
            with self.subTest(text=text):
                self.idle(agent, text, EN)
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])
        self.assertEqual(agent.repo.branches("cancelled/"), [])

    def test_before_any_request(self):
        agent = Agent(self.dir, lang="en")
        self.idle(agent, "Never mind, cancel it", EN)
        self.assertEqual(agent.repo.branches("req/"), [])


class Korean(Base):
    def test_after_all_requests_finished(self):
        agent = self.finished("ko", "내일 회의 몇 시야?")
        for text in ("그만해", "취소해줘", "됐어, 취소해", "하던 거 그만해", "취소해 주세요", "멈춰",
                     "출장 취소됐어, 그만해도 돼"):
            with self.subTest(text=text):
                self.idle(agent, text, KO)
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])
        self.assertEqual(agent.repo.branches("cancelled/"), [])


class StillRequests(Base):
    def opens(self, agent, text):
        before = len(agent.repo.branches("req/"))
        [ack] = agent.submit(text)
        self.assertEqual((ack.kind, ack.relation), ("interim", ""), ack.text)
        self.assertEqual(len(agent.repo.branches("req/")), before + 1)
        self.assertEqual(agent.run()[-1].kind, "final")

    def test_requests_that_only_use_the_word(self):
        agent = self.finished()
        for text in ("cancel my hotel booking", "Cancel the meeting with Kim tomorrow", "How do I stop a nosebleed?",
                     "Never mind the budget, plan a Daegu trip", "What is the cancellation policy?",
                     "Cancel it, book a train instead", "My flight got cancelled, find another one",
                     "호텔 예약 취소해줘", "취소 수수료 알려줘", "그만큼 싼 호텔 찾아줘"):
            with self.subTest(text=text):
                self.opens(agent, text)
        self.assertEqual(agent.repo.branches("cancelled/"), [])

    def test_request_after_a_cancel(self):
        agent = self.finished()
        agent.submit("Never mind, cancel it")
        self.opens(agent, "cancel my hotel booking")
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

    def test_request_with_the_word_needs_no_model_call(self):
        agent, judge, got = self.ask("cancel my hotel booking", "k4", 0.99)
        self.assertEqual(judge.calls, [])
        self.assertIn("cancel my hotel booking", got.text)
        self.assertEqual(agent.repo.branches("req/"), ["req/1"])

    def test_model_confirms_the_cancel(self):
        agent, judge, got = self.ask("Never mind, cancel it", "k4", 0.8)
        self.assertEqual((len(judge.calls), got.relation, got.text), (1, "k4", EN))
        self.assertEqual(list(judge.calls[0]["relation"]["criteria"]), ["k3", "k4", "k5"])
        self.assertEqual(agent.repo.branches("req/"), [])

    def test_model_says_new_request_or_is_unsure(self):
        for choice, confidence in (("k3", 0.99), ("k4", 0.79)):
            with self.subTest(choice=choice, confidence=confidence):
                shutil.rmtree(self.dir, ignore_errors=True)
                agent, judge, got = self.ask("Never mind, cancel it", choice, confidence)
                self.assertEqual((len(judge.calls), got.relation), (1, ""))
                self.assertIn("Never mind, cancel it", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                self.assertIsNone(agent.pending)


class Restart(Base):
    def test_numbers_and_history_survive_a_restart(self):
        self.finished().submit("Never mind, cancel it")
        agent = Agent(self.dir, lang="en")
        self.assertEqual(agent.open_tasks(), [])
        [ack] = agent.submit("cancel my hotel booking")
        self.assertEqual(ack.request, "req.3")
        history = agent.history()
        self.assertEqual([i["text"] for i in history if i["type"] == "user"][-2:],
                         ["Never mind, cancel it", "cancel my hotel booking"])
        said = next(i for i in history if i["type"] == "answer" and i["text"] == EN)
        self.assertEqual((said["relation"], said["relation_name"], said["request"]), ("k4", "cancel", "req.2"))

    def test_open_request_is_still_cancelled(self):
        agent = Agent(self.dir, lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        [got] = agent.submit("Never mind, cancel it")
        self.assertEqual(got.relation, "k4")
        self.assertIn("Stopped", got.text)
        self.assertEqual((agent.repo.branches("req/"), agent.repo.branches("cancelled/")), ([], ["cancelled/req/1"]))


if __name__ == "__main__":
    unittest.main()
