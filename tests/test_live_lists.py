"""Several orders in one message, facts that changed, lists that are talked on, and tables that compare options."""
import unittest

from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"


class Orders(unittest.TestCase):
    def test_two_changes_in_one_commit(self):
        for ask, qty, price in (("수량은 9개로 하고 단가는 3만원으로 바꿔줘", 9, 30000), ("수량 12개로 바꾸고 단가도 2만원으로 해줘", 12, 20000)):
            with self.subTest(ask=ask):
                talk = Talk(self, QUOTE)
                talk.say(ask)
                self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.price"]), (qty, price))
                self.assertEqual(len([m for m in talk.agent.repo.merges("main")]), 2)

    def test_what_no_input_takes_is_said(self):
        for ask, left, lang in (("수량은 12로, 마진은 30으로 바꿔줘", "바꾸지 않았습니다", "ko"), ("Change the quantity to 12 and the margin to 30", "did not change", "en")):
            with self.subTest(ask=ask):
                talk = Talk(self, QUOTE if lang == "ko" else "Quote: 8 units at 25000 won each", lang=lang)
                said = talk.say(ask)
                self.assertIn("30", said)
                self.assertIn(left, said)
                self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.price"]), (12, 25000))

    def test_from_one_value_to_another(self):
        talk = Talk(self, QUOTE)
        self.assertNotIn("바꾸지 않았습니다", talk.say("수량을 8에서 12로 바꿔줘"))
        self.assertEqual(talk.values()["invoice.qty"], 12)

    def test_a_change_and_a_question(self):
        self.assertIn("330,000", Talk(self, QUOTE).say("수량 12개로 바꾸고 합계 알려줘"))


class Changed(unittest.TestCase):
    def test_a_fact_that_moved(self):
        for ask, cid, value in (("거래처가 단가를 2천원 깎아줬어", "invoice.price", 23000), ("3개 더 필요해", "invoice.qty", 11),
                                ("단가가 3만원으로 올랐어", "invoice.price", 30000)):
            with self.subTest(ask=ask):
                talk = Talk(self, QUOTE)
                talk.say(ask)
                self.assertEqual(talk.values()[cid], value)


class Lists(unittest.TestCase):
    def test_talked_on(self):
        talk = Talk(self, "지출 목록: 점심 9000원, 택시 14000원, 간식 3000원")
        for ask, want in (("간식 빼줘", "23,000"), ("커피 5000원 추가해줘", "28,000"), ("택시는 16000원이었어", "30,000")):
            with self.subTest(ask=ask):
                self.assertIn(want, talk.say(ask))
        self.assertNotIn("알 수 없어", talk.say("커피를 6000원으로 바꿔줘"))
        self.assertIn("16,000", talk.say("제일 큰 지출은?"))

    def test_a_bar_chart_fits_the_screen(self):
        said = Talk(self, "지출 목록: 점심 9000원, 택시 18000원").say("막대그래프로 보여줘")
        bars = [line for line in said.split("\n") if "█" in line]
        self.assertEqual(len(bars), 2)
        self.assertTrue(all(len(b) <= 60 for b in bars))
        self.assertEqual(bars[1].count("█"), 2 * bars[0].count("█"))


class Options(unittest.TestCase):
    def test_a_table_of_options(self):
        talk = Talk(self, "노트북 비교: 가온 가격 150만원 무게 1.4kg, 누리 가격 120만원 무게 1.9kg")
        self.assertRegex(talk.say("뭐가 더 가벼워?"), "가온")
        self.assertRegex(talk.say("제일 싼 건?"), "누리")


if __name__ == "__main__":
    unittest.main()
