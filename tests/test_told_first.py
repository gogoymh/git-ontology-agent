"""Nothing is made up: what the user told wins over the sample calendar, a question opens no work, a copy keeps the values,
and a memo beside open work is kept without asking which work it belongs to."""
import unittest

from goa.agent import Agent
from tests.spec_talk import Talk

QUOTE = "견적서: 수량 12개, 단가 30000원"   # 360,000 before VAT, 396,000 with it


class Told(unittest.TestCase):
    def test_the_meeting_the_user_told_of(self):
        talk = Talk(self, "주간 회의는 내일 오전 11시야")
        said = talk.say("내일 회의 언제야?")
        self.assertIn("오전 11시", said)
        self.assertNotIn("예시", said)
        talk = Talk(self, "My meeting tomorrow is at 9:30 am", lang="en")
        self.assertIn("9:30 am", talk.say("When is the meeting?"))

    def test_sample_data_is_called_that_once(self):
        talk = Talk(self)
        self.assertIn("예시 자료", talk.say("내일 회의 언제야?"))
        self.assertNotIn("예시 자료", talk.say("내일 회의 몇 시라고?"))
        self.assertIn("sample", Talk(self, lang="en").say("Plan a business trip to Busan next week"))

    def test_where_goods_go_is_no_trip(self):
        talk = Talk(self, QUOTE)
        said = talk.say("배송비 5000원, 광주로 보내줘")
        self.assertIn("광주", said)
        self.assertEqual(talk.values()["invoice.shipping"], 5000)
        self.assertNotIn("trip.city", talk.values())
        talk.say("광주 말고 대전으로")
        self.assertEqual([v for k, v in talk.values().items() if k.startswith("fact.") and "#" not in k], ["대전"])   # "#" is what it was before


class Asked(unittest.TestCase):
    def test_a_question_without_values_opens_no_work(self):
        for message, word in (("연봉은 어떻게 계산해?", ""), ("대출 이자는 얼마나 나와?", "대출금"), ("How is severance calculated?", "")):
            with self.subTest(message):
                talk = Talk(self, lang="en" if message.isascii() else "ko")
                self.assertIn(word, talk.say(message))
                self.assertEqual(talk.values(), {})

    def test_of_the_total_there_is(self):
        talk = Talk(self, QUOTE)
        was = talk.values()
        self.assertIn("382,932", talk.say("3.3% 떼고 나면 얼마야?"))   # 396,000 less 13,068
        self.assertEqual(talk.values(), was)
        talk.say("60만원 예산에 맞게 수량 늘려줘")
        self.assertEqual((talk.values()["invoice.qty"], talk.values()["invoice.price"]), (18, 30000))   # 18 x 33,000 = 594,000

    def test_an_identical_one(self):
        talk = Talk(self, QUOTE, "동일한 견적 하나 더 만들어줘")
        self.assertEqual(sorted(v for k, v in talk.values().items() if k.split("@")[0] == "invoice.total"), [396000, 396000])


class Beside(unittest.TestCase):
    def open_talk(self, *messages):
        talk = Talk(self, "견적서: 수량 12개, 단가 30000원")
        for m in messages:
            talk.agent.submit(m)
        return talk

    def test_a_memo_beside_open_work(self):
        talk = self.open_talk("단가 25000원으로", "금고 번호는 8812", "할인 10%")
        talk.agent.run()
        self.assertIsNone(talk.agent.pending)
        got = talk.values()
        self.assertEqual((got["invoice.price"], got["invoice.discount"], got["invoice.total"]), (25000, 10, 297000))   # 300,000 less 10% and VAT
        self.assertIn("8812", talk.say("금고 번호가 뭐였지?"))


class Unplaced(unittest.TestCase):
    """Below the 0.8 a relation needs, an order that names nothing is asked about; only a note or a question goes on its own."""

    def test_an_order_that_names_nothing_is_asked_about(self):
        for lang, first, text in (("ko", "견적서: 수량 12개, 단가 8000원", "좀 더 싸게 해줘"), ("ko", "견적서: 수량 12개, 단가 8000원", "그거 다시 손봐줘"),
                                  ("en", "Quote: 12 units at 8000 won each", "make it somewhat cheaper")):
            with self.subTest(text=text):
                talk = Talk(self, lang=lang)
                talk.submit(first)
                talk.submit(text)
                self.assertIsNotNone(talk.agent.pending)

    def test_a_note_or_a_question_is_not(self):
        for text in ("정문 비밀 구호는 초록", "저녁은 뭐가 좋을까?"):
            with self.subTest(text=text):
                talk = Talk(self)
                talk.submit("견적서: 수량 12개, 단가 8000원")
                talk.submit(text)
                self.assertIsNone(talk.agent.pending)


if __name__ == "__main__":
    unittest.main()
