"""Batch questions through Agent.submit, including the persisted pieces of repeated work."""
import unittest

from tests.spec_talk import Talk


NAMES = ("Alder", "Birch", "Cedar", "Dogwood", "Elm", "Fir", "Ginkgo", "Hazel", "Ivy", "Juniper",
         "Kapok", "Larch", "Maple", "Nutmeg", "Oak", "Pine", "Quince", "Rowan", "Spruce", "Teak", "Willow")
AMOUNTS = (1100, 2200, 3300, 4400, 5500, 6600, 7700, 8800, 9900, 11000,
           12100, 13200, 14300, 15400, 16500, 17600, 18700, 19800, 20900, 22000)


def quote(index):
    prefix = "New quote" if index else "Quote"
    return f"{prefix} for {NAMES[index]}: {index + 1} units at 1000 won each"


def named(names):
    return "Add " + ", ".join(f"{name} quote total" for name in names[:-1]) + f", and {names[-1]} quote total"


def batch_conversation(case):
    talk = Talk(case, quote(0), quote(1), lang="en")
    before = talk.head()
    two = talk.say("Add up the two quote totals")
    if talk.head() != before:
        raise AssertionError("A sum wrote to main")
    for index in range(2, 20):
        talk.say(quote(index))
    return talk, two


class Batch(unittest.TestCase):
    def test_twenty_named_or_all(self):
        talk, two = batch_conversation(self)
        self.assertIn("3,300", two)
        before = (talk.head(), talk.values())
        values = sorted(v for k, v in before[1].items() if k.partition("@")[0] == "invoice.total" and "#" not in k)
        self.assertEqual(values, list(AMOUNTS))
        for question in (named(NAMES[:20]), "Add up all quote totals", "Sum all work results"):
            with self.subTest(question=question):
                answer = talk.say(question)
                self.assertIn("231,000 won", answer)
                self.assertEqual(answer.count(" + "), 19)
                for name, amount in zip(NAMES, AMOUNTS):
                    self.assertRegex(answer, rf"{name} [^+]+ {amount:,} won")
                self.assertEqual((talk.head(), talk.values()), before)

        for question in (named(("Alder", "Birch", "Missing")), "Add the quote total and the first quote total",
                         "Add the first quote total and the 22nd quote total", "Add the R1 quote total and the R1 quote total"):
            self.assertIn("identify every result", talk.say(question), question)
        self.assertEqual((talk.head(), talk.values()), before)
        self.assertIn("3,300 won", talk.say("Add the R1 quote total and the R2 quote total"))

        talk.say(quote(20))
        before = talk.head()
        for question in (named(NAMES), "Add up all quote totals"):
            answer = talk.say(question)
            self.assertIn("up to 20", answer)
            self.assertNotIn(" + ", answer)
        self.assertEqual(talk.head(), before)

    def test_open_and_finished_are_counted_once(self):
        talk = Talk(self, "견적서: 수량 8개, 단가 25000원")
        talk.submit("새 견적서: 수량 5개, 단가 1000원")
        before = talk.head()
        answer = talk.submit("첫 번째 견적 합계와 두 번째 견적 합계를 합산해줘")
        self.assertIn("225,500원", answer)
        self.assertIn("작업이 끝나지 않아", answer)
        self.assertEqual(talk.head(), before)
        talk.agent.run()
        answer = talk.say("두 견적서 합계를 더하면 얼마야?")
        self.assertIn("225,500원", answer)
        self.assertNotIn("작업이 끝나지 않아", answer)


if __name__ == "__main__":
    unittest.main()
