"""Offline, a question that names a city or an amount of money is not a request for a plan and not a change to
the plan in progress: it is answered as one that cannot be handled. A question that proposes that city or
amount ("how about Daegu?") and a correction ("not Busan, Daegu") still change the plan, and a request for the
plan is still planned, question or not."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa.agent import Agent
from tests.agent_template import fresh_agent
from goa.ontology import INVALID
from goa.skills import TripSkill

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
KO_TRIP = "다음 주 부산 출장 일정 짜줘"
# said once, with the first plan made of the built-in trains, hotels and prices
SAMPLE = " The trains, hotels and prices are sample data, so check them before you book."
KO_SAMPLE = " 열차 시간과 숙소, 요금은 예시 자료이니 예약 전에 확인해 주세요."
PLAN = "Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel C (2 nights, ₩420,000) → total ₩700,000." + SAMPLE
KO_PLAN = "일정입니다. 화 08:00 KTX(서울→부산) → 숙소 C(2박 42만원) → 합계 70만원." + KO_SAMPLE
DAEGU = "Here is your plan: Tue 08:30 KTX (Seoul→Dongdaegu) → Hotel B (2 nights, ₩160,000) → total ₩390,000."
KO_DAEGU = "일정입니다. 화 08:30 KTX(서울→동대구) → 숙소 B(2박 16만원) → 합계 39만원."
CAPPED = ("Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel A (2 nights, ₩180,000) → total ₩460,000 "
          "(within the ₩500,000 budget). The budget (₩500,000) came from your second request." + SAMPLE)
KO_CAPPED = ("일정입니다. 화 08:00 KTX(서울→부산) → 숙소 A(2박 18만원) → 합계 46만원(예산 50만원 안). "
             "예산 조건은 두 번째 요청에서 반영했습니다." + KO_SAMPLE)
# questions about something else, though each names a city or an amount the plan could hold
ASKS = (("en", "How far is Busan from Seoul?"), ("en", "Is the Busan trip refundable?"),
        ("en", "What is the weather in Daegu?"), ("en", "Is 500,000 won enough?"),
        ("ko", "부산 날씨 어때?"), ("ko", "대구 날씨는 어때?"), ("ko", "50만원이면 충분해?"))
WRONG = ("already", "이미", "Changed", "바꿨", "Noted", "반영", "disagree", "다르게 나왔습니다")


def cannot(lang, text):
    return f"‘{text}’ 요청은 오프라인에서는 처리할 수 없습니다." if lang == "ko" else f"I can't handle “{text}” offline."


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def agent(self, lang="en", *first):
        return fresh_agent(self.dir, lang, *first)     # copied from a template built once per process

    def held(self, agent, ref, prefix=("trip.", "constraint.", "plan.", "hotel.")):
        """What `ref` holds of a trip plan: its city, its budget and the plan itself."""
        return {c.id: c.value for c in agent.repo.read_state(ref) if c.id.startswith(prefix) and c.status != INVALID}

    def cli(self, *messages, lang="en"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.dir, "config"), PYTHONPATH=str(ROOT),
                   NO_COLOR="1")
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--lang", lang, "--repo",
                            os.path.join(self.dir, "conv"), "--llm", "offline", "--decision", "local", *messages],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout


class Idle(Base):
    def test_a_question_that_names_a_city_is_not_planned(self):
        for lang, ask in ASKS:
            with self.subTest(ask=ask):
                agent = self.agent(lang)
                [ack] = agent.submit(ask)
                self.assertIn(ask, ack.text)                               # named by its own words, not as a trip plan
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", cannot(lang, ask)))
                self.assertEqual(self.held(agent, "main"), {})             # no city, no budget, no plan
                self.assertIn(f"Merge req/1: {ask}", agent.repo.git("log", "--format=%s", "main"))

    def test_without_a_question_mark(self):
        agent = self.agent("en")
        agent.submit("how far is busan from seoul")
        got = agent.run()[-1]
        self.assertEqual(got.text, cannot("en", "how far is busan from seoul"))
        self.assertEqual(self.held(agent, "main"), {})

    def test_after_a_finished_trip_the_plan_is_not_passed_off_as_the_answer(self):
        agent = self.agent("en", TRIP)
        agent.run()
        before = self.held(agent, "main")
        agent.submit("How far is Busan from Seoul?")
        got = agent.run()[-1]
        self.assertEqual(got.text, cannot("en", "How far is Busan from Seoul?"))
        self.assertEqual(self.held(agent, "main"), before)                 # the finished plan stays as it was

    def test_cli_prints_no_plan(self):
        out = self.cli("How far is Busan from Seoul?")
        final = next(line for line in out.splitlines() if "Agent (final)" in line)
        self.assertIn(cannot("en", "How far is Busan from Seoul?"), final)
        self.assertNotIn("KTX", out)
        self.assertNotIn("trip plan", out)


class OpenTrip(Base):
    def test_the_question_changes_nothing_and_is_answered_as_unhandled(self):
        for lang, ask in ASKS:
            trip, plan = (KO_TRIP, KO_PLAN) if lang == "ko" else (TRIP, PLAN)
            with self.subTest(ask=ask):
                agent = self.agent(lang, trip)
                before = self.held(agent, "req/1")
                [ack] = agent.submit(ask)
                self.assertEqual(ack.relation, "k3", ack.text)             # not a correction, not a supplement
                self.assertIn(ask, ack.text)
                self.assertEqual(self.held(agent, "req/1"), before)        # the city is Busan, and no budget was set
                self.assertEqual(agent.open_tasks()[0].title, "부산 출장 일정" if lang == "ko" else "Busan trip plan")
                answers = agent.run()
                rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
                self.assertEqual([(a.kind, a.relation) for a in rel_or_final], [("interim", "k3"), ("final", "")])
                still = "부산 출장 일정은 계속 짜고 있습니다." if lang == "ko" else "Still working on the Busan trip plan."
                self.assertEqual(rel_or_final[0].text, f"{cannot(lang, ask)} {still}")
                self.assertEqual(rel_or_final[1].text, plan)               # Busan, no budget, nothing about a change
                for text in (ack.text, *(a.text for a in answers)):
                    for wrong in WRONG:
                        self.assertNotIn(wrong, text)
                self.assertEqual(self.held(agent, "req/2"), {})            # the question planned nothing of its own
                main = agent.repo.read_state("main")
                self.assertEqual((main.get("trip.city").from_, main.get("constraint.budget")), ("req.1", None))

    def test_after_a_restart(self):
        self.agent("en", TRIP, "Is the Busan trip refundable?")
        answers = Agent(self.dir, lang="en").run()
        rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
        self.assertEqual([a.text for a in rel_or_final], [
            cannot("en", "Is the Busan trip refundable?") + " Still working on the Busan trip plan.", PLAN])

    def test_cli_keeps_the_busan_plan(self):
        out = self.cli(TRIP, "Is the Busan trip refundable?")
        self.assertIn(cannot("en", "Is the Busan trip refundable?"), out)
        self.assertIn(PLAN, next(line for line in out.splitlines() if "Agent (final)" in line))
        self.assertNotIn("already Busan", out)


class Proposals(Base):
    def test_a_proposed_or_corrected_city_replaces_the_plan(self):
        said = "Changed the trip city to Daegu. Dropping the KTX, hotel candidates, hotel and total found for Busan " \
               "and redoing them for Daegu."
        ko_said = "출장지를 대구로 바꿨습니다. 부산 기준으로 찾던 KTX, 숙소 후보, 숙소, 합계는 버리고 대구 기준으로 다시 찾고 있습니다."
        cases = [("en", text) for text in ("How about Daegu?", "Can we go to Daegu instead?", "not Busan, Daegu")]
        cases += [("ko", text) for text in ("부산 말고 대구는 어때?", "대구로 바꿀까?", "대구 출장으로 바꿔줘")]
        for lang, text in cases:
            trip, final, interim = (KO_TRIP, KO_DAEGU, ko_said) if lang == "ko" else (TRIP, DAEGU, said)
            with self.subTest(text=text):
                agent = self.agent(lang, trip)
                [got] = agent.submit(text)
                self.assertEqual((got.relation, got.text), ("k2", interim))
                self.assertEqual(agent.open_tasks()[0].title, "대구 출장 일정" if lang == "ko" else "Daegu trip plan")
                last = agent.run()[-1]
                changed = " 출장지는 두 번째 요청에서 대구로 바꿨습니다." if lang == "ko" else \
                    " The trip city was changed to Daegu in your second request."
                self.assertEqual((last.kind, last.text), ("final", final + changed + (KO_SAMPLE if lang == "ko" else SAMPLE)))
                self.assertEqual(agent.repo.read_state("main").get("trip.city").from_, "req.2")

    def test_a_proposed_or_stated_budget_is_applied(self):
        cases = (("en", "Keep the budget under 500,000 won"), ("en", "How about 500,000 won?"),
                 ("ko", "예산은 50만원으로 할까?"))
        for lang, text in cases:
            trip, final = (KO_TRIP, KO_CAPPED) if lang == "ko" else (TRIP, CAPPED)
            with self.subTest(text=text):
                agent = self.agent(lang, trip)
                [got] = agent.submit(text)
                self.assertEqual(got.relation, "k1", got.text)
                self.assertIn("예산 50만원 조건을 반영했습니다." if lang == "ko" else "Noted the budget of ₩500,000.", got.text)
                last = agent.run()[-1]
                self.assertEqual((last.kind, last.text), ("final", final))

    def test_with_nothing_open_a_proposed_city_is_planned(self):
        for lang, text, plan in (("en", "How about Daegu?", DAEGU + SAMPLE), ("ko", "대구는 어때?", KO_DAEGU + KO_SAMPLE)):
            with self.subTest(text=text):
                agent = self.agent(lang)
                agent.submit(text)
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", plan))

    def test_every_wording(self):
        skill = TripSkill("en")
        for text in ("How about Daegu?", "what about daegu", "What about Daegu instead?", "Can we go to Daegu instead?",
                     "Could you change it to Daegu?", "Daegu?", "Or maybe Daegu?", "Not Busan but Daegu?",
                     "What if we go to Daegu?", "Can you make it Daegu?", "How about a Daegu trip instead?",
                     "Can we go to Daegu instead of Busan next week?", "not Busan, Daegu", "Go to Daegu instead",
                     "Actually, not Busan but Daegu", "부산이 아니라 대구야",
                     "부산 말고 대구는 어때?", "대구는 어때?", "대구 어때요?", "대구로 바꿀까?", "대구로 할까?", "대구는?",
                     "대구로 가면 어때?", "대구로 바꿔줄래?", "대구로 바꿔도 돼?", "출장지를 대구로 바꾸면 어때?",
                     "대구 출장은 어때?", "대구 출장으로 바꿔줘"):
            with self.subTest(text=text):
                self.assertTrue(skill.owns(text))
                self.assertEqual([(c.id, c.value) for c in skill.interpret(text, "req.2", None, 1)], [("trip.city", "Daegu")])
        for text in ("How about 500,000 won?", "Can we keep it under 500,000 won?", "Could you cap it at 500,000 won?",
                     "What about a budget of ₩500,000?", "Keep the budget under 500,000 won",
                     "50만원은 어때?", "예산은 50만원으로 할까?", "예산 50만원 이하로 맞춰줄래?", "예산 50만원으로 해줘",
                     "예산은 50만원 이하로 해줘"):
            with self.subTest(text=text):
                self.assertEqual([(c.id, c.value) for c in skill.interpret(text, "req.2", None, 1)],
                                 [("constraint.budget", "₩500,000")])
        # a question that says anything more is about that, not about the plan
        for text in ("How far is Busan from Seoul?", "how far is busan from seoul", "Is the Busan trip refundable?",
                     "What is the weather in Daegu?", "What about the weather in Busan?", "Is 500,000 won enough?",
                     "How much is the KTX to Busan?", "Where is Daegu?", "Which is cheaper, Busan or Daegu?",
                     "How do I go to Daegu?", "Should we go to Busan by plane?", "Can I get the Busan trip refunded?",
                     "부산 날씨 어때?", "대구 날씨는 어때?", "부산까지 얼마나 걸려?", "부산 출장 환불 돼?", "50만원이면 충분해?",
                     "대구로 어떻게 가?", "대구로 가는 기차 몇 시야?", "부산 도로 상황은?", "부산 말고 대구 날씨는 어때?"):
            with self.subTest(text=text):
                self.assertFalse(skill.owns(text))
                self.assertEqual(skill.interpret(text, "req.2", None, 1), [])


class PlanRequests(Base):
    def test_a_request_for_the_plan_that_names_a_city_is_planned(self):
        for lang, ask, plan in (("en", "Can you plan my Busan trip?", PLAN),
                                ("en", "What is my Busan itinerary?", PLAN),
                                ("en", "Could you plan a trip to Daegu next week?", DAEGU + SAMPLE),
                                ("en", "I need to go to Busan next week", PLAN),
                                ("ko", "부산 출장 일정 짜줄래?", KO_PLAN),
                                ("ko", "대구 출장 계획은 어떻게 돼?", KO_DAEGU + KO_SAMPLE)):
            with self.subTest(ask=ask):
                agent = self.agent(lang)
                [ack] = agent.submit(ask)
                self.assertNotIn(ask, ack.text)                            # started as a trip plan, not quoted as unowned
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", plan))

    def test_asked_while_one_is_open_it_is_planned_too(self):
        agent = self.agent("en", "What time is tomorrow's meeting?")
        [ack] = agent.submit("Can you plan my Busan trip?")
        self.assertEqual(ack.relation, "k3", ack.text)
        answers = agent.run()
        rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
        self.assertEqual([(a.kind, a.relation) for a in rel_or_final], [("interim", "k3"), ("final", "")])
        self.assertIn("KTX is Tue 08:00 KTX (Seoul→Busan).", rel_or_final[0].text)
        self.assertIn("total is total ₩700,000.", rel_or_final[0].text)

    def test_cli_plans_the_trip(self):
        out = self.cli("Can you plan my Busan trip?")
        self.assertIn(PLAN, next(line for line in out.splitlines() if "Agent (final)" in line))


if __name__ == "__main__":
    unittest.main()
