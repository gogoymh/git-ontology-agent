"""How `goa chat` lays answers out on a terminal (PRE-2311): widths counted the way a terminal draws them (a Korean
letter takes two columns), lines broken between words and never inside one, and every wrapped line under the first.
GOA never pads letters with spaces: what looked like "이 프 로 젝 트" was the desktop terminal's drawing."""
import io
import os
import sys
import unittest
from unittest import mock as um

from goa import cli, term
from goa.agent import Answer

KO = ("이 프로젝트에는 Agent Orchestrator, Browser Use, Computer Use, Messenger, Note, Issue tracker, "
      "CRM 기능이 들어 있고, 각 기능은 서로 시너지가 나도록 만들어집니다.")


class Width(unittest.TestCase):
    def test_wide_letters_take_two_columns(self):
        self.assertEqual(term.width("프로젝트"), 8)
        self.assertEqual(term.width("abc"), 3)
        self.assertEqual(term.width("é"), 1)                      # a combining accent takes none
        self.assertEqual(term.width("日本語"), 6)

    def test_truncate_fits_the_columns(self):
        cut = term.truncate("상태 표시줄이 터미널 폭보다 길면 잘립니다", 12)
        self.assertLessEqual(term.width(cut), 12)
        self.assertTrue(cut.endswith("…"))


class Wrap(unittest.TestCase):
    def test_no_space_is_added_between_letters(self):
        lines = term.wrap(KO, 40)
        self.assertEqual(" ".join(lines), KO)                            # only the breaks changed
        self.assertNotIn("프 로", " ".join(lines))

    def test_lines_fit_and_break_between_words(self):
        for cols in (20, 31, 40, 57, 80):
            lines = term.wrap(KO, cols)
            words = KO.split()
            for line in lines:
                self.assertLessEqual(term.width(line), cols, (cols, line))
                for w in line.split():
                    self.assertIn(w, words, f"{w!r} is a broken word at {cols} columns")

    def test_english_never_breaks_mid_word(self):
        lines = term.wrap("Agent Orchestrator, Browser Use, Computer Use, Messenger, Note, Issue tracker, CRM", 24)
        self.assertIn("Issue tracker,", " ".join(lines))
        self.assertFalse(any(l.endswith("tracke") for l in lines))

    def test_a_word_wider_than_the_line_is_cut_to_fit(self):
        lines = term.wrap("https://example.com/" + "a" * 50, 20)
        self.assertTrue(all(term.width(l) <= 20 for l in lines))
        self.assertEqual("".join(lines), "https://example.com/" + "a" * 50)

    def test_unspaced_chinese_and_japanese_wrap_by_width(self):
        text = "日本語の文章は単語の間に空白を入れずに書きます" * 2
        lines = term.wrap(text, 16)
        self.assertEqual("".join(lines), text)
        self.assertTrue(all(term.width(l) <= 16 for l in lines))

    def test_line_breaks_and_list_indents_stay(self):
        self.assertEqual(term.wrap("첫 줄\n\n  - 둘째", 40), ["첫 줄", "", "  - 둘째"])


class Block(unittest.TestCase):
    def render(self, answer, cols):
        out = io.StringIO()
        with um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", True), \
                um.patch.dict(os.environ, {"COLUMNS": str(cols), "LINES": "24"}):
            cli._print_answers([answer])
        return [_plain(l) for l in out.getvalue().splitlines()]

    def test_answer_block_keeps_one_indent(self):
        lines = self.render(Answer("final", KO, "req.1", source="main@abc1234"), 50)
        col = len("  ● final    ")
        self.assertTrue(lines[0].startswith("  ● final    이 프로젝트에는"), lines[0])
        for line in lines[1:]:
            self.assertEqual(line[:col], " " * col, line)                # never back at the first column
            self.assertNotEqual(line[col], " ", line)
        for line in lines:
            self.assertLessEqual(term.width(line), 50, line)
        self.assertEqual(" ".join(l[col:] for l in lines[:-1]), KO)
        self.assertTrue(lines[-1].strip().startswith("↳ from main@abc1234"))

    def test_interim_and_final_read_apart(self):
        interim = self.render(Answer("interim", "작업을 시작했습니다", "req.1", source="req/1@a"), 60)
        final = self.render(Answer("final", "끝났습니다", "req.1", source="main@b"), 60)
        self.assertIn("◐ interim", interim[0])
        self.assertIn("● final", final[0])

    def test_status_line_never_wraps(self):
        out = io.StringIO()
        with um.patch.object(sys, "stdout", out), um.patch.object(cli, "_TTY", True), \
                um.patch.dict(os.environ, {"COLUMNS": "30", "LINES": "24"}):
            cli._live.show("req/1 · 부산 출장 일정을 짜는 중입니다 그리고 예산을 확인합니다")
            cli._live.clear()
        shown = _plain(out.getvalue().split("\r")[1])
        self.assertLessEqual(term.width(shown), 30)


def _plain(s):
    import re
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", s)


if __name__ == "__main__":
    unittest.main()
