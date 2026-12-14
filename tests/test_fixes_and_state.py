"""Regression tests for ontology/merge edge cases, policy persistence, clarification races,
conflict isolation, provider hardening, CLI state inspection, and TTY color handling."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import typing
import unittest
from pathlib import Path
from unittest import mock as um

from goa import Agent, cli, http, serve
from goa.decision import DecisionModel, LocalDecision, _normalize, make_decision
from goa.llm import Offline, make_llm, parse_json
from goa.ontology import (ASSUMPTION, CONFIRMED, CONFLICT, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID,
                          PROGRESS, Claim, State, merge3)
from goa.respond import Responder
from goa.skills import LLMSkill, Skill

ROOT = Path(__file__).resolve().parent.parent


class PolicyPersistence(unittest.TestCase):
    def test_custom_policy_survives_restart_and_commits(self):
        tmp = tempfile.mkdtemp(prefix="goa-policy-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a = Agent(tmp, lang="en")
        custom = "# custom policy\nrelation_confidence: 0.95\nintent_change: 0.6\n"
        a.repo.policy = custom
        a.repo.commit_state("main", a.repo.read_state("main"), "policy: tighten thresholds", {})

        # Restart and run a full request: the custom policy must remain in git and in effect.
        b = Agent(tmp, lang="en")
        self.assertEqual(b.policy, {"relation_confidence": 0.95, "intent_change": 0.6})
        b.submit("What time is tomorrow's meeting?")
        b.run()
        stored = b.repo.git("show", "main:policy.yaml")
        self.assertIn("relation_confidence: 0.95", stored)
        self.assertIn("intent_change: 0.6", stored)

        # A third restart still reads the custom policy.
        c = Agent(tmp, lang="en")
        self.assertEqual(c.policy, {"relation_confidence": 0.95, "intent_change": 0.6})


class UnsureOnce(DecisionModel):
    """Low confidence on the first follow-up, then delegates to LocalDecision for clarification."""
    name = "test/unsure-once"

    def _decide(self, state, questions):
        if "clarify" in questions:
            return LocalDecision()._decide(state, questions)
        return {"relation": {"choice": "k1", "confidence": 0.5}}


class ClarificationLifecycle(unittest.TestCase):
    def test_open_task_is_not_merged_while_clarification_is_pending(self):
        tmp = tempfile.mkdtemp(prefix="goa-clarify-hold-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a = Agent(tmp, lang="en", decision=UnsureOnce())
        a.submit("Plan my Busan business trip next week")
        for _ in range(4):
            a.tick()  # all 4 trip steps done; only merge remains
        [ask] = a.submit("Oh, keep the budget under 500,000 won")
        self.assertIn("Should I apply this", ask.text)
        self.assertIsNotNone(a.pending)

        # Ticking or running while waiting for clarification must NOT merge req/1 prematurely.
        self.assertEqual(a.tick(), [])
        self.assertEqual(a.run(), [])
        self.assertEqual([t.branch for t in a.open_tasks()], ["req/1"])
        self.assertEqual(a.repo.git("log", "--merges", "--format=%s", "main"), "")

        # Once the user confirms, req.2 applies to req/1 and run() produces the final plan with the budget.
        [applied] = a.submit("yes, apply it")
        self.assertEqual(applied.relation, "k1")
        final = a.run()[-1]
        self.assertEqual(final.kind, "final")
        self.assertIn("within the ₩500,000 budget", final.text)
        self.assertIn("came from your second request", final.text)

    def test_clarify_on_closed_target_opens_new_branch_instead_of_writing_dead_branch(self):
        tmp = tempfile.mkdtemp(prefix="goa-clarify-closed-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a = Agent(tmp, lang="en", decision=UnsureOnce())
        a.submit("Plan my Busan business trip next week")
        a.tick()
        a.submit("What time is tomorrow's meeting?")
        self.assertIsNotNone(a.pending)
        # Simulate target closing externally before clarification arrives.
        a.pending["target"].status = "cancelled"
        [ack] = a.submit("yes, apply it")
        self.assertEqual(ack.relation, "k3")
        self.assertTrue(any(t.branch == "req/2" for t in a.open_tasks()))

    def test_serve_eof_with_pending_clarification_does_not_deadlock(self):
        tmp = tempfile.mkdtemp(prefix="goa-serve-pending-")
        self.addCleanup(shutil.rmtree, tmp, True)
        inp = io.StringIO(
            json.dumps({"type": "submit", "text": "Plan my Busan business trip next week"}) + "\n" +
            json.dumps({"type": "submit", "text": "Remember to bring umbrella"}) + "\n"
        )
        out = io.StringIO()
        code = serve.serve(lambda on_a, on_s: Agent(tmp, lang="en", on_answer=on_a, on_step=on_s), inp=inp, out=out)
        self.assertEqual(code, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        answers = [e for e in events if e["type"] == "answer"]
        self.assertTrue(any("Should I apply this" in a["text"] for a in answers))
        # Must not have prematurely emitted a final answer while clarification was unanswered.
        self.assertFalse(any(a["kind"] == "final" for a in answers))


class ConflictSkill(Skill):
    """Two-step root task and one-step independent task that write competing `plan.hotel` decisions."""
    name = "conflict-demo"
    produces = ("plan.hotel",)

    def owns(self, text):
        return "pick hotel" in text.lower()

    def title(self, text):
        return text

    def next_step(self, state, req, at):
        c = state.get("plan.hotel")
        if c is not None and c.status != INVALID and c.from_ == req:
            return None
        val = "Hotel B" if "beta" in state.get(req).value.lower() else "Hotel C"
        if "beta" in state.get(req).value.lower() and state.get("step.prep") is None:
            return [Claim("step.prep", FINDING, "checked", req, label="prep", at=at)]
        return [Claim("plan.hotel", DECISION, val, req, label="hotel", at=at)]


class AlwaysIndependent(DecisionModel):
    name = "test/indep"

    def _decide(self, state, questions):
        out = {}
        for name, q in questions.items():
            if name == "relation":
                out[name] = {"choice": "k3", "confidence": 0.95}
            elif q["type"] == "noul":
                out[name] = {"noul": 0.3}  # below 0.7 threshold -> unresolved conflict
            else:
                out[name] = {"choice": list(q["criteria"])[0], "confidence": 0.9}
        return out


class UnrelatedSkill(Skill):
    name = "unrelated"
    produces = ("plan.summary",)

    def owns(self, text):
        return "summary" in text.lower()

    def title(self, text):
        return "summary"

    def next_step(self, state, req, at):
        c = state.get("plan.summary")
        if c is not None and c.status != INVALID and c.from_ == req:
            return None
        return [Claim("plan.summary", DECISION, "all good", req, label="summary", at=at)]


class ConflictHandling(unittest.TestCase):
    def test_conflict_is_shown_in_its_own_final_and_does_not_leak_to_later_requests(self):
        tmp = tempfile.mkdtemp(prefix="goa-conflict-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a = Agent(tmp, lang="en", decision=AlwaysIndependent(),
                  skills=[ConflictSkill("en"), UnrelatedSkill("en")])
        # R1 (root, slow) wants Hotel B; R2 (independent, fast) wants Hotel C and merges first.
        a.submit("pick hotel beta")
        a.submit("pick hotel gamma")
        a.tick()  # R1 prep (at=3), R2 Hotel C (at=4)
        a.tick()  # R1 Hotel B (at=5), R2 merges Hotel C
        answers = a.run()
        final = [x for x in answers if x.kind == "final"][-1]
        self.assertIn("Your requests disagree on the hotel:", final.text)
        self.assertEqual(a.repo.read_state("main").get("plan.hotel").status, CONFLICT)

        # Now run a completely unrelated Decision request: the stale `plan.hotel` conflict still on main
        # must NOT leak into the unrelated task's final answer!
        a.submit("write a summary")
        final2 = a.run()[-1]
        self.assertEqual(final2.kind, "final")
        self.assertIn("all good", final2.text)
        self.assertNotIn("disagree on the hotel", final2.text)
        self.assertEqual(a.repo.read_state("main").get("plan.hotel").status, CONFLICT)

    def test_conflict_where_other_branch_had_higher_clock_still_asked_in_root_final(self):
        tmp = tempfile.mkdtemp(prefix="goa-conflict-clock-")
        self.addCleanup(shutil.rmtree, tmp, True)
        a = Agent(tmp, lang="en", decision=AlwaysIndependent(), skills=[ConflictSkill("en")])
        a.submit("pick hotel beta")
        a.tick()
        task = a.tasks[0]
        a.repo.commit_state(task.branch, State([
            Claim("plan.hotel", DECISION, "Hotel B", "req.1", status=CONFIRMED, label="hotel", at=2),
        ]), "plan.hotel: decide (Hotel B)", {"Request": "req.1"})
        merged = State([
            Claim("plan.hotel", DECISION, "Hotel C", "req.2", status=CONFLICT,
                  label="hotel", alternatives=["Hotel B", "Hotel C"], at=99),
        ])
        ans = a._final([task], merged, a.repo.rev("main"))
        self.assertIn("Your requests disagree on the hotel: Hotel B or Hotel C?", ans.text)

    def test_lookup_final_still_reports_conflicts(self):
        text = Responder(Offline(), "en").template({
            "kind": "final", "lookup": True, "plan": [("meeting", "2 PM")],
            "conflicts": [("room", "A", "B")],
        })
        self.assertIn("Here is what I found: meeting 2 PM.", text)
        self.assertIn("Your requests disagree on the room: A or B?", text)


class OntologyEdgeCases(unittest.TestCase):
    def test_progress_on_ours_is_excluded_from_merge(self):
        b = State()
        o = State([Claim("progress.x", PROGRESS, "working", "req.1", at=1)])
        t = State([Claim("plan.a", DECISION, "ok", "req.2", at=2)])
        merged, conflicts = merge3(b, o, t)
        self.assertEqual(conflicts, [])
        self.assertIsNone(merged.get("progress.x"))
        self.assertEqual(merged.get("plan.a").value, "ok")

    def test_cross_type_change_goes_to_judge(self):
        b = State([Claim("x", ASSUMPTION, "v0", "req.1", at=1)])
        o = State([Claim("x", ASSUMPTION, "v1", "req.2", at=2)])
        t = State([Claim("x", CONSTRAINT, "v2", "req.3", at=3)])
        merged, conflicts = merge3(b, o, t, judge=lambda e, l: 0.2)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(merged.get("x").status, CONFLICT)
        self.assertEqual(merged.get("x").alternatives, ["v1", "v2"])

    def test_constraint_stacking_handles_empty_lists_and_max_clock(self):
        b = State()
        o = State([Claim("constraint.tags", CONSTRAINT, [], "req.1", at=5)])
        t = State([Claim("constraint.tags", CONSTRAINT, [], "req.2", at=2)])
        merged, conflicts = merge3(b, o, t)
        self.assertEqual(conflicts, [])
        self.assertEqual(merged.get("constraint.tags").value, [])
        self.assertEqual(merged.get("constraint.tags").at, 5)

    def test_both_invalid_decisions_take_later_without_conflict(self):
        b = State([Claim("plan.x", DECISION, "v0", "req.1", at=1)])
        o = State([Claim("plan.x", DECISION, "v1", "req.2", status=INVALID, at=5)])
        t = State([Claim("plan.x", DECISION, "v2", "req.3", status=INVALID, at=2)])
        merged, conflicts = merge3(b, o, t, judge=lambda e, l: 0.0)
        self.assertEqual(conflicts, [])
        self.assertEqual(merged.get("plan.x").value, "v1")

    def test_type_hints_and_in_progress_status(self):
        hints = typing.get_type_hints(Agent._supplement_facts)
        self.assertIn("noted", hints)
        skill = LLMSkill(Offline(), "en")
        st = State([Claim("plan.hotel", DECISION, "checking", "req.1", status=IN_PROGRESS, label="hotel")])
        self.assertIn("hotel", skill.pending(st))


class DecisionAndProviderHardening(unittest.TestCase):
    def test_clarify_negation_and_separate_replies(self):
        d = LocalDecision()
        q = {"clarify": {"type": "choice", "instructions": "What did the user answer?",
                         "criteria": {"k1": "Apply", "k2": "Separate"}}}
        for separate in ("No, don't apply it", "Don't apply to this one, handle separately",
                         "아니, 반영하지 말고 별도로 해줘", "네, 별도로 처리해 주세요", "따로 해줘"):
            with self.subTest(separate=separate):
                self.assertEqual(d.decide({"new": separate}, q)["clarify"]["choice"], "k2")
        for apply_it in ("yes, apply it", "yeah, merge it", "sure, add it", "응 반영해줘", "여기에 같이 넣어줘"):
            with self.subTest(apply_it=apply_it):
                self.assertEqual(d.decide({"new": apply_it}, q)["clarify"]["choice"], "k1")

    def test_normalize_guards_nan_inf_and_non_dict(self):
        spec_c = {"type": "choice", "criteria": {"k1": "a", "k2": "b"}}
        spec_n = {"type": "noul"}
        self.assertEqual(_normalize(spec_c, {"choice": "k1", "confidence": float("nan")})["confidence"], 0.0)
        self.assertEqual(_normalize(spec_c, {"choice": "k1", "confidence": float("inf")})["confidence"], 0.0)
        self.assertEqual(_normalize(spec_c, "not-a-dict")["confidence"], 0.0)
        self.assertEqual(_normalize(spec_n, {"noul": float("nan")})["noul"], 0.0)
        self.assertEqual(_normalize(spec_n, None)["noul"], 0.0)

    def test_parse_json_handles_fences_and_trailing_braces(self):
        text = 'Here is the result:\n```json\n{"claims": [{"id": "a"}]}\n```\nNote: {id} must be unique.'
        self.assertEqual(parse_json(text), {"claims": [{"id": "a"}]})
        prose = 'Answer: {"k": 1} (see {notes} for details)'
        self.assertEqual(parse_json(prose), {"k": 1})

    def test_provider_error_and_truncation_guards(self):
        orig = http.transport
        self.addCleanup(setattr, http, "transport", orig)
        env = um.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k", "ANTHROPIC_API_KEY": "k", "GEMINI_API_KEY": "k"})
        env.start()
        self.addCleanup(env.stop)

        # OpenRouter HTTP 200 with error payload surfaces cleanly instead of KeyError('choices').
        http.transport = lambda u, h, b, t: {"error": {"message": "upstream overloaded"}}
        with self.assertRaisesRegex(RuntimeError, "upstream overloaded"):
            make_llm("openrouter:demo/model").complete("s", "p")
        with self.assertRaisesRegex(RuntimeError, "upstream overloaded"):
            make_decision("openrouter:demo/model").decide("s", {"r": {"type": "noul", "instructions": "?"}})

        # Anthropic retries on stop_reason == max_tokens with doubled max_tokens.
        calls = []
        replies = [
            {"content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens"},
            {"content": [{"type": "text", "text": "complete"}], "stop_reason": "end_turn"},
        ]

        def anth(u, h, b, t):
            calls.append(b["max_tokens"])
            return replies.pop(0)

        http.transport = anth
        with self.assertLogs("goa.llm", "WARNING"):
            self.assertEqual(make_llm("anthropic").complete("s", "p", None, 200), "complete")
        self.assertEqual(calls, [200, 400])

        # Gemini empty/blocked candidates do not crash with KeyError/IndexError.
        http.transport = lambda u, h, b, t: {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}
        with self.assertRaisesRegex(RuntimeError, "SAFETY"):
            make_llm("gemini").complete("s", "p")
        dec = make_decision("gemini").decide("s", {"r": {"type": "choice", "criteria": {"k1": "a", "k2": "b"}}})
        self.assertEqual(dec["r"]["confidence"], 0.0)


class CLIStateAndLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-state-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "conv")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") or k == "GOA_CONVERSATIONS"}
        self.env.update(GOA_ENV_FILE=os.devnull, PYTHONPATH=str(ROOT), NO_COLOR="1")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "goa", *args], capture_output=True, text=True,
                              env=self.env, cwd=self.tmp, timeout=60)

    def test_log_and_state_on_missing_repo_do_not_create_directory(self):
        missing = os.path.join(self.tmp, "nope")
        for cmd in ("log", "state"):
            res = self.run_cli(cmd, "--repo", missing)
            self.assertEqual(res.returncode, 1)
            self.assertIn("no conversation repository", res.stderr)
            self.assertFalse(os.path.exists(missing))

    def test_state_inspects_main_open_branch_and_sha(self):
        a = Agent(self.repo, lang="en")
        a.submit("Plan my Busan business trip next week")
        a.tick()
        a.tick()
        [sup] = a.submit("Oh, keep the budget under 500,000 won")
        sha = sup.source.split("@")[1]

        # Inspect open branch req/1 as JSON and plain text.
        res = self.run_cli("state", "--repo", self.repo, "--ref", "req/1", "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["branches"]["open"], ["req/1"])
        by_id = {c["id"]: c for c in data["claims"]}
        self.assertEqual(by_id["constraint.budget"]["from"], "req.2")
        self.assertEqual(by_id["hotel.candidates"]["status"], "invalid")

        # Inspect by exact answer provenance SHA.
        res_sha = self.run_cli("state", "--repo", self.repo, "--ref", sha)
        self.assertEqual(res_sha.returncode, 0, res_sha.stderr)
        self.assertIn("constraint.budget", res_sha.stdout)
        self.assertIn("[invalid]", res_sha.stdout)

        # Reject flag injection.
        bad = self.run_cli("state", "--repo", self.repo, "--ref=--all")
        self.assertEqual(bad.returncode, 1)

    def test_serve_state_command(self):
        a = Agent(self.repo, lang="en")
        a.submit("What time is tomorrow's meeting?")
        a.run()
        p = subprocess.run(
            [sys.executable, "-m", "goa", "serve", "--repo", self.repo, "--llm", "offline", "--decision", "local"],
            input=json.dumps({"type": "state", "ref": "main"}) + "\n" +
                  json.dumps({"type": "state", "ref": "--all"}) + "\n" +
                  json.dumps({"type": "quit"}) + "\n",
            capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=60,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        events = [json.loads(l) for l in p.stdout.splitlines() if l.strip()]
        st = next(e for e in events if e["type"] == "state")
        self.assertEqual(st["ref"], "main")
        self.assertTrue(any(c["id"] == "meeting.tomorrow" for c in st["claims"]))
        errs = [e for e in events if e["type"] == "error"]
        self.assertTrue(any("invalid ref" in e["message"] for e in errs))

    def test_tty_color_is_not_cached_at_import_time(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli._c("32", "●"), "●")


if __name__ == "__main__":
    unittest.main()
