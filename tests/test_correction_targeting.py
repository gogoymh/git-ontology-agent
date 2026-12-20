"""Correction routing through the offline conversation interface."""
import tempfile
import unittest
from unittest.mock import patch

from goa.agent import Agent


class CorrectionTargeting(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name
        self.agent = Agent(self.path, llm="offline", decision="local", lang="ko")
        self.agent.submit("부산 출장 일정 짜줘")
        self.open_request("대구 출장 일정 짜줘")

    def open_request(self, text):
        with patch.object(self.agent.decision, "decide", return_value={
                "relation": {"choice": "k3", "confidence": 1.0}}):
            self.agent.submit(text)

    def heads(self):
        return {t.branch: self.agent.repo.rev(t.branch) for t in self.agent.open_tasks()}

    def test_ambiguous_budget(self):
        before = self.heads()
        main = self.agent.repo.rev("main")
        self.agent.submit("예산은 50만원 이하로")
        self.assertEqual(main, self.agent.repo.rev("main"))
        self.assertEqual(before, self.heads())
        self.assertIsNotNone(self.agent.pending)

    def twenty(self):
        for i in range(3, 21):
            self.open_request(f"작업{i} 보고서 작성")
        self.assertEqual(20, len(self.heads()))

    def test_restart_closed_and_repeated_budget_at_twenty(self):
        self.twenty()
        before = self.heads()
        question, = self.agent.submit("예산은 50만원 이하로")
        self.agent.tick()
        self.assertEqual(before, self.heads())
        self.agent = Agent(self.path, llm="offline", decision="local", lang="ko")
        from goa.serve import pending
        self.assertEqual({"n": 21, "question": question.text}, pending(self.agent))
        self.assertEqual("예산은 50만원 이하로", self.agent.pending["text"])
        self.assertEqual(set(map(str, range(1, 21))), set(self.agent.pending["candidates"]))
        self.agent.stop_tasks("1")
        before = self.heads()
        for reply in ("응", "R99", "R2, 그리고 새 여행도 잡아줘", "R1"):
            answer, = self.agent.submit(reply)
            self.assertEqual(before, self.heads())
        self.assertIn("종료", answer.text)
        self.agent.tasks.reverse()
        self.agent.submit("대구야")
        self.assertIsNone(self.agent.pending)
        state = self.agent.repo.read_state("req/2")
        budget = state.get("constraint.budget")
        self.assertEqual("req.21", budget.from_)
        self.assertEqual("50만원", budget.value)
        self.agent.submit("R2 예산은 50만원 이하로")
        self.assertEqual(budget.to_dict(), self.agent.repo.read_state("req/2").get("constraint.budget").to_dict())
        after = self.heads()
        self.assertEqual(["req/2"], [b for b in before if before[b] != after[b]])

    def test_conflicts_and_thresholds(self):
        from unittest.mock import Mock
        self.twenty()
        for rel in ("k1", "k2"):
            for msg, rc, tc, key in (
                ("R1 대구", 1, 1, "k1"), ("R1 부산", .79, .80, "k1"),
                ("R1 부산", .80, .79, "k1"), ("R1 부산", 1, 1, "k0"),
                ("R99", 1, 1, "k1")):
                before = self.heads()
                with patch.object(self.agent, "decision", Mock(name="model")) as model:
                    model.decide.return_value = {"target": {"choice": key, "confidence": tc},
                                                 "relation": {"choice": rel, "confidence": rc}}
                    self.agent.submit(msg + " 예산은 50만원 이하로")
                self.assertEqual(before, self.heads())
                self.agent.submit("이번 정정은 취소")
                self.assertEqual(before, self.heads())
                self.assertIsNone(self.agent.pending)
        for rel in ("k1", "k2"):
            with patch.object(self.agent, "decision", Mock()) as model:
                model.name = "model"
                model.decide.return_value = {"target": {"choice": "k1", "confidence": .80},
                                             "relation": {"choice": rel, "confidence": .80}}
                self.agent.submit("R1 부산 예산은 50만원 이하로")
                self.assertIsNone(self.agent.pending)
                self.assertEqual("50만원", self.agent.repo.read_state("req/1").get("constraint.budget").value)
        self.agent.submit("대구 출장 일정 예산은 50만원 이하로")
        self.assertEqual("50만원", self.agent.repo.read_state("req/2").get("constraint.budget").value)

    def test_duplicate_title_requires_id(self):
        self.open_request("대구 출장 일정 짜줘")
        before = self.heads()
        self.agent.submit("대구 예산은 50만원 이하로")
        self.agent.submit("대구야")
        self.assertEqual(before, self.heads())
        self.agent.submit("R3")
        self.assertEqual("req.4", self.agent.repo.read_state("req/3").get("constraint.budget").from_)

    def test_two_hundred_requests_selective_recalculation(self):
        for _ in range(4):
            self.agent.tick()
        for i in range(3, 201):
            self.open_request(f"작업{i} 보고서 작성")
        def trip():
            return {c.id: c.to_dict() for c in self.agent.repo.read_state("req/1")}
        old = trip()
        before = self.heads()
        main = self.agent.repo.rev("main")
        self.assertEqual(len(before), 200)
        self.agent.submit("예산은 50만원 이하로")
        self.assertEqual(before, self.heads())
        self.assertIsNotNone(self.agent.pending)
        self.agent.submit("R1")
        changed = {"hotel.candidates", "plan.hotel", "plan.total"}
        self.assertEqual(changed, {k for k, c in trip().items() if c["status"] == "invalid"})
        self.assertEqual(main, self.agent.repo.rev("main"))
        corrected = trip()
        for key in old.keys() - changed:
            self.assertEqual(old[key], corrected[key])
        after = self.heads()
        self.assertEqual(["req/1"], [b for b in before if before[b] != after[b]])
        for _ in range(3):
            self.agent.tick()
        new = trip()
        for key in old.keys() - changed:
            self.assertEqual(old[key], new[key])
        self.assertTrue(all(new[k]["at"] > old[k]["at"] for k in changed))
        self.agent.submit("R1 예산은 50만원 이하로")
        for key in changed:
            self.assertEqual(new[key], trip()[key])

    def test_csv_scope(self):
        from tests.test_stage4_intent_incremental import _CsvExportSkill
        with tempfile.TemporaryDirectory() as folder:
            agent = Agent(folder, llm="offline", decision="local", lang="ko", skills=[_CsvExportSkill("ko")])
            agent.submit("일반 CSV와 관리자 CSV 내보내기 및 기존 정렬 구현해줘")
            for _ in range(3):
                agent.tick()
            def state():
                return agent.repo.read_state("req/1")
            kept = {k: state().get(k).to_dict() for k in ("csv.admin", "csv.sort")}
            head = agent.repo.rev("req/1")
            question, = agent.submit("이메일은 빼줘")
            self.assertIn("관리자 CSV", question.text)
            self.assertEqual(head, agent.repo.rev("req/1"))
            answer, = agent.submit("일반 CSV에서만")
            self.assertIn("asc_by_id", answer.text)
            agent.tick()
            self.assertEqual(["id", "name"], state().get("csv.regular").value)
            self.assertEqual(kept, {k: state().get(k).to_dict() for k in kept})


class SingleOpenRequest(unittest.TestCase):
    def test_mismatched_id_waits_across_restart(self):
        for closed in (False, True):
            with self.subTest(closed=closed), tempfile.TemporaryDirectory() as path:
                agent = Agent(path, llm="offline", decision="local", lang="ko")
                if closed:
                    agent.submit("대구 출장 일정 짜줘")
                    agent.stop_tasks("1")
                agent.submit("부산 출장 일정 짜줘")
                task, = agent.open_tasks()
                branches = ["main", task.branch]
                if closed:
                    branches.append("cancelled/req/1")
                before = [agent.repo.rev(b) for b in branches]
                wrong = "R1" if closed else "R99"
                agent.submit(wrong + " 예산은 50만원 이하로")
                self.assertIsNotNone(agent.pending)
                agent = Agent(path, llm="offline", decision="local", lang="ko")
                agent.submit(wrong)
                self.assertIsNotNone(agent.pending)
                self.assertEqual(before, [agent.repo.rev(b) for b in branches])
                agent.submit(f"R{task.n}")
                self.assertIsNone(agent.pending)
                self.assertEqual("50만원", agent.repo.read_state(task.branch).get("constraint.budget").value)

    def test_ko_kr_locale_withdrawal_and_all_candidates_closed(self):
        with tempfile.TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="ko_KR")
            agent.lang = "ko_KR"
            agent.submit("부산 출장 일정 짜줘")
            with patch.object(agent.decision, "decide", return_value={
                    "relation": {"choice": "k3", "confidence": 1.0}}):
                agent.submit("대구 출장 일정 짜줘")
            agent.submit("예산은 50만원 이하로")
            self.assertIsNotNone(agent.pending)
            withdrawn, = agent.submit("이번 정정은 취소")
            self.assertEqual(withdrawn.text, "정정을 철회했습니다.")
            self.assertIsNone(agent.pending)

            # Now enter pending again, close all candidate tasks, and reply: pending must clear
            agent.submit("예산은 50만원 이하로")
            self.assertIsNotNone(agent.pending)
            agent.stop_tasks("all")
            closed_reply, = agent.submit("R1")
            self.assertIsNone(agent.pending)
            self.assertIn("모두 종료", closed_reply.text)

            # Reopening the repo keeps pending cleared and accepts the next turn as a fresh request
            reopened = Agent(path, llm="offline", decision="local", lang="ko_KR")
            self.assertIsNone(reopened.pending)
            reopened.submit("내일 회의 몇 시였지?")
            self.assertEqual([t.branch for t in reopened.open_tasks()], ["req/5"])

    def test_single_open_request_conflicting_city_or_cancelled_title_asks(self):
        # 1. Single open Busan trip R1 with conflicting city "R1 대구 ..."
        with tempfile.TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="ko")
            agent.submit("부산 출장 일정 짜줘")
            before_head = agent.repo.rev("req/1")
            ask, = agent.submit("R1 대구 예산은 50만원 이하로")
            self.assertIsNotNone(agent.pending)
            self.assertIn("R1", ask.text)
            self.assertEqual(agent.repo.rev("req/1"), before_head)
            self.assertEqual(agent.repo.read_state("req/1").get("trip.city").value, "부산")

            # Confirming R1 applies the budget without overwriting Busan with Daegu
            agent.submit("R1")
            self.assertIsNone(agent.pending)
            st = agent.repo.read_state("req/1")
            self.assertEqual(st.get("trip.city").value, "부산")
            self.assertEqual(st.get("constraint.budget").value, "50만원")

        # 2. Cancelled non-trip R1 ("보고서 초안") + single open Busan trip R2, tested across restart
        with tempfile.TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="ko")
            agent.submit("분기 보고서 초안 작성")
            agent.stop_tasks("1")
            agent.submit("부산 출장 일정 짜줘")
            agent = Agent(path, llm="offline", decision="local", lang="ko")
            before_head = agent.repo.rev("req/2")
            agent.submit("R2 분기 보고서 초안 예산은 50만원 이하로")
            self.assertIsNotNone(agent.pending)
            self.assertEqual(agent.repo.rev("req/2"), before_head)
            agent.submit("이번 정정은 취소")
            self.assertIsNone(agent.pending)
            self.assertEqual(agent.repo.rev("req/2"), before_head)

    def test_general_multi_owner_attribute_scopes(self):
        from goa.ontology import ASSUMPTION, CONFIRMED, DECISION, INVALID, Claim
        from goa.skills import Skill

        class _ApiTimeoutSkill(Skill):
            name = "api_timeout"
            produces = ("api.public", "api.internal")

            def owns(self, text: str) -> bool:
                t = text.lower()
                return "api" in t or "타임아웃" in text or "timeout" in t

            def title(self, text: str) -> str:
                return "API timeout config"

            def interpret(self, text: str, req: str, state, at: int):
                t = text.lower()
                m_sec = None
                import re as _re
                hit = _re.search(r"(\d+)\s*(?:s|초)", t)
                if hit:
                    m_sec = f"{hit.group(1)}s"
                out = []
                if m_sec and ("public" in t or "공개" in text):
                    out.append(Claim("api.public.timeout", ASSUMPTION, m_sec, req,
                                     label="public API timeout", at=at))
                elif m_sec and ("internal" in t or "내부" in text):
                    out.append(Claim("api.internal.timeout", ASSUMPTION, m_sec, req,
                                     label="internal API timeout", at=at))
                elif "api" in t and state.get("api.public.timeout") is None:
                    out.append(Claim("api.public.timeout", ASSUMPTION, "30s", req,
                                     label="public API timeout", at=at))
                    out.append(Claim("api.internal.timeout", ASSUMPTION, "30s", req,
                                     label="internal API timeout", at=at))
                return out

            def next_step(self, state, req: str, at: int):
                for cid, dep in (("api.public", "api.public.timeout"), ("api.internal", "api.internal.timeout")):
                    c = state.get(cid)
                    if c is not None and c.status != INVALID:
                        continue
                    val = state.get(dep).value if state.get(dep) else "30s"
                    return [Claim(cid, DECISION, f"{cid}={val}", req, CONFIRMED,
                                  depends_on=[dep], label=cid.replace(".", " "), at=at)]
                return None

            def pending(self, state):
                return [cid for cid in self.produces if state.get(cid) is None or state.get(cid).status == INVALID]

        with tempfile.TemporaryDirectory() as folder:
            agent = Agent(folder, llm="offline", decision="local", lang="ko", skills=[_ApiTimeoutSkill("ko")])
            agent.submit("공개 API와 내부 API 설정 구현해줘")
            agent.tick()
            agent.tick()
            kept_internal = agent.repo.read_state("req/1").get("api.internal").to_dict()
            head_before = agent.repo.rev("req/1")

            # Owner omitted -> asks which owner scope to update
            question, = agent.submit("타임아웃을 10초로 줄여줘")
            self.assertIsNotNone(agent.pending)
            self.assertIn("public API", question.text)
            self.assertIn("internal API", question.text)
            self.assertEqual(agent.repo.rev("req/1"), head_before)

            # Selecting public API updates only api.public.timeout & api.public
            agent.submit("public API에서만")
            self.assertIsNone(agent.pending)
            agent.tick()
            st = agent.repo.read_state("req/1")
            self.assertEqual(st.get("api.public.timeout").value, "10s")
            self.assertEqual(st.get("api.public").value, "api.public=10s")
            self.assertEqual(st.get("api.internal").to_dict(), kept_internal)

            # Owner explicitly named -> 0 clarifying questions
            agent.submit("internal API 타임아웃을 5초로 줄여줘")
            self.assertIsNone(agent.pending)
            agent.tick()
            st2 = agent.repo.read_state("req/1")
            self.assertEqual(st2.get("api.internal.timeout").value, "5s")
            self.assertEqual(st2.get("api.internal").value, "api.internal=5s")

    def test_conflicting_target_city_punctuation_particles_and_genuine_destination_changes(self):
        from goa.agent import _strip_conflicting_target_city

        # 1. Korean conflicting target city variants with punctuation and target particles
        ko_variants = (
            "R1 대구, 예산은 50만원 이하로",
            "R1 대구: 예산은 50만원 이하로",
            "R1 대구; 예산은 50만원 이하로",
            "R1 대구—예산은 50만원 이하로",
            "R1 대구–예산은 50만원",
            "R1 대구 - 예산은 50만원",
            "R1 대구-예산은 50만원",
            "R1 대구/예산은 50만원",
            "R1 대구·예산은 50만원",
            "R1 대구，예산은 50만원 이하로",
            "R1 대구：예산은 50만원 이하로",
            "R1 대구；예산은 50만원 이하로",
            "R1（대구） 예산은 50만원 이하로",
            "R1 대구（예산은 50만원 이하로）",
            "R1 대구에서 예산은 50만원 이하로",
            "R1 대구의 예산은 50만원 이하로",
            "R1 대구는 예산은 50만원 이하로",
            "R1 대구 쪽 예산은 50만원 이하로",
            "R1 대구 건 예산은 50만원 이하로",
            "R1(대구) 예산은 50만원 이하로",
            "R1 대구 출장, 예산은 50만원 이하로",
            "R1 대구, 예산을 50만원으로 바꿔줘",
        )
        for msg in ko_variants:
            with self.subTest(msg=msg), tempfile.TemporaryDirectory() as path:
                agent = Agent(path, llm="offline", decision="local", lang="ko")
                agent.submit("부산 출장 일정 짜줘")
                head_before = agent.repo.rev("req/1")
                agent.submit(msg)
                self.assertIsNotNone(agent.pending, f"expected clarification for {msg!r}")
                self.assertEqual(agent.repo.rev("req/1"), head_before)
                agent.submit("R1")
                self.assertIsNone(agent.pending)
                st = agent.repo.read_state("req/1")
                self.assertEqual(st.get("trip.city").value, "부산")
                self.assertEqual(st.get("constraint.budget").value, "50만원")

        # 2. English conflicting target city with comma / parentheses
        for msg in (
            "R1 Daegu, keep the budget under 500,000 won",
            "R1(Daegu) keep the budget under 500,000 won",
        ):
            with self.subTest(msg=msg), tempfile.TemporaryDirectory() as path:
                agent = Agent(path, llm="offline", decision="local", lang="en")
                agent.submit("Plan my Busan business trip next week")
                agent.submit(msg)
                self.assertIsNotNone(agent.pending)
                agent.submit("R1")
                self.assertIsNone(agent.pending)
                st = agent.repo.read_state("req/1")
                self.assertEqual(st.get("trip.city").value, "Busan")
                self.assertEqual(st.get("constraint.budget").value, "₩500,000")

        # 3. Genuine destination changes must NEVER have the new city stripped
        with tempfile.TemporaryDirectory() as path:
            agent = Agent(path, llm="offline", decision="local", lang="ko")
            agent.submit("부산 출장 일정 짜줘")
            st = agent.repo.read_state("req/1")
            for keep_msg in (
                "R1 부산 말고 대구",
                "R1 대구 말고 부산",
                "R1 부산 아니라 대구",
                "R1 대구로 바꿔줘",
                "R1 대구으로 바꿔줘",
                "R1 대구 대신",
                "R1 change to Daegu",
                "R1 Daegu instead",
                "R1 change Busan to Daegu",
            ):
                self.assertIn(
                    "대구" if "대구" in keep_msg else "Daegu",
                    _strip_conflicting_target_city(keep_msg, "부산 출장 일정", st),
                )
            agent.submit("R1 대구로 바꿔줘")
            self.assertIsNone(agent.pending)
            self.assertEqual(agent.repo.read_state("req/1").get("trip.city").value, "대구")

    def test_reverse_csv_claim_order_dedicated_prompt_and_bidirectional_scope_aliases(self):
        from goa.correction import csv_email_scopes, match_scope_reply
        from goa.ontology import ASSUMPTION, Claim, State
        from tests.test_stage4_intent_incremental import _CsvExportSkill

        # 1. Reverse claim insertion order (admin before regular, plus extra owner)
        rev_state = State([
            Claim("csv.admin.email", ASSUMPTION, True, "req.1", label="관리자 CSV 이메일"),
            Claim("csv.regular.email", ASSUMPTION, True, "req.1", label="일반 CSV 이메일"),
        ])
        self.assertEqual(csv_email_scopes("이메일은 빼줘", rev_state, "ko"), ["일반 CSV", "관리자 CSV"])
        self.assertEqual(csv_email_scopes("remove email", rev_state, "en"), ["regular CSV", "admin CSV"])

        rev_three = State([
            Claim("csv.audit.email", ASSUMPTION, True, "req.1", label="감사 CSV 이메일"),
            Claim("csv.admin.email", ASSUMPTION, True, "req.1", label="관리자 CSV 이메일"),
            Claim("csv.regular.email", ASSUMPTION, True, "req.1", label="일반 CSV 이메일"),
        ])
        self.assertEqual(csv_email_scopes("이메일은 빼줘", rev_three, "ko"),
                         ["일반 CSV", "관리자 CSV", "audit CSV"])

        # 2. Bidirectional Korean <-> English match_scope_reply aliases
        ko_csv = ["일반 CSV", "관리자 CSV"]
        self.assertEqual(match_scope_reply("regular", ko_csv), "일반 CSV")
        self.assertEqual(match_scope_reply("only regular", ko_csv), "일반 CSV")
        self.assertEqual(match_scope_reply("admin", ko_csv), "관리자 CSV")
        self.assertEqual(match_scope_reply("어드민", ko_csv), "관리자 CSV")
        self.assertEqual(match_scope_reply("어드민에서만", ko_csv), "관리자 CSV")

        en_csv = ["regular CSV", "admin CSV"]
        self.assertEqual(match_scope_reply("일반", en_csv), "regular CSV")
        self.assertEqual(match_scope_reply("일반에서만", en_csv), "regular CSV")
        self.assertEqual(match_scope_reply("관리자", en_csv), "admin CSV")
        self.assertEqual(match_scope_reply("어드민", en_csv), "admin CSV")

        en_api = ["public API", "internal API"]
        self.assertEqual(match_scope_reply("공개", en_api), "public API")
        self.assertEqual(match_scope_reply("내부에서만", en_api), "internal API")

        ko_api = ["공개 API", "내부 API"]
        self.assertEqual(match_scope_reply("public", ko_api), "공개 API")
        self.assertEqual(match_scope_reply("internal only", ko_api), "내부 API")

        # 3. End-to-end Agent with admin stored before regular uses dedicated email prompt and accepts "regular"
        class _ReversedCsvSkill(_CsvExportSkill):
            def interpret(self, text, req, state, at):
                claims = super().interpret(text, req, state, at)
                return list(reversed(claims))

        with tempfile.TemporaryDirectory() as folder:
            agent = Agent(folder, llm="offline", decision="local", lang="ko", skills=[_ReversedCsvSkill("ko")])
            agent.submit("일반 CSV와 관리자 CSV 내보내기 및 기존 정렬 구현해줘")
            for _ in range(3):
                agent.tick()
            st_before = agent.repo.read_state("req/1")
            claim_ids = [c.id for c in st_before if c.id.endswith(".email")]
            self.assertEqual(claim_ids, ["csv.admin.email", "csv.regular.email"])

            question, = agent.submit("이메일은 빼줘")
            self.assertTrue(question.text.startswith("어디에서 이메일을 뺄까요? 일반 CSV, 관리자 CSV"), question.text)
            agent.submit("regular")
            self.assertIsNone(agent.pending)
            agent.tick()
            st_after = agent.repo.read_state("req/1")
            self.assertEqual(st_after.get("csv.regular").value, ["id", "name"])
            self.assertEqual(st_after.get("csv.admin").value, ["id", "name", "email", "role"])
