"""A conflict the merge leaves on main is settled by the user's next reply.

Two trip requests run side by side (Busan, then Daegu as a separate request) and disagree on the city;
the noul judge stays below 0.7, so main keeps `trip.city` and the plan built on it as `conflict` and the
final answer asks which city. A reply that picks one confirms it on a new req/<n> branch, only the claims
built on it are redone, and the branch is merged into main.

    python3 -m unittest tests.test_conflict_choice -q
"""
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, mock
from goa.decision import DecisionModel, LocalDecision
from goa.ontology import CONFIRMED, CONFLICT, DECISION, FINDING, INVALID, Claim, State
from goa.skills import Skill

BUSAN, DAEGU = "Plan my Busan business trip next week", "Plan my Daegu business trip next week"
KO_BUSAN, KO_DAEGU = "다음 주 부산 출장 일정 짜줘", "다음 주 대구 출장 일정 짜줘"
ASKED = "Your requests disagree on the trip city: Busan or Daegu?"
DAEGU_PLAN = "Tue 08:30 KTX (Seoul→Dongdaegu) → Hotel B (2 nights, ₩160,000) → total ₩390,000"
BUSAN_PLAN = "Tue 08:00 KTX (Seoul→Busan) → Hotel C (2 nights, ₩420,000) → total ₩700,000"


class Apart(LocalDecision):
    """Every message sent while a request is open is a separate request, so two trips clash on main."""
    name = "test/apart"

    def _decide(self, state, questions):
        out = super()._decide(state, questions)
        if "relation" in questions and isinstance(state, dict) and state.get("in_progress"):
            out["relation"] = {"choice": "k3", "confidence": 0.95}
        return out


class Unsure(Apart):
    """Picks a value, but not surely enough to act on it."""
    name = "test/unsure"

    def _decide(self, state, questions):
        out = super()._decide(state, questions)
        for q in questions:
            if q.startswith("pick") and out[q]["choice"] != "k1":
                out[q]["confidence"] = 0.5
        return out


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-choice-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def clash(self, lang="en", decision=None, llm="offline"):
        a = Agent(self.dir, llm=llm, lang=lang, decision=decision or Apart())
        for text in ((KO_BUSAN, KO_DAEGU) if lang == "ko" else (BUSAN, DAEGU)):
            a.submit(text)
        answers = a.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertEqual(a.repo.read_state("main").get("trip.city").status, CONFLICT)
        return a, answers[-1]

    def settled(self, a, city):
        main = a.repo.read_state("main")
        self.assertEqual([c.id for c in main if c.status in (CONFLICT, INVALID)], [])
        self.assertEqual((main.get("trip.city").value, main.get("trip.city").status), (city, CONFIRMED))
        self.assertEqual(main.get("trip.city").alternatives, [])
        self.assertEqual(a.open_tasks(), [])
        return main


class Offline(Base):
    def test_a_reply_naming_a_city_confirms_it_and_redoes_the_plan(self):
        for reply, city, plan in (("Daegu", "Daegu", DAEGU_PLAN), ("Busan, please", "Busan", BUSAN_PLAN),
                                  ("not Busan but Daegu", "Daegu", DAEGU_PLAN)):
            with self.subTest(reply=reply):
                shutil.rmtree(self.dir, True)
                a, final = self.clash()
                self.assertIn(ASKED, final.text)
                self.assertEqual(final.text.count("disagree"), 1)  # only the city; the plan shows both values
                [ack] = a.submit(reply)
                self.assertEqual(ack.kind, "interim")
                self.assertIn(f"Going with {city} for the trip city.", ack.text)
                done = a.run()[-1]
                self.assertEqual(done.kind, "final")
                self.assertIn(plan, done.text)
                self.assertNotIn("disagree", done.text)
                main = self.settled(a, city)
                self.assertEqual(main.get("trip.city").from_, done.request)
                merges = a.repo.git("log", "--merges", "--format=%s", "-n", "1", "main")
                self.assertEqual(merges, f"Merge req/{done.request.split('.')[1]}: {city} trip plan")

    def test_korean(self):
        a, final = self.clash("ko")
        self.assertIn("출장지가 두 요청에서 다르게 나왔습니다. 부산과 대구 중 어느 쪽으로 할까요?", final.text)
        [ack] = a.submit("대구로 해줘")
        self.assertIn("출장지는 대구로 정했습니다.", ack.text)
        done = a.run()[-1]
        self.assertIn("화 08:30 KTX(서울→동대구) → 숙소 B(2박 16만원) → 합계 39만원", done.text)
        self.settled(a, "대구")


class HotelSkill(Skill):
    """Picks a hotel, then totals it; the total is built on the hotel only."""
    name = "hotel"
    produces = ("plan.hotel", "plan.total")

    def owns(self, text):
        return "hotel" in text.lower()

    def next_step(self, state, req, at):
        hotel = state.get("plan.hotel")
        if hotel is None or hotel.status == INVALID:
            return [Claim("plan.hotel", DECISION, "Hotel B", req, label="hotel", at=at)]
        total = state.get("plan.total")
        if total is None or total.status in (INVALID, CONFLICT):
            price = {"Hotel B": 100, "Hotel C": 300}.get(str(hotel.value), 0)
            return [Claim("plan.total", DECISION, f"total {price}", req, depends_on=["plan.hotel"],
                          label="total", at=at)]
        return None


class Recompute(Base):
    def test_only_claims_built_on_the_choice_are_redone(self):
        a = Agent(self.dir, lang="en", decision=Apart(), skills=[HotelSkill("en")])
        note = Claim("weather.note", FINDING, "sunny", "req.1", label="weather", at=1)
        main = State([
            Claim("req.1", "Request", "pick a hotel", "req.1", label="hotel", at=1),
            Claim("req.2", "Request", "pick another hotel", "req.2", label="hotel", at=2),
            note,
            Claim("plan.hotel", DECISION, "Hotel C", "req.2", status=CONFLICT, label="hotel", at=3,
                  alternatives=["Hotel B", "Hotel C"]),
            Claim("plan.total", DECISION, "total 300", "req.2", status=CONFLICT, depends_on=["plan.hotel"],
                  label="total", at=4, alternatives=["total 100", "total 300"]),
        ])
        a.repo.commit_state("main", main, "test: two hotels clash", {})
        a = Agent(self.dir, lang="en", decision=Apart(), skills=[HotelSkill("en")])
        [ack] = a.submit("Hotel B")
        self.assertEqual(ack.text, "Going with Hotel B for the hotel. Redoing the total to match.")
        [task] = a.open_tasks()
        opened = a.repo.log(f"{task.base}..refs/heads/{task.branch}", n=10)
        self.assertIn("Invalidates: plan.total\n", opened[0][1] + "\n")
        self.assertIn("Chooses: plan.hotel", opened[0][1])
        done = a.run()[-1]
        commits = a.repo.log(f"{task.base}..refs/heads/{task.branch}", n=10)
        self.assertEqual([body.splitlines()[0] for _, body in commits],
                         ["plan.total: redo (total 100)", "plan.hotel: choose (Hotel B)"])
        merged = a.repo.read_state("main")
        self.assertEqual((merged.get("plan.hotel").value, merged.get("plan.hotel").status), ("Hotel B", CONFIRMED))
        self.assertEqual((merged.get("plan.total").value, merged.get("plan.total").status), ("total 100", CONFIRMED))
        self.assertTrue(merged.get("weather.note").same(note))
        self.assertIn("total 100", done.text)
        self.assertEqual([c.id for c in merged if c.status in (CONFLICT, INVALID)], [])


def _no_network(*a, **k):
    raise AssertionError("network used in mock mode")


class MockOnline(Base):
    def setUp(self):
        super().setUp()
        env = {k: v for k, v in os.environ.items() if k not in mock.FAKE_KEYS and not k.startswith("GOA_")}
        env["GOA_ENV_FILE"] = os.devnull
        for p in (um.patch.dict(os.environ, env, clear=True), um.patch("urllib.request.urlopen", _no_network)):
            p.start()
            self.addCleanup(p.stop)

    def test_the_online_path_settles_the_conflict(self):
        with mock.session() as sim:
            sim.judge = Apart()
            a, final = self.clash(llm="anthropic", decision="typesafe")
            self.assertFalse(a.llm.offline)
            self.assertIn(ASKED, final.text)
            seen = len(sim.calls)
            [ack] = a.submit("Daegu")
            self.assertIn("Going with Daegu for the trip city.", ack.text)
            done = a.run()[-1]
            self.assertIn(DAEGU_PLAN, done.text)
            self.settled(a, "Daegu")
            used = {p for p, _, _ in sim.calls[seen:]}
            self.assertTrue({"typesafe", "anthropic"} <= used, used)


class NotAChoice(Base):
    def test_a_new_request_leaves_the_conflict(self):
        a, _ = self.clash()
        [ack] = a.submit("What time is tomorrow's meeting?")
        self.assertIn("tomorrow's meeting", ack.text.lower())
        done = a.run()[-1]
        self.assertIn("at 2:00 PM", done.text)
        main = a.repo.read_state("main")
        self.assertEqual(main.get("trip.city").status, CONFLICT)
        self.assertNotIn("disagree", done.text)

    def test_an_unsure_pick_asks_again_and_changes_nothing(self):
        a, _ = self.clash(decision=Unsure())
        head, branches = a.repo.rev("main"), a.repo.branches("req/")
        [ask] = a.submit("Daegu")
        self.assertEqual(ask.text, "I'm not sure which value you meant. " + ASKED)
        self.assertEqual((a.repo.rev("main"), a.repo.branches("req/"), a.open_tasks()), (head, branches, []))
        self.assertEqual(a.repo.read_state("main").get("trip.city").status, CONFLICT)


class Reopened(Base):
    def test_a_choice_after_a_restart(self):
        self.clash()
        a = Agent(self.dir, lang="en", decision=Apart())
        a.submit("Daegu")
        done = a.run()[-1]
        self.assertIn(DAEGU_PLAN, done.text)
        self.settled(a, "Daegu")

    def test_a_restart_while_the_choice_is_redone(self):
        a, _ = self.clash()
        a.submit("Busan")
        a.tick()
        b = Agent(self.dir, lang="en", decision=Apart())
        [task] = b.open_tasks()
        self.assertEqual((task.skill.name, task.picked), ("trip", [("trip city", "Busan")]))
        done = b.run()[-1]
        self.assertIn("Going with Busan for the trip city.", done.text)
        self.assertIn(BUSAN_PLAN, done.text)
        self.settled(b, "Busan")


if __name__ == "__main__":
    unittest.main()
