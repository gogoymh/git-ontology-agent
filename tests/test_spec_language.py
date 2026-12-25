"""GOA-29: how specs read numbers, what they refuse, and what they can compute. Expected values are worked out by hand."""
import copy
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa.agent import Agent
from goa.ontology import CONFIRMED, CONSTRAINT, Claim, State
from goa.specskill import BUILTIN_DIR, SpecError, check_examples, check_spec, evaluate, read_numbers

KEYS = [("qty", ["개", "수량"]), ("price", ["단가", "원"])]


def spec(name):
    with open(os.path.join(BUILTIN_DIR, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


class Zeros(unittest.TestCase):
    def test_empty_looking_values_survive_state_yaml_with_their_type(self):
        for value in (0, 0.0, False, "", []):
            with self.subTest(value=value):
                state = State()
                state.put(Claim("a.b", CONSTRAINT, value, "req.1", CONFIRMED, [], "l", 1))
                back = State.from_yaml(state.to_yaml()).get("a.b").value
                self.assertEqual((type(back), back), (type(value), value))
        self.assertFalse(Claim("a.b", CONSTRAINT, 0).same(Claim("a.b", CONSTRAINT, None)))
        self.assertFalse(Claim("a.b", CONSTRAINT, 1).same(Claim("a.b", CONSTRAINT, True)))

    def test_a_state_written_before_reads_a_missing_value_as_none(self):
        state = State()
        state.put(Claim("a.b", CONSTRAINT, None, "req.1"))
        self.assertNotIn("value", state.to_yaml())
        self.assertIsNone(State.from_yaml(state.to_yaml()).get("a.b").value)


class Numbers(unittest.TestCase):
    def test_reading(self):
        for text, want in (("단가 150만원,수량 3개", {"price": 1500000, "qty": 3}), ("수량 -5개", {"qty": -5}),
                           ("수량 20-30개", {}), ("수량 1/2개", {}), ("단가 15,00원", {}),
                           ("수량은 20개 말고 30개", {"qty": 30}), ("단가 15,000원", {"price": 15000})):
            with self.subTest(text=text):
                self.assertEqual(read_numbers(text, KEYS), want)

    def test_a_keyword_two_inputs_share_binds_to_neither(self):
        self.assertEqual(read_numbers("재고 12개", [("a", ["재고"]), ("b", ["재고"])]), {})

    def test_an_example_that_expects_true_is_not_met_by_one(self):
        s = spec("event")
        s["examples"] = [{"text": "event 1 guests", "lang": "en", "expect": {"event.guests": True}}]
        self.assertTrue(check_examples(s)[1])


class Ranges(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-range-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        p = um.patch.dict(os.environ, dict(env, GOA_ENV_FILE=os.devnull), clear=True)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, text):
        a = Agent(tempfile.mkdtemp(dir=self.tmp), llm="offline", decision="local", lang="ko")
        said = " ".join(x.text for x in a.submit(text) + a.run())
        return a.repo.read_state("main").get("invoice.total"), said

    def test_zero_is_a_value(self):
        total, _ = self.ask("견적서: 수량 0개, 단가 15000원")
        self.assertEqual((total.value, total.status), (0, CONFIRMED))

    def test_values_out_of_range_are_said_and_never_used(self):
        for text in ("견적서: 수량 -5개, 단가 15000원", "견적서: 수량 3개, 단가 15000원, 할인 150%",
                     "견적서: 수량 " + "9" * 400 + "개, 단가 15000원", "견적서: 수량 3개, 단가 $250, 배송비 3000원"):
            with self.subTest(text=text[:40]):
                total, said = self.ask(text)
                self.assertTrue(total is None or total.status != CONFIRMED, total)
                self.assertIn("쓰지 않았습니다", said)
                self.assertNotRegex(said, "nan|inf|None|₩250")

    def test_a_division_by_zero_is_not_confirmed(self):
        a = Agent(self.tmp + "/be", llm="offline", decision="local", lang="ko")
        said = " ".join(x.text for x in a.submit("손익분기 계산: 구독료 0원, 고정비 500만") + a.run())
        main = a.repo.read_state("main").get("breakeven.margin_rate")
        self.assertTrue(main is None or main.status != CONFIRMED)
        self.assertNotRegex(said, "nan|inf|None")


class Language(unittest.TestCase):
    def test_operations(self):
        for expr, want in (({"ceil": {"div": [61, 45]}}, 2), ({"round": [{"mul": [19.99, 3, 1.1]}, 2]}, 65.97),
                           ({"pow": [2, 10]}, 1024), ({"ceil": 3}, 3)):
            with self.subTest(expr=expr):
                self.assertEqual(evaluate(expr, {}), want)

    def test_a_long_chain_and_a_slow_pattern_are_refused(self):
        s = spec("invoice")
        s["claims"] = [{"id": "a.b%d" % i, "type": "Finding", "depends_on": ["a.b%d" % (i - 1)] if i else [],
                        "value": 1} for i in range(1200)][::-1]
        with self.assertRaises(SpecError):
            check_spec(s, "long")
        for pattern in ("code ((?:a+)+)", "code ((?:a|a)*)b"):
            with self.subTest(pattern=pattern), self.assertRaises(SpecError):
                s = copy.deepcopy(spec("invoice"))
                s["inputs"].append({"id": "invoice.code", "type": "Assumption", "parse": "pattern",
                                    "pattern": pattern, "label": "code"})
                check_spec(s, "slow")

    def test_twenty_specs_are_built_in(self):
        self.assertGreaterEqual(len([f for f in os.listdir(BUILTIN_DIR) if f.endswith(".json")]), 20)


if __name__ == "__main__":
    unittest.main()
