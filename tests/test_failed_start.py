"""A request whose start fails after its "started" answer (no `claude`, a provider that raises, a process that
stops) is closed as cancelled/req/<n>: one commit names the failure, main is untouched, an interim answer says it
could not start, and the same message sent again starts over as req/<n+1>."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from goa import Agent, serve

ROOT = Path(__file__).resolve().parent.parent
TRIP, TRIP_KO = "Plan my Busan business trip next week", "다음 주 부산 출장 일정 짜줘"
MEETING = "What time is tomorrow's meeting?"
STARTED = "Busan trip plan: checking KTX timetable first."
MISSING = "goa-missing-claude is not installed. Install it: curl -fsSL https://claude.ai/install.sh | bash " \
          "(or: npm i -g @anthropic-ai/claude-code)"
# A real `goa serve` that stops dead while it reads the first request, after "started" was said: no except, no finally.
DIES = """import os, sys
from goa import cli
from goa.skills import TripSkill

def interpret(self, *args, **kwargs):
    os._exit(137)

TripSkill.interpret = interpret
sys.exit(cli.main(sys.argv[1:]))
"""


def trailers(body):
    return dict(l.split(": ", 1) for l in body.splitlines()[1:] if ": " in l)


def submit_failing(test, agent, text, error="claude is not installed"):
    """Submit `text` with the skill it routes to raising when it reads it, as a missing provider does."""
    with mock.patch.object(agent._route(text), "interpret", side_effect=RuntimeError(error)), \
            test.assertRaisesRegex(RuntimeError, error):
        agent.submit(text)


def conversation(owner):
    """A temporary folder on `owner` (a test, or a class sharing one run): its repo and env without `claude`."""
    owner.tmp = tempfile.mkdtemp(prefix="goa-failed-start-")
    owner.repo = os.path.join(owner.tmp, "conv")
    owner.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
    owner.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(owner.tmp, "config"), PYTHONPATH=str(ROOT),
                     GOA_CLAUDE_BIN="goa-missing-claude", GOA_LOG="info")
    return owner.tmp


def run_serve(owner, *lines, llm="claude-code", run=("-m", "goa")):
    """A real `goa serve` on `owner`'s conversation fed these lines, then end of input: the process, its events."""
    argv = [sys.executable, *run, "serve", "--lang", "en", "--repo", owner.repo, "--llm", llm,
            *(("--decision", "local") if llm == "offline" else ())]
    p = subprocess.run(argv, input="".join(l + "\n" for l in lines), capture_output=True, text=True,
                       env=owner.env, cwd=owner.tmp, timeout=120)
    return p, [json.loads(l) for l in p.stdout.splitlines()]                    # stdout stays pure JSON


class Case(unittest.TestCase):
    """Reads the conversation with git itself."""

    def setUp(self):
        if not hasattr(self, "repo"):                                           # not shared by the whole class
            self.addCleanup(shutil.rmtree, conversation(self), True)

    def serve(self, *lines, **kwargs):
        return run_serve(self, *lines, **kwargs)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True, check=True,
                              env=self.env).stdout.strip()

    def refs(self):
        return self.git("for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines()

    def names(self):
        return [r.split()[0] for r in self.refs()]

    def answers(self):
        """Every answer on `answers`, oldest first: (text, trailers)."""
        return [(self.git("show", f"{sha}:answer.txt"), trailers(self.git("log", "-1", "--format=%B", sha)))
                for sha in self.git("rev-list", "--reverse", "answers").split()]


class Closed(Case):
    """No `claude`: "started" is said, then reading the request fails. req/1 is closed, never merged."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(shutil.rmtree, conversation(cls), True)
        cls.p, cls.events = run_serve(cls, json.dumps({"type": "submit", "text": TRIP}))

    def test_req_1_is_closed_as_cancelled_req_1(self):
        self.assertEqual(self.p.returncode, 1, self.p.stderr)                    # the message was still not applied
        self.assertEqual(self.names(), ["answers", "cancelled/req/1", "main"])
        self.assertIn("goa.agent: req/1 closed as cancelled/req/1, its start failed: " + MISSING, self.p.stderr)

    def test_one_commit_on_it_names_the_failure(self):
        [(sha, subject)] = [l.split(" ", 1) for l in self.git("log", "--format=%H %s", "main..cancelled/req/1")
                            .splitlines()]
        self.assertEqual(subject, "req.1: failed to start (goa-missing-claude is not installed. Install it…)")
        self.assertEqual(trailers(self.git("log", "-1", "--format=%B", sha)), {
            "Request": "req.1", "Branch": "req/1", "Base": self.git("rev-parse", "--short=7", "main"),
            "Failed": MISSING})
        [request] = [json.loads(l[2:]) for l in self.git("show", "cancelled/req/1:state.yaml").splitlines()
                     if l.startswith("- ")]
        self.assertEqual((request["id"], request["type"], request["value"]), ("req.1", "Request", TRIP))  # asked

    def test_main_is_untouched(self):
        self.assertEqual(self.git("log", "--format=%s", "main"), "C0: empty conversation state")
        self.assertNotIn("req.1", self.git("show", "main:state.yaml"))
        self.assertEqual(self.git("log", "--merges", "--format=%s", "--all"), "")

    def test_the_error_still_reaches_the_front_end(self):
        types = [e["type"] for e in self.events]
        self.assertEqual(types, ["ready", "user", "answer", "answer", "error", "submitted", "error"])
        self.assertEqual(self.events[4]["message"], "goa-missing-claude is not installed. Install it: curl -fsSL "
                                                    "https://claude.ai/install.sh | bash   (or: npm i -g "
                                                    "@anthropic-ai/claude-code)")       # the closing answer came first

    def test_an_independent_request_that_fails_leaves_the_open_one_going(self):
        a = Agent(os.path.join(self.tmp, "independent"), lang="en")
        a.submit(TRIP)
        submit_failing(self, a, MEETING, "provider is down")
        self.assertEqual([t.branch for t in a.open_tasks()], ["req/1"])
        self.assertEqual(sorted(a.repo.branches()), ["answers", "cancelled/req/2", "main", "req/1"])
        failed = a.answers[-1]
        self.assertEqual((failed.request, failed.relation), ("req.2", "k3"))
        self.assertTrue(failed.source.startswith("cancelled/req/2@"), failed.source)
        final = a.run()[-1]
        self.assertEqual((final.kind, final.request), ("final", "req.1"))
        self.assertEqual(a.repo.git("log", "--merges", "--format=%s", "main"), "Merge req/1: Busan trip plan")


class Notice(Case):
    """After "started", one more interim answer on `answers` says the request could not start, and why."""

    def said(self, lang, text):
        a = Agent(self.repo, lang=lang)
        submit_failing(self, a, text)
        log = a.repo.log("answers", n=10)
        return a, [a.repo.show(sha, "answer.txt") for sha, _ in reversed(log)], trailers(log[0][1])

    def test_english(self):
        a, texts, last = self.said("en", TRIP)
        self.assertEqual(texts, [STARTED, "I couldn't start “Busan trip plan”: claude is not installed. Nothing was "
                                          "changed, so send it again to start over."])
        self.assertEqual({k: last[k] for k in ("Answer", "Request", "Failed")},
                         {"Answer": "interim", "Request": "req.1", "Failed": "claude is not installed"})
        self.assertEqual(last["Source"], "cancelled/req/1@" + a.repo.short(a.repo.rev("cancelled/req/1")))

    def test_korean(self):
        _, texts, _ = self.said("ko", TRIP_KO)
        self.assertEqual(texts, ["부산 출장 일정: KTX 시간표부터 확인합니다.",
                                 "‘부산 출장 일정’ 작업을 시작하지 못했습니다. 오류: claude is not installed. "
                                 "바뀐 것은 없으니 다시 보내 주시면 새로 시작합니다."])

    def test_it_falls_back_to_template_when_provider_fails(self):
        calls = []

        class Down:
            name, offline, model = "down", False, ""

            def complete(self, *args, **kwargs):
                calls.append(args[1][:40])
                raise RuntimeError("provider is down")

            def json(self, *args, **kwargs):
                return json.loads(self.complete(*args, **kwargs))

        said = []
        a = Agent(self.repo, llm=Down(), decision="local", lang="en", on_answer=said.append)
        with self.assertRaisesRegex(RuntimeError, "provider is down"):
            a.submit("Write a tutorial")
        # start, interpret, and failed all attempt the online provider; start/failed fall back to templates on error.
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual([x.text for x in said], [
            "“Write a tutorial”: outlining the key points first.",
            "I couldn't start “Write a tutorial”: provider is down. Nothing was changed, so send it again to start "
            "over."])


class Restart(Case):
    """The next `goa serve` on the conversation: the history says the request did not start, nothing is open,
    and the same message sent again is req/2 and gets its final answer."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(shutil.rmtree, conversation(cls), True)
        cls.first, _ = run_serve(cls, json.dumps({"type": "submit", "text": TRIP}))
        cls.p, cls.events = run_serve(cls, TRIP, llm="offline")

    def test_history_shows_it_did_not_start(self):
        self.assertEqual(self.first.returncode, 1, self.first.stderr)
        [history] = [e for e in self.events if e["type"] == "history"]
        self.assertEqual([(i["type"], i["text"]) for i in history["items"]], [
            ("user", TRIP),
            ("answer", "“Plan my Busan business trip next week”: checking the requirements and first step."),
            ("answer", f"I couldn't start “Plan my Busan business trip next week”: {MISSING}. Nothing was changed, "
                       "so send it again to start over.")])
        self.assertEqual(history["items"][-1]["source"].split("@")[0], "cancelled/req/1")

    def test_nothing_is_open_at_start(self):
        self.assertEqual([e["type"] for e in self.events[:3]], ["ready", "history", "user"])   # no tasks: none open
        self.assertEqual([e["open"] for e in self.events if e["type"] == "tasks"][0],
                         [{"n": 2, "title": "Busan trip plan", "branch": "req/2"}])

    def test_sent_again_it_is_req_2_and_gets_a_final_answer(self):
        self.assertEqual(self.p.returncode, 0, self.p.stderr)
        self.assertEqual([e["n"] for e in self.events if e["type"] == "user"], [2])
        final = [e for e in self.events if e["type"] == "answer"][-1]
        self.assertEqual((final["kind"], final["request"]), ("final", "req.2"))
        self.assertEqual(final["text"], "Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel C (2 nights, "
                                        "₩420,000) → total ₩700,000. The trains, hotels and "
                                        "prices are sample data, so check them before you book.")
        self.assertEqual(self.events[-1], {"type": "done", "pending": None})
        self.assertEqual(self.names(), ["answers", "cancelled/req/1", "main", "req/2"])
        self.assertEqual(self.git("log", "--merges", "--format=%s", "main"), "Merge req/2: Busan trip plan")


class Interrupted(Case):
    """A process that stopped between "started" and the open commit left req/1 on a commit of main. The next start
    closes it the same way, without announcing it, and the start after that changes nothing."""

    def test_the_next_start_closes_it_and_the_one_after_changes_nothing(self):
        died, events = self.serve(json.dumps({"type": "submit", "text": TRIP}), llm="offline", run=("-c", DIES))
        self.assertEqual(died.returncode, 137, died.stderr)
        self.assertEqual(events[-1]["text"], STARTED)                            # said, then the process was gone
        self.assertEqual(self.names(), ["answers", "main", "req/1"])
        self.assertEqual(self.git("rev-parse", "req/1"), self.git("rev-parse", "main"))

        p, events = self.serve(llm="offline")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("answer", [e["type"] for e in events])                  # read as history, not announced
        self.assertIn("goa.agent: found 1 request branch(es) never opened: ['req/1']", p.stderr)
        self.assertEqual(self.names(), ["answers", "cancelled/req/1", "main"])
        self.assertEqual(self.git("log", "--format=%s", "main..cancelled/req/1"),
                         "req.1: failed to start (stopped before req/1 was opened)")
        failed = "I couldn't start “Busan trip plan”. Nothing was changed, so send it again to start over."
        [history] = [e for e in events if e["type"] == "history"]
        self.assertEqual([i["text"] for i in history["items"]], [TRIP, STARTED, failed])
        self.assertEqual([e["type"] for e in events], ["ready", "history", "done"])   # nothing opened, none left

        refs, said = self.refs(), self.answers()
        p, events = self.serve(llm="offline")
        self.assertEqual((p.returncode, self.refs(), self.answers()), (0, refs, said))
        self.assertNotIn("never opened", p.stderr)
        [history] = [e for e in events if e["type"] == "history"]
        self.assertEqual([i["text"] for i in history["items"]], [TRIP, STARTED, failed])

    def test_one_never_answered_is_closed_without_an_answer(self):
        Agent(self.repo, lang="en").repo.branch("req/1", "main")                # stopped before "started"
        a = Agent(self.repo, lang="en")
        self.assertEqual((sorted(a.repo.branches()), a.open_tasks(), a.n), (["cancelled/req/1", "main"], [], 1))
        self.assertIsNone(a.repo.rev("answers"))

    def test_merged_requests_stay_as_they_are(self):
        a = Agent(self.repo, lang="en")
        a.submit(TRIP)
        a.run()
        a.repo.branch("req/2", "main")                                          # its head is the merge of req/1
        merged = a.repo.rev("req/1")
        b = Agent(self.repo, lang="en")
        self.assertEqual(sorted(b.repo.branches()), ["answers", "cancelled/req/2", "main", "req/1"])
        self.assertEqual(b.repo.rev("req/1"), merged)
        self.assertEqual((b.open_tasks(), b.n), ([], 2))
        self.assertEqual(b.submit(TRIP)[0].request, "req.3")


class Docs(unittest.TestCase):
    def test_readme_says_how_a_failed_start_is_closed(self):
        readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
        self.assertIn("A request that fails after its \"started\" answer is closed as `cancelled/req/<n>` with one "
                      "commit that names the error, an answer on `answers` says it could not start, and `main` is "
                      "untouched, so sending it again starts over as `req/<n+1>`. A `req/<n>` left by a process "
                      "that stopped before opening its request is closed the same way at the next start.", readme)

    def test_serve_says_how_a_failed_start_is_closed(self):
        self.assertIn("A message whose start failed after its \"started\" answer was closed first: req/<n> became "
                      "cancelled/req/<n>, main is untouched and an interim answer says it could not start, so the "
                      "same message sent again starts over as req/<n+1>", " ".join(serve.__doc__.split()))


if __name__ == "__main__":
    unittest.main()
