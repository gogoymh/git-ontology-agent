"""A city turned down after "not" and an article ("not the Busan trip, the Daegu trip"), or made into the one that
follows ("change the Busan trip into a Daegu trip", "make the Busan trip a Daegu one"), is not the trip city.
With no other city right after it, it stands."""
import unittest

from tests.test_city_from import Moved, cities
from tests.test_city_question import DAEGU, PLAN, TRIP, Base

NEGATED = "not the Busan trip, the Daegu trip"
INTO = "change the Busan trip into a Daegu trip"
MADE_ONE = "make the Busan trip a Daegu one"


class Turned(Moved):
    TEXTS = ()
    REVERSED = ()

    def test_the_new_city_is_planned(self):
        for text in self.TEXTS:
            with self.subTest(text=text):
                self.moves("en", text)

    def test_the_other_way_round(self):
        for text in self.REVERSED:
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Busan"])


class Negated(Turned):
    TEXTS = (NEGATED, "Not the Busan trip but the Daegu trip", "not the Busan trip, Daegu",
             "it's not the Busan trip, it's the Daegu trip", "not my Busan trip but rather a Daegu one",
             "not the Busan trip, the Daegu trip?")
    REVERSED = ("not the Daegu trip, the Busan trip",)


class Into(Turned):
    TEXTS = (INTO, "turn the Busan trip into a Daegu trip", "convert Busan into Daegu",
             "Can you change the Busan trip into a Daegu trip?", "Could you turn the Busan trip into a Daegu one?")
    REVERSED = ("change the Daegu trip into a Busan trip",)


class MadeOne(Turned):
    TEXTS = (MADE_ONE, "make the Busan trip a Daegu trip", "make the Busan trip a Daegu one?",
             "Can you make our Busan trip a Daegu one?")
    REVERSED = ("make the Daegu trip a Busan one",)


class Cli(Base):
    def test_it_prints_the_daegu_plan(self):
        for text in (NEGATED, INTO, MADE_ONE):
            with self.subTest(text=text):
                out = self.cli(TRIP, text)
                self.assertIn(DAEGU, out)
                self.assertNotIn("already Busan", out)


class Kept(Base):
    def test_with_no_other_city_right_after_it_the_city_is_read(self):
        for text in ("not the Busan hotel, a cheaper one", "make the Busan trip a short one",
                     "change the Busan trip into a two-day one", "not the Busan trip",
                     "make the Busan trip a day trip, not Daegu", "plan a Busan trip, not a Busan holiday"):
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Busan"])

    def test_it_is_planned_for_busan(self):
        for text in ("not the Busan hotel, a cheaper one", "make the Busan trip a short one"):
            with self.subTest(text=text):
                agent = self.agent()
                agent.submit(text)
                got = agent.run()[-1]
                self.assertTrue(got.text.startswith(PLAN), got.text)


if __name__ == "__main__":
    unittest.main()
