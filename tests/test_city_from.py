"""A city the message moves away from ("부산에서 대구로 바꿔줘", "change it from Busan to Daegu") is not the trip
city: only the one it moves to is read, asked as a question or not. With no new city after it the first one
stands ("부산에서 하는 출장")."""
import unittest

from goa.skills import TripSkill
from tests.test_city_question import DAEGU, KO_DAEGU, KO_SAMPLE, KO_TRIP, TRIP, Base, cannot

SAID = ("Changed the trip city to Daegu. Dropping the KTX, hotel candidates, hotel and total found for Busan and "
        "redoing them for Daegu.")
KO_SAID = ("출장지를 대구로 바꿨습니다. 부산 기준으로 찾던 KTX, 숙소 후보, 숙소, 합계는 버리고 대구 기준으로 다시 "
           "찾고 있습니다.")


def cities(text, lang="en"):
    return [c.value for c in TripSkill(lang).interpret(text, "req.2", None, 1) if c.id == "trip.city"]


class Moved(Base):
    def moves(self, lang, text):
        """`text`, sent while the Busan trip is open, turns it into a Daegu trip."""
        trip, said, plan, city = (KO_TRIP, KO_SAID, KO_DAEGU, "대구") if lang == "ko" else (TRIP, SAID, DAEGU, "Daegu")
        agent = self.agent(lang, trip)
        [got] = agent.submit(text)
        self.assertEqual((got.relation, got.text), ("k2", said))
        self.assertEqual(agent.open_tasks()[0].title, "대구 출장 일정" if lang == "ko" else "Daegu trip plan")
        last = agent.run()[-1]
        self.assertEqual(last.kind, "final")
        self.assertTrue(last.text.startswith(plan), last.text)
        self.assertEqual(self.held(agent, "main")["trip.city"], city)


class Korean(Moved):
    TEXTS = ("부산에서 대구로 바꿔줘", "출장지를 부산에서 대구로 변경해줘", "부산 출장에서 대구 출장으로 바꿔줘")

    def test_the_new_city_is_planned(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.moves("ko", text)

    def test_with_nothing_open(self):
        agent = self.agent("ko")
        agent.submit("부산에서 대구로 바꿔줘")
        got = agent.run()[-1]
        self.assertEqual(got.text, KO_DAEGU + KO_SAMPLE)

    def test_cli(self):
        out = self.cli(KO_TRIP, "부산에서 대구로 바꿔줘", lang="ko")
        self.assertIn(KO_DAEGU, out)
        self.assertNotIn("출장지는 이미 부산", out)


class English(Moved):
    TEXTS = ("Change it from Busan to Daegu", "change the trip city from Busan to Daegu",
             "Move the trip from Busan to Daegu")

    def test_the_new_city_is_planned(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.moves("en", text)

    def test_cli(self):
        out = self.cli(TRIP, "Change it from Busan to Daegu")
        self.assertIn(DAEGU, out)
        self.assertNotIn("already Busan", out)


class Asked(Moved):
    def test_a_question_that_moves_the_city_changes_the_plan(self):
        for lang, text in (("ko", "출장지를 부산에서 대구로 바꿔줄래?"), ("ko", "부산에서 대구로 바꿔서 알려줘"),
                           ("en", "Can you change it from Busan to Daegu?")):
            with self.subTest(text=text):
                self.moves(lang, text)

    def test_a_question_about_something_else_is_still_no_change(self):
        for lang, text in (("en", "How far is it from Busan to Daegu?"), ("en", "Why did it go from Busan to Daegu?"),
                           ("ko", "부산에서 대구까지 얼마나 걸려?")):
            with self.subTest(text=text):
                agent = self.agent(lang, KO_TRIP if lang == "ko" else TRIP)
                before = self.held(agent, "req/1")
                agent.submit(text)
                self.assertEqual(self.held(agent, "req/1"), before)
                self.assertIn(cannot(lang, text), " ".join(a.text for a in agent.run()))
                self.assertEqual(self.held(agent, "main")["trip.city"], "부산" if lang == "ko" else "Busan")


class Kept(Base):
    def test_with_no_new_city_after_it_the_city_is_read(self):
        for text in ("부산에서 하는 출장", "부산에서 하는 출장 일정 짜줘", "부산에서 일정 짜줘",
                     "부산에서 하는 출장인데 대구도 들러줘", "a trip from Busan", "Plan the trip from Busan, add a day to it", "대구로 바꿔줘, 부산에서 말고"):
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Daegu" if text.startswith("대구로") else "Busan"])

    def test_it_is_planned_for_busan(self):
        agent = self.agent("ko")
        agent.submit("부산에서 하는 출장 일정 짜줘")
        got = agent.run()[-1]
        self.assertIn("서울→부산", got.text)


if __name__ == "__main__":
    unittest.main()
