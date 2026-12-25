"""Taking back one value or several corrections, and plans saved, compared and gone back to."""
import unittest

from tests.spec_talk import Talk

QUOTE = "견적서: 수량 8개, 단가 45000원"


class TakingBack(unittest.TestCase):
    def three(self):
        return Talk(self, QUOTE, "수량을 9개로 바꿔줘", "단가를 50000원으로 바꿔줘", "할인율 10%로 바꿔줘")

    def test_one_value_to_its_first(self):
        talk = self.three()
        talk.say("단가만 처음 값으로 돌려줘")
        got = talk.values()
        self.assertEqual((got["invoice.qty"], got["invoice.price"], got["invoice.discount"]), (9, 45000, 10))
        self.assertEqual(got["invoice.total"], 400950)         # 9 x 45,000 x 0.9 x 1.1

    def test_a_number_of_corrections_and_forward_again(self):
        talk = self.three()
        talk.say("최근 두 번 정정 되돌려줘")
        got = talk.values()
        self.assertEqual((got["invoice.qty"], got["invoice.price"], got["invoice.discount"]), (9, 45000, 0))
        self.assertEqual(got["invoice.total"], 445500)
        talk.say("다시 원래대로 해줘")

    def test_more_than_there_are(self):
        talk = Talk(self, QUOTE, "수량을 9개로 바꿔줘")
        said = talk.say("최근 정정 다섯 번 되돌려줘")
        self.assertEqual(talk.values()["invoice.qty"], 8)
        self.assertRegex(said, r"1건|한 번|1번|하나|되돌")

    def test_the_commit_names_what_it_takes_back(self):
        talk = self.three()
        talk.say("최근 두 번 정정 되돌려줘")
        log = talk.agent.repo.git("log", "--format=%B", "main", "req/5")
        self.assertRegex(log, r"Undoes: req\.\d, ?req\.\d")


class Plans(unittest.TestCase):
    def two(self):
        return Talk(self, QUOTE, "이걸 A안으로 저장해줘", "수량을 30개로 바꿔줘", "B안으로 저장해줘")

    def test_compared(self):
        talk = self.two()
        head = talk.head()
        said = talk.say("A안이랑 B안 비교해줘")
        self.assertIn("396,000", said)
        self.assertIn("1,485,000", said)                       # 30 x 45,000 x 1.1
        self.assertEqual(talk.head(), head)

    def test_gone_back_to(self):
        talk = self.two()
        talk.say("A안으로 돌아가줘")
        self.assertEqual(talk.values()["invoice.total"], 396000)
        talk.say("B안으로 바꿔줘")
        self.assertEqual(talk.values()["invoice.total"], 1485000)

    def test_one_that_was_never_saved(self):
        talk = self.two()
        head = talk.head()
        said = talk.say("C안으로 돌아가줘")
        self.assertIn("C안", said)
        self.assertEqual(talk.head(), head)

    def test_planning_a_trip_names_no_plan(self):
        talk = Talk(self, "Plan a trip to Busan, 2 nights", lang="en")
        said = talk.say("Drop the trip to Busan and plan a Daegu trip")
        self.assertNotIn("saved plan", said)


if __name__ == "__main__":
    unittest.main()
