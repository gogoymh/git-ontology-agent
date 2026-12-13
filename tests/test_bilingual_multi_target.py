"""Unit tests for 2-syllable Korean stemming, mixed possessive cancels, and multi-branch bilingual routing."""
from __future__ import annotations

import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.decision import (
    LocalDecision,
    _as_it,
    _content_tokens,
    _expand_aliases,
    _ko_stem,
    _named_target,
    _names,
    _stopped,
)


class KoreanStemAndAliasTest(unittest.TestCase):
    def test_two_syllable_noun_is_preserved_while_three_plus_strips_particle(self) -> None:
        self.assertEqual(_ko_stem("회의"), "회의")
        self.assertEqual(_ko_stem("회의는"), "회의")
        self.assertEqual(_ko_stem("회의가"), "회의")
        self.assertEqual(_ko_stem("출장은"), "출장")
        self.assertEqual(_ko_stem("내일"), "내일")
        self.assertEqual(_ko_stem("내일은"), "내일")

    def test_content_tokens_and_aliases_preserve_meeting_and_tomorrow(self) -> None:
        tokens = _content_tokens("내일 회의")
        self.assertIn("회의", tokens)
        self.assertIn("meeting", tokens)
        self.assertIn("내일", tokens)
        self.assertIn("tomorrow", tokens)

        self.assertTrue({"회의", "미팅", "meeting"}.issubset(_expand_aliases({"회의"})))
        self.assertTrue({"회의", "미팅", "meeting"}.issubset(_expand_aliases({"회의는"})))
        self.assertTrue({"내일", "tomorrow"}.issubset(_expand_aliases({"내일"})))
        self.assertTrue({"내일", "tomorrow"}.issubset(_expand_aliases({"tomorrow"})))

        patterns = _names("내일 회의", "부산 출장")
        self.assertTrue(any("meeting" in p for p in patterns))
        self.assertTrue(any("tomorrow" in p for p in patterns))

    def test_possessive_mixed_cancel_normalizes_without_apostrophe_remnant(self) -> None:
        normalized = _as_it("tomorrow's meeting 취소해줘", {"내일", "회의"})
        self.assertEqual(normalized, "그거 그거 취소해줘")

        names = ["다음 주 부산 출장 일정 짜줘", "내일 회의 몇 시였지?"]
        self.assertEqual(_stopped("tomorrow's meeting 취소해줘", names), 1)
        self.assertEqual(_stopped("tomorrow’s meeting 취소해줘", names), 1)

    def test_unrelated_cancel_does_not_false_match(self) -> None:
        names = ["다음 주 부산 출장 일정 짜줘", "내일 회의 몇 시였지?"]
        self.assertIsNone(_stopped("서울 출장 취소해줘", names))
        self.assertIsNone(_stopped("cancel the Seoul trip", names))

    def test_local_decision_target_priority_and_k1_k2_fallback(self) -> None:
        dec = LocalDecision()
        names = ["Plan my Busan business trip next week", "What time is tomorrow's meeting?"]
        questions = {
            "relation": {"type": "choice", "instructions": "rel", "criteria": {"k1": "s", "k2": "c", "k3": "i", "k4": "x", "k5": "p"}},
            "target": {"type": "choice", "instructions": "tgt", "criteria": {"k1": "R1", "k2": "R2"}},
        }
        # k1/k2 falls back to _named_target when target_hint is empty.
        ans_fallback = dec.decide(
            {"in_progress": "R1\nR2", "new": "내일 회의 말고 모레로 바꿔줘", "touches": ["Assumption"], "names": names, "target_hint": ""},
            questions,
        )
        self.assertEqual(ans_fallback["relation"]["choice"], "k2")
        self.assertEqual(ans_fallback["target"]["choice"], "k2")

        # k1/k2 keeps explicit target_hint when provided.
        ans_hint = dec.decide(
            {"in_progress": "R1\nR2", "new": "예산은 50만원 이하로", "touches": ["Constraint"], "names": names, "target_hint": "k1"},
            questions,
        )
        self.assertEqual(ans_hint["relation"]["choice"], "k1")
        self.assertEqual(ans_hint["target"]["choice"], "k1")

        # k5 prefers _named_target over target_hint.
        ans_k5 = dec.decide(
            {"in_progress": "R1\nR2", "new": "내일 회의 진행 상황 어때?", "touches": [], "names": names, "target_hint": "k1"},
            questions,
        )
        self.assertEqual(ans_k5["relation"]["choice"], "k5")
        self.assertEqual(ans_k5["target"]["choice"], "k2")
        self.assertEqual(_named_target("내일 회의 진행 상황 어때?", names), 1)


class MultiBranchBilingualAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="goa-bilingual-multi-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _open_two(self, lang: str) -> Agent:
        agent = Agent(self.tmp, llm="offline", decision="local", lang=lang)
        if lang == "en":
            agent.submit("Plan my Busan business trip next week")
            agent.tick()
            agent.submit("What time is tomorrow's meeting?")
        else:
            agent.submit("다음 주 부산 출장 일정 짜줘")
            agent.tick()
            agent.submit("내일 회의 몇 시였지?")
        return agent

    def test_bilingual_k4_cancels_meeting_branch_only(self) -> None:
        cases = [
            ("en", "내일 회의 취소해줘"),
            ("ko", "cancel tomorrow's meeting"),
            ("ko", "tomorrow's meeting 취소해줘"),
        ]
        for lang, followup in cases:
            with self.subTest(lang=lang, followup=followup):
                sub = tempfile.mkdtemp(prefix="goa-bilingual-k4-", dir=self.tmp)
                agent = Agent(sub, llm="offline", decision="local", lang=lang)
                if lang == "en":
                    agent.submit("Plan my Busan business trip next week")
                    agent.tick()
                    agent.submit("What time is tomorrow's meeting?")
                else:
                    agent.submit("다음 주 부산 출장 일정 짜줘")
                    agent.tick()
                    agent.submit("내일 회의 몇 시였지?")
                answers = agent.submit(followup)
                self.assertEqual(answers[0].relation, "k4")
                self.assertTrue(answers[0].source.startswith("cancelled/req/2@"), answers[0].source)
                self.assertEqual(agent.repo.branches("req/"), ["req/1"])
                self.assertEqual(agent.repo.branches("cancelled/"), ["cancelled/req/2"])

    def test_bilingual_k5_checks_meeting_branch_only(self) -> None:
        cases = [
            ("en", "내일 회의 진행 상황 어때?"),
            ("ko", "tomorrow's meeting status?"),
        ]
        for lang, followup in cases:
            with self.subTest(lang=lang, followup=followup):
                sub = tempfile.mkdtemp(prefix="goa-bilingual-k5-", dir=self.tmp)
                agent = Agent(sub, llm="offline", decision="local", lang=lang)
                if lang == "en":
                    agent.submit("Plan my Busan business trip next week")
                    agent.tick()
                    agent.submit("What time is tomorrow's meeting?")
                else:
                    agent.submit("다음 주 부산 출장 일정 짜줘")
                    agent.tick()
                    agent.submit("내일 회의 몇 시였지?")
                answers = agent.submit(followup)
                self.assertEqual(answers[0].relation, "k5")
                self.assertTrue(answers[0].source.startswith("req/2@"), answers[0].source)

    def test_unrelated_cancel_leaves_both_branches_open(self) -> None:
        agent = self._open_two("ko")
        answers = agent.submit("서울 출장 취소해줘")
        self.assertNotEqual(answers[0].relation, "k4")
        self.assertEqual(agent.repo.branches("req/"), ["req/1", "req/2"])
        self.assertEqual(agent.repo.branches("cancelled/"), [])


if __name__ == "__main__":
    unittest.main()
