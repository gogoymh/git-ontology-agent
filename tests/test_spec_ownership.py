"""GOA-24: each spec's examples belong to that spec alone.

Every example text must be owned by its own spec and by no other spec, nor by the trip or calendar skill, so routing
never depends on the order the specs load in; no spec owns another spec's trigger words either. Checked for every
spec found (built-in and GOA_SPECS), with no test code per spec."""
import re
import unittest

from goa.skills import CalendarSkill, TripSkill
from goa.specskill import BUILTIN_DIR, check_examples, spec_skills


class SpecOwnership(unittest.TestCase):
    def setUp(self):
        self.specs = spec_skills("en")
        self.others = [TripSkill("en"), CalendarSkill("en")]

    def test_each_example_is_owned_by_its_spec_only(self):
        self.assertGreaterEqual(len(self.specs), 20)
        for spec in self.specs:
            examples = spec.spec.get("examples", [])
            self.assertGreaterEqual(len(examples), 6, spec.name)
            for ex in examples:
                with self.subTest(spec=spec.name, text=ex["text"]):
                    owners = [s.name for s in self.specs + self.others if s.owns(ex["text"])]
                    self.assertEqual(owners, [spec.name])

    def test_no_spec_owns_another_specs_triggers(self):
        for spec in self.specs:
            for word in spec.spec["triggers"]:
                with self.subTest(spec=spec.name, trigger=word):
                    owners = [s.name for s in self.specs + self.others if s.owns(word)]
                    self.assertEqual(owners, [spec.name])

    def test_builtin_examples_cover_both_languages_two_numbers_and_none(self):
        for spec in self.specs:
            if not spec.source.startswith(BUILTIN_DIR):
                continue
            examples = spec.spec["examples"]
            with self.subTest(spec=spec.name):
                self.assertLessEqual({"en", "ko"}, {ex["lang"] for ex in examples})
                self.assertGreaterEqual(sum(len(ex["expect"]) >= 2 or _digits(ex["text"]) >= 2 for ex in examples), 2)
                self.assertTrue(any(not ex["expect"] for ex in examples))
                self.assertGreaterEqual(len(spec.work), 5)
                for item in [spec.spec] + spec.inputs + list(spec.work.values()):
                    lab = item.get("title" if item is spec.spec else "label")
                    self.assertTrue(isinstance(lab, dict) and {"en", "ko"} <= set(lab), item.get("id", spec.name))
                self.assertEqual(check_examples(spec.spec, spec.name)[1], [])


def _digits(text):
    return len(re.findall(r"\d+(?:[.,]\d+)*", text))


if __name__ == "__main__":
    unittest.main()
