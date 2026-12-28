"""A trip that is planned already, or two of them: what it costs and when it leaves, and another budget, hotel or stay.

    총 얼마야? / 기차 몇 시야? / 왜 숙소 C야? / 대구로 바꾸면 얼마야?      answered from what is settled, nothing changes
    예산 빼줘 / 숙소 B로 바꿔줘 / 하루 더 묵을래                          one correction, and only what leans on it is redone
    대구 출장도 짜줘                                                    a trip of its own beside the first (`trip.city@2`)

A message is a change of one trip: the one it names by its city or its request number, the only one there is, or else the
user is asked which. The amounts are the ones `TripSkill.costs` plans with, so an answer never differs from the plan."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Tuple

from . import arith, earlier, heard, i18n, inquiry, log, negation, notes, orders, settled, speech, tripmore
from .history import Correction
from .ontology import CONFIRMED, CONFLICT, FINDING, IN_PROGRESS, Claim, State
from .patterns import lazy
from .skills import CITIES, TripSkill, parse_money

if TYPE_CHECKING:
    from .agent import Agent, Answer, Task

_log = log.get("trips")

MAX_CHARS = 200
WHICH = "trip"      # the `Which` trailer of a question about which trip is meant


class Trip(NamedTuple):
    skill: Any              # the TripSkill that reads it under its ids
    n: int                  # the request that began it
    state: State            # where its values are, worked out to the end
    task: Optional["Task"]  # its open request; None for one on main
    city: str               # its key in CITIES


def trips(a: "Agent") -> List[Trip]:
    """Every trip there is, in the order asked for."""
    base = next((s for s in a.skills if type(s) is TripSkill), None)
    if base is None:
        return []
    out: Dict[int, Trip] = {}
    for t in a.open_tasks():
        if isinstance(t.skill, TripSkill):
            state = a.repo.read_state(t.branch)
            out.setdefault(t.skill.of or (t.n if _beside(state, t) else 0), _trip(t.skill, state, t, t.n))
    if not out and a._held("main")[1].get("plan.total") is None and not any(cid.startswith("plan.total@") for cid in a._held("main")[1].claims):
        return []
    main = a.repo.read_state("main")
    for c in main:
        head, _, n = c.id.partition("@")
        if head == "plan.total" and "#" not in c.id and (not n or n.isdigit()) and int(n or 0) not in out:
            skill = base.numbered(int(n)) if n else base
            out[int(n or 0)] = _trip(skill, main, None, int(n) if n else _began(main, skill))
    return sorted(out.values(), key=lambda t: t.n)


def _beside(state: State, task: "Task") -> bool:
    c = state.get(task.req)
    return c is not None and c.source_ref == earlier.BESIDE


def number(a: "Agent", task: "Task") -> None:
    """A trip asked for beside another keeps the plain ids on its own branch, where no other trip is. Before it goes to
    main its claims take the number of its request, in a commit of the branch, so the two never meet there."""
    if type(task.skill) is not TripSkill:
        return
    state = a.repo.read_state(task.branch)
    if not _beside(state, task):
        return
    skill = task.skill.numbered(task.n)
    a.repo.commit_state(task.branch, skill.taken(state), f"{task.req}: kept beside the other trip", {
        "Request": task.req, "Branch": task.branch, "Skill": skill.name})
    task.skill = skill
    _log.info("%s keeps its trip under @%d", task.branch, task.n)


def _began(state: State, skill: Any) -> int:
    nums = [notes.request_of(c.from_) for c in state if skill.names(c.id) and "#" not in c.id]
    return min(nums) if nums else 0


def _trip(skill: Any, state: State, task: Any, n: int) -> Trip:
    state = finished(skill, state)
    c = state.get(f"trip.city@{skill.of}" if skill.of else "trip.city")
    city = next((k for k, x in CITIES.items() if c is not None and c.value in (x["en"], x["ko"])), "busan")
    return Trip(skill, n, state, task, city)


def finished(skill: Any, state: State) -> State:
    """`state` with the work of `skill` done on it, in memory."""
    out = state.copy()
    for _ in range(12):
        got = skill._step(out, "probe", 0)
        if not got:
            return out
        for c in got:
            out.put(c)
    return out


# --- what a message says --------------------------------------------------------------------------------------------------
_TRIP = r"출장|여행|\b(?:business )?trips?\b|\btravel\b"
_ABOUT = lazy(rf"{_TRIP}|숙소|호텔|숙박|기차|열차|ktx|교통|예산|묵|박(?:으로|만|에|이|\s|$)|밤|어디서 ?자|\b(?:hotels?|trains?|fare|budget|nights?|stay)\b")
_TOTAL = lazy(r"얼마|합계|총액|총 ?비용|비용|\b(?:how much|total|cost)\b")
_TIME = lazy(r"(?:기차|열차|ktx|출발|버스).{0,8}(?:몇 ?시|언제|시간)|몇 ?시.{0,6}(?:기차|열차|ktx|출발)|\b(?:what time|when)\b.{0,24}\b(?:trains?|leave|depart\w*|ktx)\b|\btrain time\b")
_FARE = lazy(r"교통비|(?:기차|열차|ktx|버스)\s?(?:값|비|요금|비용|표)|(?:기차|열차|ktx)(?:는|은|가)?\s?얼마|\b(?:train|transport|ktx)\b.{0,12}\b(?:cost|fare|price|much)\b|\bhow much is the (?:train|ktx)\b")
_STAY_COST = lazy(r"(?:숙소|호텔|숙박)\s?(?:비|값|요금|비용|가격)|(?:숙소|호텔)(?:는|은|가)?\s?얼마|\bhotel\b.{0,12}\b(?:cost|price)\b|\bhow much is the hotel\b")
_EXTRAS = lazy(r"기타 ?비용|식비|그 ?외 ?비용|\b(?:extras?|other costs?)\b")
_WHY = lazy(r"왜|이유|\bwhy\b")
_WHERE = lazy(r"어디서\s?(?:자|묵|잠)|어디에서\s?(?:자|묵)|(?:숙소|호텔).{0,10}(?:어디|뭐|어느|무엇|어떤)|(?:어느|어떤|무슨)\s?(?:숙소|호텔)|\b(?:which|what) hotel\b|\bwhere\b.{0,14}\b(?:stay\w*|sleep\w*)\b")
_OTHERS = lazy(r"(?:다른|숙소) ?(?:후보|숙소|호텔|선택지)|\b(?:other|alternative) hotels?\b|\bhotel options\b")
_LEFT = lazy(r"남|여유|\b(?:left|remain\w*|spare)\b")
_LONG = lazy(r"(?:며칠|몇 ?(?:박|밤|일))|\bhow (?:long|many (?:nights?|days?))\b")
_RIGHT = lazy(r"맞(?:지|죠|아|나|습니까)|\b(?:right|correct)\b")
_IF = lazy(r"(?:면|다면|라면)(?=\s|[?？,]|$)|\b(?:if|what about|how about)\b")
_BUDGET = r"(?:예산|한도|budget|cap|limit)"
_NO_BUDGET = lazy(rf"{_BUDGET}\s?(?:은|는|을|를|도|제한은?|제한을?)?\s*(?:이제\s*|그냥\s*)?(?:빼|없애|지워|삭제|취소|제거|해제|풀어|상관\s?없|신경\s?(?:안|쓰지)|없는|없이|무시|필요\s?없)|\b(?:drop|remove|forget|ignore|lift|scrap|without|no|cancel|clear)\b.{{0,14}}\bbudget\b|\bbudget\b.{{0,20}}\b(?:does ?n['’]?t matter|is gone|is off|no longer)\b")
_BY = lazy(rf"{_BUDGET}.{{0,8}}?(?P<amount>\d[\d,.]*\s?(?:천|백|십)?만?\s?원?|[₩]?\d[\d,.]*k?)(?:을|를)?\s*(?:더|정도|만큼)?\s*(?P<how>늘려|올려|추가|줄여|낮춰|내려|깎|늘리|줄이)|\b(?P<how_en>raise|increase|lower|reduce|cut)\b.{{0,14}}\bbudget\b by [₩]?(?P<amount_en>\d[\d,.]*k?)")
_ALL_OF = lazy(r"합치|합쳐|합하|더하|둘 ?다|모두|전부|두 ?출장|\b(?:both|together|combined|altogether|two trips)\b")
_BESIDE = lazy(r"(?<=출장)도(?![가-힣])|(?<=여행)도(?![가-힣])|(?<=[가-힣])도\s?(?:출장|여행|가)|따로|별도로|하나\s?더|또\s|추가로|(?<=일정)도(?![가-힣])|\b(?:also|another|as well|too|separate(?:ly)?|second)\b")
_PLAN_IT = lazy(r"계획|준비|잡아|짜|만들|세워|부탁|\b(?:plan|book|arrange|make|schedule|need|organi[sz]e)\b")
_INSTEAD = lazy(r"바꿔|변경|말고|대신|\b(?:instead|change|switch)\b")
_GONE = lazy(r"삭제|지워|없애|취소|안 ?(?:가|해)|\b(?:delete|remove|cancel(?:l?ed)?|drop|scrap)\b")
_NOT_OURS = lazy(r"날씨|맛집|추천|예약|환불|지도|거리|\b(?:weather|restaurants?|recommend|refund\w*|book(?:ed|ing)?|map|far)\b")


# "합계가 왜 50만원에서 60만원으로 올랐어?" tells of a change there was not, "how much longer?" asks how far the work is
_ELSE_ASKED = lazy(r"(?:왜|이유).{0,40}에서\s.{0,30}(?:올랐|내렸|늘었|줄었|바뀌|변했)|에서\s.{0,20}까지.{0,12}(?:얼마나|몇)|얼마나\s?(?:걸|더|남았|오래)|\bwhy\b.{0,60}\bfrom\b.{0,40}\bto\b|\bhow much (?:longer|more time)\b")
_JUST_THAT = lazy(r"^\W*(?:방금|아까|마지막)\s?(?:한|말한|바꾼|넣은)?\s?(?:거|것|건|걸|말)(?:은|는|를|을)?\s*(?:취소|없던 ?걸로)[가-힣 ]*[.!]*$|^\W*cancel (?:that|the) last (?:one|change)\W*$")


def _meant(t: str, all_: List[Trip]) -> List[Trip]:
    """The trips a message names: by city, by "R2", or by which one it is."""
    m = re.search(r"\br ?(\d{1,4})\b", t)
    if m:
        return [x for x in all_ if x.n == int(m.group(1))]
    out = [x for x in all_ if any(w in t for w in CITIES[x.city]["names"])]
    if not out and len(all_) > 1:
        m = re.search(rf"(첫|두|세) ?번째 ?(?:출장|여행)|\b(first|second|third) trip\b", t)
        k = {"첫": 0, "두": 1, "세": 2, "first": 0, "second": 1, "third": 2}[m.group(1) or m.group(2)] if m else len(all_)
        out = all_[k:k + 1]
    return out


def _elsewhere(t: str, all_: List[Trip]) -> str:
    """A city the message names that no trip goes to."""
    return next((k for k, c in CITIES.items() if any(w in t for w in c["names"]) and all(k != x.city for x in all_)), "")


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """What a message about the trips there are gets; None when it is about something else."""
    if not a.n or a.pending or len(text) > MAX_CHARS or "\n" in text.strip() or a._side == "goa" or getattr(a._now, "within", False):
        return None
    all_ = trips(a)
    if not all_ or any(c.status == CONFLICT for x in all_ for c in x.state if x.skill.names(c.id)):
        return None   # a city two requests disagree on is settled by the reply that picks one
    waiting = notes.last(a)
    if waiting.get("Which") == WHICH and len(text) < 30:
        got = _named_now(a, text, waiting.get("About", ""), all_)
        if got is not None:
            return got
    t = " ".join(text.lower().split())
    if not _NO_BUDGET.search(t) and (negation.read(text).kind or orders.called_off(text)[1] or heard.without(text)[1]):
        return None   # "대구로 바꾸지 마", "바꾸려다 말았어": what forbids or takes back changes nothing
    if _NOT_OURS.search(t) or _ELSE_ASKED.search(t) or re.match(r"^[^\d,.?!]{1,20}:(?!\d)", t):
        return None
    others = [s for s in settled.owners(a.skills, text) if not isinstance(s, TripSkill)]
    works = [j for j in a._jobs() if not isinstance(j.skill, TripSkill)]
    named = _meant(t, all_)
    got = tripmore.answer(a, text, t, named, all_)
    if got is not None:
        return got
    if _JUST_THAT.match(t) and not a.open_tasks():   # nothing is open to be stopped: the last change is what goes
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        return a._undo(text, a.n)
    if speech.undecided(t).kind in (speech.CALLED_OFF, speech.MISTAKEN, speech.MAYBE) and (named or all_[0].skill._city(t) or not works and not others) and _change(a, (named or all_)[0], text) is not None:
        say = inquiry._Words(a.lang)
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        return notes.tell(a, text, a.n, "trip", say("정해진 변경이 아니라서 일정은 그대로 두었습니다. 바꾸려면 ‘대구로 바꿔줘’처럼 말씀해 주세요.", "That is no decided change, so the trip stays as it is. To change it, say it like “change it to Daegu”."))
    from . import together
    what = _PRICED.search(t)
    if what and len(together.parts(text)) < 2 and not all_[0].skill._city(t) and not re.search(rf"{_TRIP}|{_TRIP_MONEY}", what.group(1) or what.group(2)):
        return None   # the price of something no trip has: "환율 얼마야?"
    if not named and not (_THAT_CITY.match(t) and all_[0].skill._city(t)) and not (_ABOUT.search(t) if works or others else _ABOUT.search(t) or _TOTAL.search(t) or _SHOWN.match(t) or parse_money(t) or not speech.asks(t) and _only_party(all_[0], text)):
        return None
    if others and not named and not re.search(_TRIP, t) or works and not named and not _THAT_CITY.match(t) and not re.search(rf"{_TRIP}|숙소|호텔|기차|ktx|교통|묵|\d\s?박|밤|\b(?:hotel|train|nights?)\b", t):
        return None   # "예산" of an event, "합계" of a quote
    return _begun(a, text, t, all_) or _linked(a, text, t, named or all_) or _deleted(a, text, t, named, all_) or _read(a, text, t, named, all_) or _unclear(a, text, t, named, all_)


def _only_party(x: Trip, text: str) -> bool:
    """"2명이 갈 거야" with nothing but a trip there: who comes along is a condition of it, whenever it is said."""
    got = x.skill.interpret(text, "probe", x.state, 0)
    return bool(got) and all(c.id.partition("@")[0] == "constraint.party" for c in got)


def _unclear(a: "Agent", text: str, t: str, named: List[Trip], all_: List[Trip]) -> Optional[List["Answer"]]:
    """"대구 쪽으로", with trips to both cities: the name of one trip is no new destination for the other."""
    if len(all_) < 2 or not named or len(t) > 24 or re.search(r"\d|취소|그만|멈춰|중단|지워|삭제|계속|재개|\b(?:cancel|stop|drop|delete|go on|resume|continue)\b", t) or not all_[0].skill._city(t) \
            or re.search(r"어디|언제|몇|보여|알려|[?？]|\b(?:what|when|where|how)\b", t) or not _BARE_CITY.search(t):
        return None
    say = inquiry._Words(a.lang)
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    return notes.tell(a, text, a.n, "trip", say(f"{', '.join(_title(x) for x in named)}에서 무엇을 바꿀지 말씀해 주세요. 예: ‘{CITIES[named[0].city]['ko']} 예산 50만원’. 바꾼 것은 없습니다.",
                                               f"Tell me what to change of the {', '.join(_title(x) for x in named)}, like “{CITIES[named[0].city]['en']} budget 500,000 won”. Nothing was changed."))


_BARE_CITY = lazy(r"^\W*(?:음|어|아)?\W*[가-힣]{2,4}(?: ?(?:출장|여행))?(?:\s?[가-힣]{1,4}){0,2}\W*$|^\W*(?:the )?[a-z]+(?: trip| one)?\W*$", re.IGNORECASE)


def _begun(a: "Agent", text: str, t: str, all_: List[Trip]) -> Optional[List["Answer"]]:
    """"대구 출장도 짜줘": a trip of its own beside the ones there are."""
    if not _BESIDE.search(t) or not _PLAN_IT.search(t) or _INSTEAD.search(t) or not re.search(_TRIP, t) or speech.asks(t) and not all_[0].skill.owns(text):
        return None
    base = next(s for s in a.skills if type(s) is TripSkill)
    city = base._city(t)
    if city is None or any(x.city == city for x in all_) and not re.search(r"하나 ?더|따로|별도|\b(?:another|separate|second)\b", t):
        return None
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    a._now.decider = "local"   # the sentence itself says it: no model is asked
    _log.info("req.%d asks for another trip beside %d", a.n, len(all_))
    main = a.repo.read_state("main")   # a branch off a main that has a trip holds that one too
    held = any(base.names(c.id.partition("#")[0]) for c in main)
    return a._start(text, a.n, True, base.numbered(a.n) if held else base)[1]


def _deleted(a: "Agent", text: str, t: str, named: List[Trip], all_: List[Trip]) -> Optional[List["Answer"]]:
    """"부산 출장은 취소됐어. 지워줘", with another trip that stays."""
    if len(all_) < 2 or len(named) != 1 or not _GONE.search(t) or not re.search(_TRIP, t) or re.search(rf"{_BUDGET}|숙소|호텔|\bhotel\b|\d", t) or speech.asks(t):
        return None
    from . import removal
    x = named[0]
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    if x.task is not None:
        return a._apply("k4", 1.0, text, a.n, x.task)
    return removal._delete(a, text, a.n, a.repo.read_state("main"), [removal.Target(x.skill, x.skill, x.n, _title(x))], inquiry._Words(a.lang))


def _title(x: Trip) -> str:
    return x.skill.title_on("", x.state)


_THAT_CITY = lazy(r"^\W*(?:그럼|그러면|and|then)?\s*(?P<city>[가-힣]{2,4}?)(?:은|는|이라면|라면|이면|면)(?:\s*(?:어때|어떤데|얼마야))?\s*[?？]+\s*$|^\W*(?:and |then )?(?:what|how) about (?P<city_en>[a-z]+)\s*\??\s*$", re.IGNORECASE)


def _read(a: "Agent", text: str, t: str, named: List[Trip], all_: List[Trip]) -> Optional[List["Answer"]]:
    if inquiry.undo_asked(text) or re.search(r"취소해|취소할", t) and not re.search(_BUDGET, t):
        return None   # taking a change back is one path for every kind of work
    from . import together
    m = _THAT_CITY.match(t)
    city = all_[0].skill._city(t) if m else None
    if city is not None:   # "대구는?" after a question asks the same of that city, and moves no trip there
        there = [x for x in all_ if x.city == city]
        named, text = there, "총 얼마야?" if there else f"{m.group('city')}로 바꾸면 얼마야?"   # type: ignore[union-attr]
        if a.lang != "ko":
            text = "what is the total?" if there else f"how much would it be if it were {m.group('city_en') or m.group('city')}?"   # type: ignore[union-attr]
        t = text
        if not there and len(all_) > 1:
            named = all_[:1]
    asks, changes = [], []
    for p in together.parts(text):
        (asks if p.kind == together.ASK else changes).append(p.text)
    if speech.wavers(t):
        asks, changes = [text], []
    if asks and not changes and len(all_) == 1 and all_[0].task is not None:
        return _so_far(a, text, asks, all_[0])
    order = ", ".join(changes) if asks else text if changes else ""
    x = named[0] if len(named) == 1 else all_[0] if len(all_) == 1 else None
    say = inquiry._Words(a.lang)
    state, out = None, []   # type: Optional[State], List[Answer]
    if order:
        if x is None and (_change(a, all_[0], order) is not None):
            return _ask_which(a, text, named or all_)
        got = _change(a, x, order) if x is not None else None
        if got is None:
            return None
        if x.task is not None and not got.drop and not got.said and not asks:   # type: ignore[union-attr]
            if len(all_) == 1:
                return None   # the readers of open work take it
        state = _with(x, got)   # type: ignore[arg-type]
        if asks and not any(_asked(a, q, x._replace(state=state), all_, say) for q in asks):   # type: ignore[union-attr]
            return None
        out = _apply(a, x, got, text, state, say)   # type: ignore[arg-type]
    elif x is None and not named and not _ALL_OF.search(t) and not _TOTAL.search(t) and not _TIME.search(t) and not _WHERE.search(t):
        return None
    rows, ref = [], "main"
    for q in asks:
        among = [x._replace(state=state)] if state is not None and x is not None else [x] if x is not None else named or all_
        said = _together(q, among, say) if len(among) > 1 and _ALL_OF.search(q.lower()) else None
        if said is None:
            lines = [(y, _asked(a, q, y, all_, say)) for y in among]   # type: ignore[arg-type]
            if any(r is None for _, r in lines):
                return None if not out else out
            said = "\n".join((f"{_title(y)}: " if len(among) > 1 else "") + r for y, r in lines)   # type: ignore[operator]
        if among[0].task is not None:   # type: ignore[union-attr]
            ref = among[0].task.branch   # type: ignore[union-attr]
        rows.append(said)
    if not rows:
        return out or None
    if not out:
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
    return out + notes.tell(a, " ".join(asks) if out else text, a.n, "trip", "\n".join(rows), ref)


def _so_far(a: "Agent", text: str, asks: List[str], x: Trip) -> Optional[List["Answer"]]:
    """A question about a trip that is still being planned: what its branch holds as settled is said, and of the rest that it
    is being worked on. "How about Daegu?" proposes, and the readers of open work take it."""
    say, held = inquiry._Words(a.lang), a.repo.read_state(x.task.branch)   # type: ignore[union-attr]
    at = lambda cid: held.get(f"{cid}@{x.skill.of}" if x.skill.of else cid)  # noqa: E731
    there = lambda cid: at(cid) is not None and at(cid).status == CONFIRMED  # noqa: E731
    rows: List[str] = []
    for q in asks:
        t = q.lower()
        if _IF.search(t) or speech.wavers(t):
            return None
        need = "plan.hotel" if _WHY.search(t) and re.search(r"숙소|호텔|\bhotel\b", t) else next((cid for pat, cid in _NEEDS if pat.search(t)), None)
        if need is None:
            return None
        if not need or there(need):
            said = _asked(a, q, x._replace(state=finished(x.skill, held)), [x], say)
            if said is None:
                return None
            if need == "plan.hotel" and _WHERE.search(t) and not there("plan.total"):   # the total is worked out after the hotel
                said = say(f"{at(need).value}입니다. 합계는 아직 정하는 중입니다.", f"It is {at(need).value}. The total is still being worked out.")
            rows.append(said)
            continue
        label = x.skill.label(need)
        rows.append(say(f"{i18n.josa(label, '은/는')} 아직 정하는 중입니다.", f"The {label} is still being worked out."))
        known = [str(at(c).value) for c in ("plan.train", "plan.hotel") if c != need and there(c)]
        if known:
            rows.append(say(f"지금까지 정한 것은 {', '.join(known)}입니다.", f"Settled so far: {', '.join(known)}."))
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    _log.info("req.%d asks about a trip that is still being planned", a.n)
    return notes.tell(a, text, a.n, "trip", " ".join(dict.fromkeys(rows)), x.task.branch)   # type: ignore[union-attr]


# --- changes ----------------------------------------------------------------------------------------------------------------
_UNREAD = ("constraint.lodging", "constraint.meal", "constraint.party", "constraint.return")    # no step of the plan reads these


class Change(NamedTuple):
    claims: List[Claim]
    drop: List[str]         # ids of conditions that go
    said: str = ""          # why nothing is changed


def _change(a: "Agent", x: Trip, text: str) -> Optional[Change]:
    """What `text` changes of the trip; None when it changes nothing of a trip."""
    t, say = text.lower(), inquiry._Words(a.lang)
    budget = f"constraint.budget@{x.skill.of}" if x.skill.of else "constraint.budget"
    if _NO_BUDGET.search(t):
        if x.state.get(budget) is None:
            return Change([], [], say("이 출장에는 정해 둔 예산이 없습니다. 바꾼 것은 없습니다.", "This trip has no budget, so nothing was changed."))
        return Change([], [budget])
    m = _BY.search(t)
    if m and not re.search(r"(?:으로|로|까지)\s*(?:더\s*)?(?:늘|올|줄|낮|내)", t):
        now, by = x.skill.costs(x.state)["budget"], parse_money(f"{m.group('amount') or m.group('amount_en')} 원" if re.search(r"\d$", (m.group("amount") or m.group("amount_en")).strip()) else (m.group("amount") or m.group("amount_en")))
        if now is None or not by:
            return Change([], [], say("이 출장에는 정해 둔 예산이 없어 얼마로 바꿀지 알 수 없습니다. ‘예산 50만원’처럼 금액을 말씀해 주세요.", "This trip has no budget yet. Say the amount, like “budget 500,000 won”."))
        new = now + (by if re.match(r"늘|올|추가|raise|increase", m.group("how") or m.group("how_en")) else -by)
        if new <= 0:
            return Change([], [], say("그만큼 줄이면 예산이 남지 않습니다. 바꾼 것은 없습니다.", "That would leave no budget, so nothing was changed."))
        old = x.state.get(budget).clone()   # type: ignore[union-attr]
        old.value = i18n.money(new, x.skill.lang)
        return Change([old], [])
    if re.search(r"말고|\bnot\b", t) and not re.search(r"\d", t):
        return None
    claims = [c for c in x.skill.interpret(text, "probe", x.state, 0)]
    if x.skill.of or not re.search(rf"(?:으로|로)\s*(?:바꿔|변경|해|가)|\b(?:to|instead)\b", t):   # the city names the trip here, and is no new one
        claims = [c for c in claims if not c.id.startswith("trip.city") or c.value not in (CITIES[x.city]["ko"], CITIES[x.city]["en"])]
    return Change(claims, []) if claims else None


def _with(x: Trip, change: Change) -> State:
    """The trip as it would be with `change`, worked out to the end."""
    state = x.state.copy()
    state.correct_all([c.clone() for c in change.claims])
    for cid in change.drop:
        state.claims.pop(cid, None)
    state.invalidate(change.drop)
    return finished(x.skill, state)


def _apply(a: "Agent", x: Trip, change: Change, text: str, state: State, say: Any) -> List["Answer"]:
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    n, costs = a.n, x.skill.costs(state)
    if change.said:
        return notes.tell(a, text, n, "trip", change.said, x.task.branch if x.task else "main")
    ids = {c.id.partition("@")[0] for c in change.claims}
    if costs["hotel"] is not None and costs["budget"] and costs["total"] and costs["total"] > costs["budget"] and ids & {"constraint.hotel", "constraint.budget", "constraint.duration"}:
        a._notices.append(say(f"합계 {_money(x, costs['total'])}은 예산 {_money(x, costs['budget'])}보다 {_money(x, costs['total'] - costs['budget'])} 많습니다.",
                              f"The total of {_money(x, costs['total'])} is {_money(x, costs['total'] - costs['budget'])} over the budget of {_money(x, costs['budget'])}."))
    if costs["hotel"] is None and costs["bed"] and costs["budget"]:
        name, least = costs["cheapest"]
        a._notices.append(say(f"예산 {_money(x, costs['budget'])} 안에 드는 숙소가 없어 합계를 정하지 않습니다. 가장 싼 {x.skill._hotel_name(name)} 구성이 {_money(x, least)}입니다.",
                              f"No hotel fits the budget of {_money(x, costs['budget'])}, so there is no total. The cheapest plan, with {x.skill._hotel_name(name)}, is {_money(x, least)}."))
    if costs["train"] is None and "constraint.transport" in ids:
        ride = str(next(c.value for c in change.claims if c.id.startswith("constraint.transport")))
        a._notices.append(say(f"{ride} 요금과 시간표 자료가 없어 교통비를 뺀 금액만 알 수 있습니다.", f"I have no fares or timetable for the {ride}, so I can only tell the cost without it."))
    unread = [c for c in change.claims if c.id.partition("@")[0] in _UNREAD]
    if unread and len(unread) == len(change.claims) and x.task is None:   # it is kept, and never said to have changed the plan
        names = ", ".join(f"{c.label} ‘{c.value}’" if say.ko else f"{c.label} “{c.value}”" for c in unread)
        return notes.keep(a, text, n, "condition", say(f"{names} 조건을 적어 두었습니다. 견줘 볼 자료가 없어 일정에는 반영하지 못했고, 일정은 그대로입니다.",
                                                       f"I noted the condition: {names}. I have no data to check it against, so the plan stays as it is."), unread, snap=True)
    if x.task is not None:
        if change.drop:
            back = Correction("", x.task.branch, x.skill, [(cid, None) for cid in change.drop], [])
            return a._correct_open(x.task, [], text, n, {"Drops": ", ".join(change.drop)}, back)
        return a._apply("k2", 1.0, text, n, x.task, probed=[c.clone() for c in change.claims])
    back = Correction("", "main", x.skill, [(cid, None) for cid in change.drop], []) if change.drop else None   # type: ignore[assignment]
    if change.drop:
        a._notices.append(say("예산 조건을 뺐습니다.", "I took the budget out."))
    return a._correct_main(settled.Reading(x.skill, change.claims, []), text, n, bool(a.open_tasks()), back)


def _ask_which(a: "Agent", text: str, among: List[Trip]) -> List["Answer"]:
    say = inquiry._Words(a.lang)
    a.n += 1
    names = ", ".join(f"R{x.n} {_title(x)}" for x in among)
    _log.info("req.%d: which of %d trips is not said", a.n, len(among))
    return notes.tell(a, text, a.n, "which", say(f"어느 출장인가요? {names}. 아직 바꾼 것은 없습니다.", f"Which trip? {names}. Nothing is changed yet."), Which=WHICH, About=" ".join(text.split()))


def _named_now(a: "Agent", text: str, about: str, all_: List[Trip]) -> Optional[List["Answer"]]:
    """"부산이야" after the question which trip is meant: the message before it, about that one."""
    t = text.lower()
    named = _meant(t, all_)
    rest = re.sub(r"\br ?\d+\b|출장|여행|\btrip\b|(?:말)?(?:이야|이요|이에요|이지|예요|입니다|으로|야|요|로|지|쪽(?:이야|이요)?|꺼?(?:야|요)|거(?:야|요)?|말)(?!\w)|\b(?:the|one|for)\b|[^\w]", " ", re.sub("|".join(w for x in all_ for w in CITIES[x.city]["names"]), " ", t))
    if len(named) != 1 or rest.split() or not about:
        return None
    return _read(a, about, about.lower(), named, all_)


# --- another work that takes the total ----------------------------------------------------------------------------------------
_PUT = lazy(r"(?:에|에다|에다가)\s*(?:추가|넣|더해|포함|반영)|\b(?:add|put|include)\b.{0,60}\b(?:to|in|into)\b")


def source(a: "Agent", task: "Task") -> str:
    """The id the total of the trip `task` plans has once it is on main; "" when it plans none."""
    if not isinstance(task.skill, TripSkill):
        return ""
    cid = next(iter(task.skill.work))
    return cid if "@" in cid or not _beside(a.repo.read_state(task.branch), task) else f"{cid}@{task.n}"


def total(a: "Agent", main: State, cid: str) -> Optional[Claim]:
    """The total of a trip main holds, as the number other work can take over under `cid`."""
    of = cid.partition("@")[2]
    x = next((x for x in trips(a) if x.task is None and str(x.skill.of or "") == of), None)
    got = x.skill.costs(main)["total"] if x is not None else None
    return None if got is None else Claim(cid, FINDING, got, "", CONFIRMED, [f"plan.total@{of}" if of else "plan.total"], x.skill.label(cid))   # type: ignore[union-attr]


def _linked(a: "Agent", text: str, t: str, among: List[Trip]) -> Optional[List["Answer"]]:
    """"출장 합계를 지출에 넣어줘": the list gets an item that follows the total of the trip."""
    from . import links, listing, lists, workunits
    if not _PUT.search(t) or not re.search(_TRIP, t) or speech.asks(t):
        return None
    made = [j for j in a._jobs() if isinstance(j.skill, lists.ListSkill) and j.skill.takes_amounts and (j.skill.owns(t) or settled.named(t, [j.skill], j.state))]
    if len(made) != 1 or len(among) != 1:
        return None
    x, job, say = among[0], made[0], inquiry._Words(a.lang)
    total = x.skill.costs(x.state)["total"] if x.task is None else None
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    if total is None and x.task is None:
        return notes.tell(a, text, a.n, "link", say("출장 합계가 정해지지 않아 넣지 않았습니다.", "The trip has no total yet, so I added nothing."))
    source_, end = source(a, x.task) if x.task is not None else next(iter(x.skill.work)), f"plan.total@{x.skill.of}" if x.skill.of else "plan.total"
    if source_ in links.live(job.state).values():
        return notes.tell(a, text, a.n, "link", say(f"{_title(x)} 합계는 이미 목록에 있습니다.", f"The total of the {_title(x)} is in the list already."))
    name = _title(x).replace(" 일정", "").replace(" plan", "")
    k = listing.next_item(job)
    to, label = f"{job.skill.name}.a{k}", f"{name} {say('금액', 'amount')}"
    if links.transferred(job.skill, job.state, to, x.skill, x.state, source_, total if total is not None else 0) is None:
        return notes.tell(a, text, a.n, "link", workunits.refusal(say.ko))
    a._notices.append(say(f"{name} 금액은 이제 출장 합계를 따라갑니다.", f"The amount of the {name} now follows the trip total."))
    if x.task is not None:
        a._notices.append(say("일정이 정해지면 합계를 넣어서 계산합니다.", "I'll put it in as soon as the trip is planned."))
    given = [Claim(to, "Assumption", None, "", IN_PROGRESS, [source_], label)] if x.task is not None else [
        Claim(source_, FINDING, total, "", CONFIRMED, [end], x.skill.label(source_)), Claim(to, "Assumption", total, "", CONFIRMED, [source_], label)]
    return listing._commit(a, text, a.n, job, [*job.skill.items, (k, name)],
                           [*given,
                            Claim(links.link_id(to), "Constraint", f"{_title(x)} {say('합계', 'total')}", "", IN_PROGRESS if x.task else CONFIRMED, [], label + say(" 출처", " source"), source_ref=source_)])


# --- questions ----------------------------------------------------------------------------------------------------------------
def _money(x: Trip, v: int) -> str:
    return i18n.money(v, x.skill.lang)


def _together(q: str, among: List[Trip], say: Any) -> Optional[str]:
    """"두 출장 합치면 얼마야?"."""
    if not _TOTAL.search(q.lower()):
        return None
    from .across import MAX_RESULTS
    if len(among) > MAX_RESULTS:
        return say("한 번에 출장 결과 20개까지 합산할 수 있습니다.", "I can add up to 20 trip totals at a time.")
    if any(x.task is not None for x in among):
        return say("열린 출장의 합계가 정해지면 모두 더할 수 있습니다.", "I can add the trip totals once the open plans are finished.")
    rows = [(x, x.skill.costs(x.state)["total"]) for x in among]
    if any(v is None for _, v in rows):
        return None
    total, parts = _money(among[0], sum(v for _, v in rows)), " + ".join(f"{CITIES[x.city]['ko' if say.ko else 'en']} {_money(x, v)}" for x, v in rows)
    return say(f"두 출장을 합치면 {total}입니다. {parts}." if len(rows) == 2 else f"모두 합치면 {total}입니다. {parts}.", f"Together that is {total}: {parts}.")


def _total(x: Trip, state: State, say: Any) -> str:
    c = x.skill.costs(state)
    if c["total"] is None:
        none = state.get(f"hotel.candidates@{x.skill.of}" if x.skill.of else "hotel.candidates")
        first = f"{none.value}, " if c["hotel"] is None and none is not None and isinstance(none.value, str) else ""
        return first + x.skill._no_total(state) + say("입니다.", ".")
    h = c["hotel"]
    if h is None:   # no hotel is wanted
        return say(f"합계 {_money(x, c['total'])}입니다. KTX {_money(x, c['train'])}, 숙소 없음, 기타 비용 {_money(x, c['extras'])}입니다.", f"The total is {_money(x, c['total'])}: KTX {_money(x, c['train'])}, no hotel, extras {_money(x, c['extras'])}.")
    budget = "" if not c["budget"] else say(f" 예산 {_money(x, c['budget'])} {'안입니다' if c['total'] <= c['budget'] else '을 넘습니다'}.".replace(" 을 넘", "을 넘"), f" That is {'within' if c['total'] <= c['budget'] else 'over'} the budget of {_money(x, c['budget'])}.")
    return say(f"합계 {_money(x, c['total'])}입니다. KTX {_money(x, c['train'])}, {x.skill._hotel_name(h[0])} {c['nights']}박 {_money(x, h[1])}, 기타 비용 {_money(x, c['extras'])}입니다.{budget}",
               f"The total is {_money(x, c['total'])}: KTX {_money(x, c['train'])}, {x.skill._hotel_name(h[0])} for {c['nights']} night{'s' if c['nights'] > 1 else ''} {_money(x, h[1])}, extras {_money(x, c['extras'])}.{budget}")


_SHOWN = lazy(r"(?:일정|계획)(?:표|을|를|은|는)?\s*(?:좀\s*)?(?:다시\s*)?(?:보여|알려|말해|뭐|어때)|\b(?:show|see|give)\b.{0,20}\b(?:trip|plan|itinerary)\b", re.IGNORECASE)


# which claim an answer to each kind of question needs; "" is what the conditions say themselves
_NEEDS = ((_TIME, "plan.train"), (_FARE, "plan.train"), (_OTHERS, "hotel.candidates"), (_STAY_COST, "plan.hotel"), (_WHERE, "plan.hotel"), (_EXTRAS, ""), (_TOTAL, "plan.total"), (_LEFT, "plan.total"), (_SHOWN, "plan.total"), (_LONG, ""))


_CHIPS_IN = lazy(rf"(?P<who>[가-힣]{{1,8}})(?:이|가|에서)\s*(?P<n>{arith.AMOUNT})\s?원?(?:을|를|만|은)?\s*(?:지원|내|대|부담|보태|후원|주)[가-힣 ]{{0,6}}면(?=[\s,?？]|$)|\bif (?:my |the |a )?(?P<en>[a-z]{{2,14}}) (?:pays|gives|covers|chips in|pitches in|sponsors)(?: me| us)? [₩$]?(?P<n2>{arith.AMOUNT})", re.IGNORECASE)
_OWN = lazy(r"^(?:내|제|우리|나|저|예산|경비|돈|i|we)$")


_OTHERS_MONEY = lazy(rf"^\W*(?:만약\s*|혹시\s*)?([가-힣]{{2,8}}?)(?:이|가|은|는)?\s+(?:{arith.AMOUNT})\s?원?이?면")


_PRICED = lazy(r"([가-힣]{2,12}?)(?:은|는|이|가)?\s*얼마|\bhow much (?:is|are) (?:the |a |an |my |our )?([a-z]{3,}(?: [a-z]{3,})?)")
_TRIP_MONEY = (rf"{_BUDGET}|합계|총|전부|전체|모두|비용|경비|금액|한도|숙소|호텔|숙박|방값|교통|기차|열차|ktx|버스|식비|기타|그거|이거|그럼|그러면|지금|혹시|대략|일정|계획|[서면고씩당에게도]$|^(?:다|합|돈|총액|그건|이건|이게|그게|전부|결국|도합)$"
               r"|\b(?:it|this|that|all|everything|total|cost|hotel|train|ktx|transport|fare|room|stay|food|extras?|whole|budget|left)\b")


def _is_new(word: str, x: Trip) -> bool:
    """Whether `word` is none of the words a trip has for its money."""
    return not re.search(rf"{_BUDGET}|합계|총|비용|경비|금액|한도|숙소|호텔|방값|교통|기차", word)


def _chipped_in(q: str, x: Trip, say: Any) -> Optional[str]:
    """"회사가 30만원 지원해 주면 내가 얼마 내?": somebody else's money comes off the total and is no budget of the trip."""
    m = _CHIPS_IN.search(q)
    who = (m.group("who") or m.group("en")) if m else ""
    total = x.skill.costs(x.state)["total"] if m and not _OWN.match(who.lower()) else None
    if m is None or total is None:
        return None
    n = arith.amount(m.group("n") or m.group("n2"))
    left = max(0, total - n)
    return say(f"합계 {_money(x, total)}에서 {i18n.josa(who, '이/가')} 내는 {i18n.josa(_money(x, n), '을/를')} 빼면 {_money(x, left)}입니다. 예산과 일정은 그대로입니다.",
               f"The total of {_money(x, total)} minus {_money(x, n)} from the {who} leaves {_money(x, left)}. The budget and the plan stay as they are.")


def _asked(a: "Agent", q: str, x: Trip, all_: List[Trip], say: Any) -> Optional[str]:
    """The answer to one question about the trip, or None."""
    shared = _chipped_in(q, x, say) if _IF.search(q.lower()) else None
    if shared:
        return shared
    t, state, kept = q.lower(), x.state, ""
    if _IF.search(t) or _BESIDE.search(t) and _IF.search(t) or speech.wavers(t):
        order = re.sub(r"(?:얼마|어디|뭐|몇|어떻게)[^,]*$", "", re.sub(r"(?:으로|로)\s*(?:하면|바꾸면|가면|하는 ?거면|할까.*|올려야.*|해야.*)", "로 ", re.sub(r"이면|라면|면(?=\s|[?？,]|$)", " ", t)))
        order = re.sub(r"\b(?:what if|what about|how about|if|how much|what|which|where|would|will|is|it|be|cost|do|we)\b", " ", order).strip(" ?？,") if not say.ko else order.strip(" ?？,")
        city = _elsewhere(t, [x])
        change = _change(a, x, _upper(order, q)) if order else None
        claims = [c for c in change.claims] if change is not None else []
        if city and not any(c.id.startswith("trip.city") for c in claims):
            old = state.get(f"trip.city@{x.skill.of}" if x.skill.of else "trip.city")
            if old is not None:
                new = old.clone()
                new.value = CITIES[city][x.skill.lang]
                claims.append(new)
        if not claims and not (change and change.drop):
            return None
        other = _OTHERS_MONEY.search(t) if any(c.id.startswith("constraint.budget") for c in claims) else None
        if other and not _OWN.match(other.group(1)) and _is_new(other.group(1), x):
            return say(f"‘{other.group(1)}’{i18n.josa(other.group(1), '은/는')[-1]} 출장 일정에 없는 말이라 예산으로 넣어 계산하지 않았습니다. 저장된 일정은 그대로입니다.",
                       f"“{other.group(1)}” is nothing the trip has, so I did not take it for the budget. Nothing stored was changed.")
        state = _with(x, Change(claims, change.drop if change else []))
        kept = say(" 가정한 계산이라 저장된 일정은 그대로입니다.", " Nothing stored was changed.")
    c, name = x.skill.costs(state), x.skill._hotel_name
    get = lambda cid: state.get(f"{cid}@{x.skill.of}" if x.skill.of else cid)  # noqa: E731
    h = c["hotel"]
    if _SHOWN.search(t) and get("plan.train") is not None and h is not None:
        stay = say(f"{name(h[0])} {c['nights']}박", f"{name(h[0])}, {c['nights']} night{'s' if c['nights'] > 1 else ''}")
        return f"{get('plan.train').value} → {stay} → {_total(x, state, say)}"
    if _LEFT.search(t) and re.search(rf"{_BUDGET}|돈|\bmoney\b", t):
        if not c["budget"]:
            return say(f"정해 둔 예산이 없습니다. {_total(x, state, say)}", f"There is no budget. {_total(x, state, say)}") + kept
        if c["total"] is None:
            return _total(x, state, say) + kept
        gap = c["budget"] - c["total"]
        return say(f"예산 {_money(x, c['budget'])}에서 합계 {i18n.josa(_money(x, c['total']), '을/를')} 빼면 {_money(x, abs(gap))} {'남습니다' if gap >= 0 else '모자랍니다'}.",
                   f"The budget of {_money(x, c['budget'])} minus the total of {_money(x, c['total'])} leaves {_money(x, gap)}." if gap >= 0 else f"The total of {_money(x, c['total'])} is {_money(x, -gap)} over the budget of {_money(x, c['budget'])}.") + kept
    if _WHY.search(t) and re.search(r"숙소|호텔|\bhotel\b", t):
        if h is None:
            return _total(x, state, say) + kept
        if get("constraint.hotel") is not None:
            return say(f"말씀하신 대로 {i18n.josa(name(h[0]), '으로/로')} 잡았습니다. 평점은 {h[2]}, {c['nights']}박에 {_money(x, h[1])}입니다.", f"You picked {name(h[0])}. It is rated {h[2]} and costs {_money(x, h[1])} for {c['nights']} nights.")
        among = ", ".join(f"{name(o[0])} {o[2]}({_money(x, o[1])})" for o in x.skill._all_hotels(state))
        return say(f"{'예산 안에 드는 숙소' if c['budget'] else '후보'} 가운데 평점이 {h[2]}로 가장 높아서입니다. 후보는 평점 순으로 {among}입니다.", f"It has the best rating, {h[2]}, of the hotels{' within the budget' if c['budget'] else ''}. By rating they are {among}.")
    if _TIME.search(t):
        ride = get("plan.train")
        if ride is None or c["train"] is None:
            return say("그 교통편의 시간표 자료가 없습니다.", "I have no timetable for that ride.")
        return say(f"{ride.value} 편입니다.", f"It is the {ride.value}.") + kept
    if _FARE.search(t):
        return say(f"교통비는 {_money(x, c['train'])}입니다.", f"The train costs {_money(x, c['train'])}.") + kept if c["train"] is not None else say("그 교통편의 요금 자료가 없습니다.", "I have no fare for that ride.")
    if _STAY_COST.search(t) and h is not None:
        return say(f"{i18n.josa(name(h[0]), '은/는')} {c['nights']}박에 {_money(x, h[1])}입니다.", f"{name(h[0])} is {_money(x, h[1])} for {c['nights']} night{'s' if c['nights'] > 1 else ''}.") + kept
    if _EXTRAS.search(t):
        return say(f"기타 비용은 {_money(x, c['extras'])}입니다.", f"The extras are {_money(x, c['extras'])}.") + kept
    if _OTHERS.search(t):
        return say("평점 순으로 ", "By rating: ") + ", ".join(f"{name(o[0])} {o[2]}({_money(x, o[1])})" for o in x.skill._all_hotels(state)) + say("입니다.", ".")
    said = re.search(r"(\d{1,2}|한|두|세|네)\s?(?:박|밤)|\b(\d{1,2}|one|two|three|four) nights?\b", t)
    if _RIGHT.search(t) and said and not kept:
        word = said.group(1) or said.group(2)
        k = int(word) if word.isdigit() else {"한": 1, "두": 2, "세": 3, "네": 4, "one": 1, "two": 2, "three": 3, "four": 4}[word]
        return say(f"네, {c['nights']}박입니다." if k == c["nights"] else f"아니요, 지금은 {c['nights']}박입니다. 바꾼 것은 없습니다.", f"Yes, {c['nights']} nights." if k == c["nights"] else f"No, it is {c['nights']} nights now. Nothing was changed.")
    if _LONG.search(t):
        return say(f"{c['nights']}박입니다.", f"It is {c['nights']} night{'s' if c['nights'] > 1 else ''}.") + kept
    if _WHERE.search(t):
        if h is None:
            return _total(x, state, say) + kept
        return say(f"{name(h[0])}입니다. 평점 {h[2]}, {c['nights']}박에 {_money(x, h[1])}이고 합계는 {_money(x, c['total']) if c['total'] else '미정'}입니다.",
                   f"{name(h[0])}, rated {h[2]}, {_money(x, h[1])} for {c['nights']} night{'s' if c['nights'] > 1 else ''}. The total is {_money(x, c['total']) if c['total'] else 'open'}.") + kept
    if _TOTAL.search(t) or kept:
        return _total(x, state, say) + kept
    return None


def _upper(order: str, q: str) -> str:
    """`order` with the capital letters `q` has: "hotel B" is no "hotel b"."""
    for m in re.finditer(r"\b[A-Z]\b", q):
        order = re.sub(rf"\b{m.group().lower()}\b", m.group(), order)
    return order


__all__ = ["Change", "Trip", "answer", "finished", "trips"]
