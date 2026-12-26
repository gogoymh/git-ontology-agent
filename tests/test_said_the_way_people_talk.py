"""Schedules, shared bills, spending, to-dos and small sums in everyday words. The amounts are worked out by hand."""
import unittest

from goa import household

from .spec_talk import Talk

PLAN = "일정 짜줘: 기획 3일, 디자인 5일, 개발 10일, 시작일 2027-03-02"


def items(talk):
    return next(v for k, v in talk.values().items() if k.endswith(".items"))


class Lists(unittest.TestCase):
    def test_who_paid_and_who_paid_nothing(self):
        for text, share, names in (
                ("민지랑 준호랑 나랑 셋이 여행 갔는데 내가 숙소 24만원, 민지가 식비 9만원 냈어", 110000, "나, 민지, 준호"),      # 330,000 / 3
                ("넷이서 캠핑 갔는데 현우가 장비 16만원 냈고 소라가 고기 8만원 냈어. 정산해줘", 60000, "현우, 소라, 나머지 1번, 나머지 2번"),
                ("셋이 저녁 먹었는데 내가 9만원 냈어", 30000, "나, 나머지 1번, 나머지 2번")):
            with self.subTest(text=text):
                talk = Talk(self, text)
                self.assertEqual(items(talk), names)
                self.assertIn(share, talk.values().values())

    def test_a_stage_goes_where_it_is_said(self):
        for change, order, end in (("기획이랑 디자인 사이에 검토 2일 넣어줘", "기획, 검토, 디자인, 개발", "2027-03-21"),
                                   ("디자인 끝나면 점검 하루 넣어줘", "기획, 디자인, 점검, 개발", "2027-03-20"),
                                   ("add 1 day of QA between 디자인 and 개발", "기획, 디자인, QA, 개발", "2027-03-20")):
            with self.subTest(change=change):
                talk = Talk(self, PLAN, change)
                self.assertEqual(items(talk), order)
                self.assertIn(end, talk.values().values())     # 18 days from March 2 end on the 19th, and what was added

    def test_two_changes_of_the_things_to_do(self):
        talk = Talk(self, "투두: 1. 원고 쓰기 2. 표 예매 3. 화분 물주기", "빵 사기 추가하고 표 예매는 지워줘")
        self.assertEqual(sorted(v for k, v in talk.values().items() if k.startswith("todo.") and "#" not in k), ["빵 사기", "원고 쓰기", "화분 물주기"])

    def test_days_of_the_week_are_no_meeting_of_tomorrow(self):
        self.assertNotIn("오후 2시", Talk(self).say("일정: 월요일 회의, 화요일 디자인, 수요일 개발"))


class Sums(unittest.TestCase):
    def test_a_story_of_a_sum(self):
        for text, said in (("저녁값 9만원 5명이 나누면 얼마씩이야?", "18,000"),
                           ("대전에서 광주까지 180km를 시속 90km로 가면 얼마나 걸려?", "2시간"),
                           ("800명 중 20명이 가입하면 가입률은?", "2.5%"),
                           ("원가 12000원인데 마진 40% 남기려면 얼마에 팔아야 돼?", "20,000"),
                           ("바닥 4m x 3m에 타일 60x60cm면 몇 장?", "35"),
                           ("월세 55만원, 관리비 12만원, 인터넷 3만원 더하면?", "700,000"),
                           ("직원 두 명 채용하면 회사가 한 달에 얼마 들어? 월급 250만원, 4대보험 9.5%", "5,475,000"),
                           ("2시간 30분짜리 강의를 1.25배속으로 들으면 얼마나 걸려?", "2시간")):
            with self.subTest(text=text):
                self.assertIn(said, str(household.answer(text, "ko")))

    def test_what_belongs_to_work_is_left_alone(self):
        for text in ("단가를 9000원으로 바꿔줘", "의자 3개 추가해줘", "기본급 300만원 급여 계산해줘", "예산 50만원에서 식비 10만원으로 바꿔줘", "월급 300만원 보험 10%로 바꿔줘"):
            with self.subTest(text=text):
                self.assertIsNone(household.answer(text, "ko"))


if __name__ == "__main__":
    unittest.main()
