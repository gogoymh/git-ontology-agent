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
