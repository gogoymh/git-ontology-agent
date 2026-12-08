"""`tick()` runs model calls outside `Agent.lock`, so `submit()` responds at once during slow work,
and stale in-flight results are discarded when a concurrent message changes or cancels the task."""
import json
import shutil
import tempfile
import threading
import unittest

from goa import Agent
from goa.decision import LocalDecision
from goa.ontology import ASSUMPTION, CONFIRMED, DECISION, Claim
from goa.skills import CalendarSkill, Skill, TripSkill

TRIP = "Plan my Busan business trip next week"


class GatedTripSkill(TripSkill):
    """TripSkill whose `next_step` pauses on a caller-controlled step until released."""

    def __init__(self, lang: str = "en", gate_step: int = 1):
        super().__init__(lang)
        self.gate_step = gate_step
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def next_step(self, state, req, at):
        self.calls += 1
        if self.calls == self.gate_step:
            self.entered.set()
            assert self.release.wait(5.0), "test timed out waiting to release next_step"
        return super().next_step(state, req, at)


class GatedNoulDecision(LocalDecision):
    """DecisionModel that pauses on the first `noul` (merge conflict) question until released."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self._gated = False

    def _decide(self, state, questions):
        if not self._gated and any(q.get("type") == "noul" for q in questions.values()):
            self._gated = True
            self.entered.set()
            assert self.release.wait(5.0), "test timed out waiting to release merge3 decision"
        return super()._decide(state, questions)


class ConflictSkill(Skill):
    """Produces one Assumption claim `topic.choice` with the message text, to trigger a 3-way merge conflict."""
    name = "conflict"
    produces = ("topic.choice",)

    def __init__(self, lang: str = "en"):
        super().__init__(lang)

    def owns(self, text: str) -> bool:
        return "pick" in text.lower()

    def title(self, text: str) -> str:
        return text[:30]

    def next_step(self, state, req, at):
        c = state.get("topic.choice")
        if c is not None and c.from_ == req:
            return None
        req_claim = state.get(req)
        val = req_claim.value if req_claim else req
        return [Claim("topic.choice", ASSUMPTION, val, req, CONFIRMED, [], "choice", at)]


class GatedAnswerLLM:
    """Online LLM that pauses when writing a final answer (`schema is None`) until released."""
    name = "gated"
    offline = False

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.answer_calls = 0

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        if schema is None:
            self.answer_calls += 1
            if '"kind": "final"' in prompt:
                self.entered.set()
                assert self.release.wait(5.0), "test timed out waiting to release final answer"
                return "Final LLM answer."
            return "Interim LLM answer."
        if "Return only the Constraint" in prompt:
            return json.dumps({"claims": []})
        return json.dumps({"done": True, "remaining": [], "claims": [
            {"id": "result.item", "type": DECISION, "value": "done", "label": "result", "depends_on": []}]})

    def json(self, system, prompt, schema, max_tokens=1024):
        return json.loads(self.complete(system, prompt, schema, max_tokens))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-concurrent-")
        self.addCleanup(shutil.rmtree, self.dir, True)


class ConcurrentSubmit(Base):
    def test_submit_responds_during_slow_next_step(self):
        skill = GatedTripSkill("en", gate_step=1)
        agent = Agent(self.dir, lang="en", skills=[skill, CalendarSkill("en")])
        agent.submit(TRIP)

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(skill.entered.wait(2.0), "tick() did not enter next_step")

        # next_step is still blocked: submit() must NOT block on agent.lock
        [prog] = agent.submit("How far along are you?")
        self.assertEqual((prog.kind, prog.relation), ("interim", "k5"))
        [indep] = agent.submit("By the way, what time is tomorrow's meeting?")
        self.assertEqual((indep.kind, indep.relation), ("interim", "k3"))
        self.assertTrue(worker.is_alive(), "worker should still be waiting inside next_step")

        skill.release.set()
        worker.join(timeout=5.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

        answers = agent.run()
        self.assertTrue(any(a.kind == "interim" and a.relation == "k3" and "2:00 PM" in a.text for a in answers))
        self.assertEqual(answers[-1].kind, "final")

    def test_submit_responds_during_slow_merge_and_answer(self):
        # Part 1: submit() runs immediately while tick() is blocked in merge3's decision model (_intent_changed)
        decision = GatedNoulDecision()
        agent = Agent(self.dir, lang="en", decision=decision, skills=[ConflictSkill("en"), CalendarSkill("en")])
        agent.submit("pick alpha")
        agent.submit("By the way, what is pick beta?")  # independent branch from same base
        # Step both branches so each has its own conflicting topic.choice, then merge req/1 first
        agent.tick()  # both req/1 and req/2 produce topic.choice
        # Merge req/1 alone (no conflict with main yet), then req/2 will conflict with main in merge3
        t1, t2 = agent.open_tasks()
        agent._merge(t1)
        self.assertEqual(t1.status, "merged")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(decision.entered.wait(2.0), "tick() did not enter merge3 decision")

        [prog] = agent.submit("How far along are you?")
        self.assertEqual((prog.kind, prog.relation), ("interim", "k5"))
        self.assertTrue(worker.is_alive(), "worker should still be blocked in merge3")

        decision.release.set()
        worker.join(timeout=5.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(t2.status, "merged")

        # Part 2: submit() runs immediately while tick() is blocked in responder.write() for a final answer
        d2 = tempfile.mkdtemp(prefix="goa-concurrent-ans-")
        self.addCleanup(shutil.rmtree, d2, True)
        llm = GatedAnswerLLM()
        agent2 = Agent(d2, llm=llm, decision="local", lang="en")
        agent2.submit("Write a short summary")
        agent2.tick()  # produces result.item + progress.done

        errors2 = []
        worker2 = threading.Thread(target=lambda: _capture(agent2.tick, errors2), daemon=True)
        worker2.start()
        self.assertTrue(llm.entered.wait(2.0), "tick() did not enter responder.write for final answer")

        [ack] = agent2.submit("Plan my next task")
        self.assertEqual(ack.kind, "interim")
        self.assertTrue(worker2.is_alive(), "worker2 should still be blocked in responder.write")

        llm.release.set()
        worker2.join(timeout=5.0)
        self.assertFalse(worker2.is_alive())
        self.assertEqual(errors2, [])
        self.assertTrue(any(a.kind == "final" and a.text == "Final LLM answer." for a in agent2.answers))


class StaleCommitSafety(Base):
    def test_k2_correction_mid_step_discards_stale_claims(self):
        skill = GatedTripSkill("en", gate_step=1)
        agent = Agent(self.dir, lang="en", skills=[skill])
        agent.submit(TRIP)

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(skill.entered.wait(2.0))

        # Correct city to Daegu while next_step is computing Busan's plan.train
        [corr] = agent.submit("Change it to Daegu instead")
        self.assertEqual((corr.kind, corr.relation), ("interim", "k2"))

        skill.release.set()
        worker.join(timeout=5.0)
        self.assertEqual(errors, [])

        # Stale Busan plan.train must NOT have been committed
        state = agent.repo.read_state("req/1")
        self.assertEqual(state.get("trip.city").value, "Daegu")
        self.assertIsNone(state.get("plan.train"))

        answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertIn("Dongdaegu", answers[-1].text)
        self.assertNotIn("Seoul→Busan", answers[-1].text)

    def test_k1_supplement_mid_step_discards_stale_claims(self):
        # Gate step 2: hotel.candidates (computed before budget arrives)
        skill = GatedTripSkill("en", gate_step=2)
        agent = Agent(self.dir, lang="en", skills=[skill])
        agent.submit(TRIP)
        agent.tick()  # step 1: plan.train

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(skill.entered.wait(2.0))

        # Add budget constraint while hotel.candidates is being computed without it
        [supp] = agent.submit("Oh, keep the budget under 500,000 won")
        self.assertEqual((supp.kind, supp.relation), ("interim", "k1"))

        skill.release.set()
        worker.join(timeout=5.0)
        self.assertEqual(errors, [])

        # Stale unconstrained hotel.candidates must NOT have been committed
        state = agent.repo.read_state("req/1")
        self.assertIsNotNone(state.get("constraint.budget"))
        self.assertIsNone(state.get("hotel.candidates"))

        answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertIn("within the ₩500,000 budget", answers[-1].text)

    def test_k4_cancel_mid_step_discards_result(self):
        skill = GatedTripSkill("en", gate_step=1)
        agent = Agent(self.dir, lang="en", skills=[skill])
        agent.submit(TRIP)

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(skill.entered.wait(2.0))

        [cancelled] = agent.submit("The trip got cancelled, you can stop")
        self.assertEqual((cancelled.kind, cancelled.relation), ("interim", "k4"))
        closed_sha = agent.repo.rev("cancelled/req/1")
        self.assertIsNotNone(closed_sha)

        skill.release.set()
        worker.join(timeout=5.0)
        self.assertEqual(errors, [])

        # req/1 must stay closed and cancelled/req/1 untouched
        self.assertIsNone(agent.repo.rev("req/1"))
        self.assertEqual(agent.repo.rev("cancelled/req/1"), closed_sha)
        self.assertEqual(agent.open_tasks(), [])

    def test_clear_mid_step_discards_result(self):
        skill = GatedTripSkill("en", gate_step=1)
        agent = Agent(self.dir, lang="en", skills=[skill])
        agent.submit(TRIP)

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(skill.entered.wait(2.0))

        agent.clear()

        skill.release.set()
        worker.join(timeout=5.0)
        self.assertEqual(errors, [])

        # Cleared conversation must stay completely empty
        self.assertIsNone(agent.repo.rev("req/1"))
        self.assertEqual(agent.tasks, [])
        self.assertEqual(agent.answers, [])

    def test_k4_cancel_mid_merge_discards_merge(self):
        decision = GatedNoulDecision()
        agent = Agent(self.dir, lang="en", decision=decision, skills=[ConflictSkill("en")])
        agent.submit("pick alpha")
        agent.submit("By the way, what is pick beta?")
        agent.tick()
        t1, t2 = agent.open_tasks()
        agent._merge(t1)
        main_before = agent.repo.rev("main")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        self.assertTrue(decision.entered.wait(2.0))

        # Cancel req/2 while merge3 is running its conflict decision
        [cancelled] = agent.submit("Stop it, cancel")
        self.assertEqual((cancelled.kind, cancelled.relation), ("interim", "k4"))
        self.assertEqual(t2.status, "cancelled")

        decision.release.set()
        worker.join(timeout=5.0)
        self.assertEqual(errors, [])

        # req/2 must NOT have been merged into main
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertIsNone(agent.repo.rev("req/2"))
        self.assertIsNotNone(agent.repo.rev("cancelled/req/2"))


def _capture(fn, errors):
    try:
        fn()
    except BaseException as e:
        errors.append(e)


if __name__ == "__main__":
    unittest.main()
