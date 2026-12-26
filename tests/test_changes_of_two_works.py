"""One message that changes two pieces of work, or several items of a list. Every amount below is worked out by hand."""
import unittest

from .spec_talk import Talk

QUOTE = "견적서: 수량 12개, 단가 20000원"
PAY = "급여 계산: 기본급 260만원"
LIST = "견적서: 램프 3개 개당 4만원, 선반 5개 개당 7만원"


class Two(unittest.TestCase):
    def test_both_change_and_each_keeps_its_own_history(self):
        talk = Talk(self, QUOTE, PAY, "견적 수량은 14개로 하고 급여 기본급은 270만원으로 바꿔줘")
        got = talk.values()
        self.assertEqual((got["invoice.qty"], got["invoice.price"], got["payroll.base"]), (14, 20000, 2700000))
        self.assertEqual(got["invoice.total"], 308000)          # 14 x 20,000 and 10%
        talk.say("견적만 되돌려줘")
        got = talk.values()
        self.assertEqual((got["invoice.qty"], got["payroll.base"]), (12, 2700000))

    def test_an_item_is_set_from_another_one(self):
        for change, price in (("선반 단가를 램프 단가의 두 배로 해줘", 80000), ("선반 단가를 램프랑 똑같이 맞춰줘", 40000)):
            with self.subTest(change=change):
                got = Talk(self, LIST, change).values()
                self.assertEqual([v for k, v in got.items() if k.endswith(".u2")], [price])
                # 3 x 40,000 + 5 x the new price, and 10%
                self.assertEqual([v for k, v in got.items() if k.endswith(".total")], [(120000 + 5 * price) * 11 // 10])

    def test_what_cannot_be_read_whole_changes_nothing(self):
        talk = Talk(self, QUOTE)
        before = talk.values()
        for change in ("할인을 0.2로 해줘", "4박스로 바꿔줘"):
            with self.subTest(change=change):
                talk.say(change)
                self.assertEqual(talk.values(), before)


if __name__ == "__main__":
    unittest.main()
