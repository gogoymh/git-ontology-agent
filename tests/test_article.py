"""English templates put no "the" before a name that already starts with a possessive or a determiner."""
import re
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.llm import Offline
from goa.respond import Responder

DETERMINED = ["tomorrow's meeting", "Tomorrow’s meeting", "users' feedback", "my schedule", "Your flight",
              "the report", "a hotel", "an update", "this week", "their budget", "each room", "all hotels"]


def say(kind, **facts):
    return Responder(Offline(), "en").template({"kind": kind, **facts})


def every_sentence(x, y):
    """One reply for each English template that names something, with x and y as the names."""
    both = [x, y]
    return [
        say("supplement", new=[(x, "1"), (y, "2")], redoing=both, working_on=both, unchanged=[(x, "3")]),
        say("supplement", new=[(x, "1")]),
        say("correction", changed=[(x, 1, 2)], redoing=both, dropped=both, working_on=both, unchanged=[(y, "3")]),
        say("correction", changed=[(x, 1, 2)], redoing=both),
        say("correction", changed=[], redoing=both),
        say("independent", answer=[], still_working=both),
        say("progress", working_on=both),
        say("cancel", stopped=x),
        say("clarify", target=x),
        say("final", plan=[("p", "v")], provenance=[(x, "1", "second", "changed"), (y, "2", "third", "added")],
            conflicts=[(x, "a", "b")]),
    ]


class Sweep(unittest.TestCase):
    def test_no_article_before_a_determined_name(self):
        for name in DETERMINED:
            for text in every_sentence(name, name):
                with self.subTest(name=name, text=text):
                    self.assertNotRegex(text, r"(?i)\bthe " + re.escape(name))
                    self.assertIn(name.lower(), text.lower())

    def test_sentence_starts_with_a_capital(self):
        for text in every_sentence("tomorrow's meeting", "my schedule"):
            with self.subTest(text=text):
                self.assertNotRegex(text, r"(^|[.?] )[a-z]")


class Article(unittest.TestCase):
    def test_plain_name_keeps_the_article(self):
        self.assertEqual(say("clarify", target="Busan trip plan"),
                         "Should I apply this to the Busan trip plan in progress, or handle it separately?")
        self.assertEqual(say("cancel", stopped="Busan trip plan"), "Stopped the Busan trip plan.")
        self.assertEqual(say("supplement", unchanged=[("budget", "₩500,000")]), "The budget is already ₩500,000.")

    def test_one_article_covers_plain_names(self):
        self.assertEqual(say("progress", working_on=["hotel candidates", "hotel", "total"]),
                         "Now working on the hotel candidates, hotel and total.")

    def test_only_names_that_need_it_get_one(self):
        for names, said in ((["Busan trip plan", "tomorrow's meeting"], "the Busan trip plan and tomorrow's meeting"),
                            (["tomorrow's meeting", "Busan trip plan"], "tomorrow's meeting and the Busan trip plan")):
            self.assertEqual(say("progress", working_on=names), f"Now working on {said}.")

    def test_a_word_that_only_looks_like_a_determiner(self):
        for name in ("theme", "answer list", "thesis", "bus schedule"):
            self.assertEqual(say("cancel", stopped=name), f"Stopped the {name}.")


class EndToEnd(unittest.TestCase):
    """R1 trip, R2 independent meeting question, R3 a supplement on R2 that the agent asks about."""

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.agent = Agent(tmp, lang="en")
        self.agent.submit("Plan my Busan business trip next week")
        self.agent.tick()
        self.agent.submit("By the way, what time is tomorrow's meeting?")
        [self.asked] = self.agent.submit("keep it quiet")

    def test_clarify(self):
        self.assertEqual(self.asked.text,
                         "Should I apply this to tomorrow's meeting in progress, or handle it separately?")

    def test_still_working(self):
        [got] = self.agent.submit("yes, apply it")
        self.assertEqual(got.text, "Noted “keep it quiet”. Still working on tomorrow's meeting.")


if __name__ == "__main__":
    unittest.main()
