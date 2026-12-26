"""A quote whose items have no price computes nothing until the prices are said."""
import unittest

from goa import priced
from tests.spec_talk import Talk

BARE = "견적서: 커튼 3개, 이불 2개"


class Priced(unittest.TestCase):
    def total(self, *messages, lang="ko"):
        talk = Talk(self, *messages, lang=lang)
        return next((v for k, v in talk.values().items() if k.endswith(".total")), None)

    def test_asks_and_computes_nothing(self):
        for text, names, lang in ((BARE, ("커튼", "이불"), "ko"), ("견적서: 커튼 네 개, 이불 두 채", ("커튼", "이불"), "ko"), ("커튼 3개랑 이불 2개 견적서 만들어줘", ("커튼", "이불"), "ko"),
                                  ("견적서: 커튼 3개 개당 4만원, 이불 2개", ("이불",), "ko"), ("Invoice: 3 lamps and 2 rugs", ("lamps", "rugs"), "en")):
            with self.subTest(text=text):
                talk = Talk(self, lang=lang)
                said = talk.say(text)
                for name in names:
                    self.assertIn(name, said)
                self.assertEqual(talk.values(), {})

    def test_the_reply_gives_them(self):
        for replies, want in ((("커튼은 4만원, 이불은 7만원",), 286000), (("커튼 4만원 이불 7만원이야",), 286000), (("4만원, 7만원",), 286000), (("둘 다 5만원",), 275000), (("커튼은 4만원", "이불 7만원이야"), 286000),
                              (("커튼은 4만원, 이불은 모두 합쳐서 8만원",), 220000), (("아직 몰라", "커튼은 4만원, 이불은 7만원"), 286000), (("커튼은 4만원, 이불은 7만원, 할인 10%",), 257400)):
            with self.subTest(replies=replies):
                self.assertEqual(self.total(BARE, *replies), want)
        self.assertEqual(self.total("Invoice: 3 lamps, 2 rugs", "lamps are 40000 won and rugs 90000 won", lang="en"), 330000)

    def test_words_beside_the_reply_are_read(self):
        self.assertEqual(self.total("견적서: 커튼 3개 12만원", "개당이야. 그리고 이불 2개 개당 7만원 추가해줘"), 550000)

    def test_a_two_digit_quantity_is_no_price(self):
        self.assertEqual(self.total("견적서: 양초 36개, 이불 2개"), None)
        self.assertEqual(self.total("견적서: 양초 36개, 이불 2개", "양초는 5천원, 이불은 7만원"), 352000)   # (180,000 + 140,000) x 1.1

    def test_a_quote_without_items_keeps_its_defaults(self):
        self.assertEqual(self.total("견적서: 수량 20개"), 2200000)
        self.assertEqual(priced.bare("견적서: 수량 20개, 단가 15000원", ["수량", "단가"]), [])

    def test_how_to_write_one_opens_no_work(self):
        for text, lang, needle in (("청구서 작성 방법 알려줘", "ko", "단가"), ("견적서에 어떤 내용을 적어야 해?", "ko", "수량"), ("How do I make an invoice?", "en", "unit price")):
            with self.subTest(text=text):
                talk = Talk(self, lang=lang)
                self.assertIn(needle, talk.say(text))
                self.assertEqual(talk.values(), {})


if __name__ == "__main__":
    unittest.main()
