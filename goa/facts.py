"""What the user tells about the work that nothing is computed from: "고객사 이름은 한빛상사야", "납기는 1월 15일까지야".

Each is one Assumption claim (`fact.<n>`) with the request it came from. It is answered when asked, corrected when told
again under the same name, and forgotten on request. A sentence that sets a value of some work is none of this."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, List, Optional, Tuple

from . import days, i18n, inquiry, lists, log, notes, settled
from .patterns import later, lazy
from .intake import MASK
from .ontology import ASSUMPTION, Claim, State

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("facts")
changed, tally = later("changed"), later("tally")

PREFIX = "fact."
_TOLD = lazy(r"^\s*(?:참고로|그리고|아|음|저기)?[\s,]*(?P<name>(?:\d{1,4}\s?(?:번째|번|호점|호기|호|층|동|반|팀|분기)\s?)?[^\d,.?!=:]{2,30}?)(?:은|는|이|가)\s+(?P<value>[^?？\n]{1,80}?)\s*(?:(?:으로|로)\s*(?:정했|잡았|확정했|확정됐|결정했|결정됐|정해졌|정해짐|확정)(?:어요?|다|습니다|음)?|이야|야|입니다|이에요|예요|이다|이고|임|(?<=까지)|(?<=부터))(?:\s*기억해 ?(?:줘|둬|주세요))?\s*[.!]*\s*$")
_TOLD_EN = lazy(r"^\s*(?:by the way|note that|fyi|remember(?: that)?|and|so)?[\s,]*(?!(?:how|what|when|where|which|who|whose|why|is|are|can|does|do|if|whether)\b)(?:the |our |my )?(?P<name>[a-z][a-z' -]{2,30}?) (?:is|are|will be|has(?= \d)|have(?= \d)) (?P<value>[^?\n]{1,80}?)\s*[.!]*\s*$", re.IGNORECASE)
_SHORT = lazy(r"^\s*(?:참고로|그리고|아|음)?[\s,]*(?P<name>[^\d,.?!=:]{2,20}?)(?:은|는)\s+(?P<value>(?:[^\s?？\n,]{1,16}\s){0,2}(?:[\w-]*\d[\w-]*|[가-힣]{1,8}(?:동|구|시|군|층|호|팀|부|점|역|님|씨|실|과장|대리|부장|팀장|요일)))\s*[.!]*\s*$")
_PLACE = lazy(r"^\s*(?P<name>납품 ?(?:장소|지|처)|납품|배송(?: ?지)?|배달(?: ?(?:장소|지))?|도착지|보낼 ?곳|설치(?: ?(?:장소|지))?|수령(?: ?지)?|회의 ?장소|모임 ?장소|(?:납품|배송|배달|회의|설치|행사) ?장소)(?:은|는)\s+(?P<value>[가-힣A-Za-z0-9 ]{2,24}?)(?:으로|로|에서)?\s*(?:해 ?(?:줘|주세요)|이야|야|입니다|부탁해)?\s*[.!]*\s*$")
_NO_NAME = lazy(r"^(?:나|저|너|우리|이건?|그건?|저건?|이거|그거|저거|이것|그것|여기|거기|오늘|내일|어제|지금|문제|답|정답|결과|이번|다음|그게|이게|그럼|그런데|사실|아마|혹시|그 ?값|it|this|that|there|he|she|they|we|you|i|what|who|here|today|tomorrow|everything|nothing|which|how|why|when|where)$")
# "무슨 색이야?", "how many people are on our team?": asked by a side of it
_SIDE = lazy(r"^\W*(?P<name>.{2,30}?)(?:은|는|이|가)?\s*(?:무슨|어떤|어느)\s*[가-힣]{1,6}?(?:이야|야|이지|지|예요|이에요|인가요|이었지|였지|이었어|였어)\s*[?？]*\s*$|^\W*how many \w+ (?:are|do we have|is|were)(?: there)? (?:on|in|at) (?:the |our |my )?(?P<en>[a-z][a-z' -]{1,40}?)\s*[?.!]*\s*$|^\W*how many \w+ (?:does|do) (?:the |our |my )?(?P<en2>[a-z][a-z' -]{1,40}?) have\s*[?.!]*\s*$")
# "회의 결정사항: 출시일은 5월 2일, 담당자는 민수"
_NOTED = lazy(r"^\W*(?P<head>[^:：\n\d]{0,20}(?:결정|정해진|정리|메모|공지|참고|정보|사항|합의)[^:：\n\d]{0,6}|(?:[a-z ]{0,20})(?:decisions?|decided|notes?|facts?|info|details))\s*[:：]\s*(?P<body>.{4,600})$", re.DOTALL | re.IGNORECASE)
_PAIR = lazy(r"^\s*(?:[-*•]\s*)?(?P<name>(?:\d{1,4}\s?(?:번|호|층|차|팀)\s?)?[^\d,.?!=:]{2,30}?)(?:은|는|이|가|\s*[:=])\s+(?P<value>[^?？\n]{1,80}?)(?:이야|야|입니다|이에요|예요|이고|고)?[\s.!]*$|^\s*(?:the |our )?(?P<en>[a-z][a-z' -]{2,30}?) (?:is|are|:) (?P<value_en>[^?\n]{1,80}?)[\s.!]*$", re.IGNORECASE)
_NO_VALUE = lazy(r"^(?:별로|그대로|좋|괜찮|안 ?돼|없|있|아니|맞|틀|뭐|어디|언제|누구|얼마|몇|not |fine|good|great|ok\b|okay|wrong|right|correct|what|too |very |so )")
_ASKS_KO = lazy(r"^\W*(?P<name>.{2,40}?)(?:은|는|이|가|을|를)?\s*(?:뭐(?:야|였지|였어|지|예요|에요|라고 했지)?|무엇(?:이야|인가요|입니까)?|누구(?:야|지|였지|예요|인가요)?|어디(?:야|지|였지|예요|인가요)?|언제(?:야|지|였지|까지야|까지지|예요|인가요|까지인가요)?|얼마(?:야|였지|지)?|며칠(?:이야|이지|이었지|인가요|까지야)?|알려 ?(?:줘|주세요)|몇 ?[가-힣]{1,3}?(?:야|이야|이지|지|예요|인가요)?|기억(?:나|해|하지)|말해 ?줘)\s*[?？.!]*\s*$")
_ASKS_EN = lazy(r"^\W*(?:(?:what|who|when|where)(?:['’]?s| is| was| are)|tell me|do you remember) (?:the |our |my )?(?P<name>[a-z][a-z' -]{1,40}?)(?: again)?\s*[?.!]*\s*$")
_FORGET = lazy(r"^\W*(?P<name>.{2,40}?)(?:은|는|을|를)?\s*(?:이제 )?(?:잊어|지워|삭제해|없애|잊어버려) ?(?:줘|주세요|버려)?\W*$|^\W*(?:please )?(?:forget|delete|remove) (?:the |our |my )?(?P<en>[a-z][a-z' -]{1,40}?)\W*$")


_CHANGED = lazy(r"^\s*(?:참고로|그리고|아|음)?[\s,]*(?P<name>[^\d,.?!=:]{2,30}?)(?:은|는|이|가|을|를)\s+(?:이제\s+|오늘부터\s+)?(?P<value>[^?？\n]{1,80}?)(?:으로|로)\s*(?:바뀌었|바뀜|바꼈|변경됐|변경되었|변경|교체됐|교체되었|바뀐|옮겼|정정|바꿔|수정해|고쳐)[가-힣 ]*[.!]*\s*$")
_CHANGED_EN = lazy(r"^\s*(?:the |our |my )?(?P<name>[a-z][a-z' -]{2,30}?) (?:(?:has |was |is )?(?:changed|been changed|moved|switched) to|is now) (?P<value>[^?\n]{1,80}?)\s*[.!]*\s*$", re.IGNORECASE)
_SHIFT = lazy(r"^\W*(?P<name>.{2,30}?)(?:을|를|은|는|이|가)?\s*(?P<n>\d{1,3}|하루|이틀|사흘|나흘|일주일|이주일|보름|한 ?달|한|두|세)\s?(?P<unit>일|주일?|개월|달)?\s*(?:만큼|더|정도)?\s*(?P<how>미뤄|미루|늦춰|늦추|연기|앞당겨|앞당기|당겨|당기)[가-힣 ]*[.!]*$"
               r"|^\W*(?:please )?(?P<how_en>push|move|postpone|delay|bring|extend) (?:back |forward |up )?(?:the |our |my )?(?P<name_en>[a-z][a-z' -]{1,30}?)(?P<dir> back| forward| up)? (?:by )?(?P<n_en>\d{1,3}|an?|one|two|three) (?P<unit_en>days?|weeks?|months?)(?P<late> (?:later|earlier|back|forward))?\W*$")
_SPANS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "일주일": 7, "이주일": 14, "보름": 15}
_ONE = {"한": 1, "두": 2, "세": 3, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3}
_LEFT = lazy(r"^\W*(?P<name>.{2,30}?)(?:까지|은|는|이|가)\s*(?:앞으로\s*|이제\s*)?(?:며칠|몇 ?일|얼마나?)\s*(?:이나\s*)?(?:남|있)[가-힣 ]*\W*$|^\W*how (?:many days|long) (?:is it |are left |left )?(?:until|till|to|before) (?:the |our |my )?(?P<en>[a-z][a-z' -]{1,40}?)\W*$")


# What a quote says and nothing is computed from: "유효기간 30일 넣어줘", "valid for 30 days".
_TERM = lazy(r"^\W*(?:견적(?:서)?에\s*)?(?P<name>(?:견적\s?)?유효 ?기간|납기(?:일)?|납품(?:일| ?기한| ?장소)?|배송(?:일| ?예정일)|결제 ?(?:조건|기한|방법|일)|지급 ?(?:조건|기한)|보증 ?기간|(?:a/?s|무상) ?기간|계약 ?기간|담당자|연락처|비고)(?:은|는|을|를|도|이)?\s*(?P<value>[^?？\n]{1,40}?)(?:으로|로|이라고|라고|을|를|도)?\s*(?:넣어|적어|써|추가 ?해?|표시 ?해|명시 ?해|기재 ?해|해)\s?(?:줘|주세요|둬|주라)[\s.!]*$"
             r"|^\W*(?:it is |it['’]s |the quote is |make it )?valid (?:for|until|till) (?P<until>[^?\n]{1,40}?)[\s.!]*$|^\W*(?:add |put )?(?P<en>payment terms|delivery date|warranty|validity)(?: is| are|:| of)? (?P<value_en>[^?\n]{1,40}?)[\s.!]*$", re.IGNORECASE)
_VALID_ASKED = lazy(r"^\W*(?:how long|until when|till when) is (?:it|the quote|this|that) (?:still )?valid(?: for)?\W*$")


def _term(a: "Agent", text: str, n: int, state: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """A term of the quote: kept as a fact, and no value of the calculation."""
    label = say("유효기간", "validity")
    if _VALID_ASKED.match(text.lower()):
        c = _find(state, label)
        return notes.tell(a, text, n, "fact", say(f"{i18n.josa(label, '은/는')} {c.value}입니다({say.nth(c.from_)}).", f"It is valid for {c.value} (from {say.nth(c.from_)}).")) if c is not None else None
    m = _TERM.match(text) if len(text) <= 80 and not a.open_tasks() and settled.jobs(a.skills, state) else None
    if m is None:
        return None
    g = m.groupdict()
    name, value = (g["name"] or g["en"] or label).strip(), (g["value"] or g["value_en"] or g["until"]).strip()
    old = _find(state, name)
    note = say(" 계산에는 넣지 않았습니다.", " It is not part of any calculation.")
    return notes.keep(a, text, n, "facts", say(f"{i18n.josa(name, '을/를')} {i18n.josa(value, '으로/로')} 적어 두었습니다.", f"Noted: {name} {value}.") + note,
                      [Claim(old.id if old else f"{PREFIX}{n}", ASSUMPTION, value, label=old.label if old else name)], snap=True)


def _shifted(day: datetime.date, m: "re.Match[str]") -> Optional[datetime.date]:
    """`day` moved as "일주일 미뤄줘" or "bring it forward by 3 days" asks."""
    g = m.groupdict()
    word, unit = (g["n"] or g["n_en"]).replace(" ", ""), g["unit"] or g["unit_en"] or ""
    how = g["how"] or f"{g['how_en']} {g['dir'] or ''} {g['late'] or ''} {m.group()}"
    sign = -1 if re.search(r"앞|당겨|당기|\b(?:bring|forward|up|earlier)\b", how) else 1
    if word in _SPANS:
        return day + datetime.timedelta(sign * _SPANS[word])
    if word == "한달":
        return days.add_months(day, sign)
    if word.isdigit() and not unit:
        return None
    count = int(word) if word.isdigit() else _ONE[word]
    if unit.startswith(("개월", "달", "month")):
        return days.add_months(day, sign * count)
    return day + datetime.timedelta(sign * count * (7 if unit.startswith(("주", "week")) else 1))


def _changes(a: "Agent", text: str, n: int, state: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """A fact that became another one, a day that moved, and how long it is until one."""
    got = changed.answer(a, text, n, state, _find, say, PREFIX) if notes.kept(state, PREFIX) and not a.open_tasks() else None
    if got is not None:
        return got
    t = text.lower()
    m = _LEFT.match(t)
    c = _find(state, m.group("name") or m.group("en")) if m else None
    day = changed.day_in(str(c.value)) if c is not None else None
    if c is not None and day is not None:
        left = (day - datetime.date.today()).days
        said = (say(f"{c.label}까지 {left}일 남았습니다({day}).", f"{left} days until the {c.label} ({day}).") if left > 0 else
                say(f"{i18n.josa(c.label, '은/는')} 오늘입니다({day}).", f"The {c.label} is today ({day}).") if left == 0 else
                say(f"{i18n.josa(c.label, '은/는')} {-left}일 지났습니다({day}).", f"The {c.label} was {-left} days ago ({day})."))
        return notes.tell(a, text, n, "fact", said)
    m = _SHIFT.match(t)
    c = _find(state, m.group("name") or m.group("name_en")) if m else None
    day = changed.day_in(str(c.value)) if c is not None else None
    if c is not None and m is not None and day is not None:
        try:
            now = _shifted(day, m)
        except OverflowError:
            now = None
        if now is not None:
            return notes.keep(a, text, n, "facts", say(f"{i18n.josa(c.label, '을/를')} {day}에서 {i18n.josa(str(now), '으로/로')} 옮겼습니다.", f"I moved the {c.label} from {day} to {now}."),
                              [Claim(c.id, ASSUMPTION, now.isoformat(), label=c.label)], snap=True)
    m = _CHANGED.match(text) or _CHANGED_EN.match(text)
    if m is None or a.open_tasks():
        return None
    c, value = _find(state, m.group("name")), m.group("value").strip()
    if c is None or settled.corrections(text, a.skills, state):
        return None
    if value.lower() == str(c.value).lower():
        return notes.tell(a, text, n, "fact", say(f"{i18n.josa(c.label, '은/는')} 이미 {i18n.josa(value, '으로/로')} 기억하고 있습니다.", f"I already have the {c.label} as {value}."))
    return notes.keep(a, text, n, "facts", say(f"{i18n.josa(c.label, '을/를')} {c.value}에서 {i18n.josa(value, '으로/로')} 고쳐 기억하겠습니다.", f"Noted: the {c.label} is {value} now, not {c.value}."),
                      [Claim(c.id, ASSUMPTION, value, label=c.label)], snap=True)


def _key(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^(?:우리|저희|이번|the|our|my)\s+", "", name.lower().strip()))


def _find(state: State, name: str) -> Optional[Claim]:
    """The fact `name` calls: the whole name, or some words of it that only one fact has."""
    held, key = notes.kept(state, PREFIX), _key(name)
    for c in held:
        if _key(c.label) == key:
            return c
    words = [re.sub(r"(?:의|은|는|이|가)$", "", w) if not w.isascii() and len(w) > 2 else w for w in key.split()]
    near = [c for c in held if words and all(w in _key(c.label) for w in words)]
    return near[0] if len(near) == 1 else None


_JOINED_KO = lazy(r"^(?P<a>[^?？\n]{4,80}?)(?:이고|고|이며|며),?\s+(?P<b>[^?？\n]{4,80})$")
_AT = lazy(r"^\W*(?:the |our |my )?(?P<name>[a-z][a-z' -]{1,30}? (?:opens?|closes?|starts?|begins?|ends?)) (?:at|on) (?P<value>[^?\n]{1,40}?)\W*$", re.IGNORECASE)
_AT_ASKED = lazy(r"^\W*(?:when|what time) (?:does|do) (?:the |our |my )?(?P<name>[a-z][a-z' -]{1,30}?) (?P<verb>open|close|start|begin|end)\W*$")
_BARE = lazy(r"^\s*(?:[-*•]\s*)?(?P<name>[^\s\d,.?!=:]{1,10} [^\s\d,.?!=:]{1,10}(?=\s+\d)|[^\s\d,.?!=:]{2,12})\s+(?P<value>[^?？\n]{1,60}?)[\s.!]*$")
_DUTY = lazy(r"(?:이|가|은|는|의)?\s*(?:할|맡은|해야\s?할|하기로\s?한|담당한?)\s?(?:일|거|것|업무|건)$")
_SETTLED = lazy(r"(?:으로|로)\s*(?:확정|결정|정함|정했음|합의)(?:됨|함|했음)?$|\s*(?:확정|결정)$")
_SHOW_HEAD = lazy(r"^\W*(?:회의\s?)?(?P<head>결정\s?사항|합의\s?사항|회의록|메모|공지|정리한\s?(?:거|것|내용)|(?:meeting )?(?:notes|decisions))(?:들)?(?:을|를|은|는|이)?\s*(?:다시\s*|다\s*|전부\s*)?(?:보여|알려|뭐|정리해)[가-힣 ]*\W*$|^\W*(?:show|list)(?: me)? (?:the |our )?(?P<en>(?:meeting )?(?:notes|decisions))\W*$")


def _joined(text: str) -> List[Tuple[str, str]]:
    """Two facts in one sentence: "직원 수는 40명이고 매출은 12억이야"."""
    m = _JOINED_KO.match(text) if len(text) <= 160 else None
    if m is None:
        return []
    pairs = [told(m.group("a") + "이야"), told(m.group("b"))]
    return pairs if all(name and re.search(r"\d", value) for name, value in pairs) else []


def told(text: str) -> Tuple[str, str]:
    """(name, value) of a sentence that states one, or ("", "")."""
    if len(text) > 160 or settled.CHANGE.search(text.lower()):
        return "", ""
    m = _TOLD.match(text) or (_TOLD_EN.match(text) if text.isascii() else None)
    if not m:
        m = _PLACE.match(text) or _SHORT.match(text)   # "창고 코드는 77", "납품은 부산으로"
    if not m:
        return "", ""
    name, value = m.group("name").strip(), m.group("value").strip()
    more = re.match(r"(?P<rest>[^\s\d,.]{1,12}(?: [^\s\d,.]{1,12})?)(?:은|는)\s+(?P<value>\S.*)$", value) if text[m.end("name"):m.end("name") + 1] in "이가" else None
    if more:   # "와이파이 비밀번호는 ...": the 이 is the end of a word
        name, value = f"{name}{text[m.end('name')]} {more.group('rest')}", more.group("value").strip()
    if _NO_NAME.match(name.lower()) or _NO_VALUE.match(value.lower()) or len(name.split()) > 4:
        return "", ""
    return name, value


_TRIP = lazy(r"출장|여행|일정|숙소|호텔|기차|ktx|비행기|예산|\b(?:trip|travel|hotel|train|flight|itinerary)\b")   # what makes a city a trip


def _masked(name: str, say: "inquiry._Words") -> str:
    return say(f"{i18n.josa(name, '은/는')} 비밀번호나 비밀키라서 값을 저장하지 않았습니다. 대화 기록이 Git에 남기 때문입니다. 필요하면 비밀번호 관리 앱에 보관해 주세요.",
               f"I did not store the {name}: it is a password or a key, and this conversation is kept in Git. A password manager is the place for it.")


def _several(a: "Agent", text: str, n: int, state: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """The facts under a heading: "회의 결정사항: 출시일은 5월 2일, 담당자는 민수"."""
    m = _NOTED.match(text)
    pairs = [] if m or a.open_tasks() or settled.owners(a.skills, text) or settled.corrections(text, a.skills, state) else _joined(text)
    if a.open_tasks() and not (m and a.offline) or re.search(r"[?？]", text) or not m and not pairs:
        return None
    for part in re.split(r",(?!\d)|[;\n]+|\.\s+", m.group("body")) if m else ():
        x = _PAIR.match(part) or _BARE.match(part)
        g = x.groupdict() if x else {}
        name, value = ((g["name"] or g["en"]).strip(), _SETTLED.sub("", (g["value"] or g["value_en"]).strip())) if x else ("", "")
        if x and not _NO_NAME.match(name.lower()) and len(name.split()) <= 4:
            pairs.append((name, value))
        elif part.strip():
            return None
    if len(pairs) < 2:
        return None
    claims = []
    for i, (name, value) in enumerate(pairs, 1):
        old = next((c for c in notes.kept(state, PREFIX) if _key(c.label) == _key(name)), None)
        claims.append(Claim(old.id if old else f"{PREFIX}{n}x{i}", ASSUMPTION, value, label=old.label if old else name))
    rows = ", ".join(f"{c.label} {c.value}" for c in claims)
    return notes.keep(a, text, n, "facts", say(f"기억해 두겠습니다: {rows}.", f"I'll remember: {rows}."), claims)


_BOOK = lazy(r"^\W*(?P<when>[^?？]*?)\s*(?P<what>(?:(?<!\S)(?!오늘|내일|모레|\S*(?:에|시|일|때) )[가-힣]{1,8} )?(?:회의|미팅|약속|면담|상담))(?: ?일정)?(?:을|를|이|가|은|는)?\s*(?:하나 ?|좀 ?)?(?:(?:잡아|예약 ?해?|만들어|추가 ?해?|넣어)\s?(?:줘|주세요|줄래|둬)|있어요?|잡혔어|잡았어)\s*(?P<after>[^?？]*?)\W*$"
             r"|^\W*(?:please |can you )?(?:book|schedule|set up|arrange) (?:a |an |the )?(?P<en>(?:[a-z]+ )?(?:meeting|call|appointment))(?: (?:for|on|at) )?(?P<en_when>[^?]*?)\W*$", re.IGNORECASE)
_WHEN = lazy(r"\d\s?(?:시|월|일|분|am|pm|:\d)|오늘|내일|모레|[월화수목금토일]요일|\b(?:today|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.IGNORECASE)


def _booked(a: "Agent", text: str, n: int, state: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """"회의 일정 잡아줘", "내일 3시에 회의 있어": kept as what was said, or asked for when no time was."""
    m = _BOOK.match(text) if len(text) <= 80 else None
    if not m or re.search(r"[,:](?!\d)", text):
        return None
    what = (m.group("what") or m.group("en")).strip()
    when = " ".join(x.strip() for x in (m.group("when"), m.group("after"), m.group("en_when")) if x and x.strip())
    when = re.sub(r"(?:에|으로|로|부터)$", "", when)
    if when and not _WHEN.search(when) or not when and re.search(r"있|잡혔|잡았", text):
        return None
    if not when:
        return notes.tell(a, text, n, "facts", say(f"{i18n.josa(what, '을/를')} 언제로 잡을까요? ‘{i18n.josa(what, '은/는')} 내일 오전 10시야’처럼 날짜와 시각을 알려 주시면 기억하겠습니다. 달력 앱과는 연결되어 있지 않습니다.",
                                                   f"When should the {what} be? Say it like “the {what} is tomorrow at 10 am” and I'll remember it. I am not connected to a calendar app."))
    old = _find(state, what)
    old = old if old is not None and _key(old.label) == _key(what) else None
    return notes.keep(a, text, n, "facts", say(f"기억해 두겠습니다. {i18n.josa(what, '은/는')} {when}입니다. 달력 앱과는 연결되어 있지 않습니다.", f"I'll remember that the {what} is {when}. I am not connected to a calendar app."),
                      [Claim(old.id if old else f"{PREFIX}{n}", ASSUMPTION, when, label=what)])


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    state, t = a.repo.read_state("main"), text.lower()
    say = inquiry._Words(a.lang)
    got = tally.answer(a, text, n, state, say) if notes.kept(state, PREFIX) else None
    if got is not None:
        return got
    got = _term(a, text, n, state, say) or _booked(a, text, n, state, say)
    if got is not None:
        return got
    got = _changes(a, text, n, state, say)
    if got is not None:
        return got
    m = _FORGET.match(t)
    if m:
        c = _find(state, re.sub(r"\s*(?:정보|내용|기록|값)(?:은|는|을|를)?$", "", m.group("name") or m.group("en")))
        if c is not None:
            return notes.keep(a, text, n, "facts", say(f"{i18n.josa(c.label, '을/를')} 지웠습니다.", f"I no longer keep the {c.label}."), drop=[c.id], snap=True)
    m = _SHOW_HEAD.match(t)
    if m:   # what one message noted under a heading, as it is now
        first = [c for c in notes.kept(state, PREFIX) if re.search(r"x\d+$", c.id)]
        last = max((int(re.findall(r"\d+", c.id)[0]) for c in first), default=0)
        rows = [c for c in first if c.id.startswith(f"{PREFIX}{last}x")]
        if rows:
            return notes.tell(a, text, n, "facts", say("기억하고 있는 내용입니다.\n", "Here is what was noted:\n") + "\n".join(f"- {c.label}: {c.value}" for c in rows))
    q = changed.asked(text) if notes.kept(state, PREFIX) else None
    if q is not None and (q.first or q.when):
        name = next((g for g in (m.group("name") for m in [_ASKS_KO.match(q.text) or _ASKS_EN.match(q.text)] if m) if g), q.text)
        c = _find(state, re.sub(r"(?:은|는|이|가)?\W*$", "", name) if not name.isascii() else re.sub(r"^(?:the|our|my) |\W*$", "", name))
        if c is not None:
            return notes.tell(a, text, n, "fact", changed.story(state, c, q, say))
    side = _SIDE.match(t)
    if side:
        c = _find(state, side.group("name") or side.group("en") or side.group("en2"))
        if c is not None:
            return notes.tell(a, text, n, "fact", say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다({say.nth(c.from_)}).", f"The {c.label}: {c.value} (from {say.nth(c.from_)})."))
    m = _AT_ASKED.match(t)
    if m:
        c = _find(state, f"{m.group('name')} {m.group('verb')}s")
        if c is not None:
            return notes.tell(a, text, n, "fact", f"The {c.label} at {c.value} (from {say.nth(c.from_)}).")
    m = _ASKS_KO.match(t) or _ASKS_EN.match(t)
    if m:
        c = _find(state, m.group("name")) or _find(state, _DUTY.sub("", m.group("name")))
        if c is not None:
            if MASK in str(c.value):
                return notes.tell(a, text, n, "fact", _masked(c.label, say))
            nth = say.nth(c.from_)
            return notes.tell(a, text, n, "fact", say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다({nth}).", f"The {c.label} is {c.value} (from {nth})."))
        gone = next((c for c in state if c.id.startswith(PREFIX) and "#" in c.id and _key(c.label) == _key(m.group("name")) and state.get(c.id.partition("#")[0]) is None), None)
        if gone is not None:
            return notes.tell(a, text, n, "fact", say(f"{i18n.josa(gone.label, '은/는')} 지워 달라고 하셔서 기억하고 있지 않습니다.", f"You asked me to forget the {gone.label}, so I don't have it."))
        return None
    got = _several(a, text, n, state, say)
    if got is not None:
        return got
    name, value = told(text)
    at = _AT.match(text) if not name else None
    if at:
        name, value = at.group("name"), at.group("value")
    if not name:
        return None
    if a.open_tasks() and (not a.offline or any(t.skill.interpret(text, "probe", a.repo.read_state(t.branch), 0) or t.skill.refused(text, a.repo.read_state(t.branch)) for t in a.open_tasks())) or any(s.name != "calendar" and not (s.name == "trip" and not _TRIP.search(t)) for s in settled.owners(a.skills, text)) or settled.corrections(text, a.skills, state):
        return None
    if any(s.settled and s.interpret(text, "probe", state, 0) and any(settled._at(w.lower(), t) for i in getattr(s, "inputs", ()) for w in s.names(i["id"]))
           for s in settled.jobs(a.skills, state)):
        return None  # it says a value of finished work
    old = _find(state, name)
    old = old if old is not None and _key(old.label) == _key(name) else None
    claim = Claim(old.id if old else f"{PREFIX}{n}", ASSUMPTION, value, label=old.label if old else name)
    unused = bool(re.search(r"\d", value) and settled.jobs(a.skills, state) and not re.search(r"월|일|시|am|pm|20\d\d", value))
    note = say(" 계산에는 넣지 않았습니다.", " It is not part of any calculation.") if unused else ""
    if MASK in value:
        return notes.keep(a, text, n, "facts", _masked(name, say), [claim])
    if old is not None:
        return notes.keep(a, text, n, "facts", say(f"{i18n.josa(old.label, '을/를')} {old.value}에서 {i18n.josa(value, '으로/로')} 고쳐 기억하겠습니다.", f"Noted: the {old.label} is {value} now, not {old.value}.") + note, [claim])
    return notes.keep(a, text, n, "facts", say(f"기억해 두겠습니다. {i18n.josa(name, '은/는')} {value}입니다.", f"I'll remember that the {name} {'at' if at else 'is'} {value}.") + note, [claim])
