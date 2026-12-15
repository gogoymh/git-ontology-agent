"""LLM-authored interim answers (with template fallback only when offline/failing/timed out) and deduplicated step updates."""
import json
import shutil
import tempfile
import threading
import unittest

from goa import Agent
from goa.llm import Offline
from goa.ontology import CONFIRMED, DECISION, FINDING, Claim
from goa.respond import Responder
from goa.skills import Skill


class _RecordingLLM:
    name, offline = "recording", False

    def __init__(self):
        self.calls = 0
        self.prompts = []  # list of (system, facts_dict) for prose calls (schema is None)

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        self.calls += 1
        if schema is None:
            facts = json.loads(prompt)
            self.prompts.append((system, facts))
            kind = facts.get("kind", "unknown")
            title = facts.get("title") or facts.get("started") or ""
            return f"LLM[{kind}#{len(self.prompts)}]: {title}".strip()
        if "Return only the Constraint" in prompt:
            return json.dumps({"claims": []})
        return json.dumps({"done": True, "remaining": [], "claims": []})

    def json(self, system, prompt, schema, max_tokens=1024):
        return json.loads(self.complete(system, prompt, schema, max_tokens))


class _FailingLLM:
    name, offline = "failing", False

    def __init__(self, mode: str = "raise"):
        self.mode = mode  # "raise" | "empty" | "slow"
        self.calls = 0
        self.release = threading.Event()

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        self.calls += 1
        if schema is None:
            if self.mode == "raise":
                raise RuntimeError("provider unavailable")
            if self.mode == "empty":
                return "   \n  "
            if self.mode == "slow":
                self.release.wait(2.0)
                return "too late"
        if "Return only the Constraint" in prompt:
            return json.dumps({"claims": []})
        return json.dumps({"done": True, "remaining": [], "claims": []})

    def json(self, system, prompt, schema, max_tokens=1024):
        return json.loads(self.complete(system, prompt, schema, max_tokens))


class _StepProgressSkill(Skill):
    """Emits new Finding/Decision claims and intentional duplicates across ticks."""
    name = "step_progress"
    produces = ("f1", "d1")

    def __init__(self, lang: str = "en"):
        super().__init__(lang)
        self.step_no = 0

    def owns(self, text: str) -> bool:
        return True

    def title(self, text: str) -> str:
        return text

    def next_step(self, state, req, at):
        self.step_no += 1
        cause_label = "원인" if self.lang == "ko" else "root cause"
        fix_label = "수정안" if self.lang == "ko" else "fix"
        if self.step_no == 1:
            return [Claim("f1", FINDING, "template repeats fixed text", req, CONFIRMED, label=cause_label, at=at)]
        if self.step_no == 2:
            # Exact same claim id and value: must not emit a duplicate interim.
            return [Claim("f1", FINDING, "template repeats fixed text", req, CONFIRMED, label=cause_label, at=at)]
        if self.step_no == 3:
            # Different claim id but identical label & value -> identical rendered text (offline): must be suppressed.
            return [Claim("f1_dup", FINDING, "template repeats fixed text", req, CONFIRMED, label=cause_label, at=at)]
        if self.step_no == 4:
            return [Claim("d1", DECISION, "build start answer from facts", req, CONFIRMED, label=fix_label, at=at)]
        return None

    def pending(self, state):
        if state.get("f1") is None:
            return ["원인" if self.lang == "ko" else "root cause"]
        if state.get("d1") is None:
            return ["수정안" if self.lang == "ko" else "fix"]
        return []


class InterimDynamicTest(unittest.TestCase):
    def setUp(self):
        self.dirs = []

    def tearDown(self):
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    def _tmp(self) -> str:
        d = tempfile.mkdtemp(prefix="goa-interim-")
        self.dirs.append(d)
        return d

    def test_online_llm_writes_start_and_step_interims(self):
        for lang, msg in (
            ("ko", "goa/respond.py 중간 답변 버그 고쳐줘"),
            ("en", "Fix the interim bug in goa/respond.py"),
        ):
            llm = _RecordingLLM()
            skill = _StepProgressSkill(lang)
            a = Agent(self._tmp(), llm=llm, lang=lang, skills=[skill])
            [start_ack] = a.submit(msg)
            self.assertEqual(start_ack.kind, "interim")
            self.assertTrue(start_ack.text.startswith("LLM[start#1]:"), start_ack.text)

            start_system, start_facts = llm.prompts[0]
            self.assertEqual(start_facts["kind"], "start")
            self.assertEqual(start_facts["title"], msg)
            self.assertEqual(start_facts["started"], msg)
            self.assertEqual(start_facts.get("targets"), ["goa/respond.py"])
            self.assertEqual(start_facts.get("intent"), "fix")
            self.assertNotIn("variant", start_facts)
            self.assertIn("previous_interim", start_system)

            step1 = a.tick()
            self.assertEqual(len(step1), 1)
            self.assertEqual(step1[0].kind, "interim")
            self.assertTrue(step1[0].text.startswith("LLM[step#2]:"), step1[0].text)

            _, step_facts = llm.prompts[1]
            self.assertEqual(step_facts["kind"], "step")
            self.assertEqual(step_facts["title"], msg)
            self.assertEqual(step_facts.get("previous_interim"), start_ack.text)
            self.assertTrue(step_facts.get("findings"))

            # Finish task and submit a second request; previous_interim must carry the prior start text.
            a.run()
            [start_ack2] = a.submit("goa/agent.py 버그 고쳐줘" if lang == "ko" else "Fix the bug in goa/agent.py")
            self.assertEqual(start_ack2.kind, "interim")
            self.assertTrue(start_ack2.text.startswith("LLM[start#"), start_ack2.text)
            self.assertNotEqual(start_ack2.text, start_ack.text)
            _, start_facts2 = llm.prompts[-1]
            self.assertEqual(start_facts2["kind"], "start")
            self.assertEqual(start_facts2.get("previous_interim"), start_ack.text)

    def test_online_llm_writes_idle_failed_stopped_incomplete_and_keeps_explicit_cancel_instant(self):
        for lang in ("ko", "en"):
            llm = _RecordingLLM()
            r = Responder(llm, lang)

            for facts in (
                {"kind": "idle", "asked": "progress"},
                {"kind": "failed", "started": "deploy", "reason": "network error"},
                {"kind": "stopped_incomplete", "title": "deploy", "outcome": "stalled", "reason": "no progress", "remaining": ["tests"]},
            ):
                out = r.write(facts)
                self.assertTrue(out.startswith(f"LLM[{facts['kind']}#"), f"{lang} {facts['kind']}: {out}")

            calls_before_cancel = llm.calls
            cancel_facts = {"kind": "cancel", "instant": True, "stopped": "deploy", "kept": []}
            cancel_out = r.write(cancel_facts)
            self.assertEqual(llm.calls, calls_before_cancel)
            self.assertEqual(cancel_out, r.template(cancel_facts))

    def test_template_fallback_only_when_offline_or_llm_fails_or_empty_or_timeout(self):
        start_facts = {"kind": "start", "title": "Busan trip plan", "started": "Busan trip plan", "first_step": "KTX timetable", "intent": "plan"}
        step_facts = {"kind": "step", "title": "Busan trip plan", "decisions": [("KTX", "08:00")], "findings": [], "working_on": ["hotel"]}

        for lang in ("ko", "en"):
            offline_r = Responder(Offline(), lang)
            self.assertEqual(offline_r.write(start_facts), offline_r.template({**start_facts, "variant": 0}))
            self.assertEqual(offline_r.write(step_facts), offline_r.template(step_facts))

            for mode in ("raise", "empty"):
                failing = _FailingLLM(mode)
                r = Responder(failing, lang)
                self.assertEqual(r.write(start_facts), r.template({**start_facts, "variant": 0}))
                self.assertEqual(r.write(step_facts), r.template(step_facts))
                self.assertEqual(failing.calls, 2)

            slow = _FailingLLM("slow")
            try:
                r_slow = Responder(slow, lang, interim_timeout=0.05)
                self.assertEqual(r_slow.write(start_facts), r_slow.template({**start_facts, "variant": 0}))
                self.assertEqual(r_slow.write(step_facts), r_slow.template(step_facts))
                self.assertEqual(slow.calls, 2)
            finally:
                slow.release.set()

    def test_interim_distinct_first_answers_across_requests(self):
        ko_requests = [
            "다음 주 부산 출장 일정 짜줘",
            "다음 주 부산 출장 일정 예산 50만원으로 짜줘",
            "내일 회의 몇 시야?",
            "goa/respond.py에서 중간 답변 버그 고쳐줘",
            "README.md 구조 요약해줘",
            "새 튜토리얼 초안 작성해줘",
        ]
        en_requests = [
            "Plan my Busan business trip next week",
            "Plan my Busan business trip under 500,000 won",
            "What time is tomorrow's meeting?",
            "Fix the interim bug in goa/respond.py",
            "Summarize README.md",
            "Write a tutorial about git branches",
        ]
        for lang, reqs in (("ko", ko_requests), ("en", en_requests)):
            texts = []
            for msg in reqs:
                a = Agent(self._tmp(), lang=lang)
                [ack] = a.submit(msg)
                self.assertEqual(ack.kind, "interim")
                self.assertNotIn("진행되는 대로 알려 드릴게요", ack.text)
                self.assertNotIn("작업을 시작했습니다", ack.text)
                self.assertNotIn("I'll keep you posted", ack.text)
                self.assertNotIn("—", ack.text)
                texts.append(ack.text)
            self.assertEqual(len(set(texts)), len(reqs), f"duplicate start interim in {lang}: {texts}")

    def test_interim_distinct_for_consecutive_same_type_requests_offline_fallback(self):
        for lang, r1, r2 in (
            ("ko", "goa/respond.py 버그 고쳐줘", "goa/agent.py 버그 고쳐줘"),
            ("ko", "첫 번째 요약 작성해줘", "두 번째 요약 작성해줘"),
            ("en", "Fix the bug in goa/respond.py", "Fix the bug in goa/agent.py"),
            ("en", "Write a release note", "Write a migration guide"),
        ):
            a = Agent(self._tmp(), lang=lang)
            [ack1] = a.submit(r1)
            a.run()
            [ack2] = a.submit(r2)
            self.assertNotEqual(ack1.text, ack2.text)

    def test_interim_progress_on_new_claims_and_no_duplicate_repeat(self):
        for lang in ("ko", "en"):
            skill = _StepProgressSkill(lang)
            a = Agent(self._tmp(), lang=lang, skills=[skill])
            [start_ack] = a.submit("Investigate interim answers")
            self.assertEqual(start_ack.kind, "interim")

            step1 = a.tick()
            self.assertEqual(len(step1), 1)
            self.assertEqual(step1[0].kind, "interim")
            self.assertIn("template repeats fixed text", step1[0].text)

            # Step 2 (same claim id + value) and Step 3 (same rendered text) must be suppressed.
            step2 = a.tick()
            self.assertEqual(step2, [], f"expected duplicate interim to be suppressed: {step2}")
            step3 = a.tick()
            self.assertEqual(step3, [], f"expected text-identical interim to be suppressed: {step3}")

            # Step 4 confirms a new Decision -> new interim with its value.
            step4 = a.tick()
            self.assertEqual(len(step4), 1)
            self.assertEqual(step4[0].kind, "interim")
            self.assertIn("build start answer from facts", step4[0].text)
            self.assertNotEqual(step4[0].text, step1[0].text)

            # Step 5 merges and produces final answer.
            step5 = a.tick()
            self.assertEqual([x.kind for x in step5], ["final"])

    def test_interim_progress_trip_steps_are_non_repeating(self):
        for lang, msg in (("ko", "다음 주 부산 출장 일정 짜줘"), ("en", "Plan my Busan business trip next week")):
            a = Agent(self._tmp(), lang=lang)
            [start_ack] = a.submit(msg)
            rest = a.run()
            interims = [start_ack.text] + [x.text for x in rest if x.kind == "interim"]
            finals = [x for x in rest if x.kind == "final"]
            self.assertEqual(len(finals), 1)
            # Start + 4 distinct step updates (KTX, hotel candidates, hotel, total)
            self.assertGreaterEqual(len(interims), 4)
            for prev, cur in zip(interims, interims[1:]):
                self.assertNotEqual(prev, cur)


if __name__ == "__main__":
    unittest.main()
