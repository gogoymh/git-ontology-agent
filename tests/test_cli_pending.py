"""The plain-text front ends say when a clarifying question still waits in git: `goa chat` shows it when it
opens, and `goa ask` says that its first message was taken as the reply. When a run asks back itself, `goa ask`
ends on a notice and `goa chat` puts it right under the question. Each one runs as a new process.
The JSON front ends end on one `done` line instead: `goa ask --json`, and `goa serve` at end of input and on quit."""
import contextlib
import io
import json
import os
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from goa import Agent, cli, i18n, serve

ROOT = Path(__file__).resolve().parent.parent
TRIP = {"en": "Plan my Busan business trip next week", "ko": "다음 주 부산 출장 일정 짜줘"}
UMBRELLA = {"en": "Remember to bring umbrella", "ko": "우산 챙기는 것 잊지 마"}   # the local judge asks back
QUESTION = {"en": "Should I apply this to the Busan trip plan in progress, or handle it separately?",
            "ko": "지금 하던 부산 출장 일정에 반영할까요, 별도로 처리할까요?"}
MEETING = "What time is tomorrow's meeting?"
LABEL = "  ? R2             "
HINT = "                   ↳ "
NEXT = {"en": "Your next message answers this question.", "ko": "다음 메시지가 이 질문의 답변으로 쓰입니다."}
TAKEN = {"en": "Your message answers this question: ", "ko": "이 메시지가 이 질문의 답변으로 쓰입니다: "}
ABOVE = {"en": "Your next message answers the question above.", "ko": "다음 메시지가 위 질문의 답변으로 쓰입니다."}


_ASKED = {}  # language -> a conversation that asked back, built once (see Case.asked)


class Case(unittest.TestCase):
    lang = "en"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-cli-pending-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "conv")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"), PYTHONPATH=str(ROOT),
                        PYTHONIOENCODING="utf-8", NO_COLOR="1")

    def asked(self):
        """An earlier agent asked back and is gone: every step is done, only the merge waits for the reply.
        Built once per language for the module, then copied byte for byte into this test's folder."""
        if self.lang not in _ASKED:
            folder = tempfile.mkdtemp(prefix="goa-cli-pending-fixture-")
            unittest.addModuleCleanup(shutil.rmtree, folder, True)
            first = Agent(os.path.join(folder, "conv"), llm="offline", decision="local", lang=self.lang)
            first.submit(TRIP[self.lang])
            for _ in range(4):
                first.tick()
            [ask] = first.submit(UMBRELLA[self.lang])
            self.assertEqual(ask.text, QUESTION[self.lang])
            _ASKED[self.lang] = os.path.join(folder, "conv")
        shutil.copytree(_ASKED[self.lang], self.repo, symlinks=True)

    def goa(self, cmd, *args, stdin=""):
        """One new `goa <cmd>` process on the conversation; its stdout lines."""
        p = subprocess.run([sys.executable, "-m", "goa", cmd, "--lang", self.lang, "--llm", "offline",
                            "--decision", "local", "--repo", self.repo, *args], input=stdin, capture_output=True,
                           text=True, encoding="utf-8", env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.splitlines()

    def waiting(self):
        return Agent(self.repo, llm="offline", decision="local", lang=self.lang).pending


class Chat(Case):
    def test_start_shows_the_question_and_that_the_next_message_answers_it(self):
        self.asked()
        out = self.goa("chat")
        self.assertTrue(out[0].startswith("Git Ontology Agent "))
        self.assertTrue(out[1].startswith("Talk any time"))
        self.assertEqual(out[2:], ["", LABEL + QUESTION["en"], HINT + NEXT["en"]])
        self.assertEqual(self.waiting()["n"], 2)                         # looking at it does not answer it

    def test_the_first_line_typed_is_taken_as_the_reply(self):
        self.asked()
        out = self.goa("chat", stdin="yes, apply it\n")
        at = out.index(LABEL + QUESTION["en"])
        self.assertTrue(out[at + 2].startswith("  Agent (interim)"))     # right under the notice
        self.assertIn("k1 supplement", out[at + 3])
        self.assertIsNone(self.waiting())
        self.assertNotIn("? R2", "\n".join(self.goa("chat")))            # answered: the next start is quiet


class Ask(Case):
    def test_first_message_taken_as_the_reply_says_so_in_one_line(self):
        self.asked()
        out = self.goa("ask", "yes, apply it")
        self.assertEqual(out[0], LABEL + TAKEN["en"] + QUESTION["en"])
        self.assertTrue(out[1].startswith("  Agent (interim)"))
        self.assertIn("k1 supplement", out[2])
        self.assertEqual([l for l in out if "? R" in l], [out[0]])       # said once
        self.assertTrue(any("Agent (final)" in l for l in out))          # the held merge went through
        self.assertIsNone(self.waiting())
        again = self.goa("ask", MEETING)                                 # answered: a new request, no notice
        self.assertTrue(again[0].startswith("  Agent (interim)"))

    def test_several_messages_mark_the_reply_and_number_the_rest(self):
        self.asked()
        out = self.goa("ask", "no, handle it separately", MEETING)
        self.assertEqual(out[:3], ["", "User (reply)       no, handle it separately",
                                   LABEL + TAKEN["en"] + QUESTION["en"]])
        self.assertIn("User (R3)          " + MEETING, out)
        self.assertEqual(sum("? R" in l for l in out), 1)                # only the first message is a reply

    def test_a_question_asked_in_the_same_run_is_not_repeated(self):
        out = self.goa("ask", TRIP["en"], UMBRELLA["en"], "yes, apply it")
        self.assertIn("  Agent (interim)  " + QUESTION["en"], out)       # it was just on screen as an answer
        self.assertIn("User (reply)       yes, apply it", out)
        self.assertNotIn("? R", "\n".join(out))


class AskEnds(Case):
    def test_a_run_that_asks_back_ends_on_the_notice(self):
        out = self.goa("ask", TRIP["en"], UMBRELLA["en"])
        self.assertEqual(out[-3:], ["  Agent (interim)  " + QUESTION["en"], out[-2], LABEL + ABOVE["en"]])
        self.assertEqual(sum("? R" in l for l in out), 1)
        self.assertEqual(self.waiting()["n"], 2)
        again = self.goa("ask", "yes, apply it")                         # the next ask takes it as the reply
        self.assertEqual(again[0], LABEL + TAKEN["en"] + QUESTION["en"])
        self.assertNotIn(ABOVE["en"], "\n".join(again))                 # answered: it ends without the notice
        self.assertIsNone(self.waiting())

    def test_one_message_on_a_conversation_with_work_open_ends_on_it_too(self):
        first = Agent(self.repo, llm="offline", decision="local", lang=self.lang)
        first.submit(TRIP[self.lang])
        out = self.goa("ask", UMBRELLA["en"])
        self.assertEqual(out[0], "  Agent (interim)  " + QUESTION["en"])
        self.assertEqual(out[-1], LABEL + ABOVE["en"])


class ChatAsks(Case):
    def test_the_notice_follows_the_question_and_the_next_line_answers_it(self):
        out = self.goa("chat", stdin=f"{TRIP['en']}\n{UMBRELLA['en']}\n\nyes, apply it\n")
        at = out.index("  Agent (interim)  " + QUESTION["en"])
        self.assertTrue(out[at + 1].startswith(HINT + "from "))
        self.assertEqual(out[at + 2], LABEL + ABOVE["en"])               # right under it
        self.assertEqual(sum(ABOVE["en"] in l for l in out), 1)          # the empty line does not repeat it
        self.assertTrue(any("k1 supplement" in l for l in out[at + 3:]))
        self.assertIsNone(self.waiting())


class Quiet(Case):
    def test_chat_with_nothing_asked_prints_its_two_lines(self):
        out = self.goa("chat")
        self.assertEqual(len(out), 2)
        self.assertTrue(out[1].startswith("Talk any time"))

    def test_ask_with_nothing_asked_prints_only_the_answers(self):
        out = self.goa("ask", TRIP["en"])
        self.assertTrue(out[0].startswith("  Agent (interim)"))
        self.assertNotIn("? R", "\n".join(out))

    def test_json_lines_stay_json_and_say_it_in_ready(self):
        self.asked()
        events = [json.loads(line) for line in self.goa("ask", "--json", "yes, apply it")]   # every line parses
        self.assertEqual((events[0]["type"], events[0]["pending"]), ("ready", {"n": 2, "question": QUESTION["en"]}))
        self.assertEqual(events[1], {"type": "user", "n": None, "text": "yes, apply it"})
        self.assertFalse(any(TAKEN["en"].strip() in json.dumps(e) for e in events))

    def test_json_lines_stay_json_when_ask_ends_on_a_question(self):
        events = [json.loads(line) for line in self.goa("ask", "--json", TRIP["en"], UMBRELLA["en"])]
        self.assertIn(QUESTION["en"], [e["text"] for e in events if e["type"] == "answer"])
        self.assertFalse(any(ABOVE["en"] in json.dumps(e) for e in events))


class Done(Case):
    """`goa ask --json` ends on one `done` line that says whether the next message answers a question."""

    def events(self, *args, code=0):
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--json", "--lang", self.lang, "--llm", "offline",
                            "--decision", "local", "--repo", self.repo, *args], capture_output=True, text=True,
                           encoding="utf-8", env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, code, p.stderr)
        return [json.loads(line) for line in p.stdout.splitlines()]                   # every line parses

    def test_a_run_that_asks_back_ends_on_done_with_the_question(self):
        events = self.events(TRIP["en"], UMBRELLA["en"])
        self.assertEqual(events[-1], {"type": "done", "pending": {"n": 2, "question": QUESTION["en"]}})
        self.assertEqual([e["type"] for e in events].count("done"), 1)
        self.assertEqual(self.waiting()["n"], 2)

    def test_the_question_in_done_is_in_the_conversation_language(self):
        self.lang = "ko"
        events = self.events(TRIP["ko"], UMBRELLA["ko"])
        self.assertEqual(events[-1], {"type": "done", "pending": {"n": 2, "question": QUESTION["ko"]}})

    def test_a_run_with_nothing_left_ends_on_done_with_null(self):
        events = self.events(MEETING)
        self.assertEqual(events[-1], {"type": "done", "pending": None})
        self.assertEqual([e["type"] for e in events].count("done"), 1)

    def test_a_reply_that_settles_the_question_ends_on_done_with_null(self):
        self.asked()
        events = self.events("yes, apply it")
        self.assertEqual(events[0]["pending"], {"n": 2, "question": QUESTION["en"]})   # ready: waiting
        self.assertTrue(any(e["type"] == "answer" and e["kind"] == "final" for e in events))
        self.assertEqual(events[-1], {"type": "done", "pending": None})
        self.assertIsNone(self.waiting())

    def test_a_failed_run_ends_on_error_without_done(self):
        self.env.update(GOA_CLAUDE_BIN="goa-missing-claude")
        p = subprocess.run([sys.executable, "-m", "goa", "ask", "--json", "--lang", "en", "--llm", "claude-code",
                            "--decision", "local", "--repo", self.repo, MEETING], capture_output=True, text=True,
                           encoding="utf-8", env=self.env, cwd=self.tmp, timeout=120)
        self.assertEqual(p.returncode, 1, p.stderr)
        events = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual(events[-1]["type"], "error")
        self.assertNotIn("done", [e["type"] for e in events])


class Serve(Case):
    def serve(self, *lines):
        """One `goa serve` process: write the lines (a str is a message, a dict a command), close stdin; its events."""
        sent = "".join(json.dumps(l if isinstance(l, dict) else {"type": "submit", "text": l}) + "\n" for l in lines)
        return [json.loads(line) for line in self.goa("serve", stdin=sent)]              # every line parses

    def ends_on_done(self, events, pending):
        self.assertEqual(events[-1], {"type": "done", "pending": pending})
        self.assertEqual([e["type"] for e in events].count("done"), 1)
        tasks = [e for e in events if e["type"] == "tasks"]
        self.assertEqual(tasks[-1]["pending"] if tasks else None, pending)                # as the last tasks said


class ServeDone(Serve):
    """`goa serve` ends on the same `done` line as `goa ask --json` when its input ends."""

    def test_end_of_input_finishes_the_work_and_ends_on_done_with_null(self):
        events = self.serve(TRIP["en"])
        self.ends_on_done(events, None)
        self.assertEqual([e["kind"] for e in events if e["type"] == "answer"][-1], "final")   # the work came first
        self.assertEqual([e["open"] for e in events if e["type"] == "tasks"][-1], [])

    def test_a_question_left_waiting_is_in_done(self):
        events = self.serve(TRIP["en"], UMBRELLA["en"])
        self.ends_on_done(events, {"n": 2, "question": QUESTION["en"]})
        self.assertEqual(self.waiting()["n"], 2)
        again = self.serve("yes, apply it")                              # the next start takes the reply
        self.assertEqual(again[0]["pending"], {"n": 2, "question": QUESTION["en"]})
        self.ends_on_done(again, None)

    def test_the_question_in_done_is_in_the_conversation_language(self):
        self.lang = "ko"
        self.ends_on_done(self.serve(TRIP["ko"], UMBRELLA["ko"]), {"n": 2, "question": QUESTION["ko"]})

    def test_nothing_sent_and_nothing_asked_is_ready_then_done(self):
        self.assertEqual([e["type"] for e in self.serve()], ["ready", "done"])


class LateStep:
    """An agent whose step is still running when quit comes in, like a slow LLM call."""
    llm = type("L", (), {"name": "slow", "model": ""})()
    decision = type("D", (), {"name": "slow"})()
    lang, n, pending = "en", 0, None
    repo = type("R", (), {"path": "/x"})()

    def __init__(self, on_step):
        self.on_step = on_step
        self.started, self.release, self.finished = threading.Event(), threading.Event(), threading.Event()

    def busy(self):
        return not self.finished.is_set()

    def open_tasks(self):
        return []

    def tick(self):
        self.started.set()
        self.release.wait(10)
        self.on_step("req/1", "late step")
        self.finished.set()


class ServeQuit(Serve):
    """`{"type": "quit"}` stops now and ends on the same `done` line."""

    def test_quit_with_a_question_waiting_ends_on_done_with_the_question(self):
        self.asked()
        self.ends_on_done(self.serve({"type": "quit"}), {"n": 2, "question": QUESTION["en"]})
        self.assertEqual(self.waiting()["n"], 2)                         # quitting does not answer it

    def test_quit_right_after_a_message_ends_on_done_with_null(self):
        events = self.serve(TRIP["en"], {"type": "quit"}, MEETING)
        self.ends_on_done(events, None)
        self.assertEqual([e["text"] for e in events if e["type"] == "user"], [TRIP["en"]])   # nothing read after quit

    def test_a_step_that_outlives_quit_writes_nothing_after_done(self):
        out, agents = io.StringIO(), []

        def make(on_answer, on_step):
            agents.append(LateStep(on_step))
            return agents[0]

        def lines():
            self.assertTrue(agents[0].started.wait(10))                  # quit arrives in the middle of a step
            yield json.dumps({"type": "quit"}) + "\n"

        with mock.patch.object(serve, "STOP_WAIT", 0.05):
            self.assertEqual(serve.Server(make, lines(), out).run(), 0)
        self.assertFalse(agents[0].finished.is_set())                    # quit did not wait for the work
        agents[0].release.set()
        self.assertTrue(agents[0].finished.wait(10))
        self.assertEqual([json.loads(l) for l in out.getvalue().splitlines()][1:], [{"type": "done", "pending": None}])

    def test_done_closes_the_event_stream(self):
        out = io.StringIO()
        ev = serve.Events(out)
        for kind in ("step", "done", "step", "done"):
            ev.emit(kind)
        self.assertEqual([json.loads(l)["type"] for l in out.getvalue().splitlines()], ["step", "done"])


class DoneDocs(unittest.TestCase):
    def test_readme_says_ask_json_ends_on_done(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn('`goa ask --json` writes the same events and ends on `{"type": "done", "pending": ...}`', readme)

    def test_readme_says_serve_ends_on_done_at_end_of_input_and_on_quit(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn('When `goa serve` stops, at end of input or on `{"type": "quit"}`, its last line is '
                      '`{"type": "done", "pending": ...}`', readme)

    def test_serve_lists_the_done_event(self):
        self.assertRegex(serve.__doc__, r"\n    done      \{pending\}\s+the last line: when `goa serve` stops, "
                                        r"at end of input and on quit alike,\s+and when `goa ask --json` ends")

    def test_serve_help_names_the_done_event(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit), \
                mock.patch.object(cli.env, "load", lambda p: []):          # keep a local .env out of os.environ
            cli.main(["serve", "--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("a quit command stops now; both end on a done event", text)

    def test_ask_help_names_the_done_event(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit), \
                mock.patch.object(cli.env, "load", lambda p: []):          # keep a local .env out of os.environ
            cli.main(["ask", "--help"])
        self.assertIn("done event", " ".join(out.getvalue().split()))


class Korean(Case):
    lang = "ko"

    def test_chat_and_ask_say_it_in_korean(self):
        self.asked()
        self.assertEqual(self.goa("chat")[2:], ["", LABEL + QUESTION["ko"], HINT + NEXT["ko"]])
        out = self.goa("ask", "응, 반영해 줘")
        self.assertEqual(out[0], LABEL + TAKEN["ko"] + QUESTION["ko"])
        self.assertTrue(out[1].startswith("  Agent (interim)"))

    def test_a_question_left_waiting_says_it_in_korean(self):
        out = self.goa("ask", TRIP["ko"], UMBRELLA["ko"])
        self.assertEqual(out[-1], LABEL + ABOVE["ko"])
        chat = self.goa("chat", stdin="응, 반영해 줘\n")
        self.assertNotIn(ABOVE["ko"], "\n".join(chat))                  # waiting already: this line is the reply


class Strings(unittest.TestCase):
    def test_every_notice_is_written_in_every_supported_language(self):
        self.assertEqual(set(i18n.NOTICES), {"reply_next", "reply_taken", "reply_above"})
        for key, by_lang in i18n.NOTICES.items():
            self.assertEqual(set(by_lang), set(i18n.SUPPORTED), key)
            fields = {lang: sorted(f for _, f, _, _ in string.Formatter().parse(text) if f)
                      for lang, text in by_lang.items()}
            self.assertEqual(len({tuple(f) for f in fields.values()}), 1, fields)   # same blanks to fill

    def test_notices_match_what_the_cli_prints(self):
        for lang in i18n.SUPPORTED:
            self.assertEqual(i18n.notice("reply_next", lang), NEXT[lang])
            self.assertEqual(i18n.notice("reply_taken", lang, question="Q?"), TAKEN[lang] + "Q?")
            self.assertEqual(i18n.notice("reply_above", lang), ABOVE[lang])

    def test_a_language_without_a_template_reads_the_english_notice(self):
        self.assertEqual(i18n.notice("reply_next", "ja"), NEXT["en"])

    def test_the_sentences_live_in_i18n_only(self):
        source = Path(cli.__file__).read_text(encoding="utf-8")
        for text in (*NEXT.values(), *TAKEN.values(), *ABOVE.values()):
            self.assertNotIn(text.strip(), source)

    def test_a_question_whose_text_is_lost_leaves_no_trailing_space(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._print_asked(2, "", i18n.notice("reply_next", "en"))
        self.assertEqual(out.getvalue().splitlines(), ["  ? R2", HINT + NEXT["en"]])


if __name__ == "__main__":
    unittest.main()
