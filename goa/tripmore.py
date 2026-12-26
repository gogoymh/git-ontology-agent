"""More that is said of a planned trip: a price cap for one night, a rating, a cost of its own ("선물비 5만원도 넣어줘"), a trip
without a hotel, one more person; and what there is no data for, which is said and changes nothing.

Each of these is one claim the plan rests on, so taking it back or changing it plans only that part again."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional

from . import i18n, inquiry, log, notes, settled
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, Claim
from .patterns import lazy
from .skills import _NO_HOTEL, _TRIP, EXTRAS, _values, parse_money

if TYPE_CHECKING:
    from .agent import Agent, Answer
    from .trips import Trip

_log = log.get("tripmore")

_WON = r"[₩$]?\d[\d,.]{0,12}\s?(?:천만|백만|십만|만|천)?(?:\s?\d{1,4}\s?천)?\s?(?:원|won|krw)?"
_DO = r"\s*(?:으?로)?\s*(?:구해|잡아|바꿔|맞춰|찾아|골라|해|부탁(?:해|드려요)?)?\s*(?:줘|주세요|줄래요?|야|이야|하자|할게)?\W*"
_NIGHTLY = lazy(rf"^\W*(?:숙소|호텔|숙박)?(?:비|료)?(?:는|은|를|을)?\s*(?:1 ?박|하룻밤|하루|한 ?밤)(?:에|당)?\s*(?:숙소|호텔|숙박)?(?:비|료)?(?:는|은|를|을|가|이)?\s*(?:최대\s*)?(?P<n>{_WON})\s*(?P<op>이하|이내|까지만?|미만|안쪽|안으로|넘지 ?않)(?:게|는)?\s*(?:인)?\s*(?:숙소|호텔|데|곳)?{_DO}$"
                rf"|^\W*(?:(?:keep |get |find |i want )?(?:the |a )?hotel )?(?:(?:for )?(?:at most|under|below|up to|max(?:imum)?(?: of)?|no more than|less than) (?P<n2>{_WON}) (?:a|per|each) night|(?:should|must) (?:cost|be) (?:at most|under|no more than|less than) (?P<n3>{_WON}) (?:a|per|each) night)\W*$")
_RATED = lazy(rf"^\W*(?:숙소|호텔)?(?:는|은)?\s*(?:평점|별점|후기 ?점수)(?:이|은|는)?\s*(?P<r>\d(?:\.\d{{1,2}})?)\s?점?\s*(?P<op>이상|넘는|초과)(?:인|으로)?\s*(?:숙소|호텔|곳|데)?\s*(?:(?:중에?서?|가운데)?\s*(?P<cheap>(?:제일|가장)\s*(?:싼|저렴한|싸)[가-힣 ]{{0,8}}?))?{_DO}$"
              r"|^\W*(?P<cheap2>(?:the )?cheapest (?:hotel |one )?)?(?:(?:a |the )?hotel )?(?:with (?:a )?)?(?:rat(?:ed|ing)(?: of)?) (?:at least |over |above )?(?P<r2>\d(?:\.\d{1,2})?)(?: or (?:more|higher|better|above|up))?\W*$")
_ADD = lazy(rf"^\W*(?:그리고\s*)?(?P<name>[가-힣]{{1,8}}(?:비|비용|값|요금|료|대금))(?:도|는|은|로|를|을)?\s*(?P<daily>하루에?|매일|1일)?\s*(?P<n>{_WON})(?:씩)?(?:을|를|도)?\s*(?:더\s*)?(?:추가|넣어|더해|포함|잡아|반영|들어|있어|써)(?:해)?\s*(?:줘|주세요|줄래)?\W*$"
            rf"|^\W*(?:please )?(?:also )?(?:add|include|put in) (?P<n2>{_WON}) (?P<daily2>a day |per day )?for (?P<name2>[a-z ]{{3,24}}?)(?P<daily3> a day| per day| every day)?\W*$")
_ADD_OFF = lazy(r"^\W*(?P<name>[가-힣]{1,8}(?:비|비용|값|요금|료))(?:는|은|를|을|도)?\s*(?:다시\s*)?(?:빼|제외해|지워|없애)\s*(?:줘|주세요)?\W*$|^\W*(?:remove|drop|take out) the (?P<name2>[a-z ]{3,24}?)(?: cost)?\W*$")
_FRIEND = lazy(r"(?:숙소|호텔|숙박)[가-힣]{0,3}\s*(?:됐어|필요 ?없|안 ?(?:잡아도|써도|해도)|빼 ?줘|없어도|없이|말고)|(?:친구|친척|부모님|가족|지인|동생|언니|누나|형|오빠|이모|삼촌|할머니|본가)(?:네|의)?\s*(?:집|댁|네)?에서\s*(?:잘|자기로|자려|묵을|묵기로|지낼|머물)|\bno hotel\b|\bdon['’]?t need (?:a|the) hotel\b|\bwithout (?:a|the) hotel\b|\b(?:stay|staying|sleep|sleeping) (?:with|at) (?:a |my )?(?:friend|family|parents|relative|brother|sister|cousin)", re.IGNORECASE)
_DAY_TRIP = lazy(r"당일(?:치기|로|에 ?(?:돌아|다녀))|\b(?:day trip|same[- ]day|there and back in a day)\b", re.IGNORECASE)
_K = r"(?:\d{1,2}|한|두|세|네|다섯|혼자|둘|셋|넷|one|two|three|four|five)"
_KS = {"한": 1, "혼자": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PEOPLE = lazy(rf"(?<![가-힣])(?P<k>{_K})\s?(?:명|사람)?(?:이서?|으로|이)?\s*(?:같이\s*|함께\s*)?(?:가면|가는|갈|간다면|가게|가기로|이면|출장|간다|가)|\b(?:for|if) (?P<k2>{_K})(?: people| persons| of us)?\b(?: (?:go|travel))?")
_JOINS = lazy(rf"(?:같이|함께|동행)[가-힣 ]{{0,8}}(?:사람|동료|팀원|직원|일행)?(?:이|은)?\s*(?P<k>{_K})\s?(?:명|사람)\s*(?:더\s*)?(?:있|늘|추가|가)|(?P<k2>{_K})\s?(?:명|사람)(?:이)?\s*더\s*(?:같이\s*|함께\s*)?(?:가|있|늘|온|와|추가)|\b(?P<k3>{_K}) more (?:person|people|colleagues?|co-?workers?)\b|\ba colleague (?:is|will be) (?:coming|joining)\b")
_PLANE = lazy(r"비행기|항공|\b(?:fly|flying|flight|plane|by air)\b")
_LATER = lazy(r"(?P<part>오전|아침|낮|오후|저녁|밤)(?:에)?\s*(?:기차|열차|ktx|차편|출발|표)|\b(?P<en>morning|afternoon|evening|night|later|earlier) (?:train|ktx|departure)\b")
_FROM = lazy(r"(?:(?:서울\s*(?:말고|아니라|대신)\s*)(?P<a>[가-힣]{2,4}?)(?:에서|서)|(?P<a2>[가-힣]{2,4}?)(?:에서|서)\s*(?:출발|타고|떠나))|\b(?:leave|leaving|depart(?:ing)?|start(?:ing)?|go) from (?P<en>[a-z]{3,14})\b")
_BACK_WHEN = lazy(r"(?:언제|무슨 ?요일(?:에)?|며칠에?)\s*(?:돌아|복귀|올라|와|오(?:지|나|는))|(?:돌아오|복귀)[가-힣 ]{0,8}(?:언제|무슨 ?요일|며칠)|\bwhen (?:do|will|am|are) (?:i|we) (?:be |come |coming |get(?:ting)? |return\w*|go(?:ing)? )?(?:back|home|return\w*)\b|\bwhat day (?:do|will) (?:i|we) (?:come back|return)")
_SHIFT = lazy(r"^\W*(?:[월화수목금토일]요일\s*(?:말고|아니라|대신에?)\s*)?(?P<d>[월화수목금토일])요일(?:에|로|날)?\s*(?:출발|떠나|가|바꿔|변경)[가-힣 ]{0,10}\W*$|^\W*(?:leave|depart|go|make it|change it to|let['’]?s (?:leave|go)) (?:on )?(?P<en>monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:,? (?:not|instead(?: of)?)(?: on)?(?: [a-z]+)?)?\W*$")
_COND_OFF = lazy(r"^\W*(?:그|이|방금|아까)\s*(?:말한\s*)?(?:조건|제한|한도|요구)(?:은|는|을|를)?\s*(?:다시\s*)?(?:빼|없애|지워|취소|풀어|해제)\s*(?:해 ?)?(?:줘|주세요)?\W*$|^\W*(?:drop|remove|forget|take back) (?:that|the last|this) (?:condition|limit|cap|requirement)\W*$")
_ELSEWHERE = lazy(r"(?P<a>[가-힣]{2,6}?)\s*(?:말고|아니라|대신)\s*(?P<b>[가-힣]{2,6}?)(?:도)?(?:으로|로|에)(?=\W*$|\s*(?:가|바꿔|해|변경))")
_DAYS_KO, _DAYS_EN = "월화수목금토일", ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _count(word: str) -> int:
    return _KS.get(word.lower()) or int(word)


def _id(x: "Trip", cid: str) -> str:
    return f"{cid}@{x.skill.of}" if x.skill.of else cid


def _claim(x: "Trip", cid: str, value: str, label: str = "", kind: str = CONSTRAINT) -> Claim:
    return Claim(_id(x, cid), kind, value, "probe", CONFIRMED, [], label or x.skill.label(cid), 0)


def _money(x: "Trip", v: int) -> str:
    return i18n.money(v, x.skill.lang)


def _told(a: "Agent", x: "Trip", text: str, ko: str, en: str) -> List["Answer"]:
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    _log.info("req.%d: no data or a question about the trip, nothing changed", a.n)
    return notes.tell(a, text, a.n, "trip", inquiry._Words(a.lang)(ko, en), x.task.branch if x.task else "main")


def _put(a: "Agent", x: "Trip", claims: List[Claim], text: str) -> List["Answer"]:
    from . import trips
    change = trips.Change(claims, [])
    state = trips._with(x, change)
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    if x.skill.bed(state) and x.skill.costs(state)["hotel"] is None:
        a._notices.append(inquiry._Words(a.lang)("그 조건에 맞는 숙소가 자료에 없습니다.", "No hotel in the data meets that."))
    a._now.all_read = True
    try:
        if x.task is not None:
            return a._apply("k2", 1.0, text, a.n, x.task, probed=[c.clone() for c in claims])
        return a._correct_main(settled.Reading(x.skill, claims, []), text, a.n, bool(a.open_tasks()))
    finally:
        a._now.all_read = False


def answer(a: "Agent", text: str, t: str, named: List["Trip"], all_: List["Trip"]) -> Optional[List["Answer"]]:
    x = named[0] if len(named) == 1 else all_[0] if len(all_) == 1 else None
    if x is None or x.city == "" or len(t) > 120 or a._jobs() and any(j.skill.name.partition("@")[0] != "trip" for j in a._jobs()) and not named and not re.search(rf"{_TRIP}|숙소|호텔|기차|ktx|1 ?박|\b(?:hotel|train|night|fly|trip)\b", t):
        return None
    return _nodata(a, x, text, t) or _asks(a, x, text, t) or _changes(a, x, text, t)


def _nodata(a: "Agent", x: "Trip", text: str, t: str) -> Optional[List["Answer"]]:
    from . import places
    stays = ("지금 일정은 그대로 두었습니다.", "The plan stays as it is.")
    if _PLANE.search(t) and re.search(r"갈래|갈게|가자|가고|바꿔|타고|탈래|가면|가도|\b(?:can|could|let|want|instead|rather|switch|by|if|take|fly)\b", t):
        return _told(a, x, text, f"비행기 시간표와 요금 자료가 없어 비행기로는 일정을 짜지 못합니다. {stays[0]}", f"I have no flight times or fares, so I cannot plan it by plane. {stays[1]}")
    m = _LATER.search(t)
    if m and not re.search(r"몇 ?시|언제|what time", t):
        part = m.group("part") or m.group("en")
        return _told(a, x, text, f"{part} 기차 시간표 자료가 없습니다. 제가 아는 것은 {x.state.get(_id(x, 'plan.train')).value if x.state.get(_id(x, 'plan.train')) else 'KTX'} 한 편뿐입니다. {stays[0]}",
                     f"I have no timetable for the {part} trains: the only one I know is {x.state.get(_id(x, 'plan.train')).value if x.state.get(_id(x, 'plan.train')) else 'the KTX'}. {stays[1]}")
    m = _FROM.search(t)
    where = (m.group("a") or m.group("a2") or m.group("en")) if m else ""
    if m and where not in ("서울", "seoul", "거기", "여기", "역", "집", "work", "home", "there", "here"):
        return _told(a, x, text, f"{where}에서 출발하는 열차 시간표와 요금 자료가 없습니다. 서울 출발만 알고 있습니다. {stays[0]}", f"I have no times or fares from {where.capitalize()}, only from Seoul. {stays[1]}")
    m = _ELSEWHERE.search(t)
    if m and x.skill._city(m.group("b")) is None and x.skill._city(m.group("a")) == x.city and places._PLACE.search(m.group("b") + " "):
        return _told(a, x, text, f"{i18n.josa(m.group('b'), '은/는')} 열차 시간표와 숙소 자료가 없어 일정을 바꾸지 못합니다. {stays[0]}", f"I have no data for {m.group('b')}. {stays[1]}")
    return None


def _asks(a: "Agent", x: "Trip", text: str, t: str) -> Optional[List["Answer"]]:
    from . import trips
    costs = x.skill.costs(x.state)
    if _BACK_WHEN.search(t):
        go = x.state.get(_id(x, "plan.train"))
        first = str(go.value)[:3] if go is not None else ""
        day = next((i for i, (ko, en) in enumerate(zip(_DAYS_KO, _DAYS_EN)) if first.startswith((ko, en[:3]))), 1)
        nights = costs["nights"] if costs["bed"] or not _values(x.state.get(_id(x, "constraint.duration"))) or _values(x.state.get(_id(x, "constraint.duration")))[0] not in _NO_HOTEL else 0
        back = (day + nights) % 7
        return _told(a, x, text, f"{_DAYS_KO[day]}요일에 출발해 {f'{nights}박이라' if nights else '당일에 다녀오니'} {_DAYS_KO[back]}요일에 돌아옵니다. 돌아오는 열차 시간은 자료가 없습니다.",
                     f"You leave on {_DAYS_EN[day]} for {nights} night{'s' if nights != 1 else ''}, so you are back on {_DAYS_EN[back]}. I have no times for the train back.")
    m = _PEOPLE.search(t)
    if m and (re.search(r"[?？]|얼마", t)):
        k = _count(m.group("k") or m.group("k2"))
        if not 1 <= k <= 20:
            return None
        state = trips._with(x, trips.Change([_claim(x, "constraint.party", x.skill.lang == "ko" and f"{k}명" or f"{k} people")], []))
        c = x.skill.costs(state)
        if c["total"] is None:
            return None
        return _told(a, x, text, f"{k}명이면 합계 {_money(x, c['total'])}입니다. {_how(x, k, c, True)} 가정한 계산이라 저장된 일정은 그대로입니다.",
                     f"For {k} people the total is {_money(x, c['total'])}. {_how(x, k, c, False)} Nothing stored was changed.")
    return None


def _how(x: "Trip", k: int, c: Any, ko: bool) -> str:
    if ko:
        return f"KTX는 {k}명분 {_money(x, c['train'])}이고, 숙소는 방 하나를 같이 쓰는 것으로, 기타 비용은 그대로 두고 셌습니다."
    return f"The KTX is {_money(x, c['train'])} for {k}; I counted one shared room and the same extras."


def _changes(a: "Agent", x: "Trip", text: str, t: str) -> Optional[List["Answer"]]:
    from . import trips
    if re.search(r"[?？]|얼마|\bhow much\b", t):
        return None
    say, ko = inquiry._Words(a.lang), x.skill.lang == "ko"
    if _COND_OFF.match(t):
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        return a._undo(text, a.n)
    m = _SHIFT.match(t)
    if m and re.search(r"말고|아니라|대신|바꿔|변경|\b(?:not|instead|change|make)\b", t):   # "월요일 출발이야" is one more condition
        i = _DAYS_KO.index(m.group("d")) if m.group("d") else [d.lower() for d in _DAYS_EN].index(m.group("en"))
        return _put(a, x, [_claim(x, "constraint.depart", f"{_DAYS_KO[i]}요일" if ko else _DAYS_EN[i])], text)
    m = _NIGHTLY.match(t)
    if m:
        cap = parse_money(m.group("n") or m.group("n2") or m.group("n3")) or 0
        return _put(a, x, [_claim(x, "constraint.nightly", f"{_money(x, cap)} 이하" if ko else f"at most {_money(x, cap)}")], text) if cap >= 1000 else None
    m = _RATED.match(t)
    if m:
        r = m.group("r") or m.group("r2")
        claims = [_claim(x, "constraint.rating", f"{r} 이상" if ko else f"{r} or more")]
        if m.group("cheap") or m.group("cheap2"):
            fit = [h for h in x.skill._all_hotels(x.state) if h[2] >= float(r)]
            if fit:
                claims.append(_claim(x, "constraint.hotel", x.skill._hotel_name(min(fit, key=lambda h: h[1])[0])))
        return _put(a, x, claims, text)
    if _DAY_TRIP.search(t):
        a._notices.append(say("당일치기라 숙소를 뺐습니다. 돌아오는 열차 시간은 자료가 없습니다.", "It is a day trip now, so there is no hotel. I have no times for the train back."))
        return _put(a, x, [_claim(x, "constraint.duration", "당일" if ko else "day trip")], text)
    if _FRIEND.search(t):
        a._notices.append(say("숙소 비용을 뺐습니다.", "I took the hotel out."))
        return _put(a, x, [_claim(x, "constraint.hotel", "없음" if ko else "none")], text)
    m = _JOINS.search(t)
    if m:
        k = x.skill.people(x.state) + (_count(m.group("k") or m.group("k2") or m.group("k3")) if any(m.groups()) else 1)
        claim = _claim(x, "constraint.party", f"{k}명" if ko else f"{k} people")
        c = x.skill.costs(trips._with(x, trips.Change([claim], [])))
        if c["train"] is not None:
            a._notices.append(_how(x, k, c, say.ko))
        return _put(a, x, [claim], text)
    held = {i: x.state.get(_id(x, f"trip.extra{i}")) for i in EXTRAS}
    m = _ADD.match(t)
    if m:
        name, amount = (m.group("name") or m.group("name2")).strip(), parse_money(m.group("n") or m.group("n2")) or 0
        if re.match(r"예산|숙소|숙박|호텔|교통|기차|hotel|train|budget", name) or amount < 100:
            return None
        free = next((i for i, c in held.items() if c is not None and c.label == name), None) or next((i for i, c in held.items() if c is None), None)
        if free is None:
            return _told(a, x, text, "추가 비용은 여섯 가지까지 적을 수 있습니다. 바꾼 것은 없습니다.", "I keep up to six added costs. Nothing was changed.")
        daily = m.group("daily") or m.group("daily2") or m.group("daily3")
        value = (f"하루 {_money(x, amount)}" if ko else f"a day {_money(x, amount)}") if daily else _money(x, amount)
        if daily:
            days = 1 if x.state.get(_id(x, "constraint.duration")) is not None and not x.skill.bed(x.state) else x.skill.costs(x.state)["nights"] + 1
            a._notices.append(say(f"{i18n.josa(name, '은/는')} {days}일치 {_money(x, amount * days)}으로 셌습니다.", f"The {name} count for {days} days, {_money(x, amount * days)}."))
        return _put(a, x, [_claim(x, f"trip.extra{free}", value, name, ASSUMPTION)], text)
    m = _ADD_OFF.match(t)
    if m:
        name = (m.group("name") or m.group("name2")).strip()
        i = next((i for i, c in held.items() if c is not None and c.label == name and parse_money(str(c.value))), None)
        return _put(a, x, [_claim(x, f"trip.extra{i}", _money(x, 0), name, ASSUMPTION)], text) if i else None
    return None


__all__ = ["answer"]
