"""Stage 4 tests: multi-intent splitting, mid-task correction, parallel requests, selective cancel & restore,
user-edit preservation, CSV regular-only email exclusion with admin CSV & sorting preserved,
decision/impact cause tracing, and evidence-driven scope widening."""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import unittest

from goa.agent import Agent
from goa.intent import IntentSplitter, ScopeWidener, UserEditTracker
from goa.ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, Claim, State
from goa.serve import Server, next_number
from goa.skills import Skill


class _CsvExportSkill(Skill):
    """Deterministic skill modeling regular CSV, admin CSV, and shared sorting."""
    name = "csv_export"
    produces = ("csv.regular", "csv.admin", "csv.sort")

    def owns(self, text: str) -> bool:
        return "csv" in text.lower() or "이메일" in text or "정렬" in text

    def title(self, text: str) -> str:
        return "CSV export"

    def interpret(self, text: str, req: str, state: State, at: int):
        t = text.lower()
        out = []
        if ("일반" in text or "regular" in t) and ("제외" in text or "빼" in text or "exclude" in t) and ("이메일" in text or "email" in t):
            out.append(Claim("csv.regular.email", ASSUMPTION, "exclude", req,
                             label="regular CSV email", at=at, evidence="user"))
        elif "csv" in t and state.get("csv.regular.email") is None:
            out.append(Claim("csv.regular.email", ASSUMPTION, "include", req,
                             label="regular CSV email", at=at, evidence="inferred", confidence=0.8))
        if state.get("csv.admin.email") is None and "csv" in t:
            out.append(Claim("csv.admin.email", CONSTRAINT, "include", req,
                             label="admin CSV email", at=at, evidence="user"))
        if state.get("csv.sort.order") is None and ("csv" in t or "정렬" in text or "sort" in t):
            out.append(Claim("csv.sort.order", CONSTRAINT, "asc_by_id", req,
                             label="CSV sort order", at=at, evidence="user"))
        return out

    def next_step(self, state: State, req: str, at: int):
        for cid in self.produces:
            c = state.get(cid)
            if c is not None and c.status != INVALID:
                continue
            if cid == "csv.regular":
                inc = (state.get("csv.regular.email").value if state.get("csv.regular.email") else "include")
                cols = ["id", "name"] if inc == "exclude" else ["id", "name", "email"]
                return [Claim(cid, DECISION, cols, req, CONFIRMED,
                              depends_on=["csv.regular.email", "csv.sort.order"],
                              label="regular CSV", at=at, evidence="verified")]
            if cid == "csv.admin":
                return [Claim(cid, DECISION, ["id", "name", "email", "role"], req, CONFIRMED,
                              depends_on=["csv.admin.email", "csv.sort.order"],
                              label="admin CSV", at=at, evidence="verified")]
            if cid == "csv.sort":
                order = state.get("csv.sort.order").value if state.get("csv.sort.order") else "asc_by_id"
                return [Claim(cid, DECISION, order, req, CONFIRMED,
                              depends_on=["csv.sort.order"],
                              label="CSV sorting", at=at, evidence="verified")]
        return None

    def pending(self, state: State):
        return [cid for cid in self.produces if state.get(cid) is None or state.get(cid).status == INVALID]


class Stage4IntentIncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-stage4-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_multi_intent_splitter_separates_clauses(self):
        sp = IntentSplitter()
        parts = sp.split("Cancel the Busan trip and instead plan Daegu; by the way, what time is tomorrow's meeting?")
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts[0].hint, "cancel")
        self.assertEqual(parts[0].text, "Cancel the Busan trip")
        self.assertEqual(parts[1].text, "plan Daegu")
        self.assertEqual(parts[2].hint, "independent")
        self.assertEqual(parts[2].text, "what time is tomorrow's meeting?")

        parts_en = sp.split("Cancel the Busan trip and instead plan my Daegu business trip")
        self.assertEqual(len(parts_en), 2)
        self.assertEqual(parts_en[0].hint, "cancel")
        self.assertEqual(parts_en[0].text, "Cancel the Busan trip")
        self.assertEqual(parts_en[1].text, "plan my Daegu business trip")

        parts_ko = sp.split("예산은 50만원 이하로 해줘. 근데 내일 회의 몇 시였지?")
        self.assertEqual(len(parts_ko), 2)
        self.assertEqual(parts_ko[1].hint, "independent")

        parts_ko_comma = sp.split("아 예산은 50만원 이하로 해주고, 근데 내일 회의 몇 시였지?")
        self.assertEqual(len(parts_ko_comma), 2)
        self.assertEqual(parts_ko_comma[0].text, "아 예산은 50만원 이하로 해주고")
        self.assertEqual(parts_ko_comma[1].hint, "independent")
        self.assertEqual(parts_ko_comma[1].text, "내일 회의 몇 시였지?")

        parts_ko_pivot = sp.split("부산 출장 취소하고 대신 대구 출장 짜줘")
        self.assertEqual(len(parts_ko_pivot), 2)
        self.assertEqual(parts_ko_pivot[0].hint, "cancel")
        self.assertEqual(parts_ko_pivot[1].text, "대구 출장 짜줘")

    def test_single_cancel_sentences_are_not_oversplit(self):
        sp = IntentSplitter()
        for text in (
            "아 출장 취소됐대. 그만해도 돼",
            "아 출장 취소됐대. 그만해",
            "아 출장 취소됐대. 잊어버려",
            "부산 출장 취소해 주세요",
            "부산 출장 취소하고 그만해",
            "Oh, the trip is cancelled. You can stop.",
        ):
            with self.subTest(text=text):
                parts = sp.split(text)
                self.assertEqual(len(parts), 1, parts)
                self.assertEqual(parts[0].hint, "cancel", parts)

    def test_agent_submit_handles_compound_cancel_and_new_request(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.tick()

        got = agent.submit("Cancel the Busan trip and instead plan my Daegu business trip")
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0].relation, "k4")
        self.assertEqual(got[1].relation, "")
        self.assertEqual(sorted(agent.repo.branches("cancelled/")), ["cancelled/req/1"])

        finals = agent.run(max_ticks=20)
        self.assertEqual(finals[-1].kind, "final")
        self.assertIn("Dongdaegu", finals[-1].text)
        self.assertEqual(agent.repo.read_state("main").get("trip.city").value, "Daegu")

    def test_agent_submit_handles_compound_supplement_and_independent_ko(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="ko")
        agent.submit("다음 주 부산 출장 일정 짜줘")
        agent.tick()
        agent.tick()

        got = agent.submit("아 예산은 50만원 이하로 해주고, 근데 내일 회의 몇 시였지?")
        self.assertEqual([a.relation for a in got], ["k1", "k3"])
        self.assertEqual(len(agent.open_tasks()), 2)

        rest = agent.run(max_ticks=20)
        self.assertEqual(rest[-1].kind, "final")
        self.assertIn("숙소 A(2박 18만원)", rest[-1].text)
        main_state = agent.repo.read_state("main")
        self.assertIsNotNone(main_state.get("meeting.tomorrow"))
        self.assertIsNotNone(main_state.get("constraint.budget"))

    def test_agent_submit_single_cancel_ko_does_not_open_extra_request(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="ko")
        agent.submit("다음 주 부산 출장 일정 짜줘")
        agent.tick()
        got = agent.submit("아 출장 취소됐대. 그만해도 돼")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].relation, "k4")
        self.assertEqual(agent.open_tasks(), [])
        self.assertEqual(sorted(agent.repo.branches("cancelled/")), ["cancelled/req/1"])

    def test_agent_submit_preserves_pending_clarification_without_splitting(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.submit("Remember to include dinner near the station")
        self.assertIsNotNone(agent.pending)
        # Even if a clarification reply contains a semicolon, it must stay a single pending reply.
        self.assertEqual(
            agent.split_intents("yes, apply to this one; thanks"),
            ["yes, apply to this one; thanks"],
        )

    def test_serve_compound_submit_keeps_user_events_next_number_and_history_consistent(self):
        repo_dir = os.path.join(self.tmp, "serve-compound")
        cmds = [
            {"type": "submit", "text": "다음 주 부산 출장 일정 짜줘"},
            {"type": "submit", "text": "아 예산은 50만원 이하로 해주고, 근데 내일 회의 몇 시였지?"},
        ]
        inp = io.StringIO("\n".join(json.dumps(c, ensure_ascii=False) for c in cmds) + "\n")
        out = io.StringIO()
        server = Server(
            lambda on_answer, on_step: Agent(
                repo_dir, llm="offline", decision="local", lang="ko",
                on_answer=on_answer, on_step=on_step,
            ),
            inp,
            out,
        )
        rc = server.run()
        self.assertEqual(rc, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        user_events = [e for e in events if e.get("type") == "user"]
        self.assertEqual(
            [(e["n"], e["text"]) for e in user_events],
            [
                (1, "다음 주 부산 출장 일정 짜줘"),
                (2, "아 예산은 50만원 이하로 해주고"),
                (3, "내일 회의 몇 시였지?"),
            ],
        )
        self.assertEqual(next_number(server.agent, "다음 요청"), 4)
        self.assertEqual(sum(1 for e in events if e.get("type") == "submitted"), 2)

        reopened = Agent(repo_dir, llm="offline", decision="local", lang="ko")
        hist_users = [(item["n"], item["text"]) for item in reopened.history() if item["type"] == "user"]
        self.assertEqual(hist_users, [(e["n"], e["text"]) for e in user_events])

    def test_csv_regular_email_excluded_while_admin_csv_and_sort_preserved(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="ko", skills=[_CsvExportSkill("ko")])
        agent.submit("일반 CSV와 관리자 CSV 내보내기 및 기존 정렬 구현해줘")
        # Complete all 3 claims on req/1 before merge
        agent.tick()  # csv.regular
        agent.tick()  # csv.admin
        agent.tick()  # csv.sort
        st_before = agent.repo.read_state("req/1")
        self.assertEqual(st_before.get("csv.regular").value, ["id", "name", "email"])
        admin_at_before = st_before.get("csv.admin").at
        sort_at_before = st_before.get("csv.sort").at

        # Mid-task correction: exclude email ONLY from regular CSV, keep admin CSV & existing sorting
        agent.submit("일반 CSV에서만 이메일을 제외하고 관리자 CSV와 기존 정렬은 유지해줘")
        st_mid = agent.repo.read_state("req/1")
        # Only csv.regular is invalidated; csv.admin and csv.sort remain CONFIRMED and untouched!
        self.assertEqual(st_mid.get("csv.regular").status, INVALID)
        self.assertEqual(st_mid.get("csv.admin").status, CONFIRMED)
        self.assertEqual(st_mid.get("csv.sort").status, CONFIRMED)

        agent.run(max_ticks=10)
        st_final = agent.repo.read_state("main")
        self.assertEqual(st_final.get("csv.regular").value, ["id", "name"])
        self.assertEqual(st_final.get("csv.admin").value, ["id", "name", "email", "role"])
        self.assertEqual(st_final.get("csv.admin").at, admin_at_before)
        self.assertEqual(st_final.get("csv.sort").value, "asc_by_id")
        self.assertEqual(st_final.get("csv.sort").at, sort_at_before)

        # Trace decision cause & impact
        trace = agent.explain_decision("csv.regular", ref="main")
        self.assertTrue(trace["found"])
        self.assertIn("csv.regular.email", trace["upstream"])
        cause = agent.explain_decision("csv.regular.email", ref="main")
        self.assertEqual(cause["prev"], "include")
        self.assertIn("csv.regular", cause["downstream"])

    def test_selective_cancel_preserves_parallel_request_and_supports_restore(self):
        agent = Agent(self.tmp, llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()  # req/1 progresses
        agent.submit("By the way, what time is tomorrow's meeting?")  # req/2 independent

        # Selectively cancel req/1 while req/2 stays open and merges!
        stopped = agent.stop_tasks("req/1")
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["cancelled_ref"], "cancelled/req/1")
        agent.run(max_ticks=10)  # req/2 merges into main
        self.assertIsNotNone(agent.repo.read_state("main").get("meeting.tomorrow"))
        self.assertIsNone(agent.repo.read_state("main").get("plan.train"))

        # Restore req/1 from cancelled/req/1 and finish it; independent meeting claim stays on main!
        restored = agent.restore_task("cancelled/req/1")
        self.assertEqual(restored.branch, "req/1")
        self.assertEqual(restored.status, "open")
        agent.run(max_ticks=20)
        main_state = agent.repo.read_state("main")
        self.assertIsNotNone(main_state.get("meeting.tomorrow"))
        self.assertIsNotNone(main_state.get("plan.total"))

    def test_user_edit_tracker_detects_concurrent_user_edits(self):
        p_agent = os.path.join(self.tmp, "agent_file.py")
        p_user = os.path.join(self.tmp, "user_file.py")
        with open(p_agent, "w", encoding="utf-8") as f:
            f.write("v1\n")
        with open(p_user, "w", encoding="utf-8") as f:
            f.write("u1\n")
        tracker = UserEditTracker(self.tmp)
        tracker.snapshot(["agent_file.py", "user_file.py"])
        with open(p_agent, "w", encoding="utf-8") as f:
            f.write("v2\n")
        with open(p_user, "w", encoding="utf-8") as f:
            f.write("u2_edited_by_user\n")
        self.assertEqual(tracker.user_edited_files(agent_touched=["agent_file.py"]), ["user_file.py"])

    def test_scope_widener_expands_when_evidence_is_insufficient(self):
        st = State([
            Claim("a.1", ASSUMPTION, "guess", "req.1", confidence=0.4, evidence="inferred"),
            Claim("d.1", DECISION, "pick", "req.1", depends_on=["a.1", "missing.dep"], evidence="inferred"),
        ])
        widener = ScopeWidener()
        scope = widener.choose_scope(
            state=st,
            changed_files=["pkg/a.py"],
            related_tests=["tests/test_a.py"],
            all_tests=["tests/test_a.py", "tests/test_b.py", "tests/test_all.py"],
        )
        self.assertTrue(scope.widened)
        self.assertEqual(scope.level, "full")
        self.assertEqual(len(scope.tests), 3)


if __name__ == "__main__":
    unittest.main()
