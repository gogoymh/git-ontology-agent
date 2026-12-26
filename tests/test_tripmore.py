"""More that is said of a planned trip: the price of one night, a rating, costs of its own, no hotel, more people, and what
there is no data for. Amounts by hand: KTX 120,000 both ways and 160,000 of extras; Busan hotels A 90,000 (4.5), B 130,000
(4.6) and C 210,000 (4.8) a night; Daegu's fare is 90,000 both ways with 140,000 of extras."""
import unittest

from tests.spec_talk import Talk

BUSAN = "부산 출장 계획 짜줘"
EN = "Plan my Busan business trip"


class Conditions(unittest.TestCase):
    def after(self, first, *rows):
        for said, hotel, total in rows:
            with self.subTest(said=said):
                v = Talk(self, first, *said, lang="en" if first == EN else "ko").values()
                self.assertIn(hotel, str(v.get("plan.hotel")))
                self.assertIn(total, str(v.get("plan.total")))

    def test_hotels(self):
        self.after(BUSAN, (["숙소는 1박에 14만원 이하로 해줘"], "숙소 B", "54만원"), (["숙소는 하룻밤에 9만원까지만"], "숙소 A", "46만원"),
                   (["평점 4.5 이상으로 해줘", "예산 60만원으로 해줘"], "숙소 B", "54만원"), (["평점 4.7 이상 중에 가장 싼 숙소로 바꿔줘"], "숙소 C", "70만원"),
                   (["호텔은 필요 없어"], "", "28만원"), (["당일로 다녀올게"], "", "28만원"))
        self.after(EN, (["keep the hotel under 140000 won a night"], "Hotel B", "540,000"), (["I'm staying with my sister"], "", "280,000"))

    def test_costs(self):
        self.after(BUSAN, (["간식비 2만원도 넣어줘"], "숙소 C", "72만원"), (["식비 하루 2만원 추가해줘"], "숙소 C", "76만원"),
                   (["간식비 2만원도 넣어줘", "되돌려줘"], "숙소 C", "70만원"), (["간식비 2만원도 넣어줘", "선물비 3만원 추가해줘"], "숙소 C", "75만원"),
                   (["간식비 2만원도 넣어줘", "간식비 빼줘"], "숙소 C", "70만원"))

    def test_people_and_days(self):
        self.after(BUSAN, (["동료 한 명 더 같이 가"], "숙소 C", "82만원"))
        self.assertIn("목", Talk(self, BUSAN, "월요일 말고 목요일에 출발해").values()["plan.train"])

    def test_the_last_condition_is_taken_back(self):
        self.after(BUSAN, (["숙소는 1박에 14만원 이하로 해줘", "그 조건 빼줘"], "숙소 C", "70만원"))


class Unknown(unittest.TestCase):
    def test_no_data_is_said_and_the_plan_stays(self):
        for said, part in (("비행기로 갈게", "비행기"), ("광주에서 출발할래", "광주"), ("저녁 기차로 바꿔줘", "저녁"), ("부산 말고 여수로 가자", "여수")):
            with self.subTest(said=said):
                talk = Talk(self, BUSAN)
                before = talk.values()
                text = talk.say(said)
                self.assertIn(part, text)
                self.assertRegex(text, "자료가? ?(?:없|에 없)")
                self.assertEqual(talk.values(), before)

    def test_a_question_changes_nothing(self):
        for said, part in (("세 명이 가면 얼마야?", "94만원"), ("언제 돌아와?", "목요일")):     # 120,000 * 3 + 420,000 + 160,000
            with self.subTest(said=said):
                talk = Talk(self, BUSAN)
                before = talk.values()
                self.assertIn(part, talk.say(said))
                self.assertEqual(talk.values(), before)


if __name__ == "__main__":
    unittest.main()
