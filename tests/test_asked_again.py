"""A request asked again after it was answered is done again and answered in full, never with an empty result."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goa.agent import Agent
from tests.test_city_question import SAMPLE

ROOT = Path(__file__).resolve().parent.parent
MEETING = "What time is tomorrow's meeting?"
KO_MEETING = "내일 회의 몇 시야?"
FOUND = "Here is what I found: Tomorrow's meeting at 2:00 PM."
KO_FOUND = "확인했습니다. 내일 회의는 오후 2시입니다."
# said once, with the first answer out of the built-in calendar
CALENDAR = " This comes from a sample calendar: tell me the real time and I will use that."
KO_CALENDAR = " 이 일정은 예시 자료입니다. 실제 시간을 알려 주시면 그 값으로 답합니다."
TRIP = "Plan my Busan business trip next week"
EMPTY = ("Here is the result: .", "Here is your plan: .", "결과입니다. .", "일정입니다. .")


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def final(self, agent, text):
        agent.submit(text)
        got = agent.run()[-1]
        self.assertEqual(got.kind, "final")
        for wrong in EMPTY:
            self.assertNotIn(wrong, got.text)
        return got.text


class Meeting(Base):
    def test_asked_again_gets_the_time_again(self):
        for lang, ask, said in (("en", MEETING, FOUND), ("ko", KO_MEETING, KO_FOUND)):
            with self.subTest(lang=lang):
                shutil.rmtree(self.dir, ignore_errors=True)
                agent = Agent(self.dir, lang=lang)
                self.assertEqual(self.final(agent, ask), said + (KO_CALENDAR if lang == "ko" else CALENDAR))
                self.assertEqual(self.final(agent, ask), said)

    def test_looked_up_again_in_git(self):
        agent = Agent(self.dir, lang="en")
        self.final(agent, MEETING)
        self.assertNotIn("Invalidates", agent.repo.git("log", "--format=%B", "req/1"))   # nothing to redo the first time
        self.final(agent, MEETING)
        log = agent.repo.git("log", "--format=%B", "main^..req/2")         # the commits req/2 made on its own
        self.assertIn("meeting.tomorrow: redo (at 2:00 PM)", log)
        self.assertIn("Invalidates: meeting.tomorrow", log)                # said in the commit that opened req/2
        found = agent.repo.read_state("main").get("meeting.tomorrow")
        self.assertEqual((found.from_, found.status, found.value), ("req.2", "confirmed", "at 2:00 PM"))
        self.assertEqual(agent.repo.git("log", "--merges", "--format=%s", "main").splitlines(),
                         ["Merge req/2: tomorrow's meeting", "Merge req/1: tomorrow's meeting"])

    def test_after_a_restart(self):
        self.assertEqual(self.final(Agent(self.dir, lang="en"), MEETING), FOUND + CALENDAR)
        self.assertEqual(self.final(Agent(self.dir, lang="en"), MEETING), FOUND)

    def test_progress_check_says_it_is_being_looked_up(self):
        agent = Agent(self.dir, lang="en")
        self.final(agent, MEETING)
        agent.submit(MEETING)
        [got] = agent.submit("how is it going?")
        self.assertEqual((got.relation, got.text), ("k5", "Now working on tomorrow's meeting."))
        self.assertEqual(agent.run()[-1].text, FOUND)

    def test_asked_again_beside_an_open_trip(self):
        agent = Agent(self.dir, lang="en")
        self.final(agent, MEETING)
        agent.submit(TRIP)
        agent.tick()
        [ack] = agent.submit(MEETING)
        self.assertEqual(ack.relation, "k3", ack.text)
        answers = agent.run()
        told = next(a for a in answers if a.relation == "k3")
        self.assertEqual(told.text, "Tomorrow's meeting is at 2:00 PM. Still working on the Busan trip plan.")
        self.assertIn("Here is your plan: Tue 08:00 KTX (Seoul→Busan)", answers[-1].text)

    def test_cli(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.dir, "config"), PYTHONPATH=str(ROOT),
                   NO_COLOR="1")
        for _ in range(2):
            p = subprocess.run([sys.executable, "-m", "goa", "ask", "--lang", "ko", "--repo",
                                os.path.join(self.dir, "conv"), "--llm", "offline", "--decision", "local", KO_MEETING],
                               capture_output=True, text=True, env=env, cwd=self.dir, timeout=120)
            self.assertEqual(p.returncode, 0, p.stderr)
            final = next(line for line in p.stdout.splitlines() if "Agent (final)" in line)
            self.assertIn(KO_FOUND, final)


class Trip(Base):
    def test_planned_again_in_full(self):
        agent = Agent(self.dir, lang="en")
        first = self.final(agent, TRIP)
        self.assertIn("Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel C", first)
        self.assertEqual(self.final(agent, TRIP) + SAMPLE, first)          # that the data is a sample is said once
        self.assertEqual({c.from_ for c in agent.repo.read_state("main") if c.id.startswith("plan.")}, {"req.2"})

    def test_another_city_gets_its_own_plan(self):
        agent = Agent(self.dir, lang="en")
        self.final(agent, TRIP)
        again = self.final(agent, "Plan a Daegu trip")
        self.assertIn("Tue 08:30 KTX (Seoul→Dongdaegu) → Hotel B", again)
        self.assertNotIn("Busan)", again)


if __name__ == "__main__":
    unittest.main()
