"""Unit conversions exercise the same public interpretation as regular spec inputs."""
from copy import deepcopy
import unittest
from fractions import Fraction

from tempfile import TemporaryDirectory

from goa import quantity
from goa.agent import Agent
from goa.ontology import State
from goa.specskill import SpecSkill
from tests.spec_talk import SPECS, skill


def differently_said(base, value):
    # One representative alternative of each scale, read from the registry.
    for name, size, english, _ in quantity.TABLE[base.kind]:
        if size == base.size or name == "2주":
            continue
        alternate = Fraction(value) * base.size / Fraction(size)
        if (alternate * 10 ** 9).denominator == 1 and alternate >= Fraction(1, 1000):
            yield english, alternate


MEASURED_INPUTS = [(name, item) for name, spec in SPECS.items() for item in spec["inputs"] if item.get("measure")]


class Quantities(unittest.TestCase):
    def test_measured_specs_agree_with_their_base_unit(self):
        for name, item in MEASURED_INPUTS:
            cid = item["id"]
            unit = item.get("measure")
            base = quantity.measure(unit) if unit else None
            if base is None:
                continue
            reader = skill(name, "en")
            label = reader.label(cid).split(" (")[0]
            value = item.get("default", item.get("min", 0)) or min(1, item.get("max", 1))
            title = reader.kind_title
            start = f"{title}: {label} "
            expected = {c.id: c.value for c in reader.interpret(start + quantity.say(Fraction(value), base, False), "req.1", State(), 0)}
            self.assertEqual(expected.get(cid), value, cid)
            for word, alternate in differently_said(base, value):
                with self.subTest(cid=cid, unit=word):
                    talked = start + quantity.written(alternate) + " " + word
                    claims = reader.interpret(talked, "req.1", State(), 0)
                    self.assertEqual({c.id: c.value for c in claims}, expected)
            wrong_unit = "kg" if base.kind != "weight" else "liters"
            with self.subTest(cid=cid, unit=wrong_unit):
                text = start + f"{value} {wrong_unit}"
                self.assertTrue(reader.refused(text, State()))
                self.assertNotIn(cid, {c.id for c in reader.interpret(text, "req.1", State(), 0) if c.value is not None})

    def test_an_existing_spec_can_name_its_unit_in_the_label(self):
        spec = deepcopy(SPECS["bmi"])
        del spec["inputs"][0]["measure"]
        reader = SpecSkill(spec, "en")
        got = {c.id: c.value for c in reader.interpret("BMI: height 1 m 75 cm", "req.1", State(), 0)}
        self.assertEqual(got["bmi.height"], 175)

    def test_annual_rate_inputs_use_the_rate_period(self):
        for name, item in MEASURED_INPUTS:
            if item["measure"] != "%/year":
                continue
            cid = item["id"]
            reader = skill(name, "en")
            label = reader.label(cid).split(" (")[0]
            with self.subTest(cid=cid):
                lead = f"{reader.kind_title}: {label} "
                annual = reader.interpret(lead + "12%", "req.1", State(), 0)
                monthly = reader.interpret(lead + "1% per month", "req.1", State(), 0)
                expected = {c.id: c.value for c in annual}
                self.assertEqual(expected.get(cid), 12)
                self.assertEqual({c.id: c.value for c in monthly}, expected)
                wrong = lead + "12 kg"
                self.assertTrue(reader.refused(wrong, State()))
                self.assertNotIn(cid, {c.id for c in reader.interpret(wrong, "req.1", State(), 0) if c.value is not None})

    def test_conversion_answers_from_open_and_finished_work(self):
        with TemporaryDirectory() as path:
            agent = Agent(path, lang="en", llm="offline", decision="local")
            agent.submit("Meeting cost: 8 people, 2 hours 30 minutes, hourly rate 30000")
            branch = agent.open_tasks()[0].branch
            for ref in (branch, "main"):
                before = agent.repo.rev(ref)
                got = " ".join(a.text for a in agent.submit("How many minutes is the meeting?"))
                self.assertIn("150 minutes", got)
                self.assertEqual(before, agent.repo.rev(ref))
                agent.run()

    def test_conjunction_inside_an_agenda_duration(self):
        with TemporaryDirectory() as path:
            agent = Agent(path, lang="en", llm="offline", decision="local")
            agent.submit("Agenda: report an hour and a half, debate 20 min")
            agent.run()
            state = agent.repo.read_state("main")
            self.assertEqual([state.get(f"list1.a{i}").value for i in (1, 2)], [90, 20])

    def test_wrong_dimension_and_signed_decrement_leave_the_input_held(self):
        with TemporaryDirectory() as path:
            agent = Agent(path, lang="ko", llm="offline", decision="local")
            agent.submit("BMI 계산: 키 175cm, 몸무게 70kg")
            agent.run()
            for request in ("키를 2kg 줄여줘", "키를 -50mm 줄여줘"):
                before = agent.repo.rev("main")
                agent.submit(request)
                agent.run()
                self.assertEqual(before, agent.repo.rev("main"))
            agent.submit("키를 1 4/5m로 바꿔줘")
            agent.run()
            self.assertEqual(agent.repo.read_state("main").get("bmi.height").value, 180)
            agent.submit("50mm 줄여줘")
            agent.run()
            self.assertEqual(agent.repo.read_state("main").get("bmi.height").value, 175)

    def test_hypotheticals_preserve_signed_and_text_results(self):
        cases = [
            ("Net present value: initial investment 10000000 won, yearly cash flow 3000000 won, discount rate 8%, years 5 years",
             "What would the value today be if the years were 42 months?", "-1,144,954"),
            ("Marketing campaign: ad budget 5000000 won, duration 4 weeks",
             "What would the ad flights be if the duration were 21 days?", "3 weekly flights on Search"),
        ]
        for start, ask, expected in cases:
            with self.subTest(question=ask), TemporaryDirectory() as path:
                agent = Agent(path, lang="en", llm="offline", decision="local")
                agent.submit(start)
                agent.run()
                before = agent.repo.rev("main")
                got = " ".join(a.text for a in agent.submit(ask))
                self.assertIn(expected, got)
                self.assertEqual(before, agent.repo.rev("main"))

    def test_conversion_constants_and_spoken_amounts(self):
        checks = [
            ("4 deciliters", "ml", 400), ("삼 데시리터", "ml", 300),
            ("two quarts", "ml", Fraction(473176473, 250000)),
            ("2배럴", "l", Fraction(19873411866, 62500000)),
            ("three nautical miles", "km", Fraction(1389, 250)),
            ("해리 4 nmi", "km", Fraction(926, 125)),
            ("eight yards", "cm", Fraction(18288, 25)),
            ("오 야드", "cm", Fraction(2286, 5)),
            ("10 furlongs", "m", Fraction(50292, 25)),
            ("이 펄롱", "m", Fraction(50292, 125)),
            ("five stone", "lb", 70), ("세 스톤", "lb", 42),
            ("17 ounces", "lb", Fraction(17, 16)), ("스무 온스", "lb", Fraction(5, 4)),
            ("3 metric tons", "kg", 3000), ("칠 톤", "kg", 7000),
            ("four hectares", "㎡", 40000), ("이 헥타르", "㎡", 20000),
            ("nine ares", "㎡", 900), ("사 아르", "㎡", 400),
            ("3 acres", "㎡", Fraction(15175711584, 1250000)),
            ("반 에이커", "㎡", Fraction(2529285264, 1250000)),
            ("six quarters", "month", 18), ("두 분기", "month", 6),
            ("eight fortnights", "day", 112), ("십사 주간", "day", 98),
            ("3 m/min", "m/s", Fraction(1, 20)), ("분속 24m", "m/s", Fraction(2, 5)),
            ("14 ft/s", "m/s", Fraction(2667, 625)), ("초속 10피트", "m/s", Fraction(381, 125)),
            ("nine megajoules", "Wh", 2500), ("삼 메가줄", "Wh", Fraction(2500, 3)),
            ("5 GWh", "kWh", 5000000), ("사 기가와트시", "kWh", 4000000),
        ]
        for text, unit, expected in checks:
            with self.subTest(text=text):
                parsed = quantity.find(text.lower())
                self.assertEqual(len(parsed), 1)
                self.assertEqual(quantity.into(parsed[0], quantity.measure(unit)), expected)
