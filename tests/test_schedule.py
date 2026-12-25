"""Schedules: planned from either end, moved, run side by side, held to a last day, and asked about. Days worked out by hand."""
import datetime
import unittest

from goa import stages
from tests.say_and_check import check
from tests.spec_talk import Talk

PLAN = "일정 짜줘: 조사 4일, 디자인 6일, 구축 8일, 시작일 2027-03-02"     # 03-02~05, 03-06~11, 03-12~19
EN = "Schedule: research 4 days, design 6 days, coding 8 days, start 2027-03-02"


class Questions(unittest.TestCase):
    def test_answers_change_nothing(self):
        check(self, [
            ((PLAN, "2027-03-25까지 끝내려면 디자인은 며칠까지 가능해?"), [r"12일"], None),        # 4 + 12 + 8 = 24 days
            ((PLAN, "2027-03-25까지 끝내려면 언제 시작해야 해?"), ["2027-03-08"], None),
            ((PLAN, "2027-03-04까지 끝내려면 구축은 며칠까지 가능해?"), ["맞출 수 없"], None),
            ((PLAN, "3월 8일에는 무슨 작업 해?"), ["디자인", "3일째"], None),
            ((PLAN, "4월 8일에는 뭐 하고 있어?"), ["끝난 뒤", "2027-03-19"], None),
            ((PLAN, "일정 전체는 며칠이야?"), ["18일"], None),
            ((PLAN, "디자인은 며칠 걸려?"), ["6일", "2027-03-06~2027-03-11"], None),
            ((PLAN, "하루에 30만원이면 전체 비용이 얼마야?"), ["5,400,000"], None),
            ((PLAN, "디자인을 사흘 늦추면 언제 끝나?"), ["2027-03-22"], None),
        ])
        check(self, [((EN, "How long can design take to finish by 2027-03-25?"), ["12 days"], None),
                     ((EN, "What are we doing on March 8?"), ["design"], None),
                     ((EN, "What if design is delayed by 3 days?"), ["2027-03-22"], None)], "en")

    def test_weekdays(self):
        # 2027-03-02 is a Tuesday: research 2~5, design 8~15, coding 16~25
        check(self, [((PLAN + ", 평일만", "전체 며칠 걸려?"), ["18일", "2027-03-25"], None),
                     ((PLAN + ", 평일만", "3월 6일에 뭐 하고 있어?"), ["주말"], None)])


class Changes(unittest.TestCase):
    def days(self, talk):
        v = talk.values()
        return [(v[f"list1.b{i}"][5:], v[f"list1.e{i}"][5:]) for i in (1, 2, 3)]

    def test_a_delay_moves_what_comes_after_only(self):
        talk = Talk(self, PLAN)
        first = {c.id: (c.value, c.from_, c.at) for c in talk.agent.repo.read_state("main") if c.id in ("list1.b1", "list1.e1", "list1.d1")}
        talk.say("디자인을 사흘 늦춰줘")
        self.assertEqual(self.days(talk), [("03-02", "03-05"), ("03-09", "03-14"), ("03-15", "03-22")])
        self.assertEqual({c.id: (c.value, c.from_, c.at) for c in talk.agent.repo.read_state("main") if c.id in first}, first)
        self.assertEqual(sorted(talk.agent.repo.read_state("main").get("list1.b2").depends_on), ["list1.basis", "list1.e1", "list1.lag2"])
        talk.say("디자인을 하루 앞당겨줘")
        self.assertEqual(self.days(talk)[1], ("03-08", "03-13"))
        talk.say("되돌려줘")
        self.assertEqual(self.days(talk)[1], ("03-09", "03-14"))

    def test_side_by_side_and_back(self):
        talk = Talk(self, PLAN, "디자인이랑 구축을 동시에 진행해줘")
        self.assertEqual(self.days(talk), [("03-02", "03-05"), ("03-06", "03-11"), ("03-06", "03-13")])
        self.assertEqual(talk.values()["list1.end"], "2027-03-13")
        talk.say("되돌려줘")
        self.assertEqual(self.days(talk)[2], ("03-12", "03-19"))

    def test_side_by_side_in_english(self):
        for text in ("Do design and coding at the same time", "Please run design and coding in parallel", "Do design and coding together"):
            with self.subTest(text=text):
                self.assertEqual(self.days(Talk(self, EN, text, lang="en"))[2], ("03-06", "03-13"))

    def test_what_follows_waits_for_the_longer_one(self):
        talk = Talk(self, PLAN, "조사하고 디자인을 동시에 진행해줘")
        self.assertEqual(self.days(talk), [("03-02", "03-05"), ("03-02", "03-07"), ("03-08", "03-15")])

    def test_the_whole_and_its_ends(self):
        talk = Talk(self, PLAN, "일정을 일주일 늦춰줘")
        self.assertEqual(talk.values()["list1.start"], "2027-03-09")
        talk.say("종료일을 2027-03-31로 맞춰줘")
        self.assertEqual((talk.values()["list1.start"], talk.values()["list1.end"]), ("2027-03-14", "2027-03-31"))
        talk.say("되돌려줘")
        self.assertEqual(talk.values()["list1.start"], "2027-03-09")

    def test_planned_back_from_the_last_day(self):
        talk = Talk(self, "일정 짜줘: 조사 1주, 구축 10일, 종료일 2027-04-30에 맞춰서 역산해줘")
        v = talk.values()
        self.assertEqual((v["list1.start"], v["list1.b2"], v["list1.end"]), ("2027-04-14", "2027-04-21", "2027-04-30"))
        talk.say("구축을 12일로 바꿔줘")
        self.assertEqual((talk.values()["list1.start"], talk.values()["list1.end"]), ("2027-04-12", "2027-04-30"))
        talk.say("시작일을 2027-04-01로 바꿔줘")
        self.assertEqual((talk.values()["list1.start"], talk.values()["list1.end"]), ("2027-04-01", "2027-04-19"))
        talk.say("되돌려줘")
        self.assertEqual((talk.values()["list1.start"], talk.values()["list1.end"]), ("2027-04-12", "2027-04-30"))

    def test_a_last_day_holds_a_change_back(self):
        talk = Talk(self, PLAN, "3월 22일까지는 끝나야 해")
        self.assertEqual(talk.agent.repo.read_state("main").get("limit.2").value, "list1.end <= 2027-03-22")
        said = talk.say("구축을 12일로 바꿔줘")
        self.assertIn("2027-03-23", said)
        self.assertRegex(said, r"최댓값은 11")
        self.assertEqual(talk.values()["list1.d3"], 8)
        talk.say("그래도 바꿔줘")
        self.assertEqual(talk.values()["list1.end"], "2027-03-23")

    def test_next_week_begins_on_monday(self):
        today = datetime.date.today()
        monday = today + datetime.timedelta(7 - today.weekday())
        for when in ("시작일 다음 주 월요일", "다음 주부터 시작"):
            with self.subTest(when=when):
                self.assertEqual(Talk(self, f"일정 짜줘: 조사 4일, 구축 2일, {when}").values()["list1.start"], monday.isoformat())


class Days(unittest.TestCase):
    def test_from_either_end_it_is_the_same(self):
        rows = [[3, 0, 0], [5, 2, 0], [4, 0, 2], [1, 0, 0]]
        for weekdays in (False, True):
            for k in range(7):
                finish = datetime.date(2027, 5, 10 + k)
                first = stages.first_day(finish, rows, weekdays)
                self.assertLessEqual(stages.last_day(first, rows, weekdays), finish)
                self.assertGreater(stages.last_day(first + datetime.timedelta(3 if weekdays else 1), rows, weekdays), finish)


if __name__ == "__main__":
    unittest.main()
