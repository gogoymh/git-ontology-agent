"""A k1 supplement no claim was read from is quoted as noted; the reply never says it was applied."""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.llm import Offline
from goa.respond import Responder


def say(lang, **facts):
    return Responder(Offline(), lang).template({"kind": "supplement", **facts})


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


if __name__ == "__main__":
    unittest.main()
