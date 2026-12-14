"""Which value a reply picks when main holds a conflict: Korean and English replies in tables.

A reply may name a value by a mark inside it ("숙소 B", "Hotel C"), by a "쪽/걸로" phrase or a number
for its place in the question ("뒤쪽이요", "2번으로", "option 2"), or by turning the other one down.
A message that only happens to hold a letter or a number ("book a room", "2박으로 바꿔줘") is no pick.

    python3 -m unittest tests.test_pick_replies -q
"""
import shutil
import tempfile
import unittest

from goa import Agent
from goa.decision import LocalDecision, picked
from goa.ontology import CONFIRMED, CONFLICT, DECISION, INVALID, Claim, State
from tests.test_conflict_choice import KO_BUSAN, KO_DAEGU, Apart, HotelSkill

HOTEL_KO = ("숙소 B(2박 16만원)", "숙소 C(2박 42만원)")
HOTEL_EN = ("Hotel B (2 nights, ₩160,000)", "Hotel C (2 nights, ₩420,000)")
CITY_KO, CITY_EN = ("부산", "대구"), ("Busan", "Daegu")
NUMBERED = ("숙소 1", "숙소 2")
PLANS = ("Plan A", "Plan B")
WORKTREE_CONFLICT = ("keep current workspace", "apply branch goa/req/2")


def _judged(text, values):
    """The local decision model's pick, as 0 (neither), 1 (first) or 2 (second)."""
    q = {"pick1": {"type": "choice", "instructions": "x", "criteria": {"k1": "neither", "k2": "a", "k3": "b"}}}
    out = LocalDecision()._decide({"new": text, "values": {"pick1": list(values)}}, q)
    return ["k1", "k2", "k3"].index(out["pick1"]["choice"])


class Table(unittest.TestCase):
    ROWS = ()

    def test_table(self):
        for text, values, want in self.ROWS:
            with self.subTest(reply=text, values=values):
                self.assertEqual(picked(text, *values), want)
                self.assertEqual(_judged(text, values), want)


class Marks(Table):
    ROWS = (
        ("B로 가자", HOTEL_KO, 1), ("B", HOTEL_KO, 1), ("B요", HOTEL_KO, 1), ("C로 해주세요", HOTEL_KO, 2),
        ("B 쪽이요", HOTEL_KO, 1), ("C쪽으로 할게요", HOTEL_KO, 2), ("B 걸로 할게요", HOTEL_KO, 1),
        ("C걸로요", HOTEL_KO, 2), ("B가 좋겠어요", HOTEL_KO, 1), ("C 말고 B", HOTEL_KO, 1),
        ("B는 빼고", HOTEL_KO, 2), ("C보다 B가 낫겠어요", HOTEL_KO, 1), ("B안으로 하죠", HOTEL_KO, 1),
        ("B 거 말고", HOTEL_KO, 2), ("숙소B로 할게요", HOTEL_KO, 1), ("숙소 C로", HOTEL_KO, 2),
        ("2번으로 할게요", NUMBERED, 2), ("1번이요", NUMBERED, 1), ("1로 할게요", NUMBERED, 1),
        ("B", HOTEL_EN, 1), ("b please", HOTEL_EN, 1), ("C, please", HOTEL_EN, 2), ("go with B", HOTEL_EN, 1),
        ("Let's go with C.", HOTEL_EN, 2), ("I'll take B", HOTEL_EN, 1), ("B works", HOTEL_EN, 1),
        ("C is fine", HOTEL_EN, 2), ("not C", HOTEL_EN, 1), ("B instead of C", HOTEL_EN, 1),
        ("B over C", HOTEL_EN, 1), ("B is better than C", HOTEL_EN, 1), ("hotel c", HOTEL_EN, 2),
        ("B it is", HOTEL_EN, 1), ("Plan B. Also book a room", PLANS, 2),
    )


class Places(Table):
    ROWS = (
        ("뒤쪽이요", CITY_KO, 2), ("앞쪽으로 할게요", CITY_KO, 1), ("앞 걸로", CITY_KO, 1), ("뒤에 거로 해줘", CITY_KO, 2),
        ("두 번째 숙소로", HOTEL_KO, 2), ("첫 번째 걸로", CITY_KO, 1), ("후자요", CITY_KO, 2),
        ("2번으로 할게요", CITY_KO, 2), ("1번", CITY_KO, 1), ("2번이 좋아요", CITY_KO, 2), ("1번 말고", CITY_KO, 2),
        ("첫 번째 말고", CITY_KO, 2), ("나중에 말한 걸로", CITY_KO, 2), ("처음 거로", CITY_KO, 1),
        ("마지막 걸로", CITY_KO, 2), ("먼저 말한 쪽으로", CITY_KO, 1), ("앞 거 말고", CITY_KO, 2), ("2번", HOTEL_KO, 2),
        ("대구 쪽이요", CITY_KO, 2), ("부산보다 대구가 낫겠어요", CITY_KO, 2),
        ("the second one", CITY_EN, 2), ("the former", CITY_EN, 1), ("option 2", CITY_EN, 2), ("#1", CITY_EN, 1),
        ("2", CITY_EN, 2), ("the 2nd one please", CITY_EN, 2), ("not the first one", CITY_EN, 2), ("1st", CITY_EN, 1),
        ("the last one", CITY_EN, 2), ("Daegu over Busan", CITY_EN, 2),
    )


class BilingualPicks(Table):
    ROWS = (
        ("대구로 해줘", CITY_EN, 2), ("부산 쪽이요", CITY_EN, 1), ("부산 말고", CITY_EN, 2),
        ("대구 말고", CITY_EN, 1), ("Busan보다 대구가 낫겠어요", CITY_EN, 2),
        ("Daegu please", CITY_KO, 2), ("Busan 말고", CITY_KO, 2), ("not Busan", CITY_KO, 2),
        ("Busan over Daegu", CITY_KO, 1), ("Daegu works", CITY_KO, 2),
        # Shared alias group ("출장"/"trip") does not cross-match; unique city alias resolves it
        ("Busan trip", ("부산 출장", "대구 출장"), 1), ("Daegu trip", ("부산 출장", "대구 출장"), 2),
        # Worktree conflict choices in Korean and English
        ("현재 작업 폴더 유지", WORKTREE_CONFLICT, 1), ("현재 유지", WORKTREE_CONFLICT, 1),
        ("기존 작업폴더 그대로", WORKTREE_CONFLICT, 1), ("keep current workspace", WORKTREE_CONFLICT, 1),
        ("keep it", WORKTREE_CONFLICT, 1),
        ("goa/req/2 브랜치 적용", WORKTREE_CONFLICT, 2), ("apply branch goa/req/2", WORKTREE_CONFLICT, 2),
        ("브랜치 반영해줘", WORKTREE_CONFLICT, 2), ("2번으로", WORKTREE_CONFLICT, 2),
        ("1번", WORKTREE_CONFLICT, 1),
    )


class NotAPick(Table):
    ROWS = (
        ("book a room near the station", PLANS, 0), ("I need a taxi at 9 a.m.", PLANS, 0),
        ("pick a hotel near the beach", PLANS, 0), ("book a table for 2", CITY_EN, 0),
        ("meeting at 2:30", ("Hotel 1", "Hotel 2"), 0),
        ("2박으로 바꿔줘", NUMBERED, 0), ("2번 출구 근처로 잡아줘", CITY_KO, 0), ("성인 2명으로 예약해줘", CITY_KO, 0),
        ("내일 2시에 회의 잡아줘", NUMBERED, 0), ("먼저 거래처 미팅부터 잡아줘", CITY_KO, 0),
        ("호텔 앞 거리 맛집 찾아줘", CITY_KO, 0), ("B랑 C 둘 다 별로예요", HOTEL_KO, 0), ("부산이랑 대구 둘 다", CITY_KO, 0),
        ("1.5배 넓은 방으로", NUMBERED, 0), ("B는 얼마예요?", HOTEL_KO, 0), ("2번 갈아타는 걸로 바꿔줘", CITY_KO, 0),
        ("종로 2가 근처로", NUMBERED, 0), ("2가지 다 보여줘", NUMBERED, 0),
        ("Busan이랑 대구 둘 다", CITY_EN, 0), ("Busan이랑 대구 둘 다", CITY_KO, 0),
        ("Busan 말고 대구도 말고", CITY_KO, 0), ("trip", ("부산 출장", "대구 출장"), 0),
    )


class Settles(unittest.TestCase):
    """A short reply settles the conflict main holds end to end."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="goa-pick-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _cities(self):
        shutil.rmtree(self.dir, True)
        a = Agent(self.dir, llm="offline", lang="ko", decision=Apart())
        for text in (KO_BUSAN, KO_DAEGU):
            a.submit(text)
        a.run()
        self.assertEqual(a.repo.read_state("main").get("trip.city").status, CONFLICT)
        return a

    def _settled(self, a, cid, value):
        main = a.repo.read_state("main")
        self.assertEqual((main.get(cid).value, main.get(cid).status), (value, CONFIRMED))
        self.assertEqual([c.id for c in main if c.status in (CONFLICT, INVALID)], [])
        self.assertEqual(a.open_tasks(), [])
        return main

    def test_korean_city_replies(self):
        for reply in ("대구 쪽이요", "2번으로 할게요", "뒤쪽이요", "Daegu please", "Busan 말고"):
            with self.subTest(reply=reply):
                a = self._cities()
                [ack] = a.submit(reply)
                self.assertIn("출장지는 대구로 정했습니다.", ack.text)
                done = a.run()[-1]
                self.assertIn("숙소 B(2박 16만원)", done.text)
                self._settled(a, "trip.city", "대구")

    def test_a_mark_settles_the_hotel_and_redoes_only_the_total(self):
        a = Agent(self.dir, lang="en", decision=Apart(), skills=[HotelSkill("en")])
        a.repo.commit_state("main", State([
            Claim("req.1", "Request", "pick a hotel", "req.1", label="hotel", at=1),
            Claim("req.2", "Request", "pick another hotel", "req.2", label="hotel", at=2),
            Claim("plan.hotel", DECISION, "Hotel C", "req.2", status=CONFLICT, label="hotel", at=3,
                  alternatives=["Hotel B", "Hotel C"]),
            Claim("plan.total", DECISION, "total 300", "req.2", status=CONFLICT, depends_on=["plan.hotel"],
                  label="total", at=4, alternatives=["total 100", "total 300"]),
        ]), "test: two hotels clash", {})
        a = Agent(self.dir, lang="en", decision=Apart(), skills=[HotelSkill("en")])
        [ack] = a.submit("B로 가자")
        self.assertIn("Going with Hotel B for the hotel.", ack.text)
        done = a.run()[-1]
        main = self._settled(a, "plan.hotel", "Hotel B")
        self.assertEqual(main.get("plan.total").value, "total 100")


if __name__ == "__main__":
    unittest.main()
