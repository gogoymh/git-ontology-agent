"""Offline, a request to be told or shown something, or to have it checked ("tell me the weather in Daegu",
"대구 날씨 알려줘", "check the flight status to Busan"), is a request of its own (k3) while a plan is in progress:
the city or amount it names is not read into the plan, and it is no progress check. A request that changes the
plan and asks to be told ("대구로 바꿔서 알려줘") still changes it, and one about the work itself ("진행 상황
알려줘") still reports it."""
import unittest

from goa.ontology import State
from goa.skills import TripSkill
from tests.test_city_question import (CAPPED, DAEGU, KO_CAPPED, KO_DAEGU, KO_PLAN, KO_TRIP, PLAN, TRIP, Base,
                                      cannot)
from tests.test_open_question import NOW, Asked, relation

# each names a city or an amount the plan could hold, and asks to be told something else
TOLD = (("en", "Tell me the weather in Daegu"), ("ko", "대구 날씨 알려줘"), ("en", "Tell me about Daegu"),
        ("en", "could you check the weather in daegu"), ("en", "Please, tell me the weather in Daegu"),
        ("en", "I'd like to know the weather in Daegu"), ("en", "Let me know if 500,000 won is enough"),
        ("ko", "대구에 대해 알려줘"), ("ko", "대구 날씨 좀 알아봐줘"), ("ko", "대구 날씨 찾아서 알려줘"),
        ("ko", "부산 말고 대구 날씨 알려줘"), ("ko", "50만원이면 충분한지 확인해줘"))


class Told(Asked):
    def test_what_it_names_is_not_read_into_the_plan(self):
        for lang, ask in TOLD:
            with self.subTest(ask=ask):
                self.apart(ask, lang)                                      # req/1 keeps its city and what it found

    def test_its_own_branch_holds_no_trip(self):
        for lang, ask in TOLD[:2]:
            with self.subTest(ask=ask):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                agent.submit(ask)
                self.assertEqual(self.held(agent, "req/2"), {})

    def test_the_trip_skill_reads_nothing_from_it(self):
        for lang, ask in TOLD:
            with self.subTest(ask=ask):
                skill = TripSkill(lang)
                self.assertEqual(skill.interpret(ask, "probe", State(), 0), [])
                self.assertFalse(skill.owns(ask))

    def test_no_city_in_it_either(self):
        self.apart("Tell me a joke")                                       # not asked back what was meant

    def test_cli(self):
        out = self.cli(TRIP, "Tell me the weather in Daegu")
        self.assertIn(cannot("en", "Tell me the weather in Daegu"), out)
        self.assertIn(PLAN, out)
        for wrong in ("Changed", "Dongdaegu", "Daegu trip"):
            self.assertNotIn(wrong, out)


class Checked(Asked):
    def test_a_status_of_something_else_is_not_a_progress_check(self):
        for lang, ask in (("en", "Check the flight status to Busan"), ("en", "check the status of my flight to busan"),
                          ("en", "Tell me the flight status"), ("ko", "부산 항공편 진행 상황 확인해줘"),
                          ("ko", "부산 항공편 진행 상황 알려줘"), ("ko", "부산 항공편 상태 확인해줘")):
            with self.subTest(ask=ask):
                self.apart(ask, lang)

    def test_it_is_judged_a_request_of_its_own(self):
        self.assertEqual(relation("check the flight status to busan"), ("k3", 0.9))

    def test_cli(self):
        out = self.cli(TRIP, "Check the flight status to Busan")
        self.assertIn(cannot("en", "Check the flight status to Busan"), out)
        self.assertNotIn("Now working on", out)


class StillCorrection(Base):
    def test_a_change_of_city_changes_it(self):
        for lang, text in (("en", "Change it to Daegu"), ("ko", "대구로 바꿔줘"), ("ko", "대구로 바꿔서 알려줘"),
                           ("ko", "대구로 해서 다시 알려줘"), ("en", "Change it to Daegu and let me know"),
                           ("en", "Tell me the plan for Daegu"), ("ko", "대구 일정으로 알려줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k2", got.text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                last = agent.run()[-1]
                self.assertTrue(last.text.startswith(KO_DAEGU if lang == "ko" else DAEGU), last.text)

    def test_a_budget_to_keep_is_applied(self):
        for lang, text in (("en", "Keep it under 500,000 won and let me know"), ("ko", "예산을 50만원으로 줄여서 알려줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k1", got.text)
                last = agent.run()[-1]
                self.assertEqual(last.text, KO_CAPPED if lang == "ko" else CAPPED)


class StillProgress(Base):
    def test_to_be_told_about_the_work_reports_it(self):
        for lang, text in (("ko", "진행 상황 알려줘"), ("en", "Tell me the status"), ("en", "Check the status"),
                           ("en", "Let me know the status of the trip"), ("en", "Show me the progress"),
                           ("en", "Tell me how far along you are"), ("ko", "진행 상황 확인해줘"),
                           ("ko", "부산 출장 진행 상황 알려줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                [got] = agent.submit(text)
                self.assertEqual((got.relation, got.text), ("k5", NOW[lang]))
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])

    def test_to_be_told_when_it_is_done_opens_no_request(self):
        for lang, text in (("en", "Tell me when you're done"), ("en", "Let me know once everything is ready"),
                           ("ko", "끝나면 알려줘"), ("ko", "다 되면 알려줘")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                agent.submit(text)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])


class Idle(Base):
    def test_it_is_not_planned_as_a_trip(self):
        for lang, ask in (("ko", "대구 날씨 알려줘"), ("en", "Tell me the weather in Daegu"),
                          ("en", "Check the flight status to Busan"), ("ko", "부산 항공편 상태 확인해줘")):
            with self.subTest(ask=ask):
                agent = self.agent(lang)
                [ack] = agent.submit(ask)
                self.assertIn(ask, ack.text)                               # named by its own words, not as a trip plan
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", cannot(lang, ask)))
                self.assertEqual(self.held(agent, "main"), {})             # no city, no budget, no plan

    def test_to_be_told_the_plan_is_planned(self):
        for lang, text, plan in (("en", "Tell me my Busan trip plan", PLAN), ("ko", "부산 출장 일정 알려줘", KO_PLAN)):
            with self.subTest(text=text):
                agent = self.agent(lang)
                agent.submit(text)
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", plan))

    def test_cli_prints_no_plan(self):
        out = self.cli("대구 날씨 알려줘", lang="ko")
        self.assertIn(cannot("ko", "대구 날씨 알려줘"), out)
        self.assertNotIn("KTX", out)


if __name__ == "__main__":
    unittest.main()
