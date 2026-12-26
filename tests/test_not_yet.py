"""What has not happened, waits for something, belongs to another time or another thing: no value moves. A change that waits
is made when the user says its condition came true, and all-but-one touches only the rest."""
import unittest

from goa import butone, limits, speech
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 12개, 단가 30000원"        # 12 x 30,000 = 360,000, with VAT 396,000
QUOTE_EN = "Quote: 12 units at 30000 won each"
SHELVES = "견적서: 선반 3개 개당 5만원, 램프 2개 개당 4만원, 거울 1개 개당 7만원"   # 150,000 + 80,000 + 70,000


class NothingMoves(unittest.TestCase):
    def test_said_of_another_time_or_thing(self):
        for first, messages in ((QUOTE, ("사장님이 허락하시면 수량 18개로 늘려줘", "수량 18개로 바꾸는 얘기는 다음 주에 하자", "수량 올리는 계획은 무산됐어, 18개", "내년부터 단가 35000원",
                                         "유사한 상품은 단가 26000원이야", "단가 26000원짜리도 있어", "단가 35000원은 아직 미정이야", "단가 5% 내리고 수량 5% 늘리면 손해야?", "수량 18개로 늘려도 될까?")),
                                (QUOTE_EN, ("once the board approves, raise the quantity to 18", "starting next month the price is 35000", "the previous price was 26000", "a different model has a price of 26000",
                                            "that price of 35000 is not final yet"))):
            talk = Talk(self, first, lang="en" if first.isascii() else "ko")
            was = talk.values()
            for m in messages:
                with self.subTest(m):
                    talk.say(m)
                    now = talk.values()
                    self.assertEqual({k: now.get(k) for k in was}, was)

    def test_stock_and_to_dos(self):
        talk = Talk(self, "재고: 컵 40개, 접시 25개", "컵 8개 예약됐어", "컵 8개 깨뜨릴 뻔했어", "접시 5개 팔릴 것 같아")
        self.assertEqual((talk.values()["list1.a1"], talk.values()["list1.a2"]), (40, 25))
        talk = Talk(self, "할 일: 화분 물주기, 세금 신고", "세금 신고 거의 다 했어", "세금 신고는 지은이가 하기로 했어", "세금 신고 아직 못 끝냈어")
        self.assertFalse([k for k in talk.values() if k.endswith(".done")])
        talk.say("세금 신고 끝냈어")
        self.assertEqual(len([k for k in talk.values() if k.endswith(".done")]), 1)


class Waits(unittest.TestCase):
    def test_done_when_it_has_happened(self):
        talk = Talk(self, QUOTE)
        self.assertIn("허락", talk.say("본사가 허락하면 수량 18개로 늘려줘"))
        self.assertEqual(talk.values()["wait.2"], "본사가 허락하면")
        talk.say("본사가 아직 허락 안 했어")
        self.assertEqual(talk.values()["invoice.qty"], 12)
        talk.say("본사가 허락했어")
        self.assertEqual(talk.values()["invoice.total"], 594000)   # 18 x 30,000 and 10% on top
        self.assertNotIn("wait.2", talk.values())

    def test_dropped_when_it_will_not(self):
        talk = Talk(self, QUOTE_EN, "if the client signs, set the discount to 5%", "the client declined, they won't sign")
        self.assertEqual(talk.values()["invoice.discount"], 0)
        self.assertNotIn("wait.2", talk.values())

    def test_what_is_a_condition(self):
        self.assertEqual(speech.waiting("결재가 떨어지면 단가 2만원으로 내려줘"), ("결재가 떨어지면", "단가 2만원으로 내려줘"))
        self.assertEqual(speech.waiting("take 5% off when they pay"), ("when they pay", "take 5% off"))
        for plain in ("괜찮으면 수량 18개로 바꿔줘", "수량이 50개 넘으면 할인 5% 해줘", "시간 되면 단가 2만원으로 고쳐줘", "if possible, set the quantity to 18"):
            with self.subTest(plain):
                self.assertIsNone(speech.waiting(plain))


class Caps(unittest.TestCase):
    def test_the_most_and_the_least(self):
        talk = Talk(self, QUOTE, "할인은 최대 7%까지만", "최소 주문 수량은 10개야")
        self.assertIn("7", talk.say("할인 9%로 해줘"))
        self.assertEqual(talk.values()["invoice.discount"], 0)
        talk.say("수량 6개로")
        self.assertEqual(talk.values()["invoice.qty"], 12)
        self.assertEqual(limits.caps("the discount can be at most 7%"), "<=")


class AllButOne(unittest.TestCase):
    def test_a_quote(self):
        for message, net in (("램프 빼고 다 지워줘", 80000), ("거울만 남겨줘", 70000), ("선반만 남기고 나머지는 빼줘", 150000), ("선반 말고 다 20% 할인", 270000), ("선반이랑 램프 빼고 다 만원씩 올려줘", 310000)):
            with self.subTest(message):
                self.assertEqual(Talk(self, SHELVES, message).values()["list1.net"], net)
        self.assertEqual(Talk(self, SHELVES, "램프 빼줘").values()["list1.items"], "선반, 거울")   # no "다": the one named goes

    def test_other_work(self):
        talk = Talk(self, "To-do: water the plants, file the taxes, call Sam", "everything but the taxes is done", lang="en")
        self.assertEqual(len([k for k in talk.values() if k.endswith(".done")]), 2)
        talk = Talk(self, QUOTE, "급여 계산: 기본급 280만원", "급여만 남기고 다 지워줘")
        self.assertNotIn("invoice.total", talk.values())
        self.assertEqual(talk.values()["payroll.base"], 2800000)

    def test_a_question_spares_nobody(self):
        self.assertIsNone(butone.read("램프 빼고 다 합치면 얼마야?"))


if __name__ == "__main__":
    unittest.main()
