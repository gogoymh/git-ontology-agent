"""GOA-21: declarative skills. A JSON spec alone defines an offline domain; the agent routes it, corrects it mid-work,
recomputes only what depends on the correction, and merges it into main like the built-in trip skill.

Expected values come from the specs' own tables (goa/specs/*.json), worked out by hand here."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import cli
from goa.agent import Agent
from goa.ontology import INVALID, REQUEST, SUPERSEDED
from goa.specskill import BUILTIN_DIR, SpecError, SpecSkill, check_spec, describe, load_spec, spec_skills

EVENT_WORK = ("venue.capacity", "venue.fee", "catering.cost", "swag.kits", "event.fit", "event.total")
RELEASE_WORK = ("checklist.items", "build.matrix", "release.tag", "release.notes", "release.ready")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-spec-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"))
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def agent(self, name="conv"):
        return Agent(os.path.join(self.tmp, name), llm="offline", decision="local", lang="en")

    def step_until(self, agent, branch, cid):
        for _ in range(20):
            if agent.repo.read_state(branch).get(cid) is not None:
                return
            agent.tick()
        self.fail(f"{cid} never computed on {branch}")

    def correct_mid_work(self, opening, last_before, correction, skill):
        """Open a request, work until `last_before` is computed, correct it, finish; return the snapshots."""
        a = self.agent()
        a.submit(opening)
        task = a.open_tasks()[0]
        self.assertEqual(task.skill.name, skill)
        self.assertIsInstance(task.skill, SpecSkill)
        self.step_until(a, task.branch, last_before)
        before = {c.id: c for c in a.repo.read_state(task.branch)}
        answers = a.submit(correction)
        self.assertEqual(len(a.open_tasks()), 1, "a correction joins the request in progress")
        self.assertIn("k2", " ".join(x.relation for x in answers))
        corrected = a.repo.read_state(task.branch)
        a.run()
        self.assertEqual(a.open_tasks(), [])
        return a, before, corrected, a.repo.read_state("main")

    def assert_partial(self, before, corrected, main, changed_input, redone, kept):
        at = main.get(changed_input).at
        self.assertEqual(main.get(changed_input).from_, "req.2")
        self.assertEqual(main.get(f"{changed_input}#req.1").status, SUPERSEDED)
        for cid in redone:  # built on the corrected claim: invalidated by the correction, computed again after it
            self.assertEqual(corrected.get(cid).status, INVALID, cid)
            self.assertGreater(main.get(cid).at, at, cid)
        for cid in kept:  # not built on it: value, origin and computation time as before
            old, new = before[cid], main.get(cid)
            self.assertEqual((new.value, new.from_, new.at, new.status), (old.value, old.from_, old.at, old.status), cid)
        self.assertEqual(sorted(c.id for c in main.of(REQUEST)), ["req.1", "req.2"])


class EventSpec(Base):
    def test_correcting_the_venue_redoes_only_what_depends_on_it(self):
        a, before, corrected, main = self.correct_mid_work(
            "Prepare the team offsite event for 60 guests", "event.fit", "Actually move the venue to Rooftop", "event")
        self.assertEqual(before["event.fit"].value, "60 guests fit Hall A (80 seats)")
        self.assertNotIn("event.total", before)
        self.assert_partial(before, corrected, main, "event.venue",
                            redone=("venue.capacity", "venue.fee", "event.fit"),
                            kept=("event.guests", "event.budget", "catering.cost", "swag.kits"))
        values = {cid: main.get(cid).value for cid in EVENT_WORK}
        self.assertEqual(values, {
            "venue.capacity": 50, "venue.fee": 1200000, "catering.cost": 1500000, "swag.kits": "60 welcome kits",
            "event.fit": "60 guests do not fit Rooftop (50 seats)",
            "event.total": "₩2,700,000 (within the ₩3,000,000 budget)"})
        self.assertEqual(main.get("event.venue").value, "Rooftop")

    def test_correcting_the_guests_leaves_the_venue_work_alone(self):
        a, before, corrected, main = self.correct_mid_work(
            "Plan our workshop event, budget 2,000,000 won", "swag.kits", "Change it to 30 guests instead", "event")
        self.assertEqual(before["event.guests"].value, 40)  # the default the first request did not name
        self.assert_partial(before, corrected, main, "event.guests",
                            redone=("catering.cost", "swag.kits"),
                            kept=("venue.capacity", "venue.fee", "event.venue", "event.budget"))
        self.assertEqual(main.get("catering.cost").value, 750000)
        self.assertEqual(main.get("event.total").value, "₩1,550,000 (within the ₩2,000,000 budget)")


class ReleaseSpec(Base):
    def test_correcting_the_version_redoes_tag_and_notes_only(self):
        a, before, corrected, main = self.correct_mid_work(
            "Write the release checklist for 2.0.0 on macOS and Linux", "release.notes",
            "Change the version to 2.1.0", "release")
        self.assertEqual(before["release.notes"].value, "Release notes for v2.0.0 (stable)")
        self.assert_partial(before, corrected, main, "release.version",
                            redone=("release.tag", "release.notes"),
                            kept=("checklist.items", "build.matrix", "release.channel", "release.platforms"))
        self.assertEqual(main.get("build.matrix").value, "macOS + Linux")
        self.assertEqual(main.get("checklist.items").value, "Run the full test suite, Update the changelog, "
                                                            "Sign and notarize the builds, Announce the release")
        self.assertEqual(main.get("release.tag").value, "v2.1.0")
        self.assertEqual(main.get("release.ready").value, "4 checks and 2 builds before v2.1.0")

    def test_switching_to_beta_filters_the_checklist(self):
        a, before, corrected, main = self.correct_mid_work(
            "Prepare the release checklist for v3.1", "build.matrix", "Actually make it a beta release", "release")
        self.assert_partial(before, corrected, main, "release.channel",
                            redone=("checklist.items",),
                            kept=("build.matrix", "release.version", "release.platforms"))
        self.assertEqual(main.get("checklist.items").value,
                         "Run the full test suite, Update the changelog, Collect beta feedback")
        self.assertEqual(main.get("release.notes").value, "Release notes for v3.1 (beta)")
        self.assertEqual(main.get("release.ready").value, "3 checks and 3 builds before v3.1")


class Specs(Base):
    def valid(self):
        with open(os.path.join(BUILTIN_DIR, "event.json"), encoding="utf-8") as f:
            return json.load(f)

    def write(self, folder, name, spec):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(spec, f)
        return path

    def test_builtin_specs_load_and_route(self):
        names = [s.name for s in spec_skills("en")]
        self.assertGreaterEqual(len(names), 10)
        self.assertLessEqual({"event", "release", "invoice", "hiring"}, set(names))
        a = self.agent()
        self.assertEqual([s.name for s in a.skills], ["trip", "calendar", *names, "unowned"])
        self.assertEqual(a._route("Plan my Busan business trip next week").name, "trip")
        self.assertEqual(a._route("Write a release note").name, "unowned")  # one word alone is no checklist

    def test_cycle_unknown_id_and_unknown_op_are_refused_in_english(self):
        cycle = self.valid()
        work = {c["id"]: c for c in cycle["claims"]}
        work["venue.capacity"]["depends_on"].append("event.fit")
        with self.assertRaisesRegex(SpecError, r"spec cycle.json: dependency cycle: "
                                               r"(venue\.capacity -> event\.fit -> venue\.capacity"
                                               r"|event\.fit -> venue\.capacity -> event\.fit)"):
            load_spec(self.write(self.tmp, "cycle.json", cycle))
        missing = self.valid()
        missing["claims"][2]["depends_on"] = ["event.headcount"]
        with self.assertRaisesRegex(SpecError, r"spec missing.json: claim catering.cost: depends on unknown id "
                                               r"'event.headcount'"):
            load_spec(self.write(self.tmp, "missing.json", missing))
        unknown = self.valid()
        unknown["claims"][2]["value"] = {"pow": [{"ref": "event.guests"}, 2]}
        with self.assertRaisesRegex(SpecError, r"spec op.json: claim catering.cost: unknown operation 'pow'"):
            load_spec(self.write(self.tmp, "op.json", unknown))

    def test_other_mistakes_are_refused_too(self):
        bad = self.valid()
        bad["claims"][2]["value"] = {"mul": [{"ref": "event.venue"}, 2]}  # not listed in depends_on
        with self.assertRaisesRegex(SpecError, "refers to event.venue without listing it in depends_on"):
            check_spec(bad, "x.json")
        bad = self.valid()
        bad["claims"][3]["value"] = {"format": "{n.__class__}", "args": {"n": 1}}
        with self.assertRaisesRegex(SpecError, r"templates take only \{name\} placeholders"):
            check_spec(bad, "x.json")
        bad = self.valid()
        bad["claims"].append(dict(bad["claims"][0]))
        with self.assertRaisesRegex(SpecError, "claim venue.capacity is defined twice"):
            check_spec(bad, "x.json")

    def test_goa_specs_adds_a_domain_and_skips_a_bad_one(self):
        folder = os.path.join(self.tmp, "my-specs")
        self.write(folder, "a_bad.json", {"name": "bad", "triggers": ["bad"], "claims": [
            {"id": "x.y", "type": "Finding", "value": {"eval": "1"}}]})
        self.write(folder, "garden.json", {
            "name": "garden", "title": "Garden plan", "triggers": ["garden"],
            "inputs": [{"id": "garden.beds", "type": "Constraint", "label": "beds", "default": 2,
                        "parse": "number", "keywords": ["beds"]}],
            "claims": [{"id": "garden.soil", "type": "Finding", "label": "soil bags", "depends_on": ["garden.beds"],
                        "value": {"mul": [{"ref": "garden.beds"}, 3]}}]})
        with um.patch.dict(os.environ, {"GOA_SPECS": folder}), self.assertLogs("goa.specs", "ERROR") as logs:
            rows = describe()
            a = self.agent("garden")
            a.submit("Plan the garden with 4 beds")
            a.run()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["tools"]), 0)
        self.assertIn("spec a_bad.json: claim x.y: unknown operation 'eval'", "\n".join(logs.output))
        self.assertEqual([r.get("name") for r in rows][-2:], [None, "garden"])
        self.assertLessEqual({"event", "release"}, {r.get("name") for r in rows})
        self.assertEqual(a.repo.read_state("main").get("garden.soil").value, 12)
        self.assertIn("garden", out.getvalue())
        self.assertIn("✗ spec a_bad.json: claim x.y: unknown operation 'eval'", out.getvalue())


if __name__ == "__main__":
    unittest.main()
