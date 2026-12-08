"""An amount the message turns down ("50만원 말고 60만원", "600,000 won, not 500,000 won") is not the budget: only
the new one is read. A Korean reply that changes the budget says it with the particle that fits ("60만원으로")."""
import unittest

from goa import i18n
from goa.skills import parse_money
from tests.test_city_question import KO_TRIP, TRIP, Base


class Budget(Base):
    def planned(self, lang, *messages):
        """The budget committed on req/1 once `messages` follow the trip request, and every reply."""
        agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
        replies = [a for text in messages for a in agent.submit(text)]
        budget = self.held(agent, "req/1").get("constraint.budget")
        return budget, replies + agent.run()


class Korean(Budget):
    TEXTS = ("50만원 말고 60만원으로 해줘", "50만원이 아니라 60만원으로 해줘", "예산은 50만원 아니고 60만원이야",
             "60만원으로 해줘, 50만원 말고", "500,000원 말고 600,000원으로 해줘", "50만원 이하 말고 60만원 이하로 해줘")

    def test_only_the_new_amount_is_the_budget(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                budget, replies = self.planned("ko", text)
                self.assertEqual(budget, "60만원")
                self.assertIn("예산 60만원 안", replies[-1].text)
                self.assertNotIn("50만원", replies[-1].text)

    def test_it_replaces_a_budget_already_set(self):
        budget, replies = self.planned("ko", "예산은 50만원 이하로", "50만원 말고 60만원으로 해줘")
        self.assertEqual(budget, "60만원")
        self.assertIn("예산 60만원 안", replies[-1].text)

    def test_cli(self):
        out = self.cli(KO_TRIP, "50만원 말고 60만원으로 해줘", lang="ko")
        self.assertIn("예산 60만원 안", out)
        self.assertNotIn("예산 50만원", out)


class English(Budget):
    TEXTS = ("Make it 600,000 won, not 500,000 won", "600,000 won instead of 500,000 won",
             "Not 500,000 won, make it 600,000 won", "Instead of a budget of 500,000 won, use 600,000 won",
             "₩600,000, not ₩500,000")

    def test_only_the_new_amount_is_the_budget(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                budget, replies = self.planned("en", text)
                self.assertEqual(budget, "₩600,000")
                self.assertIn("within the ₩600,000 budget", replies[-1].text)

    def test_a_cap_or_a_proposal_said_with_not_is_still_read(self):
        for text in ("not more than 500,000 won", "not over 500,000 won", "why not 500,000 won",
                     "not Daegu, under 500,000 won"):
            with self.subTest(text=text):
                self.assertEqual(parse_money(text), 500000)

    def test_cli(self):
        out = self.cli(TRIP, "Make it 600,000 won, not 500,000 won")
        self.assertIn("within the ₩600,000 budget", out)


class Alone(Budget):
    def test_a_turned_down_amount_sets_no_budget(self):
        for lang, text in (("ko", "50만원 말고"), ("ko", "50만원은 아니고"), ("en", "Not 500,000 won"),
                           ("en", "instead of 500,000 won")):
            with self.subTest(text=text):
                budget, replies = self.planned(lang, text)
                self.assertIsNone(budget)
                self.assertNotIn("within the", replies[-1].text)
                self.assertNotIn("예산 50만원 안", replies[-1].text)


class Particle(Budget):
    def test_a_changed_budget(self):
        budget, replies = self.planned("ko", "예산은 50만원 이하로", "50만원 말고 60만원으로 해줘")
        texts = " ".join(a.text for a in replies)
        self.assertIn("예산을 60만원으로 바꿨습니다.", texts)
        self.assertNotIn("60만원로", texts)

    def test_a_budget_changed_after_the_plan_was_made(self):
        agent = self.agent("ko", KO_TRIP, "예산은 50만원 이하로")
        agent.run()
        replies = agent.submit("예산을 60만원으로 바꿔줘") + agent.run()
        self.assertNotIn("만원로", " ".join(a.text for a in replies))

    def test_by_final_sound(self):
        for word, want in (("60만원", "60만원으로"), ("대구", "대구로"), ("서울", "서울로"), ("7", "7로"),
                           ("3", "3으로"), ("숙소 C(2박 42만원)", "숙소 C(2박 42만원)으로")):
            self.assertEqual(i18n.josa(word, "으로/로"), want)


class KSuffix(Budget):
    def test_k_abbreviated_money_formats(self):
        for text, want in (
                ("keep the budget under 500k won please", 500000),
                ("₩500k", 500000),
                ("KRW 500k", 500000),
                ("500k원", 500000),
                ("예산은 500k 이하로", 500000),
                ("budget under 500k", 500000),
                ("450.5k won", 450500),
                ("from 500k to 600k", 600000),
                ("from 500k won to 600k won", 600000),
                ("500k에서 600k으로 바꿔줘", 600000),
                ("500k 말고 600k으로 해줘", 600000),
                ("budget: not 500k, make it 600k", 600000),
                ("600k won, not 500k won", 600000)):
            with self.subTest(text=text):
                self.assertEqual(parse_money(text), want)

    def test_k_negated_and_non_budget_expressions_are_ignored(self):
        for text in ("2k resolution", "5km", "4k video", "budget for 2k resolution monitor",
                     "upgrade from 2k to 4k resolution", "not 500k", "500k 말고",
                     "budget not 500k", "예산 500k 말고", "not 500k won"):
            with self.subTest(text=text):
                self.assertIsNone(parse_money(text))

    def test_mixed_language_k_budget_supplements_open_trip(self):
        for lang, text, want in (
                ("ko", "keep the budget under 500k won please", "50만원"),
                ("ko", "예산은 500k 이하로", "50만원"),
                ("en", "budget under 500k", "₩500,000")):
            with self.subTest(lang=lang, text=text):
                budget, replies = self.planned(lang, text)
                self.assertEqual(budget, want)
                self.assertEqual(replies[0].relation, "k1")


if __name__ == "__main__":
    unittest.main()
