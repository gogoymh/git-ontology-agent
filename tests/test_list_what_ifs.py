"""A what-if of a list answers with what the change would come to and stores nothing, and a question of its items is answered at once."""
import unittest

from .list_talk import EN, KO, begin, state


class Supposed(unittest.TestCase):
    def asked(self, first, lang, rows):
        shape, items = first
        base = begin(self, shape, items, lang).packed()
        was = state(base)
        for text, said in rows:
            with self.subTest(said=text):
                talk = base.again(self)
                self.assertRegex(talk.say(text), said)
                self.assertEqual(state(talk), was)

    def test_the_result_is_told_and_nothing_is_stored(self):
        for shapes, lang, ask in ((KO, "ko", ("{} {}이면 어떻게 돼?", "{} 빼면 어떻게 돼?")), (EN, "en", ("What if {} is {}?", "What would it be without {}?"))):
            for kind in ("spent", "score", "stock", "agenda", "plan", "split", "subs"):
                shape = shapes[kind]
                (a, x), (b, y), (c, z) = shape[2]
                base = begin(self, shape, shape[2], lang).packed()
                was = state(base)
                for text, to in ((ask[0].format(b, shape[1].format(y + shape[3])), ((a, x), (b, y + shape[3]), (c, z))), (ask[1].format(b), ((a, x), (c, z)))):
                    then = state(begin(self, shape, to, lang))
                    key = next(k for k in ("list1.end", "list1.share", "list1.mean", "list1.total") if k in then)
                    with self.subTest(kind=kind, said=text):
                        talk = base.again(self)
                        reply = talk.say(text)
                        value = then[key]
                        self.assertIn(f"{value:,}" if isinstance(value, int) else f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else value, reply)
                        self.assertEqual(state(talk), was)

    def test_items_beside_each_other(self):
        self.asked((KO["spent"], KO["spent"][2]), "ko", (("숙박이랑 연료 차이가 얼마야?", "50,000"), ("간식이 연료보다 비싸?", "^아니요"), ("연료는 몇 번째로 비싸?", "2번째"), ("중앙값 알려줘", "40,000"), ("숙박 빼고 나머지 합은?", "47,000"), ("총 20만원 중에 얼마 남아?", "63,000")))
        self.asked((EN["score"], EN["score"][2]), "en", (("What is the difference between Mia and Noah?", r"\b17\b"), ("Is Owen first?", "^Yes"), ("Did Mia win?", "^No"), ("What is the median?", r"\b81\b"), ("How many scored at least 80?", "^2 of 3"), ("Sort them from smallest to largest", r"(?s)Noah.*Mia.*Owen")))

    def test_what_is_asked_of_one_kind(self):
        self.asked((KO["split"], KO["split"][2]), "ko", (("유진이는 얼마 내야 돼?", "보낼 돈도 받을 돈도 없습니다"), ("재민은 누구한테 얼마 보내야 해?", "보라에게 15,000"), ("보라는 얼마 받아?", "15,000")))
        self.asked((KO["ledger"], KO["ledger"][2]), "ko", (("관리비가 월급의 몇 퍼센트야?", "6.8%"), ("매달 260만원 남기려면 학원비 얼마까지 써야 해?", "290,000"), ("1년이면 얼마 모여?", "30,480,000")))
        self.asked((KO["series"], KO["series"][2]), "ko", (("제일 많이 오른 달은?", "^5월"), ("6월 성장률은?", "10%")))
        self.asked((EN["plan"], EN["plan"][2]), "en", (("If we start a week late, when does it end?", "2027-05-24"), ("When does writing finish?", "2027-05-14"), ("Which stage takes the longest?", "^writing")))
        self.asked((EN["recipe"], EN["recipe"][2]), "en", (("How much rice do I need for 6?", "540"),))


if __name__ == "__main__":
    unittest.main()
