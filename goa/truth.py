"""What the user said comes before what GOA keeps as sample data, and sample data is called that.

The calendar, the trains and the hotels GOA knows offline are samples. A meeting time or a place told in the conversation is
kept as a fact and answers the question about it; an answer made from the samples says so once, when the values first
arrive. Where goods are sent is no trip."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional

from . import i18n, inquiry, log, notes
from .ontology import ASSUMPTION, Claim, State
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer, Task

_log = log.get("truth")
chain, facts, sums = later("chain"), later("facts"), later("sums")

MAX_CHARS = 160
_DAY = r"(?:내일 ?모레|내일|오늘|모레|글피|(?:이번 ?주|다음 ?주)?\s?[월화수목금토일]요일|\d{1,2}월 ?\d{1,2}일)"
_TIME = r"(?:(?:오전|오후|아침|점심|저녁|밤)\s?)?\d{1,2}\s?시(?:\s?(?:\d{1,2}\s?분|반))?"
_MEETS = lazy(rf"^\W*(?:참고로|아|음)?[\s,]*(?P<day>{_DAY})?\s*(?P<who>[가-힣A-Za-z ]{{0,10}}?)\s?(?P<what>회의|미팅)(?:은|는|이|가)?\s*(?P<day2>{_DAY})?\s*(?P<time>{_TIME})\s*(?:에|로|부터)?\s*(?:이야|야|입니다|이에요|예요|임|있어요?|있습니다|시작(?:이야|해|합니다)?|잡(?:혔|았)(?:어요?|습니다)|(?:바뀌었|변경됐|옮겨졌|미뤄졌|당겨졌)(?:어요?|습니다)|(?:으로|로)?\s?(?:정했|정해졌|확정됐)(?:어요?|습니다))?\s*[.!]*$")
_DAY_EN = r"(?:tomorrow|today|(?:on |next |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
_TIME_EN = r"(?:\d{1,2}(?::\d{2})? ?(?:[ap]\.?m\.?|o['’]clock)?|noon|midnight)"
_MEETS_EN = lazy(rf"^\W*(?:by the way,? |fyi,? |note that )?(?:(?:the |my |our |a )?(?:(?P<day>{_DAY_EN})(?:['’]s)? )?(?P<who>[a-z]{{2,12}} )?meeting(?: (?P<day2>{_DAY_EN}))?)(?: is| starts| begins|['’]s)?(?: moved to| now)? (?:at |from )(?P<time>{_TIME_EN})(?: (?P<day3>{_DAY_EN}))?\W*$", re.IGNORECASE)
_WHEN = lazy(r"회의|미팅|\bmeeting\b")
_ASKS_WHEN = lazy(r"몇 ?시|언제|시간(?:이|은)? ?(?:뭐|알려|어떻게)|\b(?:when|what time)\b")
_SEND = lazy(r"(?:^|[\s,])(?P<place>[가-힣]{2,8}?)(?:으로|로|에)\s*(?:보내|배송|납품|배달|발송|부치|부쳐)(?:해)?\s*(?:줘|주세요|줄래|부탁해|할게|할 ?거야|예정이야|야)?(?=\W*$|\s*[,.])")
_SEND_EN = lazy(r"(?:^|[\s,])(?:please )?(?:(?:ship|deliver|send) (?:it|them|this|the goods|the order) to|to be delivered to|delivery to) (?P<place>[a-z]{3,16})(?=\W*$|,)", re.IGNORECASE)
_INSTEAD = lazy(r"^\W*(?P<a>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:이|가)?\s*(?:말고|아니고|아니라|대신에?)\s*(?P<b>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:으로|로|이야|야|입니다)?\s*(?:해 ?(?:줘|주세요)|바꿔 ?(?:줘|주세요)|부탁해)?\s*[.!]*$|^\W*(?:make (?:it|that) )?(?P<b2>[a-z]{3,14}),? (?:not|instead of) (?P<a2>[a-z]{3,14})\W*$", re.IGNORECASE)


def _day(text: str) -> str:
    return re.sub(r"\s|on |next |this ", "", text.lower())


def _meeting(a: "Agent", text: str) -> Optional[List["Answer"]]:
    say = inquiry._Words(a.lang)
    m = None if re.search(r"[?？]", text) else _MEETS.match(text) or _MEETS_EN.match(text)
    state = a.repo.read_state("main")
    if m:
        g = m.groupdict()
        day = (g["day"] or g["day2"] or g.get("day3") or "").strip()
        who = (g["who"] or "").strip()
        ko = "what" in g
        name = " ".join(x for x in ((day, who, g["what"]) if ko else (f"{day}'s" if day else "", who, "meeting")) if x)
        a.n += 1
        old = next((c for c in notes.kept(state, facts.PREFIX) if _WHEN.search((c.label or "").lower()) and _key(c.label) == _key(name)), None)
        value = g["time"].strip()
        claim = Claim(old.id if old else f"{facts.PREFIX}{a.n}", ASSUMPTION, value, label=old.label if old else name)
        return notes.keep(a, text, a.n, "facts", say(f"기억해 두겠습니다. {i18n.josa(name, '은/는')} {value}입니다.", f"I'll remember that {name} is at {value}." if day else f"I'll remember that the {name} is at {value}."), [claim])
    low = text.lower()
    if not (_WHEN.search(low) and _ASKS_WHEN.search(low)) or len(low) > 60:
        return None
    asked = re.search(_DAY, low) or re.search(_DAY_EN, low)
    told = [c for c in notes.kept(state, facts.PREFIX) if _WHEN.search((c.label or "").lower()) and re.search(r"\d|noon|midnight", str(c.value))]
    for c in sorted(told, key=lambda c: -notes.request_of(c.from_)):
        said = re.search(_DAY, f"{c.label} {c.value}") or re.search(_DAY_EN, f"{c.label} {c.value}".lower())
        if asked and said and _day(asked.group()) != _day(said.group()):
            continue
        a.n += 1
        _log.info("req.%d: the meeting the user told of comes before the sample calendar", a.n)
        nth, name = say.nth(c.from_), c.label
        at = str(c.value) if str(c.value).lower().startswith("at ") else f"at {c.value}"
        return notes.tell(a, text, a.n, "fact", say(f"{i18n.josa(name, '은/는')} {c.value}입니다({nth}에서 알려 주셨습니다).", f"{'The ' if not said else ''}{name} is {at} (you told me in {nth})."))
    return None


def _key(name: Any) -> str:
    return re.sub(r"\W|['’]s\b|^the ", "", str(name).lower())


def _sent(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """"배송비 3만원, 부산으로 보내줘": the place is kept, and the rest is read as it would be alone."""
    m = _SEND.search(text) or _SEND_EN.search(text)
    if not m or re.search(r"[?？]", text) or not a._jobs():
        return None
    say, place = inquiry._Words(a.lang), m.group("place")
    if re.search(r"메일|이메일|문자|팀|고객|은행|견적|카톡|다음|나중|바로|그대로|따로|별도|무료|택배|퀵", place):
        return None
    rest = (text[:m.start()] + text[m.end():]).strip(" ,.;")
    rest = re.sub(r"(?:그리고|하고|and)$", "", rest).strip(" ,")
    name = say("배송지", "delivery address")
    said = say(f"{i18n.josa(name, '은/는')} {i18n.josa(place, '으로/로')} 적어 두었습니다. 계산에는 넣지 않았습니다.", f"I noted {place} as the {name}. It is not part of any calculation.")

    def claim(n: int) -> Claim:
        old = next((c for c in notes.kept(a.repo.read_state("main"), facts.PREFIX) if _key(c.label) == _key(name)), None)
        return Claim(old.id if old else f"{facts.PREFIX}{n}", ASSUMPTION, place, label=name)
    if not rest:
        a.n += 1
        return notes.keep(a, text, a.n, "facts", said, [claim(a.n)])
    got = a._read(rest)
    a.n += 1
    return got + notes.keep(a, text, a.n, "facts", said, [claim(a.n)])


def _instead(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """"부산 말고 대구로" beside a fact that says Busan and no trip there."""
    m = _INSTEAD.match(text) if len(text) <= 40 else None
    if not m:
        return None
    old, new = (m.group("a") or m.group("a2")).strip(), (m.group("b") or m.group("b2")).strip()
    state = a.repo.read_state("main")
    if state.get("trip.city") is not None or any(t.skill.name == "trip" for t in a.open_tasks()):
        return None
    c = next((c for c in reversed(notes.kept(state, facts.PREFIX)) if isinstance(c.value, str) and re.search(rf"(?<![가-힣a-z]){re.escape(old.lower())}(?![a-z])", c.value.lower())), None)
    if c is None or any(str(x.value).lower() == old.lower() for x in state if not x.id.startswith(facts.PREFIX) and isinstance(x.value, str)):
        return None
    a.n += 1
    value = re.sub(re.escape(old), lambda _: new, c.value, count=1, flags=re.IGNORECASE)
    say = inquiry._Words(a.lang)
    return notes.keep(a, text, a.n, "facts", say(f"{i18n.josa(c.label, '을/를')} {c.value}에서 {i18n.josa(value, '으로/로')} 고쳐 기억하겠습니다.", f"Noted: the {c.label} is {value} now, not {c.value}."), [Claim(c.id, ASSUMPTION, value, label=c.label)])


def _summed(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """A sum of daily life that is the whole sentence, though a word of it names work ("전기요금", "회의")."""
    said = sums.answer(text, a.lang)
    if said is None:
        return None
    a.n += 1
    return chain.tell(a, text, a.n, said)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    if len(text) > MAX_CHARS:
        return None
    for read in (_summed, _meeting, _sent, _instead):
        got = read(a, text)
        if got is not None:
            return got
    return None


def sample(a: "Agent", tasks: List["Task"], base: State, merged: State) -> List[str]:
    """What the answer adds when its values come from the sample data for the first time."""
    if not a.offline or not a.says_sample:
        return []
    ko = i18n.template_lang(a.lang) == "ko"
    out = []
    if any(t.skill.name == "calendar" for t in tasks) and base.get("meeting.tomorrow") is None and merged.get("meeting.tomorrow") is not None:
        out.append("이 일정은 예시 자료입니다. 실제 시간을 알려 주시면 그 값으로 답합니다." if ko else "This comes from a sample calendar: tell me the real time and I will use that.")
    if any(t.skill.name == "trip" for t in tasks) and base.get("plan.train") is None and merged.get("plan.train") is not None:
        out.append("열차 시간과 숙소, 요금은 예시 자료이니 예약 전에 확인해 주세요." if ko else "The trains, hotels and prices are sample data, so check them before you book.")
    return out


__all__ = ["answer", "sample"]
