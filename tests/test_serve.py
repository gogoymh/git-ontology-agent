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

from goa import cli, connect, serve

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
# A real `goa serve` whose submits numbered in FAIL_SUBMITS (1 is the first) raise, like a provider that is missing.
SUBMIT_FAILS = """import os, sys
from goa import cli
from goa.agent import Agent

submit, calls = Agent.submit, []
fail = {int(n) for n in os.environ["FAIL_SUBMITS"].split(",") if n}

def flaky(self, text):
    calls.append(text)
    if len(calls) in fail:
        raise RuntimeError("claude is not installed")
    return submit(self, text)

Agent.submit = flaky
sys.exit(cli.main(sys.argv[1:]))
"""
MEETING = "What time is tomorrow's meeting?"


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
        self.assertEqual(answers[0]["kind"], "interim")
        self.assertEqual(answers[-1]["kind"], "final")
        self.assertTrue(all(a["kind"] == "interim" for a in answers[:-1]))
        k1 = next(a for a in answers if a["relation"] == "k1")
        self.assertEqual((k1["relation"], k1["relation_name"]), ("k1", "supplement"))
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
        self.assertEqual((final["kind"], final["text"]), ("final", "Here is what I found: Tomorrow's meeting at 2:00 PM. "
                         "This comes from a sample calendar: tell me the real time and I will use that."))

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
        rel_or_final = [(a["kind"], a["relation"]) for a in answers if a["relation"] or a["kind"] == "final"]
        self.assertEqual(answers[0]["kind"], "interim")
        self.assertEqual(rel_or_final, [("interim", "k1"), ("final", "")])
        self.assertIn("The budget (₩500,000) came from your second request.", answers[-1]["text"])

    def test_sign_ins_through_serve_with_mock(self):
        events = self.piped([json.dumps({"type": "submit", "text": "What time is tomorrow's meeting?"})],
                            "--mock", "--llm", "claude-code", "--decision", "llm:codex")
        self.assertEqual((events[0]["llm"], events[0]["model"], events[0]["decision"]),
                         ("claude-code", "fable", "llm/codex"))
        final = [e for e in events if e["type"] == "answer"][-1]
        self.assertEqual(final["kind"], "final")
        self.assertIn("2:00 PM", final["text"])

    def test_auto_without_any_connection_is_offline(self):
        self.env.update(GOA_CLAUDE_BIN="goa-missing-claude", GOA_CODEX_BIN="goa-missing-codex")
        for _, _, key in connect.API_KEYS:
            self.env.pop(key, None)
        events = self.piped([])
        self.assertEqual((events[0]["llm"], events[0]["decision"]), ("offline", "local/heuristic"))

    def test_preview_merge_and_impact_events_leave_git_refs_unchanged(self):
        from goa.agent import Agent
        from goa.ontology import CONSTRAINT, Claim

        conv = os.path.join(self.tmp, "conv")
        agent = Agent(conv, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        for _ in range(4):
            agent.tick()  # finish steps on req/1 without merging yet
        # Hold req/1 with a pending target clarification so serve's background worker does not tick req/1
        agent.submit("R99 keep the budget under 400,000 won")
        self.assertIsNotNone(agent.pending)
        main_state = agent.repo.read_state("main")
        main_state.put(Claim("constraint.budget", CONSTRAINT, "₩500,000", "req.9", label="budget", at=99))
        agent.repo.commit_state("main", main_state, "budget on main", {})
        refs_before = agent.repo.git("show-ref")

        events = self.piped([
            json.dumps({"type": "preview_merge", "branch": "req/1"}),
            json.dumps({"type": "preview_merge", "branch": "req/99"}),
            json.dumps({"type": "impact", "claim_id": "plan.hotel", "ref": "req/1"}),
            json.dumps({"type": "impact", "claim_id": "missing.claim", "ref": "main"}),
            json.dumps({"type": "impact", "claim_id": "plan.hotel", "ref": "--bad"}),
            json.dumps({"type": "quit"}),
        ], "--llm", "offline", "--decision", "local")

        preview = next(e for e in events if e["type"] == "merge_preview")
        self.assertEqual(preview["branch"], "req/1")
        self.assertFalse(preview["ready_to_merge"])
        self.assertIn("plan.hotel", preview["stale_branch"])
        self.assertIn("plan.hotel", preview["stale"])

        impacts = [e for e in events if e["type"] == "impact"]
        self.assertEqual(len(impacts), 2)
        self.assertTrue(impacts[0]["found"])
        self.assertEqual(impacts[0]["id"], "plan.hotel")
        self.assertIn("hotel.candidates", impacts[0]["upstream"])
        self.assertIn("plan.total", impacts[0]["downstream"])
        self.assertFalse(impacts[1]["found"])

        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertTrue(any("unknown branch" in m for m in errors), errors)
        self.assertTrue(any("invalid ref" in m for m in errors), errors)
        self.assertEqual(agent.repo.git("show-ref"), refs_before)

    def test_audit_and_restore_commands(self):
        from goa.agent import Agent
        from goa.ontology import DECISION, FINDING, Claim, State

        conv = os.path.join(self.tmp, "conv")
        agent = Agent(conv, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.stop_tasks("req/1")
        self.assertIsNotNone(agent.repo.rev("cancelled/req/1"))

        # Add an auxiliary snapshot with a redundant edge for audit redundant=True
        agent.repo.branch("check/red", "main")
        agent.repo.commit_state("check/red", State([
            Claim("src.a", FINDING, "1"),
            Claim("src.b", FINDING, "2", depends_on=["src.a"]),
            Claim("out", DECISION, "3", depends_on=["src.*", "src.a"]),
        ]), "redundant fixture", {})
        refs_before_audit = agent.repo.git("show-ref")

        # 1. Read-only audit + validation errors leave Git refs untouched
        audit_events = self.piped([
            json.dumps({"type": "audit"}),
            json.dumps({"type": "audit", "refs": ["main", "check/red"], "history": 2, "redundant": True}),
            json.dumps({"type": "audit", "refs": []}),
            json.dumps({"type": "audit", "history": 0}),
            json.dumps({"type": "audit", "redundant": "yes"}),
            json.dumps({"type": "quit"}),
        ], "--llm", "offline", "--decision", "local")
        audits = [e for e in audit_events if e["type"] == "audit"]
        self.assertEqual(len(audits), 2)
        self.assertTrue(audits[0]["ok"])
        self.assertFalse(audits[0]["redundant"])
        self.assertEqual([r["ref"] for r in audits[0]["rows"]], ["main"])
        self.assertTrue(audits[1]["ok"])
        self.assertTrue(audits[1]["redundant"])
        red_rows = [r for r in audits[1]["rows"] if r["ref"] == "check/red" and r.get("redundant")]
        self.assertEqual(red_rows[0]["redundant"], [["out", "src.a"]])
        audit_errors = [e["message"] for e in audit_events if e["type"] == "error"]
        self.assertEqual(len(audit_errors), 3)
        self.assertEqual(agent.repo.git("show-ref"), refs_before_audit)

        # 2. restore reopens cancelled/req/1, emits restored + tasks, and wakes worker to merge into main
        restore_events = self.piped([
            json.dumps({"type": "restore", "branch": "cancelled/req/99"}),
            json.dumps({"type": "restore", "branch": "cancelled/req/1"}),
        ], "--llm", "offline", "--decision", "local")
        restore_errors = [e["message"] for e in restore_events if e["type"] == "error"]
        self.assertTrue(any("no cancelled task" in m for m in restore_errors), restore_errors)
        restored = next(e for e in restore_events if e["type"] == "restored")
        self.assertEqual((restored["n"], restored["branch"], restored["title"]),
                         (1, "req/1", "Busan trip plan"))
        self.assertRegex(restored["base"], r"^[0-9a-f]{7}$")
        tasks_events = [e["open"] for e in restore_events if e["type"] == "tasks"]
        self.assertTrue(any(open_list == [{"n": 1, "title": "Busan trip plan", "branch": "req/1"}]
                            for open_list in tasks_events))
        self.assertEqual(tasks_events[-1], [])
        finals = [e for e in restore_events if e["type"] == "answer" and e["kind"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertIn("Busan", finals[0]["text"])

    def test_explicit_null_and_bool_bypass_rejected_and_safety_audit_event(self):
        from goa.agent import Agent
        from goa.ontology import ASSUMPTION, CONSTRAINT, DECISION, Claim, State

        conv = os.path.join(self.tmp, "conv")
        agent = Agent(conv, llm="offline", decision="local", lang="en")
        agent.repo.commit_state("main", State([
            Claim("trip.city", ASSUMPTION, "Busan", "req.1", evidence="user", confidence=0.95),
            Claim("plan.train", DECISION, "08:00 KTX", "req.1", depends_on=["trip.city"]),
        ]), "clean fixture", {})

        agent.repo.branch("check/unsafe", "main")
        agent.repo.commit_state("check/unsafe", State([
            Claim("a.guess", ASSUMPTION, "tentative", "req.1", evidence="inferred", confidence=0.4),
            Claim("c.rule", CONSTRAINT, "exclude luxury", "req.1"),
            Claim("d.pick", DECISION, "book luxury suite", "req.1", depends_on=["a.guess", "c.rule"]),
        ]), "unsafe fixture", {})
        refs_before = agent.repo.git("show-ref")
        pol_before = dict(agent.policy)

        bad_cmds = [
            {"type": "audit", "history": None},
            {"type": "audit", "history": True},
            {"type": "audit", "refs": None},
            {"type": "audit", "refs": []},
            {"type": "audit", "redundant": None},
            {"type": "history", "limit": None},
            {"type": "history", "limit": True},
            {"type": "history", "limit": 0},
            {"type": "history", "limit": -5},
            {"type": "history", "limit": "5"},
            {"type": "history", "before": None},
            {"type": "policy", "key": "intent_change", "value": True},
            {"type": "policy", "key": "intent_change", "value": False},
            {"type": "policy", "key": "intent_change", "value": None},
            {"type": "policy", "key": None, "value": 0.5},
            {"type": "state", "ref": None},
            {"type": "diff", "ref": None},
            {"type": "preview_merge", "branch": None},
            {"type": "impact", "claim_id": "plan.hotel", "ref": None},
            {"type": "stop", "branch": None},
            {"type": "restore", "branch": None},
            {"type": "safety_audit", "ref": None},
            {"type": "safety_audit", "ref": "--bad"},
            {"type": "safety_audit", "ref": "no/such/ref"},
            {"type": "safety_audit", "min_confidence": None},
            {"type": "safety_audit", "min_confidence": True},
            {"type": "safety_audit", "min_confidence": 1.2},
            {"type": "safety_audit", "required_ids": None},
            {"type": "safety_audit", "required_ids": [""]},
        ]
        events = self.piped([
            *(json.dumps(c) for c in bad_cmds),
            json.dumps({"type": "safety_audit"}),
            json.dumps({"type": "safety_audit", "ref": "check/unsafe", "min_confidence": 0.7,
                        "required_ids": ["missing.req"]}),
            json.dumps({"type": "quit"}),
        ], "--llm", "offline", "--decision", "local")

        errors = [e for e in events if e["type"] == "error"]
        self.assertEqual(len(errors), len(bad_cmds), [e["message"] for e in errors])
        self.assertEqual([e for e in events if e["type"] == "audit"], [])
        self.assertEqual([e for e in events if e["type"] == "policy"], [])

        safety_events = [e for e in events if e["type"] == "safety_audit"]
        self.assertEqual(len(safety_events), 2)
        clean_ev, unsafe_ev = safety_events
        self.assertEqual(clean_ev["ref"], "main")
        self.assertTrue(clean_ev["ok"])
        self.assertEqual(clean_ev["semantic_conflicts"], [])
        self.assertTrue(clean_ev["assumptions"]["ok"])
        self.assertFalse(any(clean_ev["unresolved"].values()))

        self.assertEqual(unsafe_ev["ref"], "check/unsafe")
        self.assertFalse(unsafe_ev["ok"])
        self.assertEqual(len(unsafe_ev["semantic_conflicts"]), 1)
        self.assertEqual(unsafe_ev["assumptions"]["missing_required"], ["missing.req"])
        self.assertEqual(len(unsafe_ev["assumptions"]["low_confidence"]), 1)
        self.assertEqual(unsafe_ev["assumptions"]["counterfactual_impact"]["a.guess"], ["d.pick"])

        reopened = Agent(conv, llm="offline", decision="local", lang="en")
        self.assertEqual(reopened.policy, pol_before)
        self.assertEqual(reopened.repo.git("show-ref"), refs_before)

    def test_simulate_trace_and_recheck_events(self):
        from goa import verify
        from goa.agent import Agent
        from goa.ontology import DECISION, INVALID, Claim
        from goa.skills import Skill

        conv = os.path.join(self.tmp, "conv")
        agent = Agent(conv, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.run()
        agent.submit("Actually, not Busan but Daegu")
        agent.run()
        refs_before = agent.repo.git("show-ref")

        events = self.piped([
            json.dumps({
                "type": "simulate",
                "ref": "main",
                "mode": "supplement",
                "merge_into": "main",
                "changes": [{"id": "constraint.budget", "value": "₩500,000"}],
            }),
            json.dumps({"type": "trace", "ref": "main"}),
            json.dumps({"type": "trace", "ref": "main", "claim_id": "trip.city", "history": 10}),
            json.dumps({"type": "simulate", "changes": []}),
            json.dumps({"type": "simulate", "changes": [{"id": "trip.city", "value": "Seoul"}], "mode": None}),
            json.dumps({"type": "trace", "history": True}),
            json.dumps({"type": "recheck", "extra": 1}),
            json.dumps({"type": "quit"}),
        ], "--llm", "offline", "--decision", "local")

        sim_ev = next(e for e in events if e["type"] == "simulate")
        self.assertEqual(sim_ev["mode"], "supplement")
        self.assertEqual(sim_ev["applied"][0]["id"], "constraint.budget")
        self.assertIn("plan.hotel", sim_ev["invalidated"])
        self.assertEqual(sim_ev["kept"], ["plan.train"])
        self.assertEqual(sim_ev["merge_preview"]["into"], "main")

        trace_evs = [e for e in events if e["type"] == "trace"]
        self.assertEqual(len(trace_evs), 2)
        self.assertIn("summary", trace_evs[0])
        self.assertEqual(trace_evs[1]["type"], "trace")
        self.assertEqual(trace_evs[1]["claim_type"], "Assumption")
        self.assertEqual(trace_evs[1]["id"], "trip.city")
        self.assertTrue(any(item["action"] == "changed" for item in trace_evs[1]["timeline"]))

        err_evs = [e for e in events if e["type"] == "error"]
        self.assertEqual(len(err_evs), 4)
        self.assertEqual(agent.repo.git("show-ref"), refs_before)

        # Recheck command over serve unblocks a held task and emits `rechecked`
        gate = {"ok": False}

        def fake_checker(cmd, cwd, timeout, cid):
            return verify.CheckResult(cid, cmd, gate["ok"], 0 if gate["ok"] else 1, "verify out", False)

        class _HeldSkill(Skill):
            name = "held-skill"

            def owns(self, text):
                return True

            def next_step(self, state, req, at):
                c = state.get("d.gate")
                if c is not None and c.status != INVALID:
                    return None
                return [Claim("d.gate", DECISION, "ship it", req, check="check-gate", label="gate", at=at)]

        held_dir = os.path.join(self.tmp, "held-conv")
        held_agent = Agent(held_dir, llm="offline", decision="local", lang="en",
                           skills=[_HeldSkill("en")], checker=fake_checker)
        held_agent.submit("run gated task")
        held_agent.run()
        self.assertTrue(held_agent.held_on_checks())

        gate["ok"] = True
        inp = io.StringIO(json.dumps({"type": "recheck"}) + "\n" + json.dumps({"type": "quit"}) + "\n")
        out = io.StringIO()
        srv = serve.Server(lambda on_a, on_s: held_agent, inp, out)
        held_agent.on_answer = srv.ev.answer
        held_agent.on_step = lambda b, s: srv.ev.emit("step", branch=b, subject=s)
        self.assertEqual(srv.run(), 0)
        recheck_events = [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]
        rechecked = next(e for e in recheck_events if e["type"] == "rechecked")
        self.assertFalse(rechecked["in_progress"])
        self.assertFalse(rechecked["held_on_checks"])
        self.assertTrue(any(e["type"] == "answer" and e["kind"] == "final" for e in recheck_events))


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


class Unapplied(Case):
    """A message whose submit fails is not taken. At end of input `goa serve` says so the way `goa ask --json` does
    when its message fails: the last line is an error, no `done` follows, the exit code is 1. Sending the same
    message again and having it applied clears it, and quit stops now, so both end on `done` with code 0."""

    def setUp(self):
        super().setUp()
        self.env["GOA_CLAUDE_BIN"] = "goa-missing-claude"                 # `claude` is not installed

    def run_goa(self, argv, lines=()):
        """A real `goa` process fed these lines, then end of input: the process and its events."""
        p = subprocess.run(argv, input="".join(l + "\n" for l in lines), capture_output=True, text=True,
                           env=self.env, cwd=self.tmp, timeout=120)
        return p, [json.loads(l) for l in p.stdout.splitlines()]          # stdout stays pure JSON

    def without_claude(self):
        """`goa serve --llm claude-code` with one message and no `claude` to run it."""
        return self.run_goa(self.argv("--llm", "claude-code"), [json.dumps({"type": "submit", "text": TRIP})])

    def flaky(self, *lines, fail="1"):
        """An offline `goa serve` whose submits numbered in `fail` raise."""
        self.env["FAIL_SUBMITS"] = fail
        return self.run_goa(self.argv("--llm", "offline", "--decision", "local", run=("-c", SUBMIT_FAILS)), lines)

    def test_a_message_never_applied_ends_on_an_error_line_with_code_1(self):
        p, events = self.without_claude()
        self.assertEqual(p.returncode, 1, p.stderr)
        errors = [e["message"] for e in events if e["type"] == "error"]
        self.assertIn("goa-missing-claude is not installed", errors[0])
        self.assertEqual(events[-1], {"type": "error", "message": "gave up at end of input: 1 message was not applied"})
        self.assertNotIn("done", [e["type"] for e in events])
        self.assertIn("goa.serve: serve gave up at end of input: 1 message was not applied, left open: none", p.stderr)

    def test_ask_json_ends_the_same_way(self):
        serve_p, served = self.without_claude()
        ask_p, asked = self.run_goa([sys.executable, "-m", "goa", "ask", "--json", "--lang", "en", "--repo",
                                     os.path.join(self.tmp, "ask"), "--llm", "claude-code", TRIP])
        self.assertEqual((serve_p.returncode, ask_p.returncode), (1, 1), serve_p.stderr + ask_p.stderr)
        self.assertEqual((served[-1]["type"], asked[-1]["type"]), ("error", "error"))
        self.assertNotIn("done", [e["type"] for e in served + asked])
        self.assertEqual([e["message"] for e in served if e["type"] == "error"][0], asked[-1]["message"])

    def test_the_same_message_sent_again_and_applied_ends_on_done_with_code_0(self):
        p, events = self.flaky(TRIP, json.dumps({"type": "submit", "text": f"  {TRIP}"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual([e["message"] for e in events if e["type"] == "error"], ["claude is not installed"])
        self.assertEqual([e["kind"] for e in events if e["type"] == "answer"][-1], "final")
        self.assertEqual(events[-1], {"type": "done", "pending": None})
        self.assertIn("goa.serve: a failed message was sent again and applied (0 not applied)", p.stderr)

    def test_quit_after_a_failed_message_ends_on_done_with_code_0(self):
        p, events = self.flaky(TRIP, json.dumps({"type": "quit"}))
        self.assertEqual(p.returncode, 0, p.stderr)                      # quit asks to stop now
        self.assertEqual([e["message"] for e in events if e["type"] == "error"], ["claude is not installed"])
        self.assertEqual(events[-1], {"type": "done", "pending": None})

    def test_the_work_taken_is_finished_before_the_last_error(self):
        p, events = self.flaky(TRIP, MEETING)                             # the trip fails, the meeting is taken
        self.assertEqual(p.returncode, 1, p.stderr)
        final = [e for e in events if e["type"] == "answer"][-1]
        self.assertEqual((final["kind"], final["text"]), ("final", "Here is what I found: Tomorrow's meeting at 2:00 PM. "
                         "This comes from a sample calendar: tell me the real time and I will use that."))
        self.assertEqual([e["open"] for e in events if e["type"] == "tasks"][-1], [])    # nothing left open
        self.assertEqual(events[-1], {"type": "error", "message": "gave up at end of input: 1 message was not applied"})
        self.assertNotIn("done", [e["type"] for e in events])


class UnappliedDocs(unittest.TestCase):
    def test_readme_says_a_message_not_applied_ends_on_an_error_line(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("A message that fails, for example when `claude` is not installed, ends `goa serve` the same "
                      "way at end of input, after the rest of the work is done, unless the same message was sent "
                      "again and applied. `{\"type\": \"quit\"}` stops now and still ends on `done` with exit code 0.",
                      readme)

    def test_serve_lists_the_last_error_for_a_message_not_applied(self):
        self.assertIn("`done` follows and the exit code is 1, as when `goa ask --json` fails. A message that failed "
                      "and was not sent again and applied before end of input ends serve the same way, once the rest "
                      "of the work is finished", " ".join(serve.__doc__.split()))

    def test_serve_help_says_a_message_not_applied_exits_with_code_1(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit), \
                mock.patch.object(cli.env, "load", lambda p: []):          # keep a local .env out of os.environ
            cli.main(["serve", "--help"])
        self.assertIn("So does a message that failed and was not sent again and applied before end of input, once "
                      "the rest of the work is done.", " ".join(out.getvalue().split()))


if __name__ == "__main__":
    unittest.main()
