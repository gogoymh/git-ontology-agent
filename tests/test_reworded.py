"""The way people speak of a quote: tiers, ceilings, prices with VAT in them, money first and the rest later. Every total was
worked out by hand from the numbers said: subtotal, less the discount, plus 10% VAT."""
import unittest

from tests.spec_talk import Talk

ONE, ONE_EN = "견적서: 수량 40개, 단가 25000원", "Quote: 40 units at 25000 won"                # 1,100,000 with VAT
MANY, MANY_EN = "견적서: 소파 2개 개당 30만원, 램프 5개 개당 4만원", "Quote: 2 sofas at 300000 won, 5 lamps at 40000 won"     # 880,000


def total(values):
    return next(v for k, v in values.items() if k in ("invoice.total", "list1.total"))


class Changes(unittest.TestCase):
    def after(self, first, lang, *rows):
        for said, want in rows:
            with self.subTest(said=said):
                self.assertEqual(total(Talk(self, first, *said, lang=lang).values()), want)

    def test_one_line(self):
        self.after(ONE, "ko", (["30개 이상이면 5%, 60개 이상이면 12% 할인해줘"], 1045000), (["30개 이상이면 5%, 60개 이상이면 12% 할인해줘", "수량 80개로 바꿔줘"], 1936000),
                   (["단가 33000원인데 부가세 포함이야"], 1320000))
        self.after(ONE_EN, "en", (["the unit price is 33000 with VAT included"], 1320000))

    def test_a_list(self):
        self.after(MANY, "ko", (["소파랑 램프 둘 다 하나씩 추가"], 1254000), (["램프를 스탠드로 바꿔줘. 개당 3만원"], 825000),
                   (["단가가 10만원 넘는 거만 20% 할인해줘"], 748000), (["램프 5개 중에 2개는 불량이라 반품"], 792000))
        self.after(MANY_EN, "en", (["one more of each"], 1254000), (["replace the lamps with stands at 30000 won each"], 825000))


class Questions(unittest.TestCase):
    def test_nothing_is_stored(self):
        for first, said, parts in ((ONE, "총액에서 수수료 2% 떼면 얼마 들어와?", ["1,078,000"]), (ONE, "총액에서 40만원 먼저 받으면 잔금은 얼마야?", ["700,000"]),
                                   (ONE, "영업이익률 20% 나오려면 단가를 얼마로 해야 해? 원가는 16000원", ["20,000"]),
                                   (MANY, "램프 1개 값이 소파의 몇 퍼센트야?", ["13.3"]), (MANY, "소파랑 램프 중에 뭐가 더 비싸?", ["소파"])):
            with self.subTest(said=said):
                talk = Talk(self, first)
                before = talk.values()
                text = talk.say(said)
                for part in parts:
                    self.assertIn(part, text)
                self.assertEqual(talk.values(), before)


if __name__ == "__main__":
    unittest.main()
