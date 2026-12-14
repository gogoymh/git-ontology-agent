"""An independent request gets no final answer of its own, so its reply says which supplement was only noted."""
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.llm import Offline
from goa.respond import Responder


# (root request, independent request, supplement no claim is read from, the user's "apply it")
EN = ("Plan my Busan business trip next week", "By the way, what time is tomorrow's meeting?",
      "keep it quiet", "yes, apply it")
KO = ("다음 주 부산 출장 일정 짜줘", "그런데 내일 회의 몇 시야?", "조용한 곳으로", "응 반영해줘")

EN_NOTE = "I noted “keep it quiet” but could not apply it."
KO_NOTE = "말씀하신 ‘조용한 곳으로’ 요청은 메모만 해 두었고 반영하지 못했습니다."


def say(lang, **facts):
    return Responder(Offline(), lang).template({"kind": "independent", **facts})


class Wording(unittest.TestCase):
    def test_note_follows_the_answer_and_precedes_open_work(self):
        self.assertEqual(say("en", answer=[("Meeting", "at 2 PM")], noted=["keep it quiet"],
                             still_working=["trip plan"]),
                         f"Meeting is at 2 PM. {EN_NOTE} Still working on the trip plan.")

    def test_no_note_leaves_the_sentence_as_it_was(self):
        for noted in ([], None):
            self.assertEqual(say("en", answer=[("Meeting", "at 2 PM")], noted=noted, still_working=["trip plan"]),
                             "Meeting is at 2 PM. Still working on the trip plan.")

    def test_note_alone_has_no_leading_space(self):
        self.assertEqual(say("en", answer=[], noted=["keep it quiet"]), EN_NOTE)


class EndToEnd(unittest.TestCase):
    """R1 trip, R2 independent meeting question, R3 a supplement on R2 that no claim is read from."""

    def start(self, lang, said):
        self.tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        agent = Agent(self.tmp, lang=lang)
        agent.submit(said[0])
        agent.tick()
        [ack] = agent.submit(said[1])
        self.assertEqual(ack.relation, "k3")
        return agent

    def noted(self, lang, said):
        agent = self.start(lang, said)
        agent.submit(said[2])                                  # too unsure to guess: it asks first
        [got] = agent.submit(said[3])
        self.assertEqual((got.kind, got.relation, got.source.split("@")[0]), ("interim", "k1", "req/2"))
        return agent

    def finish(self, agent):
        """Runs the open work to the end; returns the independent reply and the final answer."""
        out = agent.run()
        independent = next(a for a in out if a.relation == "k3")
        final = out[-1]
        self.assertEqual((independent.kind, independent.relation, final.kind), ("interim", "k3", "final"))
        return independent.text, final.text

    def test_english(self):
        text, _ = self.finish(self.noted("en", EN))
        self.assertEqual(text, f"Tomorrow's meeting is at 2:00 PM. {EN_NOTE} Still working on the Busan trip plan.")

    def test_korean(self):
        text, _ = self.finish(self.noted("ko", KO))
        self.assertEqual(text, f"내일 회의는 오후 2시입니다. {KO_NOTE} 부산 출장 일정은 계속 짜고 있습니다.")

    def test_no_note_when_nothing_was_noted(self):
        text, final = self.finish(self.start("en", EN))
        self.assertEqual(text, "Tomorrow's meeting is at 2:00 PM. Still working on the Busan trip plan.")
        self.assertNotIn("noted", final)

    def test_noted_survives_restart(self):
        self.noted("en", EN)
        again = Agent(self.tmp, lang="en")                     # a new process: only git is left
        text, _ = self.finish(again)
        self.assertIn(EN_NOTE, text)

    def test_final_does_not_repeat(self):
        _, final = self.finish(self.noted("en", EN))
        self.assertNotIn("keep it quiet", final)
        self.assertNotIn("could not apply", final)


if __name__ == "__main__":
    unittest.main()
