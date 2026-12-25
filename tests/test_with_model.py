"""With a model connected (GOA-36): what GOA computes itself, what a model may write, bad replies, outages, grounded answers,
and the size of what is sent. The model is a script; no network, no paid API."""
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock as um

from goa import Agent, admit, excuse, grounds, http, replies, taking, window, worked
from goa.decision import DecisionModel
from goa.llm import LLM
from goa.ontology import Claim, State


def claim(cid, value, kind="Decision", deps=(), label="", **more):
    return {"id": cid, "type": kind, "value": value, "label": label or cid, "depends_on": list(deps), **more}


def step(*claims, done=True, remaining=()):
    return {"done": done, "claims": list(claims), "remaining": list(remaining)}


class Script(LLM):
    name, offline, reads = "scripted", False, False

    def __init__(self, work=(), read=(), say="", idle=None):
        self.work_, self.read_, self.said, self.idle = list(work), list(read), say, idle or step()
        self.calls, self.prompts = [], []

    def complete(self, system, prompt, schema=None, max_tokens=1024):
        kind = "say" if schema is None else "read" if "\nNew message: " in prompt else "work"
        self.calls.append(kind)
        self.prompts.append(system + prompt)
        if kind == "say":
            return self.said
        out = (self.work_.pop(0) if self.work_ else self.idle) if kind == "work" else self.read_.pop(0) if self.read_ else {"claims": []}
        if isinstance(out, BaseException):
            raise out
        return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)


class Case(unittest.TestCase):
    def agent(self, llm, lang="ko", decision="local", path=""):
        if not path:
            tmp = tempfile.mkdtemp(prefix="goa-with-model-")
            self.addCleanup(shutil.rmtree, tmp, True)
            path = os.path.join(tmp, "c")
        self.heard = []
        return Agent(path, llm=llm, decision=decision, lang=lang, on_answer=lambda a: self.heard.append(a.text))

    def say(self, agent, *messages):
        return " ".join(a.text for m in messages for a in agent.submit(m) + agent.run())

    def held(self, agent):
        return {c.id: c for c in agent.repo.read_state("main") if c.type not in ("Request", "Progress") and "#" not in c.id}


class Computes(Case):
    def test_work_with_values_calls_no_model(self):
        for lang, messages, want in (
                ("ko", ["청구서: 수량 7개, 단가 9900원"], "76,230"),
                ("ko", ["청구서: 수량 7개, 단가 9900원", "수량을 9개로 바꿔줘"], "98,010"),
                ("en", ["Quote: 7 units at 9900 won each", "Raise the unit price by 100"], "77,000"),
                ("ko", ["지출 목록: 커피 5200원, 김밥 3800원", "귤 6000원 추가해줘"], "15,000"),
                ("ko", ["73 곱하기 19는?"], "1,387"),
                ("en", ["What is 20% off 45000?"], "36,000")):
            with self.subTest(messages=messages):
                llm = Script()
                self.assertIn(want, self.say(self.agent(llm, lang), *messages))
                self.assertEqual(llm.calls, [])

    def test_text_code_and_open_plans_go_to_the_model(self):
        for text in ("청구서 만드는 스크립트 짜줘", "invoice.ts 오류 고쳐줘", "급여 제도를 조사해줘", "대출 안내 메일 써줘", "돌잔치 준비해줘. 예산 90만원", "대전 출장 계획 짜줘"):
            with self.subTest(text=text):
                llm = Script(idle=step(claim("memo.one", "모델의 답")))
                agent = self.agent(llm)
                self.say(agent, text)
                self.assertIn("work", llm.calls)
                self.assertEqual(list(self.held(agent)), ["memo.one"])

    def test_a_quote_beside_open_model_work_mixes_with_nothing(self):
        llm = Script(work=[step(claim("copy.a", "첫 안"), done=False, remaining=["둘째 안"]), step(claim("copy.b", "둘째 안"))])
        agent = self.agent(llm)
        agent.submit("간판 문구 두 개 정해줘")
        agent.tick()
        self.assertIn("76,230", self.say(agent, "청구서: 수량 7개, 단가 9900원"))
        self.assertIn("98,010", self.say(agent, "수량을 9개로 바꿔줘"))
        held = self.held(agent)
        self.assertEqual((held["copy.a"].value, held["copy.b"].value, held["invoice.total"].value), ("첫 안", "둘째 안", 98010))
        self.assertEqual(held["copy.a"].from_, "req.1")

    def test_a_restart_keeps_who_works(self):
        llm = Script()
        agent = self.agent(llm)
        agent.submit("청구서: 수량 7개, 단가 9900원")
        agent.tick()
        again = self.agent(llm, path=agent.repo.path)
        self.assertEqual([t.skill.name for t in again.open_tasks()], ["invoice"])
        again.run()
        self.assertEqual(self.held(again)["invoice.total"].value, 76230)
        self.assertEqual(llm.calls, [])

    def test_an_input_named_like_a_unit_is_set_by_its_name(self):
        from goa.specskill import spec_skills
        skills = {s.name: s for s in spec_skills("en")}
        read = lambda name, text: skills[name]._numbers(text).read  # noqa: E731
        self.assertEqual(read("mealplan", "change the days to 6"), {"mealplan.days": 6})
        self.assertEqual(read("meetingcost", "set the hours to 3"), {"meetingcost.hours": 3})
        self.assertEqual(read("mealplan", "8 days to go for 3 people"), {"mealplan.days": 8, "mealplan.people": 3})


PEOPLE = claim("party.people", "14", "Assumption", label="손님 수")
CAKE = claim("party.cake", "32000", "Assumption", label="케이크 값")


class Settled(Case):
    def party(self, *more):
        llm = Script(read=[{"claims": [PEOPLE, CAKE]}], work=[step(
            claim("party.snack", "1", label="간식비", formula="party.people * 7000"),
            claim("party.all", "1", label="파티 총비용", formula="party.snack + party.cake"), *more)])
        agent = self.agent(llm)
        self.say(agent, "생일 파티 준비해줘. 손님 14명, 케이크는 32000원")
        llm.calls.clear()
        return llm, agent

    def test_questions_are_answered_from_the_state(self):
        llm, agent = self.party()
        before = {k: c.value for k, c in self.held(agent).items()}
        for text, wants in (("파티 총비용 얼마야?", ["130,000"]), ("간식비가 왜 그 값이야?", ["98,000", "14"]), ("만약 손님 수가 20명이면 파티 총비용은?", ["172,000"]),
                            ("표로 보여줘", ["98,000", "130,000"]), ("케이크 값이 어디서 나온 값이야?", ["첫 번째 요청"]), ("손님 수는 바꾸지 마", ["14"])):
            with self.subTest(text=text):
                said = self.say(agent, text)
                for want in wants:
                    self.assertIn(want, said)
        self.assertEqual(llm.calls, [])
        self.assertEqual({k: c.value for k, c in self.held(agent).items()}, before)

    def test_a_correction_redoes_what_follows_and_undo_brings_it_back(self):
        llm, agent = self.party(claim("party.place", "옥상 정원", label="장소", deps=["party.people"]))
        llm.work_ = [step(claim("party.place", "대강당", label="장소", deps=["party.people"]))]
        self.assertIn("452,000", self.say(agent, "손님 수를 60명으로 바꿔줘"))
        self.assertEqual(self.held(agent)["party.place"].value, "대강당")
        self.assertEqual(self.held(agent)["party.cake"].from_, "req.1")
        self.assertEqual(llm.calls.count("work"), 1)   # only for the place, which has no formula
        llm.calls.clear()
        self.say(agent, "되돌려줘")
        self.assertEqual({k: str(c.value) for k, c in self.held(agent).items()},
                         {"party.people": "14", "party.cake": "32000", "party.snack": "98000", "party.all": "130000", "party.place": "옥상 정원"})
        self.assertEqual(llm.calls, [])

    def test_a_value_the_model_wanted_to_change_is_told(self):
        llm = Script(read=[{"claims": [claim("fair.cap", "640000", "Constraint", label="예산")]}],
                     work=[step(claim("fair.cap", "810000", "Constraint", label="예산"), claim("fair.booth", "창가 자리", label="부스"))])
        agent = self.agent(llm)
        said = self.say(agent, "박람회 준비해줘. 돈은 640,000원까지")
        self.assertIn("640000", said)
        self.assertIn("810000", said)
        self.assertEqual((self.held(agent)["fair.cap"].value, self.held(agent)["fair.booth"].value), ("640000", "창가 자리"))

    def test_more_than_a_new_value_goes_to_the_model(self):
        llm, agent = self.party()
        self.say(agent, "손님 수를 20명으로 바꾸고 초대장도 써줘")
        self.assertIn("work", llm.calls)


class Formulas(unittest.TestCase):
    def state(self):
        return State([Claim("a.n", "Assumption", "12명"), Claim("a.p", "Assumption", "2만 5천원"), Claim("a.r", "Assumption", "15%"), Claim("a.day", "Assumption", "2027-05-04")])

    def test_values(self):
        for formula, want in (("a.n * a.p", 300000), ("a.n * a.p * a.r", 45000), ("round(a.p / a.n)", 2083), ("max(a.n, 20) * a.p", 500000), ("(a.n + 3) * 2", 30)):
            with self.subTest(formula=formula):
                self.assertEqual(worked.compute(formula, self.state()), want)

    def test_what_gives_no_value(self):
        for formula in ("a.n * a.zz", "a.n / (a.n - 12)", "7 ** 7 ** 7 ** 7", "a.n +", "open('x')", "a.day + 1", "(" * 500 + "1" + ")" * 500):
            with self.subTest(formula=formula[:30]), self.assertRaises(worked.Unworked):
                worked.compute(formula, self.state())

    def test_an_old_state_reads_and_writes_the_same(self):
        old = '# Git Ontology Agent state: one claim per line\n- {"id": "a.n", "type": "Assumption", "value": 3, "from": "req.1", "status": "confirmed", "depends_on": [], "at": 1}\n'
        self.assertNotIn("formula", State.from_yaml(old).to_yaml())
        kept = Claim("a.t", "Decision", 9, "req.1", formula="a.n * 3")
        self.assertEqual(State.from_yaml(State([kept]).to_yaml()).get("a.t").formula, "a.n * 3")


class Admits(unittest.TestCase):
    def setUp(self):
        self.state = State([Claim("req.1", "Request", "말", "req.1"), Claim("t.cap", "Constraint", 70000, "req.1", label="상한", evidence="user"),
                            Claim("t.old", "Decision", "120000", "req.1", label="지난 합계")])

    def work(self, *raw):
        return admit.work(list(raw), self.state, "req.2", 5)

    def test_what_is_refused(self):
        for raw in (claim("req.3", "x"), claim("heard.1", "x"), claim("두 말", "x"), claim("t.*", "x"), claim("t.x#req.1", "x"), claim("plain", "x"), claim("t.x", None), claim("t.x", " "),
                    claim("t." + "y" * 200, "x"), "text", {**claim("t.x", "1"), "id": 7}, claim("t.x", "x", kind="Request")):
            with self.subTest(raw=str(raw)[:50]):
                got = self.work(raw, claim("t.good", "좋음"))
                self.assertEqual([c.id for c in got.claims], ["t.good"])
                self.assertTrue(got.refused[0][1])

    def test_the_users_value_stays_and_both_are_told(self):
        got = self.work(claim("t.cap", "95000", "Constraint"))
        self.assertEqual((got.claims, got.kept), ([], [("상한", 70000, "95000")]))
        self.assertEqual(self.work(claim("t.cap", "70,000", "Constraint")).kept, [])

    def test_a_changed_result_remembers_its_value(self):
        self.assertEqual(self.work(claim("t.old", "5"))[0][0].prev, "120000")

    def test_dependencies(self):
        a, b = self.work(claim("t.a", "1", deps=["t.b", "t.a", "zz.none", "t.cap"]), claim("t.b", "2", deps=["t.a"])).claims
        self.assertIn("t.cap", a.depends_on)
        self.assertFalse({"t.a", "zz.none"} & set(a.depends_on))
        self.assertFalse("t.b" in a.depends_on and "t.a" in b.depends_on)
        self.assertEqual(self.work(claim("t.c", "1", evidence="user")).claims[0].evidence, "")


class Answers(Case):
    def test_replies_are_asked_again_with_the_reason(self):
        llm = Script(work=["글쎄요", {"done": True, "claims": "x"}, step(claim("copy.x", "하루를 먼저"))])
        agent = self.agent(llm)
        self.say(agent, "포스터 문구 정해줘")
        self.assertEqual(self.held(agent)["copy.x"].value, "하루를 먼저")
        self.assertEqual(sum("Your last reply could not be used" in p for p in llm.prompts), 2)

    def test_a_model_that_never_answers_right_leaves_main_and_can_go_on(self):
        llm = Script(idle="글쎄요")
        agent = self.agent(llm)
        with self.assertRaises(replies.BadReply):
            self.say(agent, "포스터 문구 정해줘")
        self.assertEqual(self.held(agent), {})
        self.assertRegex(self.heard[-1], "못했습니다")
        self.assertLessEqual(llm.calls.count("work"), replies.ASKS)
        llm.idle = step(claim("copy.x", "하루를 먼저"))
        self.say(self.agent(llm, path=agent.repo.path), "다시 해줘")
        self.assertEqual(self.held(agent)["copy.x"].value, "하루를 먼저")

    def test_a_decision_model_that_is_down_loses_no_message(self):
        class Down(DecisionModel):
            name = "down"

            def _decide(self, state, questions):
                raise RuntimeError("HTTP 503: busy")
        llm = Script(work=[step(claim("copy.a", "첫 안"), done=False, remaining=["b"]), step(claim("copy.b", "둘째 안"))])
        agent = self.agent(llm, decision=Down())
        agent.submit("간판 문구 두 개 정해줘")
        agent.tick()
        agent.submit("간판 문구 취소해줘")
        self.assertEqual([t.status for t in agent.tasks], ["cancelled"])
        self.assertIn("Decision-Model: local", agent.repo.log("cancelled/req/1", n=1)[0][1])

    def test_errors_in_the_users_words(self):
        for exc, want in ((http.HTTPError(401, '{"error":{"message":"bad key sk-abcd1234efgh5678"}}'), "키"), (http.HTTPError(503, "busy"), "503"), (ConnectionResetError("x"), "연결"),
                          (AttributeError("'NoneType' object has no attribute 'x'"), "GOA_LOG")):
            with self.subTest(exc=repr(exc)):
                said = excuse.why(exc, None, "ko")
                self.assertIn(want, said)
                self.assertNotRegex(said, r"sk-|\{|object has no")

    def test_a_dropped_connection_is_tried_again(self):
        good = um.MagicMock()
        with um.patch.object(http, "DROPPED_WAIT", 0), um.patch.object(http, "transport", side_effect=[ConnectionResetError("reset"), good]) as sent:
            try:
                http.post_json("http://127.0.0.1:9/x", {}, {})
            except Exception:  # the fake reply holds no JSON: only the second try matters here
                pass
        self.assertEqual(sent.call_count, 2)


class Grounded(unittest.TestCase):
    FACTS = {"kind": "final", "plan": [("총액", 735000), ("날짜", "2027-09-14"), ("할인율", "12.5%"), ("평균", 1319911.47)], "requests": ["강연 준비해줘. 청중 85명, 저녁 7시 30분 (19:30)"]}

    def why(self, text, lang="ko", more=()):
        return grounds.trouble(text, self.FACTS, more, lang, ["w.total"])

    def test_right_prose_is_kept(self):
        for lang, text in (("ko", "총액은 73만 5천원이고 날짜는 9월 14일입니다."), ("ko", "청중 85명 기준, 할인율 12.5%를 적용했습니다."), ("ko", "1. 총액 ₩735,000\n2. 날짜 2027.09.14"),
                           ("ko", "세 가지를 정했습니다. 2번째 요청대로 9/14에 합니다."), ("ko", "평균은 1,319,911원입니다."), ("ko", "총액은 약 74만 원입니다."), ("ko", "강연은 19:30에 시작합니다."),
                           ("ko", "총액은 칠십삼만 오천 원입니다."), ("en", "The total is ₩735,000 on September 14, 2027, for 85 people."), ("ko", "`w.total`에 저장했습니다."), ("ko", "PRE-3317을 만들었습니다.")):
            with self.subTest(text=text):
                self.assertEqual(self.why(text, lang), "")

    def test_what_is_not_stored_is_found(self):
        for lang, text in (("ko", "총액은 753,000원입니다."), ("ko", "날짜는 9월 15일입니다."), ("ko", "할인율은 15%입니다."), ("ko", "총액은 735만 원입니다."), ("ko", "총액: null"), ("ko", '{"총액": 735000}'),
                           ("ko", "w.total: 735000"), ("ko", "The total is 735,000 won and the day is set."), ("en", "총액은 735,000원이고 날짜는 정했습니다."), ("ko", "총액은 칠십오만 원입니다."), ("ko", "강연은 20:15에 시작합니다."),
                           ("ko", "2026년 9월 14일에 합니다.")):
            with self.subTest(text=text):
                self.assertTrue(self.why(text, lang))

    def test_a_difference_of_stored_values_is_grounded(self):
        facts = {"changed": [("합계", 76230, 98010)]}
        self.assertEqual(grounds.trouble("합계가 21,780원 늘었습니다.", facts, (), "ko"), "")
        self.assertTrue(grounds.trouble("합계가 22,780원 늘었습니다.", facts, (), "ko"))


class Sent(unittest.TestCase):
    def test_a_long_state_is_cut_to_what_matters(self):
        state = State([Claim("req.1", "Request", "정리해줘", "req.1")])
        state.put(Claim("k.cap", "Constraint", 88000, "req.1", label="상한", at=1, evidence="user"))
        for i in range(400):
            state.put(Claim(f"k.i{i}", "Assumption", 2000 + i, "req.1", label=f"재료{i}", at=2))
            state.put(Claim(f"k.o{i}", "Decision", "글" * 90, "req.1", "invalid" if i == 7 else "confirmed", [f"k.i{i}"], label=f"완성{i}", at=3))
        got = window.claims(state, "재료211 값이 뭐였지", 9000)
        self.assertLessEqual(len(got.yaml), 9200)
        for cid in ("k.o7", "k.i7", "k.i211", "k.cap"):
            self.assertIn(f'"{cid}"', got.yaml)
        self.assertGreater(got.left, 300)
        self.assertIn(str(got.left), got.note)

    def test_a_short_state_goes_whole(self):
        state = State([Claim("k.a", "Decision", 1, "req.1")])
        self.assertEqual(window.claims(state, "x", 9000).yaml, state.to_yaml())


class Fast(unittest.TestCase):
    def test_long_repeated_input_ends(self):
        for piece in ("1,000", "견적 12 원 ", "a.b*", "3월 ", "the to ", "'\"“", "12:3", "메일을 좀 ", "- 1. ", "deadbeef1", "어디서 "):
            text = (piece * 20000)[:20000]
            for read in (lambda t: grounds.trouble(t, {"a": "1"}, (), "ko", ["a.b"]), taking.written, taking.only_corrects, admit.bad_id, http.masked, lambda t: replies.fit(t, {"type": "string"}),
                         lambda t: taking.repeats(t, t[:50]), worked.number):
                with self.subTest(piece=piece):
                    began = time.monotonic()
                    read(text)
                    self.assertLess(time.monotonic() - began, 3)


if __name__ == "__main__":
    unittest.main()
