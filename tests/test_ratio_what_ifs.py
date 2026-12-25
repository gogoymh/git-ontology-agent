"""What-ifs said as a ratio, and results for several values. Expected values are worked out by hand."""
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 25000원"        # 200,000 net, 220,000 with VAT
EN = "Invoice 8 units at 25,000 won each"


class Ratios(unittest.TestCase):
    def test_nothing_stored_moves(self):
        check(self, [
            ((QUOTE, "단가를 20% 올리면 합계가 얼마야?"), [number(264000)], None),       # 8 x 30,000 x 1.1
            ((QUOTE, "단가가 20% 내려가면 합계는?"), [number(176000)], None),            # 8 x 20,000 x 1.1
            ((QUOTE, "수량이 절반이면 얼마야?"), [number(110000)], None),
            ((QUOTE, "수량이 세 배면 합계가 얼마야?"), [number(660000)], None),
            ((QUOTE, "단가를 5000원 깎으면 합계가 어떻게 돼?"), [number(176000)], None),
            ((QUOTE, "수량이 4개 늘면 얼마야?"), [number(330000)], None),                # 12 x 25,000 x 1.1
        ])

    def test_english(self):
        check(self, [
            ((EN, "What if the unit price goes up 20%?"), [number(264000)], None),
            ((EN, "What would the total be if the quantity doubled?"), [number(440000)], None),
        ], "en")


class SeveralValues(unittest.TestCase):
    def test_each_value_has_its_result(self):
        check(self, [
            ((QUOTE, "수량이 5개, 15개, 25개면 합계가 각각 얼마야?"), [number(137500), number(412500), number(687500)], None),
            ((QUOTE, "단가 2만원이랑 4만원 비교해줘"), [number(176000), number(352000)], None),
            ((QUOTE, "수량 10개에서 30개까지 10개씩 늘리면 합계가 각각 얼마야?"), [number(275000), number(550000), number(825000)], None),
        ])

    def test_english(self):
        check(self, [((EN, "What is the total for 5, 15 and 25 units?"), [number(137500), number(412500), number(687500)], None)], "en")

    def test_a_value_the_input_cannot_take_is_said(self):
        talk = Talk(self, QUOTE)
        said = talk.say("할인율이 10%, 120%면 합계가 각각 얼마야?")
        self.assertRegex(said, number(198000))
        self.assertIn("120", said)


if __name__ == "__main__":
    unittest.main()
