"""An amount the message moves the budget away from ("50만원에서 60만원으로", "from 500,000 won to 600,000 won") is
not the budget: only the one it moves to is read, asked as a question or not. With no new budget after it the
first amount stands ("50만원 안에서 잡아줘", "50만원에서 10만원 더")."""
import unittest

from goa.skills import parse_money
from tests.test_budget_negated import Budget
from tests.test_city_question import KO_TRIP, TRIP, cannot


class Korean(Budget):
    TEXTS = ("50만원에서 60만원으로 바꿔줘", "예산을 50만원에서 60만원으로 올려줘", "500,000원에서 600,000원으로 바꿔줘",
             "50만원에서 60만원까지 올려줘", "50만원에서는 부족해, 60만원 이하로 해줘", "50만원에서 600,000원으로 바꿔줘")

    def test_only_the_new_amount_is_the_budget(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                budget, replies = self.planned("ko", text)
                self.assertEqual(budget, "60만원")
                self.assertIn("예산 60만원 안", replies[-1].text)
                self.assertNotIn("50만원", replies[-1].text)

    def test_it_replaces_a_budget_already_set(self):
        budget, replies = self.planned("ko", "예산은 50만원 이하로", "50만원에서 60만원으로 바꿔줘")
        self.assertEqual(budget, "60만원")
        self.assertIn("예산을 60만원으로 바꿨습니다.", " ".join(a.text for a in replies))
        self.assertIn("예산 60만원 안", replies[-1].text)

    def test_cli(self):
        out = self.cli(KO_TRIP, "50만원에서 60만원으로 바꿔줘", lang="ko")
        self.assertIn("예산 60만원 안", out)
        self.assertNotIn("예산 50만원", out)


class English(Budget):
    TEXTS = ("from 500,000 won to 600,000 won", "Change the budget from 500,000 won to 600,000 won",
             "Raise it from ₩500,000 to ₩600,000", "From a budget of 500,000 won to under 600,000 won",
             "Move it from 500,000 won up to 600,000 won")

    def test_only_the_new_amount_is_the_budget(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                budget, replies = self.planned("en", text)
                self.assertEqual(budget, "₩600,000")
                self.assertIn("within the ₩600,000 budget", replies[-1].text)
                self.assertNotIn("500,000", replies[-1].text)

    def test_it_replaces_a_budget_already_set(self):
        budget, replies = self.planned("en", "Keep it under 500,000 won",
                                       "Change the budget from 500,000 won to 600,000 won")
        self.assertEqual(budget, "₩600,000")
        self.assertIn("Changed the budget to ₩600,000.", " ".join(a.text for a in replies))
        self.assertIn("within the ₩600,000 budget", replies[-1].text)

    def test_cli(self):
        out = self.cli(TRIP, "from 500,000 won to 600,000 won")
        self.assertIn("within the ₩600,000 budget", out)
        self.assertNotIn("₩500,000 budget", out)


class Asked(Budget):
    def test_a_question_that_moves_the_budget_changes_the_plan(self):
        for lang, text, budget, plan in (
                ("ko", "예산을 50만원에서 60만원으로 바꿔줄래?", "60만원", "예산 60만원 안"),
                ("ko", "예산 50만원에서 60만원으로 바꿔서 알려줘", "60만원", "예산 60만원 안"),
                ("en", "Can you change the budget from 500,000 won to 600,000 won?", "₩600,000",
                 "within the ₩600,000 budget"),
                ("en", "Could we go from 500,000 won to 600,000 won?", "₩600,000", "within the ₩600,000 budget")):
            with self.subTest(text=text):
                got, replies = self.planned(lang, text)
                self.assertEqual(got, budget)
                self.assertIn(plan, replies[-1].text)
                self.assertNotIn(cannot(lang, text), " ".join(a.text for a in replies))

    def test_a_question_about_something_else_is_still_no_change(self):
        for lang, text in (("ko", "합계가 왜 50만원에서 60만원으로 올랐어?"),
                           ("en", "Why did the total go from 500,000 won to 600,000 won?")):
            with self.subTest(text=text):
                budget, replies = self.planned(lang, text)
                self.assertIsNone(budget)
                self.assertIn(cannot(lang, text), " ".join(a.text for a in replies))

    def test_cli(self):
        out = self.cli(KO_TRIP, "예산을 50만원에서 60만원으로 바꿔줄래?", lang="ko")
        self.assertIn("예산 60만원 안", out)


class Kept(Budget):
    def test_with_no_new_budget_after_it_the_amount_is_read(self):
        for text, want in (("50만원 안에서 잡아줘", 500000), ("50만원 이내에서 숙소 잡아줘", 500000),
                           ("50만원에서 10만원 더 올려줘", 500000), ("50만원에서", 500000),
                           ("from 500,000 won", 500000), ("from 500,000 won, add 100,000 won", 500000),
                           ("from Busan to Daegu under 500,000 won", 500000),
                           ("60만원으로 바꿔줘, 50만원에서", 600000), ("to 600,000 won from 500,000 won", 600000)):
            with self.subTest(text=text):
                self.assertEqual(parse_money(text), want)

    def test_a_cap_said_with_the_same_word_is_the_budget(self):
        budget, replies = self.planned("ko", "50만원 안에서 잡아줘")
        self.assertEqual(budget, "50만원")
        self.assertIn("예산 50만원 안", replies[-1].text)

    def test_a_difference_is_not_read_as_the_budget(self):
        for lang, first, text, budget in (
                ("ko", "예산은 50만원 이하로", "50만원에서 10만원 더 올려줘", "50만원"),
                ("en", "Keep it under 500,000 won", "from 500,000 won, add 100,000 won", "₩500,000")):
            with self.subTest(text=text):
                self.assertEqual(self.planned(lang, first, text)[0], budget)


if __name__ == "__main__":
    unittest.main()
