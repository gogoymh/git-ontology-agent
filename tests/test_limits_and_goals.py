"""Limits that hold back a correction, and the input that reaches a goal. Expected values are worked out by hand."""
import re
import unittest

from tests.spec_talk import SPECS, Talk, request, skill

QUOTE = "견적서: 수량 8개, 단가 45000원"          # 8 x 45,000 = 360,000, with VAT 396,000


class Limits(unittest.TestCase):
    def test_a_correction_that_breaks_one_is_held_back_and_can_be_forced(self):
        talk = Talk(self, QUOTE, "총액은 50만원을 넘기지 마")
        head = talk.head()
        said = talk.say("수량을 12개로 바꿔줘")
        self.assertIn("594,000", said)                         # what it would come to
        self.assertRegex(said, r"최댓값은 10")                   # 10 x 45,000 x 1.1 = 495,000; 11 is 544,500
        self.assertEqual(talk.head(), head)
        self.assertEqual(talk.values()["invoice.qty"], 8)
        said = talk.say("그래도 바꿔줘")
        self.assertEqual(talk.values()["invoice.total"], 594000)
        self.assertIn("한도를 어긴", said)

    def test_inside_the_limit_and_after_it_is_gone(self):
        talk = Talk(self, QUOTE, "합계 한도는 50만원이야")
        talk.say("수량을 10개로 바꿔줘")
        self.assertEqual(talk.values()["invoice.total"], 495000)
        talk.say("한도 없애줘")
        talk.say("수량을 40개로 바꿔줘")
        self.assertEqual(talk.values()["invoice.total"], 1980000)

    def test_it_is_a_claim_from_the_request_that_said_it(self):
        talk = Talk(self, QUOTE, "합계 한도는 50만원이야")
        c = talk.agent.repo.read_state("main").get("limit.2")
        self.assertEqual((c.type, c.value, c.from_), ("Constraint", "invoice.total <= 500000", "req.2"))

    def test_english(self):
        talk = Talk(self, "Invoice 8 units at 45,000 won each", "Keep the total amount under 500,000", lang="en")
        said = talk.say("Change the quantity to 12")
        self.assertIn("594,000", said)
        self.assertIn("anyway", said)
        self.assertEqual(talk.values()["invoice.qty"], 8)

    def test_forbidding_a_change_is_no_limit(self):
        talk = Talk(self, QUOTE)
        talk.say("단가는 바꾸지 마")
        self.assertFalse([c for c in talk.values() if c.startswith("limit.")])


class Goals(unittest.TestCase):
    def ask(self, *said, lang="ko"):
        talk = Talk(self, *said[:-1], lang=lang)
        before = talk.head()
        out = talk.say(said[-1])
        self.assertEqual(talk.head(), before)                  # a question stores nothing
        return out

    def test_exact_and_nearest(self):
        self.assertRegex(self.ask(QUOTE, "총액을 정확히 594000원으로 맞추려면 몇 개여야 해?"), r"수량이 12이면")
        said = self.ask(QUOTE, "총액이 60만원이 되려면 수량은 얼마여야 해?")
        self.assertIn("594,000", said)                         # 12 is the nearest: 13 is 643,500
        self.assertRegex(said, r"가까운 값은 12")

    def test_the_most_that_fits(self):
        said = self.ask(QUOTE, "총액 60만원 안에서 최대 몇 개까지 살 수 있어?")
        self.assertRegex(said, r"최댓값은 12")
        self.assertIn("643,500", said)

    def test_every_spec_finds_the_input_it_started_from(self):
        """What a value of an input makes of a result, asked back, is that value or one that makes the same."""
        for name in sorted(SPECS):
            s = skill(name)
            numbers = [i for i in SPECS[name]["inputs"] if i["parse"] == "number"]
            with self.subTest(spec=name):
                talk = Talk(self, request(name))
                now = talk.values()
                state = talk.agent.repo.read_state("main")
                pair = next(((i, c) for i in numbers for c in s.work
                             if isinstance(now.get(c), (int, float)) and now[c] and c in state.dependents([i["id"]])), None)
                if pair is None:
                    continue
                item, out = pair
                said = talk.say(f"{s.label(out)} {now[out]}이 되려면 {s.label(item['id'])}은 얼마여야 해?")
                self.assertNotIn("처리할 수 없", said)
                self.assertTrue(re.search(rf"(?<![\d,.]){re.escape(format(now[out], ','))}(?![\d]|,\d)", said), said)
                self.assertEqual(talk.values(), now)


if __name__ == "__main__":
    unittest.main()
