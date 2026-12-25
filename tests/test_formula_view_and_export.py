"""How a value was worked out, JSON, and the language of the answers, for every built-in spec."""
import json
import re
import unittest

from goa import language
from goa.agent import Agent
from tests.spec_talk import SPECS, Talk, request, skill

QUOTE = "견적서: 수량 6개, 단가 30000원"


def document(said):
    return json.loads(re.search(r"```json\n(.*?)\n```", said, re.S).group(1))


class EverySpec(unittest.TestCase):
    def test_json_and_formula(self):
        for name in sorted(SPECS):
            with self.subTest(spec=name):
                s, talk = skill(name), Talk(self, request(name))
                head, held = talk.head(), talk.values()
                rows = {r["name"]: r["value"] for r in document(talk.say("JSON으로 내보내줘"))["values"]}
                for cid, v in held.items():
                    if isinstance(v, (int, float)) and "#" not in cid:
                        self.assertEqual(rows[s.label(cid)], v)
                out = [c for c in s.work if isinstance(held.get(c), (int, float))]
                if out:
                    said = talk.say(f"{s.label(out[-1])} 공식 알려줘")
                    self.assertIn("계산식:", said)
                    self.assertIn(format(held[out[-1]], ","), said)
                self.assertEqual(talk.head(), head)


class Formula(unittest.TestCase):
    def test_names_and_numbers(self):
        talk = Talk(self, QUOTE)
        self.assertIn("공급가액 + 세액 = 180,000 + 18,000 = 198,000", talk.say("합계 금액 계산식 보여줘"))
        self.assertIn("(기본값)", talk.say("세액은 어떻게 계산한 거야?"))

    def test_brackets_that_matter_are_kept(self):
        talk = Talk(self, "몫 = (가 + 나) / (다 - (라 - 1)), 가 1, 나 2, 다 5, 라 2")
        self.assertIn("(1 + 2) ÷ (5 − (2 − 1)) = 0.75", talk.say("몫 계산식 보여줘"))

    def test_net_gross_and_rate(self):
        talk = Talk(self, QUOTE)
        self.assertRegex(talk.say("부가세 제외하면 얼마야?"), "공급가액은 180,000")
        self.assertRegex(talk.say("부가세 포함하면 얼마야?"), "합계 금액은 198,000")
        self.assertIn("10%", talk.say("부가세율은 몇 프로로 적용된 거야?"))


class Language(unittest.TestCase):
    def test_changed_kept_and_changed_back(self):
        talk = Talk(self, QUOTE)
        numbers = {c: v for c, v in talk.values().items() if isinstance(v, (int, float))}
        talk.say("이제부터 영어로 대답해줘")
        self.assertEqual({c: v for c, v in talk.values().items() if isinstance(v, (int, float))}, numbers)
        self.assertIn("The grand total is 198,000", talk.say("합계 얼마야?"))
        talk.agent = Agent(talk.path)                          # opened again with no language asked for
        self.assertEqual(talk.agent.lang, "en")
        self.assertIn("incl. VAT", talk.say("표로 보여줘"))
        talk.say("Please answer in Korean")
        self.assertIn("합계 금액은 198,000", talk.say("합계 얼마야?"))

    def test_in_the_middle_of_the_work(self):
        talk = Talk(self)
        talk.submit(QUOTE)
        talk.submit("영어로 답해줘")
        self.assertIn("Here is the result", " ".join(a.text for a in talk.agent.run()))

    def test_work_in_a_language_is_no_such_request(self):
        for text in ("영어로 이메일 써줘", "영어 수업 6주 계획", "이 문장을 영어로 번역해줘", "Write the invoice in English for Kim", "한국어 교재 3권 견적"):
            with self.subTest(text=text):
                self.assertEqual(language.asked(text), "")


if __name__ == "__main__":
    unittest.main()
