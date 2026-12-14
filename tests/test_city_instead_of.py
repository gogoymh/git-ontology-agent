"""A city after "instead of" or "rather than" that another one follows ("instead of the Busan trip, plan a Daegu
trip", "rather than Busan, Daegu"), or one the next city is put "instead" of ("make the Busan trip Daegu instead"),
is not the trip city. With no other city after it, it stands."""
import unittest

from tests.test_city_from import cities
from tests.test_city_question import DAEGU, PLAN, TRIP, Base
from tests.test_city_turned_into import Turned

OF = "instead of the Busan trip, plan a Daegu trip"
THAN = "rather than Busan, Daegu"
ENDS = "make the Busan trip Daegu instead"


class InsteadOf(Turned):
    TEXTS = (OF, "Instead of Busan, plan a Daegu trip", "instead of going to Busan, let's do Daegu",
             "instead of my Busan business trip, a Daegu one", "Instead of the Busan trip, can you plan a Daegu trip?")
    REVERSED = ("instead of the Daegu trip, plan a Busan trip", "plan a Busan trip instead of the Daegu trip")


class RatherThan(Turned):
    TEXTS = (THAN, "Rather than the Busan trip, plan a Daegu trip", "rather than going to Busan, go to Daegu",
             "plan a Daegu trip rather than the Busan trip")
    REVERSED = ("rather than Daegu, Busan", "plan a Busan trip rather than the Daegu trip")


class EndsInstead(Turned):
    TEXTS = (ENDS, "make the Busan trip a Daegu trip instead", "the Busan trip, Daegu instead",
             "Can you make the Busan trip Daegu instead?")
    REVERSED = ("make the Daegu trip Busan instead",)


class Cli(Base):
    def test_it_prints_the_daegu_plan(self):
        for text in (OF, THAN, ENDS):
            with self.subTest(text=text):
                out = self.cli(TRIP, text)
                self.assertIn(DAEGU, out)
                self.assertNotIn("already Busan", out)


class Kept(Base):
    def test_with_no_other_city_after_it_the_city_is_read(self):
        for text in ("instead of the Busan hotel, a cheaper one", "make the Busan trip shorter instead",
                     "plan a Busan trip rather than a holiday", "plan Busan instead, Daegu is too far"):
            with self.subTest(text=text):
                self.assertEqual(cities(text), ["Busan"])

    def test_it_is_planned_for_busan(self):
        for text in ("instead of the Busan hotel, a cheaper one", "make the Busan trip shorter instead"):
            with self.subTest(text=text):
                agent = self.agent()
                agent.submit(text)
                got = agent.run()[-1]
                self.assertTrue(got.text.startswith(PLAN), got.text)


if __name__ == "__main__":
    unittest.main()
