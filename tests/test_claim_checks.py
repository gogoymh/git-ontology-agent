"""Tests for claim-level verification checks gating merges into `main`."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from goa.agent import Agent
from goa.llm import LLM
from goa.ontology import (ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING,
                          PROGRESS, Claim, State, merge3)
from goa.serve import Server
from goa.skills import LLMSkill, Skill
from goa.verify import CheckResult, run_check


class _CheckSkill(Skill):
    """Test skill that emits pre-configured claims with optional `check` commands."""
    name = "check-test"

    def __init__(self, claims_fn, lang: str = "en", interpret_fn=None):
        super().__init__(lang)
        self._claims_fn = claims_fn
        self._interpret_fn = interpret_fn

    def owns(self, text: str) -> bool:
        return True

    def title(self, text: str) -> str:
        return text[:40]

    def interpret(self, text: str, req: str, state: State, at: int):
        if self._interpret_fn:
            return self._interpret_fn(text, req, state, at)
        return []

    def next_step(self, state: State, req: str, at: int):
        return self._claims_fn(state, req, at)


class _StubLLM(LLM):
    name = "stub"
    offline = False
    reads = True

    def __init__(self, payload: dict):
        self._payload = payload

    def json(self, system: str, prompt: str, schema: dict, max_tokens: int = 800) -> dict:
        return self._payload

    def work(self, system: str, prompt: str, schema: dict, max_tokens: int = 1500, cwd: str = "") -> dict:
        return self._payload

    def complete(self, system: str, prompt: str, schema=None, max_tokens: int = 800) -> str:
        return ""


def _py_cmd(code: str) -> str:
    return f'"{sys.executable}" -c "{code}"'


class TestClaimCheckOntology(unittest.TestCase):
    def test_claim_check_roundtrip_and_omitted_when_empty(self):
        plain = Claim("code.fix", DECISION, "patched", "req.1", label="Code fix", at=1)
        self.assertNotIn("check", plain.to_dict())

        checked = Claim("code.fix", DECISION, "patched", "req.1", label="Code fix", at=1, check="pytest -q")
        self.assertEqual(checked.to_dict()["check"], "pytest -q")

        st = State([plain, checked])
        restored = State.from_yaml(st.to_yaml())
        self.assertEqual(restored.get("code.fix").check, "pytest -q")

        st_plain = State([plain])
        self.assertNotIn("check", st_plain.to_yaml())
        self.assertEqual(State.from_yaml(st_plain.to_yaml()).get("code.fix").check, "")

    def test_restated_detects_check_change(self):
        old = Claim("code.fix", DECISION, "patched", "req.1", CONFIRMED, at=1, check="pytest -q")
        st = State([old])
        same = Claim("code.fix", DECISION, "patched", "req.2", CONFIRMED, at=2, check="pytest -q")
        diff_check = Claim("code.fix", DECISION, "patched", "req.2", CONFIRMED, at=2, check="pytest -k smoke")
        self.assertTrue(st.restated(same))
        self.assertFalse(st.restated(diff_check))

    def test_merge3_preserves_check_on_constraint_and_agreed_claims(self):
        base = State([Claim("c.tests", CONSTRAINT, "unit", "req.0", at=1)])
        ours = State([Claim("c.tests", CONSTRAINT, "unit", "req.1", at=2, check="pytest unit")])
        theirs = State([Claim("c.tests", CONSTRAINT, "lint", "req.2", at=3)])
        merged, conflicts = merge3(base, ours, theirs)
        self.assertEqual(conflicts, [])
        self.assertEqual(merged.get("c.tests").check, "pytest unit")

        # Agreed confirmed claim preserves newly attached check from branch
        base2 = State()
        ours2 = State([Claim("res.build", DECISION, "ok", "req.1", at=1)])
        theirs2 = State([Claim("res.build", DECISION, "ok", "req.2", at=2, check="make test")])
        merged2, conflicts2 = merge3(base2, ours2, theirs2)
        self.assertEqual(conflicts2, [])
        self.assertEqual(merged2.get("res.build").check, "make test")

    def test_llm_skill_reads_check_from_schema_output(self):
        llm = _StubLLM({
            "done": True,
            "remaining": [],
            "claims": [{
                "id": "files.app",
                "type": "Finding",
                "value": "updated app.py",
                "label": "app.py",
                "depends_on": [],
                "check": "python3 -m unittest -q",
            }],
        })
        skill = LLMSkill(llm, "en")
        state = State([Claim("req.1", "Request", "fix app", "req.1", at=1)])
        claims = skill.next_step(state, "req.1", 2)
        c = next(x for x in claims if x.id == "files.app")
        self.assertEqual(c.check, "python3 -m unittest -q")


class TestClaimCheckBlocksMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, ".goa")
        self._env = mock.patch.dict(os.environ, {"GOA_ALLOW_CHECKS": "1", "GOA_WRITE": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def test_failing_check_blocks_merge_and_records_failure(self):
        fail_cmd = _py_cmd("import sys; print('test_add FAILED'); sys.exit(1)")

        def step(state, req, at):
            if state.get("code.patch"):
                return None
            return [Claim("code.patch", DECISION, "updated add()", req, label="code patch", at=at, check=fail_cmd)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en", skills=[_CheckSkill(step, "en")])
        main_before = agent.repo.rev("main")
        agent.submit("fix add()")
        answers = agent.run()

        # main is untouched
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertIsNone(agent.repo.read_state("main").get("code.patch"))

        # req/1 stays open and blocked
        self.assertEqual([t.branch for t in agent.open_tasks()], ["req/1"])
        self.assertTrue(agent.held_on_checks())

        # progress.checks and trailer recorded on req/1
        branch_state = agent.repo.read_state("req/1")
        pc = branch_state.get("progress.checks")
        self.assertIsNotNone(pc)
        self.assertEqual(pc.type, PROGRESS)
        payload = json.loads(pc.value)
        self.assertEqual(payload[0]["id"], "code.patch")
        self.assertEqual(payload[0]["returncode"], 1)
        self.assertIn("test_add FAILED", payload[0]["output"])
        self.assertIn("Checks: 0/1 passed (code.patch failed)", agent.repo.message("req/1"))

        # Interim answer explains failure and non-merge
        self.assertTrue(any(a.kind == "interim" and "not merged into main" in a.text and "code patch" in a.text
                            for a in answers))

        # Calling tick() again without changes does NOT re-run the check
        calls = []
        agent._checker = lambda cmd, cwd, timeout, cid: (calls.append(cmd), CheckResult(cid, cmd, False, 1))[1]
        agent.tick()
        self.assertEqual(calls, [])

    def test_failing_check_korean_reply_and_cancel(self):
        fail_cmd = _py_cmd("import sys; sys.exit(2)")

        def step(state, req, at):
            if state.get("code.fix"):
                return None
            return [Claim("code.fix", DECISION, "버그 수정", req, label="버그 수정", at=at, check=fail_cmd)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="ko", skills=[_CheckSkill(step, "ko")])
        main_before = agent.repo.rev("main")
        agent.submit("버그 고쳐줘")
        answers = agent.run()

        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertTrue(any("main에 병합하지 않았습니다" in a.text and "버그 수정" in a.text for a in answers))

        # Cancelling the blocked task closes it cleanly without touching main
        agent.submit("취소해줘")
        self.assertEqual(agent.open_tasks(), [])
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertIsNotNone(agent.repo.rev("cancelled/req/1"))

    def test_partial_failure_blocks_merge(self):
        ok_cmd = _py_cmd("import sys; sys.exit(0)")
        bad_cmd = _py_cmd("import sys; sys.exit(1)")

        def step(state, req, at):
            if state.get("c.one"):
                return None
            return [
                Claim("c.one", FINDING, "ok", req, label="first", at=at, check=ok_cmd),
                Claim("c.two", DECISION, "bad", req, label="second", at=at, check=bad_cmd),
            ]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en", skills=[_CheckSkill(step, "en")])
        main_before = agent.repo.rev("main")
        agent.submit("run two checks")
        agent.run()

        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertIn("Checks: 1/2 passed (c.two failed)", agent.repo.message("req/1"))

    def test_timeout_blocks_merge(self):
        slow_cmd = _py_cmd("import time; time.sleep(10)")
        res = run_check(slow_cmd, cwd=self.tmp.name, timeout=0.15, claim_id="c.slow")
        self.assertFalse(res.ok)
        self.assertTrue(res.timed_out)


class TestClaimCheckAllowsMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, ".goa")
        self._env = mock.patch.dict(os.environ, {"GOA_ALLOW_CHECKS": "1", "GOA_WRITE": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def test_passing_check_merges_with_trailer_and_deduplicates(self):
        calls = []

        def checker(cmd, cwd, timeout, cid):
            calls.append((cmd, cwd, cid))
            return run_check(cmd, cwd=cwd, timeout=timeout, claim_id=cid)

        ok_cmd = _py_cmd("import os, sys; sys.exit(0 if os.path.isdir('.') else 1)")

        def step(state, req, at):
            if state.get("c.a"):
                return None
            return [
                Claim("c.a", FINDING, "done a", req, label="A", at=at, check=ok_cmd),
                Claim("c.b", DECISION, "done b", req, label="B", at=at, check=ok_cmd),
            ]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en",
                      skills=[_CheckSkill(step, "en")], checker=checker)
        agent.submit("build feature")
        answers = agent.run()

        self.assertEqual(agent.open_tasks(), [])
        main_state = agent.repo.read_state("main")
        self.assertEqual(main_state.get("c.a").value, "done a")
        self.assertEqual(main_state.get("c.b").value, "done b")
        # Identical command ran once, trailer reports 2/2 passed
        self.assertEqual(len(calls), 1)
        self.assertEqual(os.path.realpath(calls[0][1]), os.path.realpath(self.tmp.name))
        self.assertIn("Checks: 2/2 passed", agent.repo.message("main"))
        self.assertTrue(any(a.kind == "final" for a in answers))

    def test_fail_then_external_fix_then_recheck_merges(self):
        check_cmd = _py_cmd("import os, sys; sys.exit(0 if os.path.exists('ready.txt') else 1)")

        def step(state, req, at):
            if state.get("file.ready"):
                return None
            return [Claim("file.ready", DECISION, "ready.txt created", req, label="ready file", at=at, check=check_cmd)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en", skills=[_CheckSkill(step, "en")])
        main_before = agent.repo.rev("main")
        agent.submit("create ready.txt")
        agent.run()
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertEqual(len(agent.open_tasks()), 1)

        # Fix externally in workspace, then run() again
        with open(os.path.join(self.tmp.name, "ready.txt"), "w", encoding="utf-8") as f:
            f.write("ok\n")
        answers = agent.run()

        self.assertEqual(agent.open_tasks(), [])
        self.assertNotEqual(agent.repo.rev("main"), main_before)
        main_state = agent.repo.read_state("main")
        self.assertEqual(main_state.get("file.ready").value, "ready.txt created")
        self.assertIsNone(main_state.get("progress.checks"))  # PROGRESS never leaks to main
        self.assertIn("Checks: 1/1 passed", agent.repo.message("main"))
        self.assertTrue(any(a.kind == "final" for a in answers))

    def test_fail_then_correction_advances_branch_and_merges(self):
        bad_cmd = _py_cmd("import sys; sys.exit(1)")
        good_cmd = _py_cmd("import sys; sys.exit(0)")

        def interpret(text, req, state, at):
            if "fix check" in text:
                return [Claim("code.check", ASSUMPTION, "fixed", req, label="check", at=at, check=good_cmd)]
            return []

        def step(state, req, at):
            c = state.get("code.check")
            if c is not None and c.status == CONFIRMED:
                return None
            return [Claim("code.check", ASSUMPTION, "broken", req, label="check", at=at, check=bad_cmd)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en",
                      skills=[_CheckSkill(step, "en", interpret_fn=interpret)])
        main_before = agent.repo.rev("main")
        agent.submit("add check")
        agent.run()
        self.assertEqual(agent.repo.rev("main"), main_before)

        # Follow-up correction updates the claim's check on req/1; tick() merges automatically
        agent.submit("actually fix check instead")
        agent.tick()
        self.assertEqual(agent.open_tasks(), [])
        self.assertEqual(agent.repo.read_state("main").get("code.check").check, good_cmd)
        self.assertIn("Checks: 1/1 passed", agent.repo.message("main"))

    def test_no_checks_keeps_merge_trailer_unchanged(self):
        def step(state, req, at):
            if state.get("plain.res"):
                return None
            return [Claim("plain.res", DECISION, "ok", req, label="plain", at=at)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en", skills=[_CheckSkill(step, "en")])
        agent.submit("plain work")
        agent.run()
        self.assertNotIn("Checks:", agent.repo.message("main"))


class TestClaimCheckCancelAndServe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, ".goa")
        self._env = mock.patch.dict(os.environ, {"GOA_ALLOW_CHECKS": "1", "GOA_WRITE": "1"})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self.tmp.cleanup()

    def test_cancel_interrupts_running_check_subprocess(self):
        started = threading.Event()
        slow_cmd = _py_cmd("import time; time.sleep(30)")

        def checker(cmd, cwd, timeout, cid):
            started.set()
            return run_check(cmd, cwd=cwd, timeout=timeout, claim_id=cid)

        def step(state, req, at):
            if state.get("slow.task"):
                return None
            return [Claim("slow.task", DECISION, "done", req, label="slow", at=at, check=slow_cmd)]

        agent = Agent(self.repo, llm="offline", decision="local", lang="en",
                      skills=[_CheckSkill(step, "en")], checker=checker)
        main_before = agent.repo.rev("main")
        agent.submit("run slow test")
        agent.tick()  # step commits slow.task

        t0 = time.monotonic()
        worker = threading.Thread(target=agent.tick)
        worker.start()
        self.assertTrue(started.wait(timeout=3.0))
        time.sleep(0.05)  # let Popen register with CancelToken
        agent.submit("stop it")
        worker.join(timeout=5.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(worker.is_alive())
        self.assertLess(elapsed, 4.0)
        self.assertEqual(agent.open_tasks(), [])
        self.assertEqual(agent.repo.rev("main"), main_before)
        self.assertIsNotNone(agent.repo.rev("cancelled/req/1"))

    def test_serve_exits_cleanly_when_blocked_on_failed_check(self):
        fail_cmd = _py_cmd("import sys; sys.exit(1)")
        calls = []

        def checker(cmd, cwd, timeout, cid):
            calls.append(cmd)
            return run_check(cmd, cwd=cwd, timeout=timeout, claim_id=cid)

        def step(state, req, at):
            if state.get("s.check"):
                return None
            return [Claim("s.check", DECISION, "val", req, label="check", at=at, check=fail_cmd)]

        holder = {}

        def make_agent(on_answer, on_step):
            a = Agent(self.repo, llm="offline", decision="local", lang="en",
                      skills=[_CheckSkill(step, "en")], on_answer=on_answer, on_step=on_step, checker=checker)
            holder["agent"] = a
            return a

        inp = io.StringIO("run check\n")
        out = io.StringIO()
        rc = Server(make_agent, inp=inp, out=out).run()
        agent = holder["agent"]

        self.assertEqual(rc, 0)
        self.assertIsNone(agent.repo.read_state("main").get("s.check"))
        self.assertEqual(len(calls), 1)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertTrue(any(e.get("type") == "answer" and "not merged into main" in e.get("text", "") for e in events))


class TestClaimCheckSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_blocked_by_default_without_confirmation(self):
        marker = os.path.join(self.tmp.name, "ran.txt")
        cmd = _py_cmd(f"open({marker!r}, 'w').write('x')")
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1"}, clear=False):
            os.environ.pop("GOA_ALLOW_CHECKS", None)
            res = run_check(cmd, cwd=self.tmp.name, claim_id="c.unconfirmed")
        self.assertFalse(res.ok)
        self.assertIn("confirmation required", res.output)
        self.assertFalse(os.path.exists(marker))

    def test_blocked_when_writes_disabled_even_with_confirm(self):
        marker = os.path.join(self.tmp.name, "ran.txt")
        cmd = _py_cmd(f"open({marker!r}, 'w').write('x')")
        with mock.patch.dict(os.environ, {"GOA_WRITE": "0", "GOA_ALLOW_CHECKS": "1"}):
            res = run_check(cmd, cwd=self.tmp.name, claim_id="c.nowrite", confirm=lambda *a: True)
        self.assertFalse(res.ok)
        self.assertIn("writes are disabled", res.output)
        self.assertFalse(os.path.exists(marker))

    def test_confirm_callback_gates_execution(self):
        marker = os.path.join(self.tmp.name, "ran.txt")
        cmd = _py_cmd(f"open({marker!r}, 'w').write('x')")
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1"}, clear=False):
            os.environ.pop("GOA_ALLOW_CHECKS", None)
            denied = run_check(cmd, cwd=self.tmp.name, claim_id="c.deny", confirm=lambda *a: False)
            self.assertFalse(denied.ok)
            self.assertFalse(os.path.exists(marker))
            allowed = run_check(cmd, cwd=self.tmp.name, claim_id="c.allow", confirm=lambda *a: True)
            self.assertTrue(allowed.ok)
            self.assertTrue(os.path.exists(marker))

    def test_no_shell_metacharacter_execution(self):
        pwned = os.path.join(self.tmp.name, "pwned.txt")
        cmd = f'"{sys.executable}" -c "print(1)" ; touch "{pwned}"'
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            run_check(cmd, cwd=self.tmp.name, claim_id="c.shell")
        self.assertFalse(os.path.exists(pwned))

    def test_rejects_control_characters(self):
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            res = run_check("echo hi\nid", cwd=self.tmp.name, claim_id="c.ctrl")
        self.assertFalse(res.ok)
        self.assertIn("control characters", res.output)


class TestClaimCheckDisabledMode(unittest.TestCase):
    """PRE-3136: When GOA_ALLOW_CHECKS=0 (e.g. Preconquer guarded checkout) or GOA_WRITE=0,
    workers are not asked to attach `check` commands, and any claim `check` is skipped without
    executing so requests merge cleanly instead of deadlocking forever."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, ".goa")

    def tearDown(self):
        self.tmp.cleanup()

    def test_disabled_checks_omits_check_from_worker_prompt_and_schema(self):
        captured = []

        class _CapturingLLM(_StubLLM):
            def work(self, system, prompt, schema, max_tokens=1500, cwd=""):
                captured.append((system, schema))
                return super().work(system, prompt, schema, max_tokens, cwd)

        payload = {"done": True, "remaining": [], "claims": [
            {"id": "social.collect", "type": "Finding", "value": "reads HN Algolia", "label": "social", "depends_on": []}
        ]}
        state = State([Claim("req.1", "Request", "social은 어떤 방식으로 소셜 언급을 수집해?", "req.1", at=1)])

        # Guarded mode (GOA_WRITE=1, GOA_ALLOW_CHECKS=0) and default unset GOA_ALLOW_CHECKS
        for env in ({"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "0"}, {"GOA_WRITE": "1"}):
            captured.clear()
            with mock.patch.dict(os.environ, env, clear=False):
                if "GOA_ALLOW_CHECKS" not in env:
                    os.environ.pop("GOA_ALLOW_CHECKS", None)
                skill = LLMSkill(_CapturingLLM(payload), "ko", workspace=self.tmp.name)
                skill.next_step(state, "req.1", 2)
            self.assertEqual(len(captured), 1)
            sys_prompt, schema = captured[0]
            claim_props = schema["properties"]["claims"]["items"]["properties"]
            self.assertNotIn("check", claim_props)
            self.assertNotIn("claim's `check` field", sys_prompt)

        # Enabled mode (GOA_WRITE=1, GOA_ALLOW_CHECKS=1) includes `check` and forbids shell operators
        captured.clear()
        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            skill = LLMSkill(_CapturingLLM(payload), "ko", workspace=self.tmp.name)
            skill.next_step(state, "req.1", 2)
        self.assertEqual(len(captured), 1)
        sys_prompt, schema = captured[0]
        claim_props = schema["properties"]["claims"]["items"]["properties"]
        self.assertIn("check", claim_props)
        self.assertIn("do not use shell operators", sys_prompt)

    def test_disabled_checks_merges_without_executing_claim_check(self):
        marker = os.path.join(self.tmp.name, "must-not-run.txt")
        cmd = _py_cmd(f"open({marker!r}, 'w').write('ran'); import sys; sys.exit(1)")

        def step(state, req, at):
            if state.get("social.collect"):
                return None
            return [Claim("social.collect", FINDING, "HN Algolia + Reddit RSS", req,
                          label="social 수집 방식", at=at, check=cmd)]

        for env in ({"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "0"}, {"GOA_WRITE": "0", "GOA_ALLOW_CHECKS": "0"}):
            sub_repo = os.path.join(self.tmp.name, f"repo-{env['GOA_WRITE']}")
            with mock.patch.dict(os.environ, env, clear=False):
                agent = Agent(sub_repo, llm="offline", decision="local", lang="ko", skills=[_CheckSkill(step, "ko")])
                agent.submit("social은 어떤 방식으로 소셜 언급을 수집해?")
                answers = agent.run()

                self.assertFalse(os.path.exists(marker), "disabled check command must never execute")
                self.assertEqual(agent.open_tasks(), [])
                self.assertFalse(agent.held_on_checks())
                self.assertEqual(agent.repo.read_state("main").get("social.collect").value, "HN Algolia + Reddit RSS")
                self.assertIn("Checks: 0/1 skipped (disabled)", agent.repo.message("main"))
                self.assertTrue(any(a.kind == "final" for a in answers))

    def test_check_failed_emits_check_blocked_paused_guidance_and_instant_cancel(self):
        fail_cmd = _py_cmd("import sys; sys.exit(1)")

        def step(state, req, at):
            if state.get("s.check"):
                return None
            return [Claim("s.check", DECISION, "val", req, label="검증 항목", at=at, check=fail_cmd)]

        with mock.patch.dict(os.environ, {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1"}):
            agent = Agent(self.repo, llm="offline", decision="local", lang="ko", skills=[_CheckSkill(step, "ko")])
            agent.submit("검증 실행해줘")
            answers = agent.run()
            self.assertTrue(agent.held_on_checks())
            check_msg = next(a.text for a in answers if "main에 병합하지 않았습니다" in a.text)
            self.assertIn("일시 정지", check_msg)
            self.assertIn("Esc", check_msg)

            # Serve emits `check_blocked: True` in `tasks`, and `{"type": "cancel"}` cancels cleanly
            inp = io.StringIO(json.dumps({"type": "cancel"}) + "\n" + json.dumps({"type": "quit"}) + "\n")
            out = io.StringIO()
            srv = Server(lambda on_a, on_s: agent, inp=inp, out=out)
            agent.on_answer = srv.ev.answer
            self.assertEqual(srv.run(), 0)
            events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            task_events = [e for e in events if e["type"] == "tasks"]
            self.assertTrue(any(t.get("check_blocked") is True for e in task_events for t in e["open"]), task_events)
            self.assertEqual(task_events[-1]["open"], [])
            self.assertTrue(any(e["type"] == "stopped" and e["tasks"][0]["cancelled_ref"] == "cancelled/req/1"
                                for e in events))

    def test_cancel_reply_is_instant_without_llm_roundtrip(self):
        calls = []

        class _OnlineLLM(_StubLLM):
            def complete(self, system, prompt, schema=None, max_tokens=800):
                calls.append(("complete", prompt))
                return "should not be called for instant cancel"

            def json(self, system, prompt, schema, max_tokens=800):
                calls.append(("json", prompt))
                return {"claims": []}

        agent = Agent(self.repo, llm=_OnlineLLM({}), decision="local", lang="ko")
        agent.submit("부산 출장 일정 짜줘")
        calls.clear()
        stopped = agent.stop_tasks("")
        self.assertEqual(len(stopped), 1)
        self.assertEqual(calls, [], "cancel must answer immediately via template without blocking on an LLM call")


if __name__ == "__main__":
    unittest.main()
