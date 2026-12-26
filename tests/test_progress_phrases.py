"""Offline, a plain "how is it going?" is a progress check (k5): it reports the work and opens no request."""
import shutil
import tempfile
import unittest

from goa.agent import RELATIONS, Agent
from goa.decision import LocalDecision, _named_target

PROGRESS = ["how is it going?", "How's it going?", "How’s it going", "hows it going?", "How is that going?",
            "How are things going?", "How's everything coming along?", "How is it looking?",
            "any update?", "Any updates on the hotel?", "Are you done?", "Is it almost finished?", "Done yet?",
            "Is the plan ready yet?", "How much longer?",
            "어떻게 돼가?", "어떻게 되어 가고 있어?", "어떻게 되고 있어?", "잘 돼가?", "다 됐어?", "아직 멀었어?"]

# They share words with a progress check but ask for something else.
REQUESTS = ["How is it going to affect the budget?", "How is the weather in Busan next week?",
            "How long is the flight to Busan?", "Is it going to rain tomorrow?", "Send an update to the team",
            "What's the latest train to Busan?", "Where are we staying?", "예산 얼마나 남았어?", "내일 회의 몇 시야?"]


def relation(text, touches=(), names=()):
    asked = {"relation": {"type": "choice", "instructions": "How does the new request relate to the request in progress?",
                          "criteria": dict(RELATIONS)}}
    state = {"new": text, "touches": list(touches)}
    if names:
        state["names"] = list(names)
    return LocalDecision().decide(state, asked)["relation"]["choice"]


def decide_with_target(text, names, target_hint="k2"):
    asked = {
        "relation": {"type": "choice", "instructions": "How does the new request relate to the request in progress?",
                     "criteria": dict(RELATIONS)},
        "target": {"type": "choice", "instructions": "Which request in progress is the new request about?",
                   "criteria": {f"k{i + 1}": n for i, n in enumerate(names)}},
    }
    state = {"new": text, "touches": [], "names": list(names), "target_hint": target_hint}
    ans = LocalDecision().decide(state, asked)
    return ans["relation"]["choice"], ans["target"]["choice"]


class Phrases(unittest.TestCase):
    def test_common_wordings_are_progress_checks(self):
        for text in PROGRESS:
            with self.subTest(text=text):
                self.assertEqual(relation(text), "k5")

    def test_also_when_the_message_names_a_claim(self):
        # "any updates on the hotel?" touches a constraint, and is still a question about the work
        for touches in (["Constraint"], ["Assumption"]):
            self.assertEqual(relation("Any updates on the hotel?", touches), "k5")


class NotProgress(unittest.TestCase):
    def test_a_request_that_only_sounds_like_one(self):
        for text in REQUESTS:
            with self.subTest(text=text):
                self.assertNotEqual(relation(text), "k5")


class Unchanged(unittest.TestCase):
    def test_wordings_known_before(self):
        for text in ("How far along are you?", "어디까지 됐어?", "진행 상황 알려줘", "What's the status?"):
            with self.subTest(text=text):
                self.assertEqual(relation(text), "k5")

    def test_cancel_still_wins(self):
        for text in ("The trip got cancelled, you can stop", "아 출장 취소됐대. 그만해도 돼",
                     "Are you done? Never mind, cancel it", "아직 멀었어? 그럼 그만해"):
            with self.subTest(text=text):
                self.assertEqual(relation(text), "k4")


class EndToEnd(unittest.TestCase):
    """R1 trip, R2 independent meeting question, then the user asks how it is going."""

    def agent(self, lang, first):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang=lang)
        agent.submit(first)
        agent.tick()
        return agent

    def heads(self, agent):
        return {b: agent.repo.rev(b) for b in agent.repo.branches() if b != "answers"}

    def asked(self, agent, text, said):
        before, open_ = self.heads(agent), [t.branch for t in agent.open_tasks()]
        [got] = agent.submit(text)
        self.assertEqual((got.relation, got.kind), ("k5", "interim"))
        self.assertEqual(got.text, said)
        self.assertEqual(self.heads(agent), before)                   # no new req/<n>, no commit on an open one
        self.assertEqual([t.branch for t in agent.open_tasks()], open_)
        self.assertIsNone(agent.pending)                              # and it did not ask what the user meant

    def test_during_the_meeting_check(self):
        agent = self.agent("en", "Plan my Busan business trip next week")
        agent.submit("By the way, what time is tomorrow's meeting?")
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])
        asks = ("how is it going?", "How's it going?", "any update?")
        for text in asks:                                             # a check changes nothing, so one agent takes all
            with self.subTest(text=text):
                self.asked(agent, text, "- Busan trip plan: 1 of 4 steps done, hotel candidates next.\n"
                                        "- tomorrow's meeting: 0 of 1 steps done, tomorrow's meeting next.")
        answers = agent.run()                                         # and the work goes on to the final answer
        rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
        self.assertEqual([(a.kind, a.request) for a in rel_or_final], [("interim", "req.2"), ("final", "req.1")])
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])
        for a in answers:
            self.assertFalse([t for t in asks if t.rstrip("?").lower() in a.text.lower()], a.text)

    def test_one_request_open(self):
        agent = self.agent("en", "Plan my Busan business trip next week")
        said = agent.submit("How far along are you?")[0].text         # what a progress check said before
        self.asked(agent, "how is it going?", said)

    def test_korean(self):
        agent = self.agent("ko", "다음 주 부산 출장 일정 짜줘")
        said = agent.submit("어디까지 됐어?")[0].text
        self.asked(agent, "어떻게 돼가?", said)


class BilingualAndMultiTarget(unittest.TestCase):
    KO_TRIP = ("다음 주 부산 출장 일정 짜줘 부산 출장 일정",)
    EN_TRIP = ("Plan my Busan business trip next week Busan trip plan",)
    TWO_OPEN = (
        "Plan my Busan business trip next week Busan trip plan",
        "By the way, what time is tomorrow's meeting? tomorrow's meeting",
    )

    def test_mixed_language_progress_checks_are_k5(self):
        for text in ("Busan trip progress 어때?", "Busan trip status 알려줘"):
            with self.subTest(open="ko", text=text):
                self.assertEqual(relation(text, names=self.KO_TRIP), "k5")
        for text in ("부산 출장 진행 상황 어때?", "부산 출장 status 어떻게 돼?"):
            with self.subTest(open="en", text=text):
                self.assertEqual(relation(text, names=self.EN_TRIP), "k5")

    def test_non_progress_and_unopened_city_queries_stay_non_k5(self):
        for text in (
            "What is the flight status to Busan?",
            "How long is the flight to Busan?",
            "내일 회의 몇 시야?",
            "Daegu trip status?",
            "대구 출장 진행 상황 어때?",
        ):
            with self.subTest(text=text):
                self.assertNotEqual(relation(text, names=self.EN_TRIP), "k5")
                self.assertNotEqual(relation(text, names=self.KO_TRIP), "k5")

    def test_named_target_prefers_unique_match_and_breaks_ties_to_none(self):
        self.assertEqual(_named_target("What's the status of the Busan trip?", self.TWO_OPEN), 0)
        self.assertEqual(_named_target("부산 출장 진행 상황 어때?", self.TWO_OPEN), 0)
        self.assertEqual(_named_target("Busan trip progress 어때?", self.TWO_OPEN), 0)
        self.assertEqual(_named_target("tomorrow meeting status?", self.TWO_OPEN), 1)
        self.assertIsNone(_named_target("how is it going?", self.TWO_OPEN))
        self.assertIsNone(_named_target("any update?", self.TWO_OPEN))
        # Tied match across two Busan requests returns None
        tied = ("Plan my Busan business trip", "Book a Busan hotel")
        self.assertIsNone(_named_target("Busan status?", tied))

    def test_local_decision_targets_named_k5_and_keeps_hint_for_generic_checks(self):
        for text in ("What's the status of the Busan trip?", "부산 출장 진행 상황 어때?", "Busan trip progress 어때?"):
            with self.subTest(text=text):
                self.assertEqual(decide_with_target(text, self.TWO_OPEN, target_hint="k2"), ("k5", "k1"))
        for text in ("how is it going?", "any update?"):
            with self.subTest(text=text):
                self.assertEqual(decide_with_target(text, self.TWO_OPEN, target_hint="k2"), ("k5", "k2"))
        # Cancel target (stopped) still takes priority
        self.assertEqual(decide_with_target("cancel the Busan trip", self.TWO_OPEN, target_hint="k2"), ("k4", "k1"))

    def test_e2e_multi_open_progress_routes_to_named_branch(self):
        tmp = tempfile.mkdtemp(prefix="goa-test-multi-k5-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.submit("By the way, what time is tomorrow's meeting?")
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])

        for text in ("What's the status of the Busan trip?", "부산 출장 진행 상황 어때?", "Busan trip progress 어때?"):
            with self.subTest(text=text):
                [got] = agent.submit(text)
                self.assertEqual((got.relation, got.kind), ("k5", "interim"))
                self.assertTrue(got.source.startswith("req/1@"), got.source)
                self.assertNotIn("tomorrow's meeting", got.text.lower())

        # Generic progress check still targets the latest open branch (req/2)
        [generic] = agent.submit("how is it going?")
        self.assertEqual((generic.relation, generic.kind), ("k5", "interim"))
        self.assertTrue(generic.source.startswith("req/2@"), generic.source)
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])


if __name__ == "__main__":
    unittest.main()
