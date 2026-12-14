"""Dynamic start interim answers and deduplicated step-progress interim updates."""
import json
import shutil
import tempfile
import unittest

from goa import Agent
from goa.ontology import CONFIRMED, DECISION, FINDING, Claim
from goa.skills import Skill


class _RecordingLLM:
    name, offline = "recording", False

    def __init__(self):
        self.calls = 0

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        self.calls += 1
        if schema is None:
            return "LLM answer"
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
            # Different claim id but identical label & value -> identical rendered text: must be suppressed.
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

    def test_interim_distinct_for_consecutive_same_type_requests_without_llm(self):
        for lang, r1, r2 in (
            ("ko", "goa/respond.py 버그 고쳐줘", "goa/agent.py 버그 고쳐줘"),
            ("ko", "첫 번째 요약 작성해줘", "두 번째 요약 작성해줘"),
            ("en", "Fix the bug in goa/respond.py", "Fix the bug in goa/agent.py"),
            ("en", "Write a release note", "Write a migration guide"),
        ):
            llm = _RecordingLLM()
            events = []
            a = Agent(self._tmp(), llm=llm, lang=lang, on_answer=lambda ans: events.append(ans.text))
            [ack1] = a.submit(r1)
            a.run()
            calls_before_r2 = llm.calls
            [ack2] = a.submit(r2)
            # Only interpret() calls the LLM; start ack itself is instant and distinct.
            self.assertNotEqual(ack1.text, ack2.text)
            self.assertLessEqual(llm.calls - calls_before_r2, 1)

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
