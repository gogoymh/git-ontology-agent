"""`goa serve`: JSON lines over stdin/stdout, run as a real child process the way the terminal UI runs it."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from goa import cli, serve

ROOT = Path(__file__).resolve().parent.parent
TRIP = "Plan my Busan business trip next week"
# A real `goa serve` whose every work step fails, like a provider that went away after the message was taken.
GIVES_UP = """import sys
from goa import cli, serve
from goa.agent import Agent

def tick(self):
    raise RuntimeError("provider is down")

Agent.tick = tick
serve.RETRY_WAIT = 0.01   # the 2 s between tries is not what the tests measure
sys.exit(cli.main(sys.argv[1:]))
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-serve-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"),
                        PYTHONPATH=str(ROOT), GOA_LOG="info")

    def argv(self, *extra, run=("-m", "goa")):
        return [sys.executable, *run, "serve", "--lang", "en", "--repo", os.path.join(self.tmp, "conv"), *extra]


class Serve(Case):
    def piped(self, lines, *extra):
        """Write every line, close stdin (end of input: serve finishes the work), return the events."""
        p = subprocess.run(self.argv(*extra), input="".join(l + "\n" for l in lines), capture_output=True,
                           text=True, env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        events = [json.loads(l) for l in p.stdout.splitlines()]      # stdout is pure JSON, logs went to stderr
        self.assertIn("goa.serve", p.stderr)
        return events

    def test_ready_then_answers_then_final(self):
        events = self.piped([json.dumps({"type": "submit", "text": "Plan my Busan business trip next week"}),
                             json.dumps({"type": "submit", "text": "Oh, keep the budget under 500,000 won"})],
                            "--llm", "offline", "--decision", "local")
        types = [e["type"] for e in events]
        ready = events[0]
        self.assertEqual(ready["type"], "ready")
        self.assertEqual((ready["llm"], ready["decision"], ready["lang"]), ("offline", "local/heuristic", "en"))
        self.assertEqual([e["n"] for e in events if e["type"] == "user"], [1, 2])
        answers = [e for e in events if e["type"] == "answer"]
        self.assertEqual([a["kind"] for a in answers], ["interim", "interim", "final"])
        self.assertEqual((answers[1]["relation"], answers[1]["relation_name"]), ("k1", "supplement"))
        final = answers[-1]
        self.assertTrue(final["text"].startswith("Here is your plan"))
        self.assertIn("within the ₩500,000 budget", final["text"])
        self.assertRegex(final["source"], r"^main@[0-9a-f]{7}$")
        self.assertRegex(final["commit"], r"^[0-9a-f]{7,40}$")
        self.assertIn("step", types)
        self.assertEqual(types.count("submitted"), 2)
        tasks = [e["open"] for e in events if e["type"] == "tasks"]
        self.assertEqual(tasks[0], [{"n": 1, "title": "Busan trip plan", "branch": "req/1"}])
        self.assertEqual(tasks[-1], [])                                  # idle at the end
        self.assertLess(types.index("user"), types.index("answer"))   # the message is echoed before its answer

    def test_plain_lines_bad_json_and_unknown_commands(self):
        events = self.piped(["What time is tomorrow's meeting?", "{not json", json.dumps({"type": "dance"})],
                            "--llm", "offline", "--decision", "local")
        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertEqual(len(errors), 2)
        self.assertIn("bad JSON", errors[0])
        self.assertIn("unknown command type 'dance'", errors[1])
        final = [e for e in events if e["type"] == "answer"][-1]
        self.assertEqual((final["kind"], final["text"]), ("final", "Here is what I found: Tomorrow's meeting at 2:00 PM."))

    def test_interactive_log_and_quit(self):
        p = subprocess.Popen(self.argv("--llm", "offline", "--decision", "local"), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=self.env, cwd=self.tmp)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.stdin.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())

        def until(kind, pred=lambda e: True):
            for line in p.stdout:
                e = json.loads(line)
                if e["type"] == kind and pred(e):
                    return e
            self.fail(f"no {kind} event")

        def send(cmd):
            p.stdin.write(json.dumps(cmd) + "\n")
            p.stdin.flush()

        self.assertEqual(until("ready")["llm"], "offline")
        send({"type": "submit", "text": "Plan my Busan business trip next week"})
        until("answer", lambda e: e["kind"] == "final")
        send({"type": "log"})
        self.assertIn("Merge req/1: Busan trip plan", until("log")["text"])
        send({"type": "quit"})
        self.assertEqual(p.wait(timeout=20), 0)

    def test_a_message_mid_task_joins_the_request_in_progress(self):
        p = subprocess.Popen(self.argv("--llm", "offline", "--decision", "local"), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=self.env, cwd=self.tmp)
        self.addCleanup(p.stdout.close)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        p.stdin.write(json.dumps({"type": "submit", "text": "Plan my Busan business trip next week"}) + "\n")
        p.stdin.flush()
        events = []
        for line in p.stdout:
            events.append(json.loads(line))
            if events[-1]["type"] == "submitted":
                break                                                    # R1 is open and working: interrupt it now
        p.stdin.write(json.dumps({"type": "submit", "text": "Oh, keep the budget under 500,000 won"}) + "\n")
        p.stdin.close()                                                  # end of input: serve finishes the work
        events += [json.loads(l) for l in p.stdout]
        self.assertEqual(p.wait(timeout=60), 0)
        answers = [e for e in events if e["type"] == "answer"]
        self.assertEqual([(a["kind"], a["relation"]) for a in answers], [("interim", ""), ("interim", "k1"), ("final", "")])
        self.assertIn("The budget (₩500,000) came from your second request.", answers[-1]["text"])

    def test_sign_ins_through_serve_with_mock(self):
        events = self.piped([json.dumps({"type": "submit", "text": "What time is tomorrow's meeting?"})],
                            "--mock", "--llm", "claude-code", "--decision", "llm:codex")
        self.assertEqual((events[0]["llm"], events[0]["model"], events[0]["decision"]),
                         ("claude-code", "sonnet", "llm/codex"))
        final = [e for e in events if e["type"] == "answer"][-1]
        self.assertEqual(final["kind"], "final")
        self.assertIn("2:00 PM", final["text"])

    def test_auto_without_any_connection_is_offline(self):
        self.env.update(GOA_CLAUDE_BIN="goa-missing-claude", GOA_CODEX_BIN="goa-missing-codex")
        for k in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY",
                  "LLAMA_API_KEY"):
            self.env.pop(k, None)
        events = self.piped([])
        self.assertEqual((events[0]["llm"], events[0]["decision"]), ("offline", "local/heuristic"))


class Stub:
    """What `Server` reads from an agent, with no request open."""
    llm = type("L", (), {"name": "slow", "model": ""})()
    decision = type("D", (), {"name": "slow"})()
    lang, n, pending = "en", 0, None
    repo = type("R", (), {"path": "/x"})()

    def open_tasks(self):
        return []


class SlowAgent(Stub):
    """Busy for 40 steps of 20 ms, each holding the agent lock, like a slow LLM step."""

    def __init__(self):
        self.lock, self.ticks, self.at = threading.RLock(), 0, None

    def busy(self):
        return self.ticks < 40

    def tick(self):
        with self.lock:
            time.sleep(0.02)
            self.ticks += 1

    def submit(self, text):
        with self.lock:
            self.at = self.ticks


class Fairness(unittest.TestCase):
    def test_a_message_waits_for_one_step_not_the_whole_task(self):
        agent = SlowAgent()
        s = serve.Server(lambda on_answer, on_step: agent, io.StringIO(), io.StringIO())
        worker = threading.Thread(target=s.work, daemon=True)
        worker.start()
        self.addCleanup(s.stop.set)
        time.sleep(0.1)
        sent = agent.ticks
        s.handle(json.dumps({"type": "submit", "text": "and one more thing"}))
        self.assertLessEqual(agent.at - sent, 2, "the worker kept the lock for the whole task")
        self.assertLess(agent.at, 40)


class Flaky(Stub):
    """Three steps of work. The tries listed in `fail` raise, like a provider that drops out."""

    def __init__(self, fail, error=RuntimeError):
        self.fail, self.error, self.tries, self.left = fail, error, 0, 3

    def busy(self):
        return self.left > 0

    def tick(self):
        self.tries += 1
        if self.tries in self.fail:
            raise self.error("provider is down")
        self.left -= 1


class GiveUp(Case):
    """At end of input `goa serve` waits for the work. When three steps fail in a row it gives up, and says so
    the way a failed `goa ask --json` does: the last line is an error, no `done` follows, the exit code is 1."""

    def gives_up(self):
        """One message, then end of input, to a real `goa serve` whose every step fails: the process, its events."""
        p = subprocess.run(self.argv("--llm", "offline", "--decision", "local", run=("-c", GIVES_UP)),
                           input=json.dumps({"type": "submit", "text": TRIP}) + "\n", capture_output=True, text=True,
                           env=self.env, cwd=self.tmp, timeout=120)
        return p, [json.loads(l) for l in p.stdout.splitlines()]            # stdout stays pure JSON

    def run_server(self, agent, lines=()):
        """`Server.run()` in this process with a stub agent: its exit code and its events; errors logged
        are kept in `self.logged`."""
        out = io.StringIO()
        with mock.patch.object(serve, "RETRY_WAIT", 0.01), self.assertLogs("goa.serve", "ERROR") as logs:
            code = serve.Server(lambda on_answer, on_step: agent, iter(lines), out).run()
        self.logged = logs.output
        return code, [json.loads(l) for l in out.getvalue().splitlines()]

    def test_three_failed_steps_at_end_of_input_exit_with_code_1(self):
        p, events = self.gives_up()
        self.assertEqual(p.returncode, 1, p.stderr)
        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertEqual(errors[:serve.GIVE_UP], ["provider is down"] * serve.GIVE_UP)   # it tried three times
        self.assertIn("goa.serve: serve gave up at end of input: 3 steps failed in a row, left open: req/1", p.stderr)

    def test_giving_up_ends_on_an_error_line_without_done(self):
        p, events = self.gives_up()
        self.assertEqual(events[-1], {"type": "error",
                                      "message": "gave up at end of input: 3 steps failed in a row; left open: req/1"})
        self.assertNotIn("done", [e["type"] for e in events])
        self.assertEqual([e["open"] for e in events if e["type"] == "tasks"][-1],
                         [{"n": 1, "title": "Busan trip plan", "branch": "req/1"}])       # the request is still open

    def test_the_next_start_finishes_the_request_left_open(self):
        self.gives_up()
        p = subprocess.run(self.argv("--llm", "offline", "--decision", "local"), input="", capture_output=True,
                           text=True, env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        events = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual([e["kind"] for e in events if e["type"] == "answer"][-1], "final")
        self.assertEqual(events[-1], {"type": "done", "pending": None})

    def test_a_step_that_fails_then_recovers_ends_on_done_with_code_0(self):
        agent = Flaky(fail={1, 2, 4})                    # two in a row, one more later: never three in a row
        code, events = self.run_server(agent)
        self.assertEqual(code, 0)
        self.assertEqual([e["type"] for e in events], ["ready", "error", "error", "error", "done"])
        self.assertEqual(events[-1], {"type": "done", "pending": None})
        self.assertFalse(agent.busy())                   # the work was finished
        self.assertEqual([l.split(":", 2)[2] for l in self.logged], [f"tick failed ({n} in a row): provider is down"
                                                                     for n in (1, 2, 1)])

    def test_quit_while_steps_fail_ends_on_done_with_code_0(self):
        agent = Flaky(fail=range(1, 10 ** 6))

        def lines():
            while agent.tries < serve.GIVE_UP:           # quit arrives after three failed steps in a row
                time.sleep(0.005)
            yield json.dumps({"type": "quit"}) + "\n"

        code, events = self.run_server(agent, lines())
        self.assertEqual(code, 0)                        # quit asks to stop now, not to finish the work
        self.assertEqual(events[-1], {"type": "done", "pending": None})
        self.assertGreaterEqual([e["type"] for e in events].count("error"), serve.GIVE_UP)

    def test_a_worker_that_stopped_counts_as_giving_up(self):
        code, events = self.run_server(Flaky(fail={1}, error=SystemExit))   # ends the worker thread, silently
        self.assertEqual(code, 1)
        self.assertEqual(events[1:], [{"type": "error", "message": "gave up at end of input: the worker stopped"}])
        self.assertEqual(self.logged,
                         ["ERROR:goa.serve:serve gave up at end of input: the worker stopped, left open: none"])

    def test_nothing_is_written_after_the_last_error(self):
        out = io.StringIO()
        ev = serve.Events(out)
        ev.emit("error", message="bad JSON")             # an error on the way does not close the stream
        ev.emit("error", last=True, message="gave up")
        ev.emit("step", branch="req/1", subject="a step that outlived the stop")
        ev.emit("done", pending=None)
        self.assertEqual([json.loads(l) for l in out.getvalue().splitlines()],
                         [{"type": "error", "message": "bad JSON"}, {"type": "error", "message": "gave up"}])


class GiveUpDocs(unittest.TestCase):
    def test_readme_says_giving_up_ends_on_an_error_line_with_exit_code_1(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("If three steps fail in a row once the input has ended, `goa serve` gives up: its last line "
                      "is an `error` event instead of `done` and the exit code is 1", readme)

    def test_serve_lists_the_last_error(self):
        self.assertRegex(serve.__doc__, r"\n    error     \{message\}\s+a command or a step failed and serve goes on\. "
                                        r"As the last line it means\s+serve gave up: at end of input three steps "
                                        r"failed in a row, so the work is not finished, no\s+`done` follows and "
                                        r"the exit code is 1")

    def test_serve_help_says_giving_up_exits_with_code_1(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit), \
                mock.patch.object(cli.env, "load", lambda p: []):          # keep a local .env out of os.environ
            cli.main(["serve", "--help"])
        self.assertIn("If three steps fail in a row at end of input, it gives up: the last line is an error event "
                      "and the exit code is 1.", " ".join(out.getvalue().split()))


if __name__ == "__main__":
    unittest.main()
