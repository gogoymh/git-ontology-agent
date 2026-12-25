"""Facts that change without being told again: "한 명 나갔어", "일주일 미뤄졌어", "예산이 50만원 깎였어", "moved to May 9".

What changes is one fact the conversation holds (see goa.facts): the one the message names, or the only one of that kind
when it names none; of several, it is asked which. A name no fact has changes nothing, so what happened to somebody else
does not touch the user's own. The new value is written the way the old one was, and the old one stays in the history, where
"원래 출시일이 언제였지?" and "언제 바뀌었어?" find it."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, Callable, List, NamedTuple, Optional, Tuple

from . import arith, days, i18n, inquiry, lists, log, notes
from .ontology import ASSUMPTION, Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("changed")

_N = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_NUM = r"\d{1,6}|한|두|세|네|다섯|여섯"
_NUM_EN = r"\d{1,6}|an?|one|two|three|four|five|six"
_LEAD = r"^\W*(?:(?:참고로|그리고|근데|그런데|아|음|이번에|오늘|어제|방금|드디어)[\s,]+)*"
_WHO = r"(?:(?P<name>[^,.?!]{1,30}?)(?:에서는|에서|은|는|이|가|에)\s+)?"
_END = r"(?:어요?|다|음|습니다|네요?|거든요?|고|지)?\s*[.!~]*\s*$"
_PEOPLE = lazy(_LEAD + _WHO + rf"(?:오늘\s*|이번에\s*|새로\s*)?(?P<n>{_NUM})\s?(?:명|사람|분)(?:이|만|은|을)?\s*(?:더\s*|새로\s*|추가로\s*|또\s*)*"
               r"(?:(?P<out>나갔|나가|퇴사했|퇴사|퇴직했|그만뒀|그만두었|떠났|빠졌|탈퇴했|전학 ?갔|이직했|줄었|관뒀)|(?P<into>들어왔|들어와|합류했|입사했|왔|늘었|충원됐|충원했|뽑았|채용했|전학 ?왔|가입했|추가됐))" + _END)
_PEOPLE_EN = lazy(rf"^\W*(?:(?:in|on|from) (?:the |our |my )?(?P<name>[a-z][a-z' -]{{1,30}}?),? )?(?P<n>{_NUM_EN}) (?:more |new )?(?:person|people|members?|persons|students?|employees?|of (?:us|them))? ?(?:has |have |just )?"
                  r"(?:(?P<out>left|quit|resigned|dropped out|moved away)|(?P<into>joined|came in|signed up|arrived|were hired|was hired))(?: (?:us|the|our|my)(?: [a-z ]{1,20})?)?\W*$")
_SPAN = r"\d{1,3}\s?(?:일|주일?|개월|달)|하루|이틀|사흘|나흘|일주일|이주일|보름|(?:한|두|세)\s?(?:달|주)"
_SLID = lazy(_LEAD + rf"(?:(?P<name>[^,.?!\d]{{1,30}}?)(?:은|는|이|가|을|를)?\s+)?(?P<by>{_SPAN})\s?(?:만큼|더|정도|씩)?\s*(?P<how>미뤄졌|미뤄졌|미뤘|미뤄|밀렸|늦어졌|늦춰졌|늦췄|연기됐|연기했|연기되었|앞당겨졌|앞당겼|당겨졌|당겼|빨라졌)" + _END)
_SLID_EN = lazy(r"^\W*(?:(?:the |our |my )?(?P<name>[a-z][a-z' -]{1,30}?) )?(?:has |have |was |is |got )?(?P<how>slipped|delayed|pushed back|pushed|postponed|moved up|moved forward|moved back|brought forward|slid)(?: (?:back|by|out|forward|up))* (?P<n>\d{1,3}|an?|one|two|three) (?P<unit>days?|weeks?|months?)\W*$")
_DATE_KO = r"(?:\d{4}\s?[-./년]\s?)?\d{1,2}\s?[-./월]\s?\d{1,2}(?:\s?일)?"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_TO_DAY = lazy(_LEAD + rf"(?:(?P<name>[^,.?!\d]{{1,30}}?)(?:은|는|이|가|을|를)\s+)?(?P<day>{_DATE_KO}|(?:다음|다다음) ?(?:주|달)[^,.?!]{{0,10}}?)(?:으로|로)\s*(?:미뤘|미뤄졌|미뤄|연기됐|연기했|늦췄|늦춰졌|앞당겼|앞당겨졌|당겼|당겨졌|옮겼|옮겨졌|바꿨|바뀌었|바뀜|변경됐|변경했|변경|조정됐|조정했)" + _END)
_TO_DAY_EN = lazy(rf"^\W*(?:(?:the |our |my )?(?P<name>[a-z][a-z' -]{{1,30}}?) )?(?:has |have |was |is |got |been |it )*(?:moved|pushed(?: back)?|postponed|changed|rescheduled|brought forward|delayed) (?:back |up )?to (?P<day>{_MONTH} \d{{1,2}}(?:st|nd|rd|th)?(?:,? \d{{4}})?|\d{{4}}-\d{{2}}-\d{{2}})\W*$")
_AMOUNT = lazy(_LEAD + rf"(?P<name>[^,.?!\d]{{1,30}}?)(?:은|는|이|가|도)?\s+(?P<n>{arith.AMOUNT})\s?(?P<pct>%|퍼센트|프로)?(?P<won>원)?(?:이|만큼|나|씩)?\s*(?:더\s*)?(?:(?P<down>깎였|깎였|줄었|내렸|내려갔|떨어졌|감액됐|삭감됐|인하됐|빠졌)|(?P<up>올랐|올라갔|늘었|인상됐|증액됐|추가됐|뛰었))" + _END)
_AMOUNT_EN = lazy(rf"^\W*(?:the |our |my )?(?P<name>[a-z][a-z' -]{{1,30}}?) (?:has |have |was |is |got |just )*(?:(?P<down>cut|dropped|fell|went down|decreased|reduced|lowered)|(?P<up>raised|rose|went up|increased|grew)) (?:by )?[$₩]?(?P<n>{arith.AMOUNT})\s?(?P<pct>%|percent)?(?P<won> ?(?:won|dollars?))?\W*$")
_TO = lazy(_LEAD + r"(?P<rest>[^?？\n]{2,100}?)(?:으로|로)\s*(?:바뀌었|바뀜|바꼈|바꿨|변경됐|변경되었|변경했|교체됐|교체했|옮겼|옮겨졌)" + _END)
_PEOPLE_IN = lazy(r"(?<!\d)(?P<n>\d[\d,]*)(?=\s?(?:명|사람|분|people|persons?|members?|students?|employees?)(?![a-z]))|(?<![가-힣])(?P<w>한|두|세|네|다섯|여섯)(?=\s?(?:명|사람)(?![가-힣]))")
_MONEY_IN = lazy(rf"(?P<n>{arith.AMOUNT})(?P<unit>\s?(?:원|won\b|dollars?\b|%))?")
_WAS = lazy(r"(?<![가-힣])(?:원래|처음(?:에|엔)?|최초|이전|예전|종전|기존|바뀌기 ?전|변경 ?전)(?:에는|에|의|엔)?\s*|\b(?:original(?:ly)?|first|previous(?:ly)?|old|initial(?:ly)?)\b\s*|\bused to be\b|\bbefore (?:it changed|the change)\b")
_WHEN_CHANGED = lazy(r"언제\s*(?:바뀌|바꿨|변경|바뀐|고쳤|정정)|누가 ?바꿨|\bwhen (?:did|was|were) .{0,30}(?:chang|mov|updat)")


class Asked(NamedTuple):
    first: bool      # what it was before it changed
    when: bool       # when it changed
    text: str        # the question without those words


def day_in(value: str) -> Optional[datetime.date]:
    m = lists._ISO.search(lists.dates(value))
    return datetime.date.fromisoformat(m.group()) if m else None


def like(value: str, was: datetime.date, now: datetime.date) -> str:
    """`value` with its day written as `now`, the way it wrote `was`."""
    iso = re.search(r"\d{4}-\d{2}-\d{2}", value)
    if iso:
        return value[:iso.start()] + now.isoformat() + value[iso.end():]
    m = re.search(r"(?:(?P<y>\d{4})\s?년\s?)?\d{1,2}\s?월\s?\d{1,2}\s?일", value)
    if m:
        year = f"{now.year}년 " if m.group("y") or now.year != was.year else ""
        return f"{value[:m.start()]}{year}{now.month}월 {now.day}일{value[m.end():]}"
    m = re.search(rf"(?i)(?P<mon>{_MONTH}) \d{{1,2}}(?:st|nd|rd|th)?(?P<y>,? \d{{4}})?", value)
    if m:
        name = now.strftime("%B" if len(m.group("mon").rstrip(".")) > 3 or now.strftime("%B") == "May" else "%b")
        return f"{value[:m.start()]}{name} {now.day}{f', {now.year}' if m.group('y') or now.year != was.year else ''}{value[m.end():]}"
    return now.isoformat()


def _moved(day: datetime.date, by: str, back: bool) -> Optional[datetime.date]:
    by, sign = re.sub(r"\s+", "", by), -1 if back else 1
    whole = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "일주일": 7, "이주일": 14, "보름": 15}
    if by in whole:
        return day + datetime.timedelta(sign * whole[by])
    m = re.match(r"(\d+|한|두|세)(일|주|개월|달)", by)
    if not m:
        return None
    n = _N.get(m.group(1)) or int(m.group(1))
    if m.group(2) in ("개월", "달"):
        return days.add_months(day, sign * n)
    return day + datetime.timedelta(sign * n * (7 if m.group(2) == "주" else 1))


def _people(value: str, by: int) -> Optional[str]:
    m = _PEOPLE_IN.search(value)
    if not m:
        return None
    n = (_N[m.group("w")] if m.group("w") else int(m.group("n").replace(",", ""))) + by
    return f"{value[:m.start()]}{n}{value[m.end():]}" if n >= 0 else None


def _money(value: str, by: Any, pct: bool) -> Optional[str]:
    m = _MONEY_IN.search(value)
    if not m:
        return None
    now = arith.amount(m.group("n"))
    new = now * (100 + by) / 100 if pct else now + by
    new = int(new) if float(new).is_integer() else round(new, 2)
    if new < 0:
        return None
    text = f"{i18n.number(new // 10000)}만" if re.search(r"[만억]", m.group("n")) and isinstance(new, int) and new % 10000 == 0 and new < 10 ** 8 else i18n.number(new)
    return value[:m.start()] + text + (m.group("unit") or "") + value[m.end():]


def _pick(a: "Agent", text: str, n: int, state: State, name: str, find: Callable[..., Optional[Claim]], fits: Callable[[str], bool], say: "inquiry._Words", prefix: str) -> Tuple[Optional[Claim], Optional[List["Answer"]]]:
    """(the fact that changes, None), or (None, a question when it can be one of several)."""
    if name:
        c = find(state, name)
        return (c if c is not None and fits(str(c.value)) else None), None
    held = [c for c in notes.kept(state, prefix) if fits(str(c.value))]
    if len(held) < 2:
        return (held[0] if held else None), None
    names = [c.label for c in held[-4:]]
    _log.info("req.%d can change one of %d facts: asked which", n, len(held))
    return None, notes.tell(a, text, n, "which", say(f"{', '.join(names)} 가운데 무엇이 바뀌었나요? ‘{i18n.josa(names[-1], '이/가')} {str(text).strip(' .!')}’처럼 알려 주세요. 아직 바꾼 것은 없습니다.",
                                                     f"Which one changed: {i18n.join(names, 'en')}? Nothing was changed yet."))


def answer(a: "Agent", text: str, n: int, state: State, find: Callable[..., Optional[Claim]], say: "inquiry._Words", prefix: str) -> Optional[List["Answer"]]:
    t = text.lower().strip()
    if len(t) > 120 or re.search(r"[?？]|얼마|만약", t) or not notes.kept(state, prefix):
        return None

    def put(c: Claim, value: str) -> List["Answer"]:
        _log.info("req.%d changes the fact %s", n, c.id)
        return notes.keep(a, text, n, "facts", say(f"{i18n.josa(c.label, '을/를')} {c.value}에서 {i18n.josa(value, '으로/로')} 고쳐 기억하겠습니다.", f"Noted: the {c.label} is {value} now, not {c.value}."),
                          [Claim(c.id, ASSUMPTION, value, label=c.label, source_ref=c.source_ref)], snap=True)

    m = _PEOPLE.match(t) or _PEOPLE_EN.match(t)
    if m:
        c, ask = _pick(a, text, n, state, m.group("name") or "", find, lambda v: _PEOPLE_IN.search(v) is not None, say, prefix)
        by = _N.get(m.group("n")) or int(m.group("n"))
        value = _people(str(c.value), -by if m.group("out") else by) if c is not None else None
        return put(c, value) if c is not None and value else ask
    has_day = lambda v: day_in(v) is not None  # noqa: E731
    m = _SLID.match(t) or _SLID_EN.match(t)
    if m:
        c, ask = _pick(a, text, n, state, m.group("name") or "", find, has_day, say, prefix)
        if c is None:
            return ask
        day, g = day_in(str(c.value)), m.groupdict()
        by = g.get("by") or f"{_N.get(g['n']) or g['n']}{ {'d': '일', 'w': '주', 'm': '달'}[g['unit'][0]] }"
        try:
            now = _moved(day, by, bool(re.search(r"당|빨라|up|forward", g["how"]))) if day else None
        except OverflowError:
            now = None
        return put(c, like(str(c.value), day, now)) if now and day else None
    m = _TO_DAY.match(t) or _TO_DAY_EN.match(t)
    if m:
        c, ask = _pick(a, text, n, state, m.group("name") or "", find, has_day, say, prefix)
        day = day_in(m.group("day"))
        if c is not None and day is not None:
            return put(c, like(str(c.value), day_in(str(c.value)) or day, day))
        if ask is None and m.group("name") and day is not None and not t.isascii() and find(state, m.group("name")) is None:
            name, value = m.group("name").strip(), m.group("day").strip()   # a day nobody told before: a fact of its own
            return notes.keep(a, text, n, "facts", say(f"기억해 두겠습니다. {i18n.josa(name, '은/는')} {value}입니다.", f"I'll remember that the {name} is {value}."), [Claim(f"{prefix}{n}", ASSUMPTION, value, label=name)])
        return ask
    m = _AMOUNT.match(t) or _AMOUNT_EN.match(t)
    if m:
        c = find(state, m.group("name"))
        try:
            by = arith.amount(m.group("n"))
            value = _money(str(c.value), -by if m.group("down") else by, bool(m.group("pct"))) if c is not None else None
        except arith.ParseError:
            value = None
        return put(c, value) if c is not None and value else None
    m = _TO.match(str(text).strip())
    if m:   # "회의 장소 5층으로 변경됐어": the name of a fact, with no particle after it
        rest = m.group("rest").strip()
        for c in sorted(notes.kept(state, prefix), key=lambda c: -len(c.label)):
            if rest.startswith(c.label + " ") and rest[len(c.label):].strip():
                return put(c, rest[len(c.label):].strip())
    return None


def asked(text: str) -> Asked:
    """What of a question asks for the history of a fact."""
    t = text.lower().strip()
    when = _WHEN_CHANGED.search(t)
    if when:
        parts = [p for p in re.split(r"(?<=[?？.!])\s+", t) if p and not _WHEN_CHANGED.search(p)]
        t = " ".join(parts) or re.sub(r"(?:은|는|이|가)?\s*언제\s*\S+\s*[?？]*$", "", t)
        t = re.sub(r"^\W*when (?:did|was|were) |\s+(?:changed?|moved?|updated?)\W*$", "", t)
    left = _WAS.sub("", t, count=1)
    return Asked(left != t, when is not None, left)


def story(state: State, c: Claim, q: Asked, say: "inquiry._Words") -> str:
    """What `c` was before, or when it changed, from the history the state keeps."""
    past = sorted((x for x in state if x.id.startswith(c.id + "#") and x.value != c.value), key=lambda x: x.at)
    if not past:
        return say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다. {say.nth(c.from_)}에서 말씀하신 뒤로 바뀐 적이 없습니다.", f"The {c.label} is {c.value}. It has not changed since {say.nth(c.from_)}.")
    if q.when:
        return say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다. {say.nth(c.from_)}에서 {past[-1].value}에서 바뀌었습니다.", f"The {c.label} is {c.value}. It changed from {past[-1].value} in {say.nth(c.from_)}.")
    was = past[0]
    return say(f"{i18n.josa(c.label, '은/는')} 원래 {was.value}이었습니다({say.nth(was.from_)}). {say.nth(c.from_)}에서 {i18n.josa(str(c.value), '으로/로')} 바뀌었습니다.",
               f"The {c.label} was {was.value} at first ({say.nth(was.from_)}). It became {c.value} in {say.nth(c.from_)}.")


__all__ = ["Asked", "answer", "asked", "day_in", "like", "story"]
