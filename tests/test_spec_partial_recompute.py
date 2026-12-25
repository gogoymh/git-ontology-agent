"""GOA-24: every JSON spec is graded for exact partial recomputation, with no test code per spec.

For each spec (built-in and GOA_SPECS) and each of its inputs, a request is worked until every claim is computed,
then a correction (`Agent.submit`) changes that one input. The claims invalidated and computed again must be exactly
the transitive `depends_on` closure of that input; every other claim keeps its value, origin (`from`) and time.
The correction text is built from the spec itself, and checked to read only that input before it is sent."""
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock as um

from goa.agent import Agent
from goa.ontology import INVALID
from goa.specskill import SpecSkill, spec_skills


def closure(skill, cid):
    """Work claims that depend on `cid`, directly or through other work claims."""
    out, grew = set(), True
    while grew:
        grew = False
        for wid, item in skill.work.items():
            if wid not in out and ({cid} | out) & set(item.get("depends_on", [])):
                out.add(wid)
                grew = True
    return out


def correction(skill, item, current):
    """(text, value) that change only `item` away from `current`, as the spec itself reads it; None if none does."""
    cid, parse = item["id"], item["parse"]
    if parse == "number":
        new = (current * 2 if current else 7) if isinstance(current, (int, float)) else 7
        near = [new, current / 2, current + 1] if isinstance(current, (int, float)) and not isinstance(current, bool) else [new]
        tries = [(f"{_n(x)} {kw}", x) for x in near for kw in item["keywords"]]   # twice as much may be past what the input takes
    elif parse == "choice":
        tries = [(o, o) for o in item["options"] if o != current]
    elif parse == "choices":
        tries = [(o, [o]) for o in item["options"] if [o] != skill._load(cid, current)]
    else:
        tries = [(str(v), v) for ex in skill.spec.get("examples", [])
                 for k, v in ex.get("expect", {}).items() if k == cid and v != current]
    for words, value in tries:
        text = f"Actually change it to {words} instead"
        if {i["id"]: skill._read(i, text) for i in skill.inputs} == {i["id"]: (value if i["id"] == cid else None)
                                                                      for i in skill.inputs}:
            return text, value
    return None


def _n(x):
    return str(int(x)) if float(x).is_integer() else str(x)


class SpecPartialRecompute(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-spec-pr-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") or k == "GOA_SPECS"}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"))
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def opening(self, skill):
        for ex in skill.spec.get("examples", []):
            if skill.owns(ex["text"]):
                return ex["text"]
        return skill.spec["triggers"][0]

    def grade(self, skill, item, n):
        """Problems found for one input of one spec (empty when the recomputation is exact)."""
        cid = item["id"]
        a = Agent(os.path.join(self.tmp, f"{skill.name}-{n}"), llm="offline", decision="local", lang="en")
        a.submit(self.opening(skill))
        task = a.open_tasks()[0]
        if task.skill.name != skill.name:
            return [f"opening routed to {task.skill.name}"]
        for _ in range(len(skill.work) + 2):
            if all(a.repo.read_state(task.branch).get(w) is not None for w in skill.work):
                break
            a.tick()
        before = {c.id: c for c in a.repo.read_state(task.branch)}
        if set(skill.work) - set(before) or a.open_tasks() != [task]:
            return ["the request did not compute every claim before it merged"]
        found = correction(skill, item, before[cid].value)
        if found is None:
            return [f"no correction text reads {cid} alone"]
        text, value = found
        answers = a.submit(text)
        problems = []
        if "k2" not in " ".join(x.relation for x in answers) or len(a.open_tasks()) != 1:
            problems.append(f"{text!r} was not taken as a correction of the open request")
        corrected = a.repo.read_state(task.branch)
        redo = closure(skill, cid)
        invalid = {w for w in skill.work if corrected.get(w) is not None and corrected.get(w).status == INVALID}
        if invalid != redo:
            problems.append(f"invalidated {sorted(invalid)}, expected the depends_on closure {sorted(redo)}")
        a.run()
        main = a.repo.read_state("main")
        changed = main.get(cid)
        if changed is None or skill._load(cid, changed.value) != value or changed.from_ != "req.2":
            problems.append(f"{cid} is {changed and changed.value!r} from {changed and changed.from_}, "
                            f"expected {value!r} from req.2")
            return problems
        for w in sorted(redo):
            if main.get(w).at <= changed.at:
                problems.append(f"{w} was not computed again after the correction")
        for other in sorted(set(before) - redo - {cid}):
            old, new = before[other], main.get(other)
            if other.startswith("req.") or old.type == "Request":
                continue
            if new is None or (new.value, new.from_, new.at) != (old.value, old.from_, old.at):
                problems.append(f"{other} changed: {(old.value, old.from_, old.at)} -> "
                                f"{new and (new.value, new.from_, new.at)}")
        return problems

    def test_every_input_of_every_spec_recomputes_exactly_its_dependents(self):
        skills = spec_skills("en")
        self.assertGreaterEqual(len(skills), 10)
        jobs = [(s, item, n) for s in skills for n, item in enumerate(s.inputs) if "default" in item]
        self.assertTrue(all(isinstance(s, SpecSkill) for s in skills))
        with ThreadPoolExecutor(max_workers=2) as pool:  # four fight over the interpreter lock: twice the CPU, no sooner
            results = list(pool.map(lambda j: (j, self.grade(*j)), jobs))
        for (skill, item, _), problems in results:
            with self.subTest(spec=skill.name, input=item["id"]):
                self.assertEqual(problems, [])
        self.assertEqual(len(results), sum("default" in i for s in skills for i in s.inputs))


if __name__ == "__main__":
    unittest.main()
