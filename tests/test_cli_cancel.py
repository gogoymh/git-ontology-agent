"""Cancelling ("그만", k4), correcting ("부산 말고 대구", k2), supplementing (k1), clearing, or quitting
immediately terminates an in-flight sign-in CLI subprocess (`claude -p` / `codex exec`) and discards stale work,
while progress checks (k5) and independent requests (k3) leave it running."""
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock as um

from goa import Agent, http, oauth, serve
from goa.decision import LocalDecision
from goa.llm import make_llm


FAKE_CLAUDE = f"""#!{sys.executable}
import json, os, signal, sys, time

if os.environ.get("GOA_TEST_IGNORE_SIGTERM") == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

prompt = sys.stdin.read()
marker_dir = os.environ["GOA_TEST_MARKER_DIR"]
release_file = os.environ.get("GOA_TEST_RELEASE_FILE", "")
argv = sys.argv[1:]
has_schema = "--json-schema" in argv

def reply(obj):
    if has_schema:
        print(json.dumps({{"type": "result", "is_error": False, "result": json.dumps(obj, ensure_ascii=False),
                           "structured_output": obj}}, ensure_ascii=False))
    else:
        print(json.dumps({{"type": "result", "is_error": False, "result": obj}}, ensure_ascii=False))
    sys.exit(0)

if not has_schema:
    # Responder prose
    if "대구" in prompt:
        reply("대구 출장 일정이 확정되었습니다.")
    if "500000" in prompt or "50만원" in prompt:
        reply("예산 50만원 이내로 부산 출장 일정을 확정했습니다.")
    if "부산" in prompt:
        reply("부산 출장 일정이 확정되었습니다.")
    reply("확인했습니다.")

if "Return only the Constraint" in prompt:
    new_msg = prompt.partition("New message: ")[2].splitlines()[0] if "New message: " in prompt else prompt
    claims = []
    if "대구" in new_msg:
        claims.append({{"id": "trip.city", "type": "Assumption", "value": "대구", "label": "출장지", "depends_on": []}})
    elif "부산" in new_msg:
        claims.append({{"id": "trip.city", "type": "Assumption", "value": "부산", "label": "출장지", "depends_on": []}})
    if "50만원" in new_msg or "500,000" in new_msg:
        claims.append({{"id": "constraint.budget", "type": "Constraint", "value": "50만원 이하", "label": "예산", "depends_on": []}})
    reply({{"claims": claims}})

# Work step (next_step)
is_daegu = "value: 대구" in prompt or "대구" in prompt and "부산 말고 대구" in prompt
has_budget = "constraint.budget" in prompt or "50만원" in prompt
is_meeting = "회의" in prompt

if is_meeting:
    reply({{"done": True, "remaining": [], "claims": [
        {{"id": "meeting.time", "type": "Finding", "value": "오후 2시", "label": "회의 시간", "depends_on": []}}
    ]}})

if not is_daegu and not has_budget:
    # Slow Busan step: write PID marker and wait until killed or released
    pid_file = os.path.join(marker_dir, f"pid-{{os.getpid()}}.txt")
    with open(pid_file, "w") as f:
        f.write(str(os.getpid()))
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if release_file and os.path.exists(release_file):
            reply({{"done": True, "remaining": [], "claims": [
                {{"id": "plan.busan", "type": "Decision", "value": "부산 KTX 08:00", "label": "부산 일정",
                  "depends_on": ["trip.city"]}}
            ]}})
        time.sleep(0.02)
    reply({{"done": True, "remaining": [], "claims": [
        {{"id": "plan.stale", "type": "Decision", "value": "부산 낡은 결과", "label": "부산 일정", "depends_on": []}}
    ]}})

if is_daegu:
    reply({{"done": True, "remaining": [], "claims": [
        {{"id": "plan.daegu", "type": "Decision", "value": "동대구 KTX 08:30", "label": "대구 일정",
          "depends_on": ["trip.city"]}}
    ]}})

reply({{"done": True, "remaining": [], "claims": [
    {{"id": "plan.budget", "type": "Decision", "value": "부산 호텔 A (50만원 이하)", "label": "예산 맞춤 숙소",
      "depends_on": ["trip.city", "constraint.budget"]}}
]}})
"""

FAKE_CODEX = f"""#!{sys.executable}
import json, os, sys, time

prompt = sys.stdin.read()
marker_dir = os.environ["GOA_TEST_MARKER_DIR"]
argv = sys.argv[1:]
out_file = argv[argv.index("-o") + 1]
has_schema = "--output-schema" in argv

def reply(text):
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(text)
    sys.exit(0)

if not has_schema:
    reply("확인했습니다.")

if "Return only the Constraint" in prompt:
    reply(json.dumps({{"claims": [
        {{"id": "trip.city", "type": "Assumption", "value": "부산", "label": "출장지", "depends_on": []}}
    ]}}, ensure_ascii=False))

pid_file = os.path.join(marker_dir, f"pid-{{os.getpid()}}.txt")
with open(pid_file, "w") as f:
    f.write(str(os.getpid()))
time.sleep(30.0)
reply(json.dumps({{"done": True, "remaining": [], "claims": []}}))
"""


def _write_exe(path: str, content: str) -> str:
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _wait_for_pid(marker_dir: str, timeout: float = 30.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        files = [f for f in os.listdir(marker_dir) if f.startswith("pid-")]
        if files:
            with open(os.path.join(marker_dir, files[0])) as f:
                raw = f.read().strip()
            if raw.isdigit():
                return int(raw)
        time.sleep(0.01)
    raise AssertionError(f"CLI subprocess did not start within {timeout}s")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _capture(fn, errors):
    try:
        fn()
    except BaseException as e:
        errors.append(e)


class _PipeInput:
    """Line-oriented blocking stdin for driving `serve.Server` in-process."""

    def __init__(self):
        self._r, self._w = os.pipe()
        self.reader = os.fdopen(self._r, "r", encoding="utf-8")
        self.writer = os.fdopen(self._w, "w", encoding="utf-8")

    def send(self, obj):
        self.writer.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.writer.flush()

    def close(self):
        try:
            self.writer.close()
        except OSError:
            pass

    def cleanup(self):
        self.close()
        try:
            self.reader.close()
        except OSError:
            pass


class _CLIBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-cli-cancel-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        self.markers = os.path.join(self.tmp, "markers")
        os.makedirs(self.markers)
        self.claude_bin = _write_exe(os.path.join(self.tmp, "fake-claude"), FAKE_CLAUDE)
        self.codex_bin = _write_exe(os.path.join(self.tmp, "fake-codex"), FAKE_CODEX)
        env = dict(os.environ)
        env.update(
            GOA_CLAUDE_BIN=self.claude_bin,
            GOA_CODEX_BIN=self.codex_bin,
            GOA_TEST_MARKER_DIR=self.markers,
            GOA_AGENTS_MD="0",
        )
        env.pop("GOA_TEST_IGNORE_SIGTERM", None)
        env.pop("GOA_TEST_RELEASE_FILE", None)
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)


class CancelRunningCLI(_CLIBase):
    def test_korean_stop_kills_running_claude_cli_and_closes_branch(self):
        agent = Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(), lang="ko")
        agent.submit("부산 출장 일정 짜줘")
        main_before = agent.repo.rev("main")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        pid = _wait_for_pid(self.markers)
        self.assertTrue(_pid_alive(pid))

        t0 = time.monotonic()
        [ans] = agent.submit("그만")
        self.assertEqual((ans.kind, ans.relation), ("interim", "k4"))
        worker.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(worker.is_alive(), "worker did not exit promptly after k4 cancel")
        self.assertLess(elapsed, 2.5, f"cancelling running CLI took too long: {elapsed:.2f}s")
        self.assertEqual(errors, [])
        self.assertFalse(_pid_alive(pid), "cancelled CLI child process is still alive")
        self.assertIsNone(agent.repo.rev("req/1"))
        self.assertIsNotNone(agent.repo.rev("cancelled/req/1"))
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertEqual(agent.open_tasks(), [])

    def test_cancel_kills_running_codex_cli_without_serve_error(self):
        inp = _PipeInput()
        self.addCleanup(inp.cleanup)
        out = io.StringIO()
        code_box = []

        def run_srv():
            code_box.append(serve.serve(
                lambda on_a, on_s: Agent(self.repo, llm=make_llm("codex"), decision=LocalDecision(),
                                         lang="ko", on_answer=on_a, on_step=on_s),
                inp=inp.reader, out=out))

        srv = threading.Thread(target=run_srv, daemon=True)
        srv.start()

        inp.send({"type": "submit", "text": "부산 출장 일정 짜줘"})
        pid = _wait_for_pid(self.markers)
        self.assertTrue(_pid_alive(pid))

        t0 = time.monotonic()
        inp.send({"type": "submit", "text": "그만"})
        inp.close()
        srv.join(timeout=5.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(srv.is_alive())
        self.assertLess(elapsed, 3.0)
        self.assertEqual(code_box, [0])
        self.assertFalse(_pid_alive(pid), "cancelled Codex CLI process is still alive")
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([e for e in events if e["type"] == "error"], [])
        self.assertTrue(any(e["type"] == "answer" and e["relation"] == "k4" for e in events))
        self.assertEqual(events[-1]["type"], "done")

    def test_sigterm_ignored_escalates_to_sigkill(self):
        os.environ["GOA_TEST_IGNORE_SIGTERM"] = "1"
        with um.patch.object(oauth, "KILL_GRACE", 0.05):
            agent = Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(), lang="ko")
            agent.submit("부산 출장 일정 짜줘")

            errors = []
            worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
            worker.start()
            pid = _wait_for_pid(self.markers)

            t0 = time.monotonic()
            [ans] = agent.submit("그만")
            self.assertEqual(ans.relation, "k4")
            worker.join(timeout=3.0)
            elapsed = time.monotonic() - t0

        self.assertFalse(worker.is_alive())
        self.assertLess(elapsed, 2.5)
        self.assertEqual(errors, [])
        self.assertFalse(_pid_alive(pid))


class CorrectRunningCLI(_CLIBase):
    def test_korean_correction_interrupts_busan_cli_and_completes_daegu(self):
        agent = Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(), lang="ko")
        agent.submit("부산 출장 일정 짜줘")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        pid = _wait_for_pid(self.markers)

        t0 = time.monotonic()
        [corr] = agent.submit("부산 말고 대구")
        self.assertEqual((corr.kind, corr.relation), ("interim", "k2"))
        worker.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(worker.is_alive())
        self.assertLess(elapsed, 2.5)
        self.assertEqual(errors, [])
        self.assertFalse(_pid_alive(pid), "stale Busan CLI was not terminated")
        self.assertTrue(agent._progressed, "tick should mark progress so work immediately restarts on Daegu")

        # Stale Busan decision must NOT have been committed
        state = agent.repo.read_state("req/1")
        self.assertEqual(state.get("trip.city").value, "대구")
        self.assertIsNone(state.get("plan.stale"))

        # Immediately run the corrected Daegu work to completion
        answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        self.assertIn("대구", answers[-1].text)
        main_state = agent.repo.read_state("main")
        self.assertIsNotNone(main_state.get("plan.daegu"))
        self.assertIsNone(main_state.get("plan.stale"))

    def test_supplement_interrupts_stale_cli_and_completes_with_budget_in_serve(self):
        inp = _PipeInput()
        self.addCleanup(inp.cleanup)
        out = io.StringIO()
        code_box = []

        def run_srv():
            code_box.append(serve.serve(
                lambda on_a, on_s: Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(),
                                         lang="ko", on_answer=on_a, on_step=on_s),
                inp=inp.reader, out=out))

        srv = threading.Thread(target=run_srv, daemon=True)
        srv.start()

        inp.send({"type": "submit", "text": "부산 출장 일정 짜줘"})
        pid = _wait_for_pid(self.markers)

        t0 = time.monotonic()
        inp.send({"type": "submit", "text": "예산은 50만원 이하로 해줘"})
        inp.close()
        srv.join(timeout=8.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(srv.is_alive())
        self.assertLess(elapsed, 5.0)
        self.assertEqual(code_box, [0])
        self.assertFalse(_pid_alive(pid))
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([e for e in events if e["type"] == "error"], [])
        finals = [e for e in events if e["type"] == "answer" and e["kind"] == "final"]
        self.assertEqual(len(finals), 1)
        self.assertIn("50만원", finals[0]["text"])

    def test_http_retry_wait_aborts_on_cancel(self):
        token = oauth.CancelToken("http-test")

        def rate_limited(url, headers, body, timeout):
            raise http.HTTPError(429, "slow down", {"retry-after": "30"})

        errors = []
        started = threading.Event()

        def call():
            with oauth.cancel_scope(token):
                started.set()
                try:
                    http.post_json("https://example.invalid/v1/chat", {}, {}, retries=2)
                except BaseException as e:
                    errors.append(e)

        with um.patch.object(http, "transport", rate_limited):
            t = threading.Thread(target=call, daemon=True)
            t.start()
            self.assertTrue(started.wait(2.0))
            time.sleep(0.05)
            t0 = time.monotonic()
            token.cancel("corrected")
            t.join(timeout=2.0)
            elapsed = time.monotonic() - t0

        self.assertFalse(t.is_alive())
        self.assertLess(elapsed, 1.0)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], oauth.Cancelled)


class ScopedAndLifecycleCancel(_CLIBase):
    def test_progress_and_independent_requests_do_not_cancel_running_cli(self):
        release = os.path.join(self.tmp, "release")
        os.environ["GOA_TEST_RELEASE_FILE"] = release
        agent = Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(), lang="ko")
        agent.submit("부산 출장 일정 짜줘")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        pid = _wait_for_pid(self.markers)
        self.assertTrue(_pid_alive(pid))

        # k5 progress check must NOT kill req/1's CLI
        [prog] = agent.submit("어디까지 됐어?")
        self.assertEqual((prog.kind, prog.relation), ("interim", "k5"))
        self.assertTrue(_pid_alive(pid), "k5 progress check killed running CLI")
        self.assertTrue(worker.is_alive())

        # k3 independent request must NOT kill req/1's CLI
        [indep] = agent.submit("근데 내일 회의 몇 시야?")
        self.assertEqual((indep.kind, indep.relation), ("interim", "k3"))
        self.assertTrue(_pid_alive(pid), "k3 independent request killed running CLI")
        self.assertTrue(worker.is_alive())

        # Release req/1's CLI and let both tasks finish cleanly
        with open(release, "w") as f:
            f.write("go")
        worker.join(timeout=5.0)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])

        answers = agent.run()
        self.assertEqual(answers[-1].kind, "final")
        main_state = agent.repo.read_state("main")
        self.assertIsNotNone(main_state.get("plan.busan"))
        self.assertIsNotNone(main_state.get("meeting.time"))

    def test_clear_interrupts_running_cli(self):
        agent = Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(), lang="ko")
        agent.submit("부산 출장 일정 짜줘")

        errors = []
        worker = threading.Thread(target=lambda: _capture(agent.tick, errors), daemon=True)
        worker.start()
        pid = _wait_for_pid(self.markers)

        t0 = time.monotonic()
        agent.clear()
        worker.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(worker.is_alive())
        self.assertLess(elapsed, 2.5)
        self.assertEqual(errors, [])
        self.assertFalse(_pid_alive(pid))
        self.assertEqual(agent.tasks, [])
        self.assertEqual(agent.answers, [])

    def test_serve_quit_interrupts_running_cli_without_waiting_stop_wait(self):
        inp = _PipeInput()
        self.addCleanup(inp.cleanup)
        out = io.StringIO()
        code_box = []

        def run_srv():
            code_box.append(serve.serve(
                lambda on_a, on_s: Agent(self.repo, llm=make_llm("claude-code"), decision=LocalDecision(),
                                         lang="ko", on_answer=on_a, on_step=on_s),
                inp=inp.reader, out=out))

        srv = threading.Thread(target=run_srv, daemon=True)
        srv.start()

        inp.send({"type": "submit", "text": "부산 출장 일정 짜줘"})
        pid = _wait_for_pid(self.markers)
        self.assertTrue(_pid_alive(pid))

        t0 = time.monotonic()
        inp.send({"type": "quit"})
        srv.join(timeout=3.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(srv.is_alive(), "serve did not exit promptly on quit")
        self.assertLess(elapsed, 2.5, f"serve quit waited too long ({elapsed:.2f}s vs STOP_WAIT=5.0s)")
        self.assertEqual(code_box, [0])
        self.assertFalse(_pid_alive(pid), "CLI child process survived serve quit")
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual([e for e in events if e["type"] == "error"], [])
        self.assertEqual(events[-1]["type"], "done")

    def test_chat_slash_restore_lists_and_reopens_cancelled_requests(self):
        import contextlib
        from goa import cli

        repo_dir = os.path.join(self.tmp, "slash-restore")
        agent = Agent(repo_dir, llm="offline", decision="local", lang="en")

        # /help lists /restore; /restore with nothing cancelled reports cleanly
        help_buf = io.StringIO()
        with contextlib.redirect_stdout(help_buf):
            self.assertTrue(cli._slash(agent, "/help"))
            self.assertTrue(cli._slash(agent, "/restore"))
        self.assertIn("/restore", help_buf.getvalue())
        self.assertIn("no cancelled request to restore", help_buf.getvalue())

        # Open and cancel two requests, then list and restore them via /restore
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.stop_tasks("req/1")
        agent.submit("What time is tomorrow's meeting?")
        agent.stop_tasks("req/2")
        self.assertEqual(agent.open_tasks(), [])

        list_buf = io.StringIO()
        with contextlib.redirect_stdout(list_buf):
            self.assertTrue(cli._slash(agent, "/restore"))
        listed_out = list_buf.getvalue()
        self.assertIn("cancelled/req/1", listed_out)
        self.assertIn("cancelled/req/2", listed_out)

        err_buf = io.StringIO()
        with contextlib.redirect_stdout(err_buf):
            self.assertTrue(cli._slash(agent, "/restore 99"))
        self.assertIn("no cancelled task", err_buf.getvalue())

        ok_buf = io.StringIO()
        with contextlib.redirect_stdout(ok_buf):
            self.assertTrue(cli._slash(agent, "/restore 1"))
            self.assertTrue(cli._slash(agent, "/restore cancelled/req/2"))
        ok_out = ok_buf.getvalue()
        self.assertIn("restored req/1: Busan trip plan", ok_out)
        self.assertIn("restored req/2:", ok_out)
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/1", "req/2"])

        answers = agent.run()
        self.assertTrue(any(a.kind == "final" for a in answers))
        self.assertEqual(agent.open_tasks(), [])

    def test_mcp_stop_restore_and_cli_safety_audit_lifecycle(self):
        import contextlib
        from goa import cli
        from goa.mcp import Server

        repo_dir = os.path.join(self.tmp, "mcp-lifecycle")
        agent = Agent(repo_dir, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()

        mcp_srv = Server(lambda: agent)
        stopped = mcp_srv.stop({"branch": "1"})
        self.assertEqual(stopped["target"], "1")
        self.assertEqual([s["cancelled_ref"] for s in stopped["stopped"]], ["cancelled/req/1"])
        self.assertEqual(agent.open_tasks(), [])

        restored = mcp_srv.restore({"branch": "cancelled/req/1"})
        self.assertEqual(restored["branch"], "req/1")
        agent.run()

        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            rc = cli.main(["state", "--repo", repo_dir, "--safety", "--json"])
        self.assertEqual(rc, 1)
        report = json.loads(out_buf.getvalue())
        self.assertFalse(report["ok"])
        self.assertIn(["plan.hotel", "constraint.budget"], report["missing"])
        self.assertEqual(report["cycles"], [])
        self.assertEqual(report["stale"], [])
        self.assertIn("trip.city", report["assumptions"]["counterfactual_impact"])

    def test_cli_state_simulate_trace_and_safety_options(self):
        import contextlib
        from goa import cli
        from goa.mcp import Server as MCPServer

        repo_dir = os.path.join(self.tmp, "cli-sim-trace")
        agent = Agent(repo_dir, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.run()
        agent.submit("Actually, not Busan but Daegu")
        agent.run()
        refs_before = agent.repo.git("show-ref")

        def run_state(*flags):
            out_b, err_b = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out_b), contextlib.redirect_stderr(err_b):
                code = cli.main(["state", "--repo", repo_dir, *flags])
            return code, out_b.getvalue(), err_b.getvalue()

        # 1. --simulate JSON & text (JSON literal vs string fallback, Type:id=value, mode, merge-into, MCP parity)
        rc, sim_out, sim_err = run_state(
            "--simulate", "Constraint:constraint.budget=500000",
            "--simulate", "trip.city=Daegu",
            "--mode", "supplement",
            "--merge-into", "main",
            "--json",
        )
        self.assertEqual(rc, 0, sim_err)
        cli_sim = json.loads(sim_out)
        mcp_sim = MCPServer(lambda: agent).simulate({
            "changes": [
                {"id": "constraint.budget", "type": "Constraint", "value": 500000},
                {"id": "trip.city", "value": "Daegu"},
            ],
            "mode": "supplement",
            "merge_into": "main",
        })
        self.assertEqual(cli_sim, mcp_sim)
        self.assertEqual(cli_sim["applied"][0]["new_value"], 500000)
        self.assertEqual(cli_sim["applied"][1]["action"], "restated")
        self.assertEqual(cli_sim["kept"], ["plan.train"])

        rc_txt, sim_txt, _ = run_state("--simulate", "trip.city=Busan", "--merge-into", "main")
        self.assertEqual(rc_txt, 0)
        self.assertIn("Simulate (correct)", sim_txt)
        self.assertIn("merge_preview -> main", sim_txt)

        # 2. --trace graph mode & claim_id lineage mode (JSON + plain text + parity with MCP)
        rc_tg, tg_out, tg_err = run_state("--trace", "--json")
        self.assertEqual(rc_tg, 0, tg_err)
        cli_tg = json.loads(tg_out)
        mcp_tg = MCPServer(lambda: agent).trace({})
        self.assertEqual(cli_tg, mcp_tg)

        rc_tc, tc_out, tc_err = run_state("--trace", "trip.city", "--history", "8", "--json")
        self.assertEqual(rc_tc, 0, tc_err)
        cli_tc = json.loads(tc_out)
        mcp_tc = MCPServer(lambda: agent).trace({"claim_id": "trip.city", "history": 8})
        self.assertEqual(cli_tc, mcp_tc)
        self.assertTrue(any(e["action"] == "changed" for e in cli_tc["timeline"]))

        rc_tg_txt, tg_txt, _ = run_state("--trace")
        self.assertEqual(rc_tg_txt, 0)
        self.assertIn("Traceability main@", tg_txt)
        rc_tc_txt, tc_txt, _ = run_state("--trace", "trip.city")
        self.assertEqual(rc_tc_txt, 0)
        self.assertIn("Trace trip.city@main", tc_txt)

        # Missing claim in --trace returns exit code 1
        rc_miss, _, _ = run_state("--trace", "missing.claim", "--json")
        self.assertEqual(rc_miss, 1)

        # 3. Mutual exclusivity & invalid option combinations exit with status 1
        for bad_flags in (
            ("--simulate", "trip.city=Busan", "--trace"),
            ("--simulate", "trip.city=Busan", "--safety"),
            ("--simulate", "trip.city=Busan", "--audit"),
            ("--simulate", "bad_spec_without_equals"),
            ("--simulate", "trip.city=Busan", "--mode", "invalid"),
            ("--mode", "supplement"),
            ("--merge-into", "main"),
            ("--trace", "--impact", "trip.city"),
        ):
            code, _, _ = run_state(*bad_flags)
            self.assertEqual(code, 1, bad_flags)

        self.assertEqual(agent.repo.git("show-ref"), refs_before)


if __name__ == "__main__":
    unittest.main()
