"""A preference added to the open trip (transport, hotel area, meals, departure, length) is a supplement (k1).

Measured on 2026-12-17: each of these went to a clarifying question because only a budget or a city was read
from a follow-up. They are read as Constraint claims now, and what is not a preference still is not one.
"""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.decision import LocalDecision
from goa.ontology import CONFIRMED, CONSTRAINT, Claim, State, merge3
from goa.skills import preferences

KO_SETUP = "다음 주 부산 출장 일정 짜줘"
EN_SETUP = "Plan a business trip to Busan next week"

# (language, follow-up, claim id, value): the eleven follow-ups measured, each expected as k1
SUPPLEMENTS = (
    ("ko", "KTX로 가고 싶어", "constraint.transport", "KTX"),
    ("ko", "채식 식당 위주로 부탁해", "constraint.meal", "채식 식당 위주"),
    ("ko", "그리고 숙소는 역 근처로", "constraint.lodging", "역 근처"),
    ("ko", "월요일 출발이야", "constraint.depart", "월요일"),
    ("ko", "호텔은 해운대 근처로", "constraint.lodging", "해운대 근처"),
    ("en", "I'd like to take the KTX", "constraint.transport", "KTX"),
    ("en", "vegetarian restaurants only please", "constraint.meal", "vegetarian restaurants only"),
    ("en", "and keep the hotel near the station", "constraint.lodging", "near the station"),
    ("en", "we leave on Monday", "constraint.depart", "Monday"),
    ("en", "also prefer a hotel near Haeundae", "constraint.lodging", "near Haeundae"),
    ("ko", "prefer 해운대 쪽 hotel", "constraint.lodging", "해운대 쪽"),
)

# (language, follow-up, relation): what must not change
CONTROLS = (
    ("ko", "그리고 내일 회의 몇 시야?", "k3"),
    ("en", "btw what time is tomorrow's meeting?", "k3"),
    ("ko", "부산 대신 Daegu", "k2"),
    ("en", "make it 3 days instead of 2", "k2"),
    ("en", "Actually, not Busan but Daegu", "k2"),
    ("ko", "그만해", "k4"),
    ("en", "The trip got cancelled, you can stop", "k4"),
    ("ko", "어디까지 됐어?", "k5"),
    ("en", "How far along are you?", "k5"),
    ("ko", "아 예산은 50만원 이하로", "k1"),
    # too little to tell whose it is: still asked
    ("en", "Remember to include dinner near the station", "clarify"),
    ("ko", "내일 회의 일정도 챙겨야 해", "clarify"),
    ("ko", "호텔 예약 취소해줘", "clarify"),
    ("en", "cancel my hotel booking", "clarify"),
)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-pref-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.n = 0

    def agent(self, lang: str, setup: bool = True) -> Agent:
        self.n += 1
        agent = Agent(f"{self.tmp}/{self.n}", llm="offline", decision="local", lang=lang)
        if setup:
            agent.submit(KO_SETUP if lang == "ko" else EN_SETUP)
            agent.tick()
            agent.tick()
        return agent

    def relation(self, agent: Agent, text: str) -> str:
        got = agent.submit(text)
        return "clarify" if agent.pending is not None else (got[0].relation if got else "")


class Supplements(Base):
    def test_each_preference_is_a_supplement_with_its_constraint(self):
        for lang, text, cid, value in SUPPLEMENTS:
            with self.subTest(text=text):
                agent = self.agent(lang)
                self.assertEqual(self.relation(agent, text), "k1")
                claim = agent.repo.read_state("req/1").get(cid)
                self.assertIsNotNone(claim)
                # the second pillar: a typed claim with where it came from, what it depends on, and its status
                self.assertEqual((claim.type, claim.value, claim.from_, claim.status, claim.depends_on),
                                 (CONSTRAINT, value, "req.2", CONFIRMED, []))

    def test_the_decision_model_sees_a_constraint_touched(self):
        for lang, text, _, _ in SUPPLEMENTS:
            with self.subTest(text=text):
                agent = self.agent(lang)
                probed = agent.tasks[0].skill.interpret(text, "probe", agent.repo.read_state("req/1"), 0)
                touches = [c.type for c in probed]
                self.assertEqual(touches, [CONSTRAINT])
                ans = LocalDecision().decide({"in_progress": "R1", "new": text, "touches": touches},
                                             {"relation": {"type": "choice", "criteria": {
                                                 k: k for k in ("k1", "k2", "k3", "k4", "k5")}}})["relation"]
                self.assertEqual(ans["choice"], "k1")
                self.assertGreaterEqual(ans["confidence"], 0.8)

    def test_other_wordings_read_the_same_way(self):
        for text, want in (("버스로 가자", [("transport", "버스")]),
                           ("I'd rather fly", [("transport", "fly")]),
                           ("2박 3일로 해줘", [("duration", "2박 3일")]),
                           ("come back on Friday", [("return", "Friday")]),
                           ("버스 말고 KTX로", [("transport", "KTX")]),
                           ("not by bus, KTX please", [("transport", "KTX")]),
                           ("KTX로 가고 숙소는 역 근처로 해줘", [("transport", "KTX"), ("lodging", "역 근처")]),
                           ("숙소는 4성급 호텔이었으면 좋겠어", [("lodging", "4성급 호텔")])):
            with self.subTest(text=text):
                self.assertEqual(preferences(text), want)

    def test_what_is_no_preference_reads_nothing(self):
        for text in ("그리고 내일 회의 몇 시야?", "btw what time is tomorrow's meeting?", "부산 대신 Daegu",
                     "Remember to include dinner near the station", "내일 회의 일정도 챙겨야 해", "호텔 예약 취소해줘",
                     "also book lunch with Kim tomorrow", "Is the hotel near the station?", KO_SETUP, EN_SETUP):
            with self.subTest(text=text):
                self.assertEqual(preferences(text), [])


class Controls(Base):
    def test_questions_corrections_stops_and_progress_checks_stay_as_they_were(self):
        for lang, text, want in CONTROLS:
            with self.subTest(text=text):
                self.assertEqual(self.relation(self.agent(lang), text), want)

    def test_with_nothing_open_a_preference_is_a_new_request(self):
        for lang, text in (("ko", "KTX로 가고 싶어"), ("en", "we leave on Monday")):
            with self.subTest(text=text):
                agent = self.agent(lang, setup=False)
                got = agent.submit(text)
                self.assertIsNone(agent.pending)
                self.assertNotIn(got[0].relation, ("k1", "k2"))
                self.assertEqual([t.n for t in agent.tasks], [1])

    def test_a_preference_said_again_changes_nothing(self):
        agent = self.agent("en")
        self.relation(agent, "we leave on Monday")
        self.assertEqual(self.relation(agent, "we leave on Monday"), "k1")
        self.assertEqual(agent.repo.read_state("req/1").get("constraint.depart").from_, "req.2")


class Merge(unittest.TestCase):
    def test_different_conditions_are_kept_together(self):
        base = State([Claim("trip.city", "Assumption", "Busan", "req.1", at=1)])
        ours, theirs = base.copy(), base.copy()
        ours.put(Claim("constraint.lodging", CONSTRAINT, "near the station", "req.2", at=2))
        ours.put(Claim("constraint.meal", CONSTRAINT, "vegetarian restaurants only", "req.2", at=2))
        theirs.put(Claim("constraint.lodging", CONSTRAINT, "near Haeundae", "req.3", at=3))
        merged, conflicts = merge3(base, ours, theirs)
        self.assertEqual(merged.get("constraint.lodging").value, ["near the station", "near Haeundae"])
        self.assertEqual(merged.get("constraint.meal").value, "vegetarian restaurants only")
        self.assertEqual(conflicts, [])


class FinalAnswer(Base):
    def test_the_final_answer_carries_the_preferences(self):
        for lang, turns, said in (
                ("ko", ("채식 식당 위주로 부탁해", "월요일 출발이야"),
                 ("월 08:00 KTX(서울→부산)", "식사(채식 식당 위주) 조건은 두 번째 요청에서 반영했습니다",
                  "출발일(월요일) 조건은 세 번째 요청에서 반영했습니다")),
                ("en", ("also prefer a hotel near Haeundae", "make it 4 days"),
                 ("Hotel C (3 nights, ₩630,000)", "The hotel area (near Haeundae) came from your second request",
                  "The trip length (4 days) came from your third request"))):
            with self.subTest(lang=lang):
                agent = self.agent(lang)
                for text in turns:
                    self.assertEqual(self.relation(agent, text), "k1")
                final = agent.run(max_ticks=30)[-1]
                self.assertEqual(final.kind, "final")
                for part in said:
                    self.assertIn(part, final.text)


if __name__ == "__main__":
    unittest.main()
