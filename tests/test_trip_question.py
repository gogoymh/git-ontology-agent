"""Offline, a question about a trip that its plan does not answer is not planned once more: it is answered as
one that cannot be handled. And two requests that reach the same value are no conflict: the merge takes it as
it is, and each request's answer still shows it."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa.agent import Agent
from tests.agent_template import fresh_agent
from goa.ontology import ASSUMPTION, CONFIRMED, CONFLICT, DECISION, INVALID, Claim, State, merge3
from goa.skills import TripSkill
from tests.test_city_question import KO_SAMPLE, SAMPLE

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
KO_TRIP = "다음 주 부산 출장 일정 짜줘"
PLAN = "Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel C (2 nights, ₩420,000) → total ₩700,000." + SAMPLE
KO_PLAN = "일정입니다. 화 08:00 KTX(서울→부산) → 숙소 C(2박 42만원) → 합계 70만원." + KO_SAMPLE
CALENDAR = " This comes from a sample calendar: tell me the real time and I will use that."
AGAIN = "Can you draft a travel itinerary too?"
KO_AGAIN = "여행 일정도 짜줄래?"
ASKS = (("en", TRIP, "Is the trip refundable?", PLAN),
        ("en", TRIP, "How do I cancel the trip?", PLAN),
        ("ko", KO_TRIP, "출장 환불 돼?", KO_PLAN),
        ("ko", KO_TRIP, "출장 취소하려면 어떻게 해?", KO_PLAN))
WRONG = ("disagree", "다르게 나왔습니다", "Here is your plan: .", "일정입니다. .", "Here is the result: .", "결과입니다. .")


def cannot(lang, text):
    return f"‘{text}’ 요청은 오프라인에서는 처리할 수 없습니다." if lang == "ko" else f"I can't handle “{text}” offline."


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def agent(self, lang="en", *first):
        return fresh_agent(self.dir, lang, *first)     # copied from a template built once per process

    def clean(self, *texts):
        for text in texts:
            for wrong in WRONG:
                self.assertNotIn(wrong, text)

    def planned(self, agent, ref):
        """Ids of the plan claims `ref` holds."""
        return sorted(c.id for c in agent.repo.read_state(ref) if c.id.startswith(("plan.", "hotel.")))

    def unsettled(self, agent):
        """Nothing on main is left for the user to choose, and no merge recorded a conflict."""
        self.assertEqual([c.id for c in agent.repo.read_state("main") if c.status == CONFLICT], [])
        self.assertNotIn("Conflicts:", agent.repo.git("log", "--merges", "--format=%B", "main"))


class OpenTrip(Base):
    def test_the_question_is_not_planned_and_the_final_answer_asks_nothing(self):
        for lang, trip, ask, plan in ASKS:
            with self.subTest(ask=ask):
                agent = self.agent(lang, trip)
                [ack] = agent.submit(ask)
                self.assertEqual(ack.relation, "k3", ack.text)
                self.assertIn(ask, ack.text)                               # named by its own words, not as a trip plan
                answers = agent.run()
                rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
                self.assertEqual([(a.kind, a.relation) for a in rel_or_final], [("interim", "k3"), ("final", "")])
                still = "부산 출장 일정은 계속 짜고 있습니다." if lang == "ko" else "Still working on the Busan trip plan."
                self.assertEqual(rel_or_final[0].text, f"{cannot(lang, ask)} {still}")
                self.assertEqual(rel_or_final[1].text, plan)
                self.clean(ack.text, *(a.text for a in answers))
                self.assertEqual(self.planned(agent, "req/2"), [])         # the trip was planned once, on req/1
                self.assertEqual(len(self.planned(agent, "req/1")), 4)
                self.unsettled(agent)

    def test_after_a_restart(self):
        self.agent("en", TRIP, "Is the trip refundable?")
        answers = Agent(self.dir, lang="en").run()
        rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
        self.assertEqual([a.text for a in rel_or_final], [
            cannot("en", "Is the trip refundable?") + " Still working on the Busan trip plan.", PLAN])

    def test_cli_prints_the_plan_once(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.dir, "config"), PYTHONPATH=str(ROOT),
                   NO_COLOR="1")
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--lang", "en", "--repo",
                            os.path.join(self.dir, "conv"), "--llm", "offline", "--decision", "local",
                            TRIP, "Is the trip refundable?"],
                           capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(cannot("en", "Is the trip refundable?"), p.stdout)
        final = next(line for line in p.stdout.splitlines() if "Agent (final)" in line)
        self.assertIn(PLAN, final)
        self.clean(p.stdout)


class Idle(Base):
    def test_a_question_about_a_trip_is_not_planned(self):
        for lang, ask in (("en", "How do I cancel the trip?"), ("en", "is the trip refundable"), ("ko", "출장 환불 돼?")):
            with self.subTest(ask=ask):
                agent = self.agent(lang)
                [ack] = agent.submit(ask)
                self.assertIn(ask, ack.text)
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", cannot(lang, ask)))
                self.assertEqual(self.planned(agent, "main"), [])
                self.assertIn(f"Merge req/1: {ask}", agent.repo.git("log", "--format=%s", "main"))

    def test_after_a_finished_trip_the_plan_is_not_passed_off_as_the_answer(self):
        agent = self.agent("en", TRIP)
        agent.run()
        agent.submit("Is the trip refundable?")
        got = agent.run()[-1]
        self.assertEqual(got.text, cannot("en", "Is the trip refundable?"))

    def test_a_request_for_the_plan_is_still_planned(self):
        for lang, ask, plan in (("en", "Can you plan my business trip next week?", PLAN),
                                ("ko", "출장 일정 짜줄래?", KO_PLAN)):
            with self.subTest(ask=ask):
                agent = self.agent(lang)
                agent.submit(ask)
                got = agent.run()[-1]
                self.assertEqual((got.kind, got.text), ("final", plan))

    def test_every_wording(self):
        skill = TripSkill("en")
        for text in ("Is the trip refundable?", "How do I cancel the trip?", "Should I cancel the trip?",
                     "is the trip refundable", "Does travel insurance cover delays?", "When does my travel card expire",
                     "Do I need a visa for the trip?", "Can I get the trip refunded?", "Is the plane trip refundable?",
                     "출장 진짜 환불 돼?", "출장 환불 돼?",
                     "출장 취소하려면 어떻게 해?", "출장 취소하면 어떻게 돼?", "출장비 정산은 언제 해", "여행자 보험 들어야 해?"):
            with self.subTest(text=text):
                self.assertFalse(skill.owns(text))
        for text in (TRIP, KO_TRIP, AGAIN, KO_AGAIN, "Plan trip", "Can you plan my business trip next week?",
                     "What is my travel itinerary?", "I need to travel next week", "출장 일정 짜줄래?",
                     "출장 계획은 어떻게 돼?", "출장 좀 짜줄래?", "Are you planning my trip?", "출장 가야 해",
                     # a message that proposes or corrects the city is the planner's as before
                     "How about Daegu?", "부산 말고 대구는 어때?", "not Busan, Daegu", "대구 출장으로 바꿔줘"):
            with self.subTest(text=text):
                self.assertTrue(skill.owns(text))

    def test_a_question_that_names_the_city_changes_the_open_trip_as_before(self):
        agent = self.agent("en", TRIP)
        [got] = agent.submit("How about Daegu?")
        self.assertEqual(got.relation, "k2", got.text)
        self.assertEqual(agent.open_tasks()[0].title, "Daegu trip plan")


class SamePlan(Base):
    def test_the_plan_is_shown_once_and_nothing_is_asked(self):
        for lang, trip, again, plan, ktx in (("en", TRIP, AGAIN, PLAN, "KTX is Tue 08:00 KTX (Seoul→Busan)."),
                                             ("ko", KO_TRIP, KO_AGAIN, KO_PLAN, "KTX는 화 08:00 KTX(서울→부산)입니다.")):
            with self.subTest(lang=lang):
                agent = self.agent(lang, trip)
                [ack] = agent.submit(again)
                self.assertEqual(ack.relation, "k3", ack.text)
                answers = agent.run()
                rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
                self.assertEqual([(a.kind, a.relation) for a in rel_or_final], [("interim", "k3"), ("final", "")])
                self.assertEqual(len(self.planned(agent, "req/2")), 4)     # the second request did plan the trip too
                sample = KO_SAMPLE if lang == "ko" else SAMPLE             # said with the first of the two, and once
                self.assertTrue(rel_or_final[0].text.endswith(sample), rel_or_final[0].text)
                self.assertEqual(rel_or_final[1].text + sample, plan)      # KTX, hotel and total, each once
                # what the second request decided is its answer, though main holds it from the first
                self.assertIn(ktx, rel_or_final[0].text)
                self.clean(*(a.text for a in answers))
                self.unsettled(agent)
                main = agent.repo.read_state("main")
                self.assertEqual([(main.get(i).from_, main.get(i).status) for i in ("plan.train", "plan.hotel", "plan.total")],
                                 [("req.1", CONFIRMED)] * 3)

    def test_values_that_differ_are_still_asked(self):
        agent = self.agent("en", TRIP, AGAIN, "R1: Keep the budget under 500,000 won")   # the budget goes to req/1 only
        final = agent.run()[-1].text
        self.assertIn("Your requests disagree on the hotel: Hotel A (2 nights, ₩180,000) or Hotel C (2 nights, ₩420,000)?",
                      final)
        # the plan shows both values where the requests disagree; only the hotel is asked, the total follows it
        self.assertIn("Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel A (2 nights, ₩180,000) / Hotel C (2 nights, "
                      "₩420,000) → total ₩460,000 (within the ₩500,000 budget) / total ₩700,000.", final)
        self.assertNotIn("disagree on the KTX", final)
        self.assertNotIn("disagree on the total", final)
        self.assertIn("Conflicts: 2 (2 unresolved)", agent.repo.git("log", "--merges", "--format=%B", "main"))

    def test_a_lookup_asked_twice_is_answered_twice(self):
        agent = self.agent("en", "What time is tomorrow's meeting?", "When is the meeting again?")
        answers = agent.run()
        rel_or_final = [a for a in answers if a.relation == "k3" or a.kind == "final"]
        self.assertEqual([a.text for a in rel_or_final], ["Tomorrow's meeting is at 2:00 PM." + CALENDAR,
                                                          "Here is what I found: Tomorrow's meeting at 2:00 PM."])


def sides(typ, ours, theirs, **theirs_kw):
    """Main and a request branch that each changed x.v after the base, as two requests."""
    return (State(), State([Claim("x.v", typ, ours, "req.1", at=2)]),
            State([Claim("x.v", typ, theirs, "req.2", at=5, **theirs_kw)]))


def never(earlier, later):
    raise AssertionError(f"the judge was asked about {earlier.value!r} and {later.value!r}")


class Merge(unittest.TestCase):
    def test_a_decision_two_requests_agree_on_is_taken_as_it_is(self):
        merged, conflicts = merge3(*sides(DECISION, "Tue 08:00 KTX", "Tue 08:00 KTX"), judge=never)
        got = merged.get("x.v")
        self.assertEqual(conflicts, [])
        self.assertEqual((got.value, got.status, got.from_, got.alternatives), ("Tue 08:00 KTX", CONFIRMED, "req.1", []))

    def test_an_assumption_two_requests_agree_on_is_taken_as_it_is(self):
        merged, conflicts = merge3(*sides(ASSUMPTION, "Busan", "Busan"), judge=never)
        self.assertEqual((conflicts, merged.get("x.v").status, merged.get("x.v").value), ([], CONFIRMED, "Busan"))

    def test_a_decision_they_differ_on_is_still_a_conflict(self):
        asked = []
        merged, conflicts = merge3(*sides(DECISION, "Hotel A", "Hotel C"),
                                   judge=lambda earlier, later: asked.append((earlier.value, later.value)) or 0.3)
        got = merged.get("x.v")
        self.assertEqual(asked, [("Hotel A", "Hotel C")])
        self.assertEqual((got.status, got.alternatives, len(conflicts), conflicts[0].resolved),
                         (CONFLICT, ["Hotel A", "Hotel C"], 1, ""))

    def test_a_redone_decision_still_replaces_the_invalid_one(self):
        merged, conflicts = merge3(*sides(DECISION, "Hotel C", "Hotel C", status=INVALID), judge=never)
        self.assertEqual((conflicts, merged.get("x.v").status, merged.get("x.v").from_), ([], CONFIRMED, "req.1"))


if __name__ == "__main__":
    unittest.main()
