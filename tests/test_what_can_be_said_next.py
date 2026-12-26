"""Words that cannot be read: the reply shows sentences about the work there is, and each of them does something."""
import re
import unittest

from .spec_talk import SPECS, Talk, request

WORKS = ("invoice", "payroll", "loan", "savings", "roi", "severance", "electricity", "staffing", "traveltime", "breakeven")


class Shown(unittest.TestCase):
    def test_the_sentences_shown_work(self):
        for name in WORKS:
            with self.subTest(work=name):
                self.assertIn(name, SPECS)
                talk = Talk(self, request(name))
                before = talk.values()
                shown = re.findall(r"[‘“]([^’”]{4,60})[’”]", talk.say("으으음 그거 저거 거시기"))
                shown = [s for s in shown if "거시기" not in s]
                self.assertGreaterEqual(len(shown), 2)
                self.assertEqual(talk.values(), before)
                for sentence in shown[:3]:
                    other = Talk(self, request(name))
                    told = other.say(sentence)
                    self.assertNotIn("거시기", told)
                    if sentence.endswith("?"):
                        self.assertEqual(other.values(), before, sentence)
                        self.assertRegex(told, r"\d")
                    else:
                        self.assertNotEqual(other.values(), before, sentence)


if __name__ == "__main__":
    unittest.main()
