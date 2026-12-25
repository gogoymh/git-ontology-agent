"""Conversations with every built-in spec, shared by the test modules that ask all of them the same thing.

The specs are read from goa/specs, so a new one is covered without touching a test."""
import json
import shutil
import tempfile
from pathlib import Path

from goa.agent import Agent
from goa.specskill import SpecSkill

SPECS = {s["name"]: s for s in (json.loads(p.read_text(encoding="utf-8"))
                                for p in sorted((Path(__file__).parent.parent / "goa" / "specs").glob("*.json")))}
NUMBERS = [(name, item) for name, spec in SPECS.items() for item in spec["inputs"] if item["parse"] == "number" and "default" in item]


def skill(name, lang="ko"):
    return SpecSkill(SPECS[name], lang)


def request(name, lang="ko"):
    """The first example of the spec that asks for its work."""
    s = skill(name, lang)
    return next(e["text"] for e in SPECS[name]["examples"] if e["lang"] == lang and s.owns(e["text"]))


class Talk:
    """One conversation in a throwaway folder."""

    def __init__(self, case, *messages, lang="ko"):
        folder = tempfile.mkdtemp(prefix="goa-talk-")
        case.addCleanup(shutil.rmtree, folder, True)
        self.path = folder + "/c"
        self.lang = lang
        self.agent = Agent(self.path, lang=lang)
        for m in messages:
            self.say(m)

    def submit(self, text):
        return " ".join(a.text for a in self.agent.submit(text))

    def say(self, text):
        """Everything answered to one message, its work finished."""
        return " ".join(a.text for a in self.agent.submit(text) + self.agent.run())

    def values(self, ref="main"):
        return {c.id: c.value for c in self.agent.repo.read_state(ref) if not c.id.startswith(("req.", "step."))}

    def head(self, ref="main"):
        return self.agent.repo.rev(ref)


def near(value, item):
    """Another value the input can take, one away from `value`."""
    return int(value) + 1 if value + 1 <= item.get("max", 1e15) else int(value) - 1
