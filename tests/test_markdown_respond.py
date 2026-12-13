"""Markdown formatting rules in Responder and terminal Markdown rendering in goa.term."""
import io
import os
import re
import sys
import unittest
from unittest import mock as um

from goa import cli, respond, term
from goa.agent import Answer

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(s: str) -> str:
    return _ANSI.sub("", s)


class RespondMarkdownRules(unittest.TestCase):
    def test_rules_allow_structured_markdown_for_terminal_readability(self):
        rules = respond.RULES.format(lang="ko")
        self.assertIn("Markdown", rules)
        self.assertNotIn("No headings, no bullet lists", rules)
        self.assertIn("`inline code`", rules)
        self.assertGreaterEqual(respond.ANSWER_TOKENS, 1024)


class TermMarkdownRender(unittest.TestCase):
    def test_headings_lists_code_blocks_quotes_and_inline_render_cleanly(self):
        md = (
            "## 핵심 제안\n"
            "- **자동완성**: `/state`로 상태를 봅니다\n"
            "- `goa serve` 프로토콜 확장\n"
            "1. 첫 번째 단계\n"
            "> 인용문 안내\n"
            "```bash\n"
            "echo hello\n"
            "```\n"
            "---"
        )
        lines = term.render_markdown(md, cols=44, color=True)
        plain = [_plain(l) for l in lines]
        self.assertTrue(any("핵심 제안" in l for l in plain), plain)
        self.assertTrue(any(l.startswith("• ") and "자동완성" in l for l in plain), plain)
        self.assertTrue(any(l.startswith("1. ") and "첫 번째 단계" in l for l in plain), plain)
        self.assertTrue(any(l.startswith("┃ ") and "인용문 안내" in l for l in plain), plain)
        self.assertTrue(any("│ echo hello" in l for l in plain), plain)
        self.assertTrue(any("─── bash" in l for l in plain), plain)
        # ANSI escapes applied when color=True
        self.assertTrue(any("\x1b[" in l for l in lines))
        # Every line stays within cols
        for line in plain:
            self.assertLessEqual(term.width(line), 44, line)

    def test_plain_text_matches_wrap_identically(self):
        text = "부산 출장 일정을 준비하는 중입니다. 예산은 50만원 이하로 맞춥니다."
        self.assertEqual(term.render_markdown(text, 30, color=True), term.wrap(text, 30))

    def test_cli_block_renders_markdown_answers_without_raw_hash(self):
        out = io.StringIO()
        md = "## 결과\n- **숙소**: `숙소 A`"
        with um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", True), \
                um.patch.dict(os.environ, {"COLUMNS": "60", "LINES": "24"}):
            cli._print_answers([Answer("final", md, "req.1", source="main@abc1234")])
        rendered = _plain(out.getvalue())
        self.assertNotIn("## ", rendered)
        self.assertIn("결과", rendered)
        self.assertIn("• 숙소: 숙소 A", rendered)
        for line in rendered.splitlines():
            self.assertLessEqual(term.width(line), 60, line)


if __name__ == "__main__":
    unittest.main()
