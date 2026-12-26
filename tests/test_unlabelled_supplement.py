"""A k1 supplement no claim was read from is quoted as noted; the reply never says it was applied,
and the final answer says it was not."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.respond import Responder
from tests.test_city_question import KO_SAMPLE, SAMPLE


EN = ("Plan my Busan business trip next week", "keep it quiet", "yes, apply it")
KO = ("다음 주 부산 출장 일정 짜줘", "조용한 곳으로", "응 반영해줘")


def say(lang, **facts):
    return Responder(Offline(), lang).template({"kind": "supplement", **facts})


def final(lang, **facts):
    return Responder(Offline(), lang).template({"kind": "final", **facts})


class Wording(unittest.TestCase):
    def test_english_quotes_the_request(self):
        self.assertEqual(say("en", noted=["keep it quiet"]), "Noted “keep it quiet”.")
        self.assertEqual(say("en", decided=[("KTX", "Tue 08:00")], noted=["keep it quiet"], working_on=["hotel"]),
                         "KTX is set: Tue 08:00. Noted “keep it quiet”. Still working on the hotel.")

    def test_korean_quotes_the_request(self):
        ko = say("ko", noted=["조용한 곳으로"])
        self.assertEqual(ko, "말씀하신 ‘조용한 곳으로’ 요청은 메모해 두었습니다.")
        self.assertNotIn("반영", ko)
        self.assertEqual(say("ko", decided=[("KTX", "화 08:00")], noted=["조용한 곳으로"], working_on=["숙소"]),
                         "KTX는 화 08:00로 정했습니다. 말씀하신 ‘조용한 곳으로’ 요청은 메모해 두었습니다. "
                         "지금 숙소를 진행하는 중입니다.")

    def test_only_the_labelled_condition_is_applied(self):
        new, noted = [("quota", "20")], ["keep it quiet"]
        self.assertEqual(say("en", new=new, noted=noted, redoing=["beta"]),
                         "Applying the quota of 20 you mentioned, I'm redoing the beta. Noted “keep it quiet”.")
        self.assertEqual(say("en", new=new, noted=noted), "Noted the quota of 20. Noted “keep it quiet”.")
        self.assertEqual(say("ko", new=[("예산", "50만원")], noted=["조용한 곳으로"], redoing=["숙소 후보"]),
                         "말씀하신 예산 50만원 조건을 반영해 숙소 후보를 다시 고르는 중입니다. "
                         "말씀하신 ‘조용한 곳으로’ 요청은 메모해 두었습니다.")

    def test_final_says_what_was_not_applied(self):
        plan = [("KTX", "Tue 08:00"), ("hotel", "Hotel C")]
        self.assertEqual(final("en", plan=plan, noted=["keep it quiet"]),
                         "Here is the result: Tue 08:00 → Hotel C. I noted “keep it quiet” but could not apply it.")
        self.assertEqual(final("en", plan=plan, noted=[]), "Here is the result: Tue 08:00 → Hotel C.")
        self.assertEqual(final("ko", plan=[("KTX", "화 08:00")], is_plan=True, noted=["조용한 곳으로"]),
                         "일정입니다. 화 08:00. 말씀하신 ‘조용한 곳으로’ 요청은 메모만 해 두었고 반영하지 못했습니다.")

    def test_final_lookup_and_several_notes(self):
        self.assertEqual(final("en", lookup=True, plan=[("meeting", "3 pm")], noted=["keep it quiet", "no stairs"]),
                         "Here is what I found: meeting 3 pm. "
                         "I noted “keep it quiet” and “no stairs” but could not apply them.")
        self.assertEqual(final("ko", lookup=True, plan=[("회의", "오후 3시")], noted=["조용한 곳으로"]),
                         "확인했습니다. 회의는 오후 3시입니다. "
                         "말씀하신 ‘조용한 곳으로’ 요청은 메모만 해 두었고 반영하지 못했습니다.")

    def test_final_asks_about_a_conflict_last(self):
        self.assertEqual(final("en", plan=[("hotel", "Hotel C")], noted=["keep it quiet"],
                               provenance=[("budget", "₩500,000", "2nd", "added")],
                               conflicts=[("city", "Busan", "Daegu")]),
                         "Here is the result: Hotel C. The budget (₩500,000) came from your 2nd request. "
                         "I noted “keep it quiet” but could not apply it. "
                         "Your requests disagree on the city: Busan or Daegu?")


class EndToEnd(unittest.TestCase):
    """The trip skill reads no claim from the follow-up; the user then says to apply it to the open plan."""

    def reply(self, lang, first, again, yes):
        tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        agent = Agent(tmp, lang=lang)
        agent.submit(first)
        for _ in range(2):
            agent.tick()
        [ask] = agent.submit(again)
        self.assertEqual(ask.kind, "interim")                 # too unsure to guess: it asks first
        seen, write = [], agent.responder.write
        agent.responder.write = lambda facts: seen.append(facts) or write(facts)
        [got] = agent.submit(yes)
        self.assertEqual((got.kind, got.relation), ("interim", "k1"))
        self.assertEqual((seen[-1]["new"], seen[-1]["noted"]), ([], [again]))   # nothing was read from the request
        for broken in ("  ", "the  of", "Noted the", "Applying", "반영"):
            self.assertNotIn(broken, got.text)
        return got.text

    def test_english_reply(self):
        self.assertEqual(self.reply("en", "Plan my Busan business trip next week", "keep it quiet", "yes, apply it"),
                         "KTX is set: Tue 08:00 KTX (Seoul→Busan). Noted “keep it quiet”. "
                         "Still working on the hotel and total.")

    def test_korean_reply(self):
        self.assertEqual(self.reply("ko", "다음 주 부산 출장 일정 짜줘", "조용한 곳으로", "응 반영해줘"),
                         "KTX는 화 08:00 KTX(서울→부산)로 정했습니다. 말씀하신 ‘조용한 곳으로’ 요청은 메모해 두었습니다. "
                         "지금 숙소, 합계를 진행하는 중입니다.")


class FinalAnswer(unittest.TestCase):
    """The final answer does not pass over the noted request: it quotes it and says it was not applied."""

    def start(self, lang, first):
        self.tmp = tempfile.mkdtemp(prefix="goa-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        agent = Agent(self.tmp, lang=lang)
        agent.submit(first)
        for _ in range(2):
            agent.tick()
        return agent

    def noted(self, lang, first, again, yes):
        """An agent that noted `again` on the open plan: no claim was read from it."""
        agent = self.start(lang, first)
        agent.submit(again)                                    # too unsure to guess: it asks first
        [got] = agent.submit(yes)
        self.assertEqual((got.kind, got.relation), ("interim", "k1"))
        return agent

    def finish(self, agent):
        """Runs the open work to the end; returns the final answer and the facts it was written from."""
        seen, write = [], agent.responder.write
        agent.responder.write = lambda facts: seen.append(facts) or write(facts)
        got = agent.run()[-1]
        self.assertEqual(got.kind, "final")
        return got.text, seen[-1]

    def test_english_final(self):
        text, facts = self.finish(self.noted("en", *EN))
        self.assertEqual(facts["noted"], ["keep it quiet"])
        self.assertEqual(text, "Here is your plan: Tue 08:00 KTX (Seoul→Busan) → Hotel C (2 nights, ₩420,000) → "
                               "total ₩700,000. I noted “keep it quiet” but could not apply it." + SAMPLE)

    def test_korean_final(self):
        text, facts = self.finish(self.noted("ko", *KO))
        self.assertEqual(facts["noted"], ["조용한 곳으로"])
        self.assertEqual(text, "일정입니다. 화 08:00 KTX(서울→부산) → 숙소 C(2박 42만원) → 합계 70만원. "
                               "말씀하신 ‘조용한 곳으로’ 요청은 메모만 해 두었고 반영하지 못했습니다." + KO_SAMPLE)

    def test_noted_survives_restart(self):
        self.noted("en", *EN)
        again = Agent(self.tmp, lang="en")                     # a new process: only git is left
        self.assertTrue(again.repo.read_state("req/1").get("req.2").noted)
        text, facts = self.finish(again)
        self.assertEqual(facts["noted"], ["keep it quiet"])
        self.assertIn("I noted “keep it quiet” but could not apply it.", text)
        line = [l for l in again.repo.git("show", "main:state.yaml").splitlines() if '"id": "req.2"' in l]
        self.assertEqual(len(line), 1)
        self.assertIn('"noted": true', line[0])                # the merge kept it on main

    def test_applied_supplement_is_not_noted(self):
        agent = self.start("en", EN[0])
        for said in ("Keep it within ₩500,000", "Keep it within ₩500,000"):   # applied, then said again
            [got] = agent.submit(said)
            self.assertEqual((got.kind, got.relation), ("interim", "k1"))
        self.assertIn("already", got.text)                     # the second one changed nothing
        text, facts = self.finish(agent)
        self.assertEqual(facts["noted"], [])
        self.assertNotIn("could not apply", text)
        self.assertNotIn("noted", agent.repo.git("show", "main:state.yaml"))


if __name__ == "__main__":
    unittest.main()
