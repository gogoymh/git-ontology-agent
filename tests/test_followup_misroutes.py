"""Follow-ups to an open trip that the offline decision model misrouted on 2026-12-18.

A probe of 25 realistic follow-ups to "다음 주 부산 출장 일정 짜줘" found three wrong: a polite progress check went
to k3, the travel party ("동료 2명이랑 같이 가") and unrelated work ("파이썬으로 피보나치 함수 짜줘") were asked about.
Near misses stay as they were: a correction of the party is k2, a question about tomorrow's meeting is k3, and a
request on the trip that reads no claim is still asked about.
"""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.decision import LocalDecision
from goa.skills import preferences

KO_SETUP = "다음 주 부산 출장 일정 짜줘"
EN_SETUP = "Plan a business trip to Busan next week"

# (language, follow-up, relation)
CASES = (
    # 1. a polite or indirect progress check
    ("ko", "혹시 진행 상황 알려줄 수 있어?", "k5"),
    ("ko", "진행 상황 좀 알려주실 수 있을까요?", "k5"),
    ("ko", "지금 어떻게 돼 가?", "k5"),
    ("ko", "얼마나 됐어?", "k5"),
    ("en", "could you tell me where it stands?", "k5"),
    ("en", "any update?", "k5"),
    # 2. who goes on the trip, added to it
    ("ko", "동료 2명이랑 같이 가", "k1"),
    ("ko", "3명이서 가", "k1"),
    ("en", "I'm going with two colleagues", "k1"),
    ("en", "going with my team", "k1"),
    # 3. work of its own, on nothing the trip holds
    ("ko", "파이썬으로 피보나치 함수 짜줘", "k3"),
    ("en", "write a python function for fibonacci", "k3"),
    ("ko", "python으로 fibonacci 함수 짜줘", "k3"),
    # near misses
    ("ko", "혼자 가는 거 아니고 3명이야", "k2"),
    ("ko", "근데 내일 회의 몇 시였지?", "k3"),
    ("en", "By the way, what time is tomorrow's meeting?", "k3"),
    ("ko", "내일 미팅 일정 알려줄 수 있어?", "k3"),
    ("en", "make the hotel cheaper", "clarify"),
    ("ko", "그거 파이썬으로도 짜줘", "clarify"),
    ("en", "write it in python", "clarify"),
    ("ko", "내일 회의 일정도 챙겨야 해", "clarify"),
)


class FollowupMisroutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-misroute-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def agent(self, lang: str) -> Agent:
        self.n += 1
        agent = Agent(f"{self.tmp}/{self.n}", llm="offline", decision="local", lang=lang)
        agent.submit(KO_SETUP if lang == "ko" else EN_SETUP)
        agent.tick()
        agent.tick()
        return agent

    def relation(self, agent: Agent, text: str) -> str:
        got = agent.submit(text)
        return "clarify" if agent.pending is not None else (got[0].relation if got else "")

    def test_each_follow_up_takes_its_relation(self):
        for lang, text, rel in CASES:
            with self.subTest(text=text):
                self.assertEqual(self.relation(self.agent(lang), text), rel)

    def test_the_party_is_a_constraint_and_a_correction_replaces_it(self):
        agent = self.agent("ko")
        self.assertEqual(self.relation(agent, "동료 2명이랑 같이 가"), "k1")
        party = agent.repo.read_state("req/1").get("constraint.party")
        self.assertEqual((party.type, party.value, party.from_), ("Constraint", "동료 2명", "req.2"))
        self.assertEqual(self.relation(agent, "혼자 가는 거 아니고 3명이야"), "k2")
        party = agent.repo.read_state("req/1").get("constraint.party")
        self.assertEqual((party.value, party.corrects), ("3명", "req.2"))

    def test_unrelated_work_opens_its_own_branch(self):
        agent = self.agent("en")
        agent.submit("write a python function for fibonacci")
        self.assertIsNone(agent.pending)
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/1", "req/2"])


class PartyWording(unittest.TestCase):
    def test_who_goes_is_read_in_either_language(self):
        for text, value in (("동료 2명이랑 같이 가", "동료 2명"), ("팀장님이랑 동행해", "팀장님"), ("3명이서 가", "3명"),
                            ("혼자 가는 거 아니고 3명이야", "3명"), ("I'm going with two colleagues", "two colleagues"),
                            ("going with my team", "my team"), ("we are a party of 4", "party of 4")):
            with self.subTest(text=text):
                self.assertEqual(preferences(text), [("party", value)])

    def test_a_count_of_something_else_is_no_party(self):
        for text in ("피자 3명분 주문해줘", "팀원들이랑 회의 잡아줘", "meeting with my team tomorrow",
                     "how many people are going?"):
            with self.subTest(text=text):
                self.assertEqual(preferences(text), [])


class LocalRule(unittest.TestCase):
    """The unrelated-work rule needs every condition: a request verb, no shared word, nothing near, no pointing back."""

    def relation(self, text: str, **state) -> tuple:
        st = {"in_progress": "R1: 다음 주 부산 출장 일정 짜줘 (claims: trip.city=부산 [confirmed])", "new": text,
              "touches": [], "names": ["다음 주 부산 출장 일정 짜줘 부산 출장 일정"], "near": False, **state}
        ans = LocalDecision().decide(st, {"relation": {"type": "choice", "instructions": "",
                                                       "criteria": {f"k{i}": "" for i in range(1, 6)}}})
        return ans["relation"]["choice"], ans["relation"]["confidence"]

    def test_unrelated_work_is_independent_above_the_threshold(self):
        choice, conf = self.relation("파이썬으로 피보나치 함수 짜줘")
        self.assertEqual(choice, "k3")
        self.assertGreaterEqual(conf, 0.8)

    def test_each_missing_condition_keeps_the_guess_below_the_threshold(self):
        for text, state in (("파이썬으로 피보나치 함수 짜줘", {"near": True}),  # the open skill works on it
                            ("부산 맛집 리스트 만들어줘", {}),                     # shares "부산"
                            ("그거 파이썬으로 짜줘", {}),                          # points back
                            ("피보나치 수열이 궁금해", {})):                       # asks for no work
            with self.subTest(text=text):
                self.assertLess(self.relation(text, **state)[1], 0.8)


if __name__ == "__main__":
    unittest.main()
