"""Questions about a finished result: answered from what is stored, and nothing changes. The amounts are worked out by hand."""
import unittest

from .spec_talk import Talk

QUOTE = "견적서: 수량 12개, 단가 20000원"      # 240,000, VAT 24,000, total 264,000


class Asked(unittest.TestCase):
    def test_answers_change_nothing(self):
        talk = Talk(self, QUOTE)
        before, head = talk.values(), talk.head()
        for ask, *said in (("264000원 맞아?", "264,000"),
                           ("총액이 28만원 아니야?", "264,000"),
                           ("50만원 넘어?", "264,000", "236,000"),
                           ("몇 개까지 하면 50만원 안 넘어?", "22", "484,000"),
                           ("할인 0~10%까지 5% 간격으로 보여줘", "264,000", "250,800", "237,600"),
                           ("총액을 4번에 나눠 받으면 한 번에 얼마?", "66,000")):
            with self.subTest(ask=ask):
                told = talk.say(ask)
                for x in said:
                    self.assertIn(x, told)
                self.assertEqual((talk.values(), talk.head()), (before, head))

    def test_a_loan_is_about_what_is_paid_each_month(self):
        told = Talk(self, "대출 상환 계산: 대출금 3억원, 금리 4%, 30년").say("100만원 넘어?")
        self.assertIn("1,432,246", told)                     # the level payment of 300 million at 4% over 360 months


if __name__ == "__main__":
    unittest.main()
