"""Questions about the items of a list, categories, a change of every item, and the lists of other kinds than money."""
import unittest

from tests.say_and_check import check, number
from tests.spec_talk import Talk

L = "지출 목록: 숙박 90000원, 주차 6000원, 간식 14000원, 만찬 40000원"        # 150,000
Q = "견적서: 의자 4개 개당 10만원, 책상 2개 개당 30만원"                     # 400,000 + 600,000
F = "간식, 만찬은 식비야"
S = "점수: 하나 72, 두리 96, 세찬 84"                                      # mean 84
K = "재고 표: 연필 12개, 지우개 7개"
B = "가계부: 수입 250만원, 월세 60만원, 식비 40만원"                         # 1,500,000 left
E = "Expenses: hotel 90000, parking 6000, snacks 14000, dinner 40000"


class Questions(unittest.TestCase):
    def test_answers_change_nothing(self):
        check(self, [
            ((L, "큰 순서로 정렬해줘"), [r"(?s)숙박.*만찬.*간식.*주차"], None),
            ((L, "숙박이 전체의 몇 %야?"), ["60"], None),
            ((L, "2만원 넘는 항목만 보여줘"), ["숙박", "만찬"], None),
            ((L, "평균은 얼마야?"), [number(37500)], None),
            ((L, "상위 2개만 알려줘"), [r"(?s)숙박.*만찬"], None),
            ((L, "주차랑 간식 합치면?"), [number(20000)], None),
            ((L, "숙박 빼고 합계는?"), [number(60000)], None),
            ((L, "제일 싼 항목은?"), ["주차", number(6000)], None),
            ((L, "만찬은 주차의 몇 배야?"), [r"6\.67"], None),
            ((Q, "책상 비중은 몇 %야?"), ["60"], None),
            ((Q, "의자 빼면 합계가 얼마야?"), [number(660000)], None),
            ((L, F, "식비 합계는?"), [number(54000)], None),
            ((L, "택배 빼고 합계는?"), ["숙박, 주차, 간식, 만찬"], None),               # no such item: the names there are
        ])
        check(self, [((E, "Sort by amount"), [r"(?s)hotel.*dinner.*snacks.*parking"], None), ((E, "What share is hotel?"), ["60"], None),
                     ((E, "What is the total without hotel?"), [number(60000)], None)], "en")

    def test_a_filter_names_nothing_else(self):
        self.assertNotIn("주차 ", Talk(self, L).say("2만원 넘는 항목만 보여줘").replace("주차: ", "주차 "))

    def test_a_category_leans_on_its_items(self):
        talk = Talk(self, L, F)
        sums = [c for c in talk.agent.repo.read_state("main") if c.value == 54000]
        self.assertEqual(len(sums), 1)
        self.assertLessEqual({"list1.a3", "list1.a4"}, set(sums[0].depends_on))
        self.assertNotIn("list1.a1", sums[0].depends_on)
        talk.say("만찬을 5만원으로 바꿔줘")
        self.assertEqual(talk.values()[sums[0].id], 64000)

    def test_every_item_is_one_correction(self):
        talk = Talk(self, L, "모든 항목을 20% 올려줘")
        self.assertEqual([talk.values()[f"list1.a{i}"] for i in (1, 2, 3, 4)], [108000, 7200, 16800, 48000])
        talk.say("되돌려줘")
        self.assertEqual([talk.values()[f"list1.a{i}"] for i in (1, 2, 3, 4)], [90000, 6000, 14000, 40000])


class Kinds(unittest.TestCase):
    def test_answers(self):
        check(self, [
            ((S, "평균은?"), [number(84)], None), ((S, "1등은 누구야?"), ["두리"], None),
            ((S, "하나를 99로 바꿔줘", "순위 알려줘"), [r"(?s)하나.*두리.*세찬"], None),
            ((S, "하나를 96으로 바꿔줘", "1등은 누구야?"), ["하나", "두리"], None),             # both of a tie
            ((K, "연필 5개 팔렸어", "연필 몇 개 남았어?"), ["7"], None),
            ((K, "연필 20개 팔렸어"), ["12"], None),                                        # more than there is
            (("투표: 산 4표, 바다 6표", "산 3표 추가", "뭐가 이겼어?"), ["산", "7"], None),
            ((B, "저축률은?"), ["60"], None),
            (("A점 7만원, B점 5만 5천원, C점 6만원 중 제일 싼 곳은?",), ["B점"], None),
        ])

    def test_values(self):
        for text, needles in ((B, [number(1500000)]), ("학점 계산: 물리 3학점 4.0, 체육 1학점 3.0", [r"3\.75"]), ("가중평균: 60점 25%, 80점 75%", [number(75)]),
                              ("현금흐름: 1월 +200, 2월 -90, 3월 +40", ["200", "110", "150"]),
                              ("평가표: 갑사 가격 6점 품질 8점, 을사 가격 9점 품질 5점, 가중치 가격 50% 품질 50%", ["갑사", "을사"])):
            with self.subTest(text=text):
                said = Talk(self).say(text)
                for needle in needles:
                    self.assertRegex(said, needle)

    def test_weights_that_are_not_whole_are_said(self):
        self.assertRegex(Talk(self).say("평가표: 갑사 가격 6점 품질 8점, 을사 가격 9점 품질 5점, 가중치 가격 50% 품질 30%"), r"80")


if __name__ == "__main__":
    unittest.main()
