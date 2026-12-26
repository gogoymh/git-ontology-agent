"""The same thing said another way does the same (goa.frames), over every built-in spec."""
import re
import time
import unittest
from unittest import mock

from goa import frames
from tests.spec_talk import SPECS, Talk, near, request, skill
from tests.test_with_model import Case, Script

# the plain sentence comes first; {l} the input, {v} its new value, {w} the value it has
CHANGE = {"ko": ("{l}을 {v}로 바꿔줘", "{l} {v}로 다시 계산해주실래요?", "앗 {l} 잘못 적었네. {v}이야", "{l}은 {w}가 아니라 {v}야", "거래처에서 {l}을 {v}로 해달래", "{l}: {v}", "{l}은 이제 {v}야", "{v}로 {l} 수정 부탁드려요", "아 맞다 {l} {v}였지"),
          "en": ("change the {l} to {v}", "could you please set the {l} to {v}?", "whoops, I got the {l} wrong, it's {v}", "the {l} should be {v}, not {w}", "redo it with the {l} at {v}", "{l} -> {v}", "I'd like the {l} to be {v}", "use {v} for the {l}")}
WHAT_IF = {"ko": ("{l} {v} 기준으로는 {r} 얼마야?", "{l}이 {v}이라고 치면 {r}은?"), "en": ("Suppose the {l} is {v}, what is the {r}?", "What would the {r} be with a {l} of {v}?")}
ALONG = {"ko": "{l}에 따라 {r}이 어떻게 달라져?", "en": "How does the {r} vary with the {l}?"}
MINE = {"ko": "내가 말한 조건이랑 기본값 나눠줘", "en": "Which values are defaults?"}


def bare(label):
    return re.sub(r"\s*\([^)]*\)", "", label)


class EverySpec:
    """Each spec takes a few of the wordings, another few than its neighbours, so all of them are met."""

    def of(self, turn, name, lang):
        s, base = skill(name, lang), Talk(self, request(name, lang), lang=lang).packed()
        held = base.values()
        items = [i for i in s.inputs if i["parse"] == "number" and isinstance(held.get(i["id"]), (int, float)) and "@" not in i["id"]]
        item = items[turn % len(items)]
        now, new = held[item["id"]], near(held[item["id"]], item)
        said = {"l": bare(s.label(item["id"])), "v": f"{new:,}", "w": f"{now:,}"}
        ends = [c for c in s.produces if isinstance(held.get(c), (int, float)) and c in base.agent.repo.read_state("main").dependents([item["id"]])]
        return base, held, said, s, ends

    def check(self, lang):
        for turn, name in enumerate(sorted(n for n in SPECS if any(i["parse"] == "number" for i in SPECS[n]["inputs"]))):
            base, held, said, s, ends = self.of(turn, name, lang)
            ways = CHANGE[lang]
            plain = base.again(self)
            plain.say(ways[0].format(**said))
            wanted = plain.values()
            with self.subTest(spec=name, lang=lang):
                self.assertNotEqual(wanted, held)
            talk = base.again(self)   # questions, one after the other: none of them stores anything
            questions = [(MINE[lang], said["l"])]
            if ends:
                r = ends[turn % len(ends)]
                name_r = bare(s.label(r))
                questions += [(WHAT_IF[lang][turn % 2].format(r=name_r, **said), f"{wanted[r]:,}" if isinstance(wanted[r], int) else ""),
                              (ALONG[lang].format(r=name_r, **said), "\n- ")]
            for question, expected in questions:
                with self.subTest(spec=name, asked=question):
                    self.assertIn(expected, talk.say(question))
                    self.assertEqual(talk.values(), held)
            way = ways[1 + turn % (len(ways) - 1)].format(**said)   # then the correction, in the same conversation
            with self.subTest(spec=name, said=way):
                talk.say(way)
                self.assertEqual(talk.values(), wanted)


class Korean(EverySpec, unittest.TestCase):   # English is in test_ways_of_saying_in_english
    def test_korean(self):
        self.check("ko")


class NotStored(unittest.TestCase):
    def test_what_is_no_correction_leaves_the_value(self):
        ko = Talk(self, "단가 10만원 수량 20개 견적서 만들어줘").packed()
        en = Talk(self, "Quote for 20 units at 100,000 won each", lang="en").packed()
        for base, said in [(ko, x) for x in ("수량 30개로 바꿀 필요 없어", "수량 30개로 바꿀 필요 있어?", "수량이 30개로 잘못 들어갔어", "수량을 30개로 바꾸지 마", "친구는 수량이 30개래", "수량 30개로 할까 말까 고민이야")] + [
                (en, x) for x in ("There's no need to change the quantity to 30", "Is the quantity 30?", "Don't set the quantity to 30")]:
            with self.subTest(said=said):
                talk = base.again(self)
                before = talk.values()
                talk.say(said)
                self.assertEqual({k: talk.values().get(k) for k in before}, before)

    def test_a_result_is_told_by_the_name_it_was_asked_by(self):
        talk = Talk(self, "단가 10만원 수량 20개 견적서 만들어줘")
        self.assertIn("합계 금액은 3,300,000", talk.say("수량이 30개라면 합계는 얼마야?"))
        self.assertIn("세액은 300,000", talk.say("수량이 30개라면 세액은 얼마야?"))
        self.assertIn("수량이 30이면", talk.say("합계가 330만원 나오게 하려면 수량을 몇 개로 해야 돼?"))

    def test_defaults_are_told_apart_from_what_was_said(self):
        talk = Talk(self, "단가 10만원 수량 20개 견적서 만들어줘", "부가세율 5%로 바꿔줘")
        said, usual = talk.say("어떤 조건으로 계산한 거야?").split("\n")[:2]
        self.assertIn("부가세율 5%(두 번째 요청)", said)
        self.assertIn("할인율", usual)
        self.assertNotIn("부가세율", usual)

    def test_a_name_two_works_share_is_not_guessed(self):
        talk = Talk(self, request("severance"), request("payroll"))
        before = talk.values()
        shared = {bare(skill("severance").label(i["id"])) for i in SPECS["severance"]["inputs"]} & {bare(skill("payroll").label(i["id"])) for i in SPECS["payroll"]["inputs"]}
        for label in shared:
            talk.say(f"{label} 300만원으로 다시 계산해줄래?")
            self.assertEqual(talk.values(), before)


class Machinery(unittest.TestCase):
    def test_a_long_message_costs_little(self):
        talk = Talk(self, "단가 10만원 수량 20개 견적서 만들어줘")
        with mock.patch.object(frames, "MAX_CHARS", 10 ** 6):   # the patterns themselves, not the limit in front of them
            for piece in ("수량 ", "수량 30 ", "수량이 30일 때 ", "다시 수량 ", "수량 30이랑 ", "set the quantity to ", "please can you ", "- "):
                t = time.process_time()
                for said in (piece * (4000 // len(piece)), "수량 " + piece * (4000 // len(piece))):
                    m = frames._read(talk.agent, said)
                    if m is not None:
                        frames._change(m), frames.frame(m)
                self.assertLess(time.process_time() - t, 3, piece)

    def test_why_reads_the_last_commits_only(self):
        talk = Talk(self, "단가 10만원 수량 20개 견적서 만들어줘")
        for i in range(12):
            talk.say(f"수량 {30 + i}개로 바꿔줘")
        repo = talk.agent.repo
        with mock.patch.object(repo, "read_state", wraps=repo.read_state) as read:
            from goa import inquiry
            job = talk.agent._jobs()[0]
            told = inquiry._why_moved("수량 왜 바뀌었어?", job, inquiry._Words("ko"), repo)
        self.assertIn("40에서 41", told)
        self.assertLess(read.call_count, 5)


class WithAModel(Case):
    def test_goa_reads_them_too(self):
        llm = Script()
        a = self.agent(llm)
        self.say(a, "견적서: 수량 20개, 단가 10만원")
        self.assertIn("3,300,000", self.say(a, "수량 30 기준으로는 합계 금액이 얼마야?"))
        self.assertEqual(self.held(a)["invoice.qty"].value, 20)
        self.say(a, "수량 잘못 말했네. 30이야")
        self.assertEqual(self.held(a)["invoice.qty"].value, 30)
        self.assertEqual(llm.calls, [])


del Case   # imported to build on, not to be run here

if __name__ == "__main__":
    unittest.main()
