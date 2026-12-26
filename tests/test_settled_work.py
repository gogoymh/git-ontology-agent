"""GOA-29: work of its own beside open work, and corrections of and questions about work already merged into main.

The pair matrix, the corrections and the questions run over every spec found (built-in and GOA_SPECS), so a new spec
is graded with no test code of its own."""
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock as um

from goa.agent import Agent
from goa.specskill import spec_skills
from tests.test_spec_partial_recompute import closure, correction


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-settled-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_") or k == "GOA_SPECS"}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "config"))
        p = um.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def agent(self, lang="ko", name="conv"):
        return Agent(os.path.join(self.tmp, name), llm="offline", decision="local", lang=lang)

    def each(self, work, items):
        with ThreadPoolExecutor(max_workers=2) as pool:  # four fight over the interpreter lock: twice the CPU, no sooner
            for item, problems in zip(items, pool.map(work, items)):
                with self.subTest(item=str(item)):
                    self.assertEqual(problems, [])

    @staticmethod
    def say(agent, text):
        return " ".join(a.text for a in agent.submit(text) + agent.run())


def opening(skill, lang=None):
    return next(e["text"] for e in skill.spec["examples"] if skill.owns(e["text"]) and lang in (None, e["lang"]))


def values(agent, ref):
    return {c.id: c.value for c in agent.repo.read_state(ref) if not c.id.startswith("req.")}


class EverySpec(Base):
    def test_a_request_another_spec_owns_never_changes_the_open_work(self):
        skills = spec_skills("en")

        def grade(i):
            skill, problems = skills[i], []
            a = self.agent("en", skill.name)
            a.submit(opening(skill))
            before = values(a, "req/1")
            with a.repo.reading():   # as `submit` judges
                for other in skills:  # judged for every example, which writes nothing
                    for ex in other.spec["examples"] if other is not skill else ():
                        _, rel, conf, _ = a._judge(ex["text"], a.open_tasks())
                        if (rel, conf >= 0.8) != ("k3", True):
                            problems.append((ex["text"], rel, conf))
            other = skills[(i + 1) % len(skills)]  # and submitted for one of them
            a.submit(opening(other))
            if [t.skill.name for t in a.open_tasks()] != [skill.name, other.name]:
                problems.append(f"{other.name} was not opened")
            if values(a, "req/1") != before:
                problems.append(f"{other.name} overwrote the open work")
            return problems

        self.each(grade, range(len(skills)))

    def test_each_input_of_merged_work_is_corrected_and_only_its_dependents_run_again(self):
        def grade(skill):   # one input after the other, in one conversation a spec
            a, problems = self.agent("en", skill.name), []
            a.submit(opening(skill))
            a.run()
            for n, item in enumerate((i for i in skill.inputs if "default" in i), 2):
                old = a.repo.read_state("main")
                found = correction(skill, item, old.get(item["id"]).value)
                if found is None:
                    return [*problems, f"no correction text reads {item['id']} alone"]
                a.submit(found[0])
                a.run()
                new = a.repo.read_state("main")
                if skill._load(item["id"], new.get(item["id"]).value) != found[1] or new.get(item["id"]).from_ != f"req.{n}":
                    problems.append(f"{found[0]!r} left {new.get(item['id']).value!r}")
                redone = {w for w in skill.work if new.get(w).at != old.get(w).at}
                if redone != closure(skill, item["id"]):
                    problems.append(f"{item['id']} computed again: {sorted(redone)}")
            return problems

        self.each(grade, spec_skills("en"))

    def test_each_value_of_merged_work_is_told_from_main(self):
        def grade(skill):
            a = self.agent("ko", skill.name)
            a.submit(opening(skill))
            a.run()
            head, problems = a.repo.rev("main"), []
            for cid in skill.order:
                value = a.repo.read_state("main").get(cid).value
                said = self.say(a, skill.label(cid) + " 값이 얼마야?")
                number = isinstance(value, (int, float)) and format(value, ",") in said
                if not (str(value) in said or number) or "처리할 수 없" in said:
                    problems.append((cid, value, said))
            return problems + (["main moved"] if a.repo.rev("main") != head else [])

        self.each(grade, spec_skills("ko"))


class Separation(Base):
    def test_another_quote_does_not_overwrite_the_open_one(self):
        a = self.agent()
        a.submit("견적서: 수량 20개, 단가 15000원")
        a.submit("별도로 새 견적서도 하나: 수량 5개")
        self.assertEqual([t.branch for t in a.open_tasks()], ["req/1", "req/2"])
        self.assertEqual(a.repo.read_state("req/1").get("invoice.qty").value, 20)
        self.assertEqual(a.repo.read_state("req/2").get("invoice.qty").value, 5)

    def test_a_cancel_and_a_progress_check_come_before_separation(self):
        a = self.agent()
        a.submit("행사 60명 준비해줘")
        self.assertEqual(a.submit("어디까지 됐어?")[0].relation, "k5")
        a.submit("행사 준비 취소해줘")
        self.assertEqual(a.open_tasks(), [])
        self.assertEqual(a.repo.branches("cancelled/"), ["cancelled/req/1"])

    def test_a_request_is_cancelled_by_its_number(self):
        for text in ("R1 취소해줘", "cancel req/1"):
            with self.subTest(text=text):
                a = self.agent(name=text[:2])
                a.submit("행사 60명 준비해줘")
                a.submit("견적서: 수량 20개, 단가 15000원")
                a.submit(text)
                self.assertEqual([t.branch for t in a.open_tasks()], ["req/2"])

    def test_words_pointing_at_the_open_work_keep_it_there(self):
        a = self.agent()
        a.submit("행사 60명 준비해줘")
        a.submit("R1 인원을 70명으로 바꿔줘")
        self.assertEqual([t.branch for t in a.open_tasks()], ["req/1"])
        self.assertEqual(a.repo.read_state("req/1").get("event.guests").value, 70)


class Settled(Base):
    def test_trip_budget_is_lowered_after_the_merge(self):
        a = self.agent()
        self.say(a, "부산 출장 일정 짜줘")
        old = a.repo.read_state("main")
        said = self.say(a, "예산을 50만원으로 낮춰줘")
        new = a.repo.read_state("main")
        self.assertIn("숙소 A", str(new.get("plan.hotel").value))
        self.assertEqual(new.get("plan.train").at, old.get("plan.train").at)  # not planned again from the start
        self.assertIn("두 번째 요청", said)

    def test_a_correction_two_jobs_could_take_is_asked_about(self):
        a = self.agent()
        self.say(a, "행사 60명 준비해줘")
        self.say(a, "개발자 3명 채용")
        self.say(a, "인원을 70명으로 바꿔줘")
        self.assertIsNotNone(a.pending)
        # a progress check meanwhile is answered and leaves the question open, also for the next process
        self.assertEqual(a.submit("어디까지 됐어?")[0].relation, "k5")
        a = self.agent()
        self.assertIsNotNone(a.pending)
        self.say(a, "행사")
        main = a.repo.read_state("main")
        self.assertEqual((main.get("event.guests").value, main.get("hiring.headcount").value), (70, 3))
        self.assertIsNone(a.pending)

    def test_a_waiting_correction_can_be_taken_back(self):
        a = self.agent()
        self.say(a, "행사 60명 준비해줘")
        self.say(a, "개발자 3명 채용")
        head = a.repo.rev("main")
        self.say(a, "인원을 70명으로 바꿔줘")
        self.say(a, "이번 정정은 취소")
        self.assertIsNone(a.pending)
        self.assertEqual(a.repo.rev("main"), head)

    def test_a_correction_goes_on_after_a_restart(self):
        a = self.agent()
        self.say(a, "행사 60명 준비해줘")
        a.submit("인원을 70명으로 바꿔줘")
        a = self.agent()
        self.assertEqual([(t.branch, t.skill.name) for t in a.open_tasks()], [("req/2", "event")])
        a.run()
        self.assertEqual(a.repo.read_state("main").get("event.guests").value, 70)

    def test_saying_the_same_value_again_opens_nothing(self):
        a = self.agent()
        self.say(a, "행사 60명 준비해줘")
        head = a.repo.rev("main")
        self.say(a, "인원을 60명으로 바꿔줘")
        self.assertEqual((a.open_tasks(), a.repo.rev("main")), ([], head))

    def test_two_values_can_be_asked_for_at_once(self):
        a = self.agent()
        self.say(a, "행사 60명 준비해줘")
        head = a.repo.rev("main")
        said = self.say(a, "행사 예산이랑 인원 알려줘")
        self.assertIn("3,000,000", said)
        self.assertIn("60", said)
        self.assertEqual(a.repo.rev("main"), head)

    def test_a_question_that_asks_for_more_than_a_value_is_no_value_question(self):
        a = self.agent()
        self.say(a, "부산 출장 일정 짜줘")
        a.submit("숙소 근처 맛집 알려줘")
        self.assertEqual([t.branch for t in a.open_tasks()], ["req/2"])


class Held(Base):
    def test_a_refused_value_holds_the_work_until_it_is_given(self):
        a = self.agent()
        said = self.say(a, "견적서: 수량 -5개, 단가 15000원")
        self.assertIn("‘-5’", said)
        self.assertTrue(a.held_on_checks())
        a = self.agent()  # said once, across restarts too
        self.assertEqual([x.text for x in a.run()], [])
        self.say(a, "수량 7개로 해줘")
        main = a.repo.read_state("main")
        self.assertEqual((main.get("invoice.qty").value, main.get("invoice.total").value), (7, 115500))
        self.assertIsNone(main.get("progress.held"))

    def test_a_refused_correction_changes_nothing(self):
        a = self.agent()
        self.say(a, "견적서: 수량 3개, 단가 15000원")
        head = a.repo.rev("main")
        self.assertIn("100 이하", self.say(a, "할인 150%로 바꿔줘"))
        self.assertEqual(a.repo.read_state("main").get("invoice.total").value, 49500)
        self.assertEqual(a.open_tasks(), [], head)


if __name__ == "__main__":
    unittest.main()
