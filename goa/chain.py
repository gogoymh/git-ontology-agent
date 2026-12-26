"""A sum that goes on from the last one: "거기서 3만원 빼면?", "그걸 4로 나누면?", "20%는?", "런던은?", "평일만 세면?".

What the last answer was worked out from is in its trailers: `Asks` is the question and `Worth` its value, or its values. A
follow-up is either one more step on that value or the same question with one part of it changed, and only when the whole
message is one of the two. A question about the work there is asked again of the work as it is now. Nothing is stored; with
more than one value to go on from the user is asked which."""
from __future__ import annotations

import datetime
import re
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Callable, List, NamedTuple, Optional, Tuple

from . import calculator, clock, i18n, inquiry, listask, log, notes, numerals, settled
from .calculator import _A, _amt, _n
from .intake import Message, whole
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("chain")
daily, everyday, household, instant, plainsums, stats, sums = later("daily"), later("everyday"), later("household"), later("instant"), later("plainsums"), later("stats"), later("sums")
MAX_CHARS = 60
MAX_ASKED = 300

_LEAD = r"^\W*(?:(?:그럼|그러면|근데|그런데|그리고|그다음|이제|또|아|음|자|and|then|so|ok(?:ay)?|now|what about|how about)[\s,]+)*"
_REF = r"(?:(?:거기|여기|그거|그것|그걸|이거|이것|이걸|(?:그|이|방금|나온|위)\s?(?:값|금액|결과|답|숫자|수)|결과|답)(?:에다가?|에서|에|서|을|를|의|은|는|이|가|로)?(?:\s*또)?\s+)"
_WON = r"\s?(?:원|달러|유로|엔|won|dollars?|krw|usd)?"
_FOR = r"(?:(?:부가세|부가가치세|vat|세금|소득세|수수료|할인|쿠폰|배송비|팁|봉사료|이자|보너스|여유분|예비비)(?:를|을|로|으로)?\s*)"
_PC = r"\s?(?:%|퍼센트|프로|percent)"
_KO_END = r"(?:\s*(?:얼마[가-힣]*|몇[가-힣 ]*|어떻게 ?돼|계산해 ?줘|알려 ?줘))?\s*[?？.!~]*$"
_MINUS_KO = r"(?:빼|뺀|제하|제외하|깎|차감하|떼|할인하|공제하|덜)"
_PLUS_KO = r"(?:더하|더해|추가하|추가해|보태|얹|합치|합하|붙이|올리|포함하|포함해)"
_DO_KO = r"(?:면|고 ?나면|[가-힣]{0,2}\s?(?:줘요?|주세요|봐)|자)?"
_SPAN_KO = r"(?:(?P<h>\d{1,4})\s?시간)?\s*(?:(?P<m>\d{1,4})\s?분)?(?P<half>\s?반)?"

_STEP = lazy(rf"{_LEAD}(?P<ref>{_REF})?(?:추가로\s*|다시\s*)?(?P<for>{_FOR})?(?P<x>{_A})(?P<pc>{_PC})?(?(pc)|{_WON})(?:을|를|만|씩)?\s*(?:더\s*|또\s*|추가로\s*)?(?:(?P<minus>{_MINUS_KO})|(?P<plus>{_PLUS_KO})){_DO_KO}{_KO_END}")
_MORE = lazy(rf"{_LEAD}(?P<ref>{_REF})?(?P<x>{_A})(?P<pc>{_PC})?(?(pc)|{_WON})\s*(?:더|추가)(?:로|요)?{_KO_END}")
_BY = lazy(rf"{_LEAD}(?P<ref>{_REF})?(?:(?P<x>{_A})\s?(?P<u>명|사람|개월|일|개|등분|주|번)?(?:이서|이|으로|로|을|를|에|에게|가)?|(?P<half>반|절반)(?:으로)?)\s*(?:똑같이\s*)?(?:(?P<div>나누|나눠|쪼개)|(?P<mul>곱하|곱해)){_DO_KO}(?:\s*(?:1|한)?\s?(?:인|명|사람|개)\s?당)?{_KO_END}")
_TIMES = lazy(rf"{_LEAD}(?P<ref>{_REF})?(?:(?P<x>{_A})|(?P<w>두|세|네|다섯|열))\s?배(?:로)?(?:이?면|는|은|하면|로 ?하면)?{_KO_END}|{_LEAD}(?P<ref2>{_REF})(?:의\s*)?(?P<half>절반|반)(?:은|이면|만|으로)?{_KO_END}")
_OF = lazy(rf"{_LEAD}(?P<ref>{_REF})(?P<x>{_A}){_PC}(?:만)?(?:은|는|이면|면)?{_KO_END}")
_ROUND = lazy(rf"{_LEAD}(?:{_REF})?(?:(?:소수점?\s*(?:아래\s*)?(?P<d>\d{{1,2}}|첫째|둘째|셋째)\s?(?:째\s*)?(?:자리)(?:까지|에서|로)?|1?(?P<unit>십|백|천|만|십만|백만|일|1|10|100|1000|10000)\s?(?:원\s*)?(?:단위|자리)(?:로|에서|까지)?|정수로|소수점(?:은|을)?)\s*)?(?:(?P<how>반올림|올림|버림|절사|내림)(?:하|해|으로|을)?|떼고|없이|만|보여|알려)[가-힣 ]*\W*$")
_EN = lazy(rf"{_LEAD}(?:(?P<minus>minus|less|subtract|take away|take off|take)|(?P<plus>plus|add)|(?P<div>divide(?:d)?(?: (?:it|that|this))?(?: by)?|split(?: (?:it|that|this))?(?: (?:by|between|among))?)|(?P<mul>times|multiply(?: (?:it|that|this))?(?: by)?|multiplied by)) (?:an?other |a )?[₩$]?(?P<x>{_A})(?P<pc>{_PC})?(?(pc)|{_WON})(?: (?:from|to|off) (?:it|that|this))?(?: (?:more|people|ways|tax|vat|tip|discount|for (?:tax|tip|shipping)))?(?: (?:to|from) (?:it|that|this))?\W*$")
_EN_ROUND = lazy(rf"{_LEAD}(?:please )?round(?:ed)?(?: (?:it|that|this))?(?: (?P<way>up|down|off))?(?: to (?:(?:the )?(?P<unit>nearest (?:whole number|integer|ten|hundred|thousand)|whole number)|(?P<d>\d{{1,2}}|one|two) decimals?(?: places?)?))?(?: please)?\W*$")
_EN_HALF = lazy(rf"{_LEAD}(?:(?:what(?:['’]s| is) )?(?P<half>half)(?: (?:of )?(?:it|that|this))?|(?P<twice>double)(?: (?:it|that|this))|(?:what(?:['’]s| is) )?(?P<x>{_A}){_PC} of (?:it|that|this))\W*$")
_TIME = lazy(rf"{_LEAD}(?P<ref>{_REF})?{_SPAN_KO}(?:을|를|만)?\s*(?:더|(?P<minus>빼|덜|줄이)|(?P<plus>더하|더해|추가|늘리))[가-힣 ]*\W*$")
_DAYS = lazy(rf"{_LEAD}{_REF}(?P<x>\d{{1,5}})\s?(?P<u>일|주)\s*(?:(?P<back>전|빼)|더|뒤|후|지나)[가-힣 ]*\W*$")

_PUT = lazy(rf"{_LEAD}(?:(?P<word>[가-힣]{{1,8}}?)(?:을|를|이|가|은|는|에)?\s+)?(?P<x>[₩$]?{_A})(?P<u>\s?(?:%|퍼센트|프로|㎡|[가-힣]{{1,4}}?|percent|won|dollars?|euros?|people|days?|weeks?|months?|years?|kg|km|cm|g|m|l|ml|miles?|lbs?|pounds?|cups?|hours?|minutes?))?"
            rf"(?:\s*(?:뒤|후|전))?(?:은|는|이면|면|으로|로|일\s?때|이라면|라면|짜리는|이서|이|하면)?\s*(?:(?:으로|로)?\s*(?:하|줄이|늘리|바꾸|올리|내리|나누|쓰|이용하)면)?{_KO_END}")
_PLACE = lazy(rf"{_LEAD}(?:what time is it in |in )?(?P<p>{clock._WORDS})(?:은|는|이면|면|에서는|에선|에서|로는)?(?:\s*몇\s?시[가-힣 ]*)?(?: time)?\W*$")
_WEEKDAYS = lazy(rf"{_LEAD}(?P<w>평일|주중|영업일|근무일|주말)(?:만|은|는|으로|로)?\s*(?:세|따지|치|계산하|보|하)?(?:면|이면)?{_KO_END}")
_NUMS = {"두": 2, "세": 3, "네": 4, "다섯": 5, "열": 10}
_UNITS = {"십": 10, "백": 100, "천": 1000, "만": 10000, "십만": 100000, "백만": 1000000, "일": 1, "ten": 10, "hundred": 100, "thousand": 1000}


class Step(NamedTuple):
    """One more step on a value: what it makes of it, and how that is written."""
    of: Callable[[Fraction], Fraction]
    how: Callable[[str], str]
    points: bool      # it says "거기서": it can only be about the last answer


class Plan(NamedTuple):
    step: Optional[Step]
    asks: str         # the whole question asked again, when it is no step
    values: List[Tuple[Fraction, str]]
    work: bool        # the last answer was about the work there is
    of: str = ""      # "work" when the value came from it, however many steps ago


# --- what an answer is worth ------------------------------------------------------------------------------------------------------
_SHOWN = lazy(r"(?<![\d,.\-/])(?:[₩$])?(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(?![\d,]*\d)\s?(원|달러|유로|%|㎡|평|시간|분|일|명|개|km|kg|cm|won|dollars?|percent|보|g|m)?")
_CLOCKED = lazy(r"^\W*(?:that is )?(?:(\d+)(?:시간| hours?)(?:\s?(\d+)(?:분| minutes?))?|(\d+)(?:분| minutes?))(?=\W|입니다)")
_DATED = lazy(r"^\W*(?:that is )?(\d{4}-\d{2}-\d{2})")
_SUM_END = lazy(r"입니다|합니다|(?<!\d)\.(?!\d)|\.(?=\s|$)|\(")


def worth(said: str) -> str:
    """The value, or the values, the first sentence of a sum gives, as the trailer keeps them: "150000 원"."""
    low = said.lower()
    m = _CLOCKED.match(low)
    if m:
        return f"{int(m.group(1) or 0) * 60 + int(m.group(2) or m.group(3) or 0)} min"
    m = _DATED.match(low)
    if m:
        return f"{m.group(1)} day"
    end = _SUM_END.search(low)
    found = [f"{x.group(1).replace(',', '')} {x.group(2) or ''}".strip() for x in _SHOWN.finditer(re.sub(r"^1인당 ", "", low[:end.start()] if end else low))]
    return " | ".join(dict.fromkeys(found[:8]))


def tell(a: "Agent", text: str, n: int, said: str, asks: str = "", value: str = "", of: str = "") -> List["Answer"]:
    """A sum as the answer, with what a follow-up needs to go on from it; `of` says that it began with a value of the work there is."""
    asked = " ".join((asks or str(text)).split())
    exact = calculator.last_value()
    shown = value or worth(said)
    if not value and exact is not None and shown and "|" not in shown and not shown.endswith(("min", "day")):
        head, _, unit = shown.partition(" ")
        if abs(Fraction(head) - exact) < Fraction(1, 100):
            shown = f"{exact} {unit}".strip()
    return notes.tell(a, text, n, "sum", said, "main", **{k: v for k, v in {"Asks": asked if len(asked) <= MAX_ASKED else "", "Worth": shown[:200], "Of": of}.items() if v})


def _values(kept: str) -> List[Tuple[Fraction, str]]:
    out = []
    for x in kept.split(" | "):
        head, _, unit = x.strip().partition(" ")
        try:
            out.append((Fraction(datetime.date.fromisoformat(head).toordinal()) if unit == "day" else Fraction(head), unit))
        except (ValueError, ZeroDivisionError):
            continue
    return out


# --- one more step ----------------------------------------------------------------------------------------------------------------
def _step(t: str, unit: str) -> Optional[Step]:
    if unit == "day":
        m = _DAYS.match(t)
        if not m:
            return None
        k = int(m.group("x")) * (7 if m.group("u") == "주" else 1) * (-1 if m.group("back") else 1)
        return Step(lambda v: v + k, lambda v: f"{v} {'+' if k > 0 else '−'} {abs(k)}", True)
    if unit == "min":
        m = _TIME.match(t)
        if m and (m.group("h") or m.group("m")):
            k = int(m.group("h") or 0) * 60 + (30 if m.group("half") else int(m.group("m") or 0))
            k = -k if m.group("minus") else k
            return Step(lambda v: v + k, lambda v: "", True)
    m = _ROUND.match(t) or _EN_ROUND.match(t)
    if m:
        return _rounded(m, t)
    m = _TIMES.match(t)
    if m:
        k = Fraction(1, 2) if m.group("half") else Fraction(_NUMS[m.group("w")]) if m.group("w") else _amt(m.group("x"))
        return Step(lambda v: v * k, lambda v: f"{v} × {_n(k)}", bool(m.group("ref") or m.group("ref2")))
    m = _BY.match(t)
    if m:
        x = Fraction(2) if m.group("half") else _amt(m.group("x"))
        return _of(x, "/" if m.group("div") else "*", bool(m.group("ref")))
    m = _OF.match(t)
    if m:
        x = _amt(m.group("x"))
        return Step(lambda v: v * x / 100, lambda v: f"{v} × {_n(x)}%", True)
    m = _STEP.match(t) or _MORE.match(t)
    if m:
        minus = bool(m.groupdict().get("minus"))
        cuts = re.search(r"세금|소득세|수수료|할인|쿠폰", m.groupdict().get("for") or "") and not m.groupdict().get("plus")
        return _of(_amt(m.group("x")), ("-" if minus or cuts else "+") + ("%" if m.group("pc") else ""), bool(m.group("ref")))
    m = _EN_HALF.match(t)
    if m:
        k = Fraction(1, 2) if m.group("half") else Fraction(2) if m.group("twice") else _amt(m.group("x")) / 100
        return Step(lambda v: v * k, lambda v: f"{v} × {_n(k)}", True)
    m = _EN.match(t)
    if m:
        op = "-" if m.group("minus") else "+" if m.group("plus") else "/" if m.group("div") else "*"
        if m.group("pc") and op in "/*":
            return None
        return _of(_amt(m.group("x")), op + ("%" if m.group("pc") else ""), bool(re.search(r"\b(?:it|that|this)\b", t)))
    return None


def _of(x: Fraction, op: str, points: bool) -> Step:
    if op.endswith("%"):
        sign = -1 if op[0] == "-" else 1
        return Step(lambda v: v * (100 + sign * x) / 100, lambda v: f"{v} {'−' if sign < 0 else '+'} {_n(x)}%", points)
    return {"+": Step(lambda v: v + x, lambda v: f"{v} + {_n(x)}", points), "-": Step(lambda v: v - x, lambda v: f"{v} − {_n(x)}", points),
            "*": Step(lambda v: v * x, lambda v: f"{v} × {_n(x)}", points), "/": Step(lambda v: v / x, lambda v: f"{v} ÷ {_n(x)}", points)}[op]


def _rounded(m: Any, t: str) -> Optional[Step]:
    g = m.groupdict()
    how = g.get("how") or {"up": "올림", "down": "버림"}.get(g.get("way") or "", "")
    d = g.get("d")
    if not how and not g.get("unit") and not d and not re.search(r"round|정수|소수점", t):
        return None
    unit = (g.get("unit") or "").replace("nearest ", "")
    size = Fraction(_UNITS.get(unit) or (int(unit) if unit.isdigit() else 1))
    if d:
        places = {"첫째": 1, "둘째": 2, "셋째": 3, "one": 1, "two": 2}.get(d) or int(d)
        # "소수점 둘째 자리에서 반올림" drops that place; "둘째 자리까지" keeps it
        size = Fraction(1, 10 ** (places - 1 if "자리에서" in t.replace(" ", "") else places))
    elif unit in _UNITS and re.search(r"자리\s?에서", t):
        size *= 10

    def done(v: Fraction) -> Fraction:
        q = v / size
        low = q.numerator // q.denominator
        return size * (low if how in ("버림", "절사", "내림") else low + (q != low) if how == "올림" else low + (q - low >= Fraction(1, 2)))
    return Step(done, lambda v: "", True)


# --- the same question with one part changed ---------------------------------------------------------------------------------------
_SAME = [{"원", "won"}, {"달러", "dollar", "dollars"}, {"%", "퍼센트", "프로", "percent"}, {"일", "day", "days"}, {"명", "사람", "people"}, {"개월", "달", "month", "months"}, {"년", "year", "years"}]


def _kin(x: str, y: str) -> bool:
    return x == y or any(x in s and y in s for s in _SAME)


def _changed(t: str, asked: str) -> str:
    """`asked` with the one part `t` names put in its place, or "" when none, or more than one, can be meant."""
    low = asked.lower()
    m = _WEEKDAYS.match(t)
    if m:
        hit = re.search(r"\s*(?:며칠|몇 ?일)", low)
        if not hit or re.search(r"평일|주중|영업일|주말", low):
            return re.sub(r"평일|주중|영업일|근무일|주말", m.group("w"), asked, count=1) if hit else ""
        return f"{asked[:hit.start()]} {m.group('w')}만{asked[hit.start():]}"
    m = _PLACE.match(t)
    if m:
        spots = [x for x in re.finditer(clock._PLACE, low) if x.group(1) != m.group("p")]
        if not re.search(r"몇 ?시|시간으로|\btime\b", low) or not spots:
            return ""
        spot = next((x for x in spots if re.search(r"(?:은|는)$", x.group())), spots[-1] if re.search(r"[가-힣]", low) else spots[0])
        put = m.group("p") + (i18n.josa(m.group("p"), "은/는")[len(m.group("p")):] if re.search(r"(?:은|는)$", spot.group()) else spot.group()[len(spot.group(1)):])
        return asked[:spot.start()] + put + asked[spot.end():]
    m = _PUT.match(t)
    if not m:
        return ""
    unit, word = re.sub(r"\s", "", m.group("u") or ""), m.group("word") or ""
    if word and word not in low:
        return ""
    if re.search(r"[₩$]", m.group("x")):
        unit = "달러" if "$" in m.group("x") else "원"
    spots = []
    for x in re.finditer(rf"(?<![\d.,:/-])[₩$]?(?:{_A})(?![\d:]|\s?[:/]\s?\d)\s?(?P<u>%|㎡|[가-힣]+|[a-z]+)?", low):
        own = x.group("u") or ""
        if x.group().lstrip().startswith("$"):
            own = "달러"
        if unit and own and (own.startswith(unit) or any(own.startswith(k) for s in _SAME if unit in s for k in s)) or not unit and not own:
            spots.append(x)
    if len(spots) > 1 and word:
        spots = [x for x in spots if low[:x.start()].rstrip().endswith(word)] or spots
    if len(spots) != 1:
        return ""
    x = spots[0]
    number = re.match(rf"[₩$]?(?:{_A})", x.group()).group()  # type: ignore[union-attr]
    own = "₩" if number.startswith("₩") else "$" if number.startswith("$") else ""
    return asked[:x.start()] + own + m.group("x").lstrip("₩$").strip() + asked[x.start() + len(number):]


# --- reading and answering ---------------------------------------------------------------------------------------------------------
_KINDS = ("sum", "value", "list", "table", "share", "ask", "stat")


def read(a: "Agent", text: str) -> Optional[Plan]:
    """How `text` goes on from the last answer, or None when it does not."""
    if len(text) > MAX_CHARS or "\n" in text or getattr(a._now, "chained", False):
        return None
    sha, last = next(iter(notes.replies(a)), ("", {}))
    kind = last.get("Inquiry", "")
    if not kind or kind in ("which", "unsure", "keep", "undo", "redo", "what-if") or any(last.get(k) for k in ("Unclear", "Waits", "Holds", "Clarify")):
        return None
    t = numerals.plain(" ".join(re.sub(r"(?<![\d가-힣])(만|천)(?=\s?원)", r"1\1", text.lower()).split()))
    work = kind != "sum" or not last.get("Asks")
    try:
        asked = last.get("Asks") or " ".join(a.repo.show(sha, "user.txt").split())
        values = _values(last.get("Worth") or (worth(a.repo.show(sha, "answer.txt")) if work else ""))
    except RuntimeError:
        return None
    if a._jobs() and not re.match(_LEAD + _REF, t) and settled.owners(a.skills, text):
        return None   # it names a value of the work there is
    step = _step(t, values[0][1] if values else "")
    if step is not None and (step.points or not work):
        return Plan(step, "", values, work, "work" if work else last.get("Of", "")) if values else None
    again = _changed(t, asked) if len(asked) <= MAX_ASKED else ""
    if not again or again == asked or work and not inquiry._asks(asked.lower()):
        return None
    return Plan(None, again, values, work)


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    got = read(a, text)
    if got is None:
        return None
    say = inquiry._Words(a.lang)
    if got.step is not None:
        if len(got.values) > 1:
            shown = ", ".join(_shown(v, u, say) for v, u in got.values)
            _log.info("req.%d goes on from an answer with %d values: asked which", n, len(got.values))
            return notes.tell(a, text, n, "which", say(f"앞선 답에 값이 여러 개라 어느 것으로 계산할지 알 수 없습니다: {shown}. ‘{_n(got.values[0][0])}에서 10,000 빼면?’처럼 값을 함께 적어 주세요.",
                                                       f"The last answer has several values, so I can't tell which one you mean: {shown}. Please write the value too, like “{_n(got.values[0][0])} minus 10,000”."))
        v, unit = got.values[0]
        try:
            end = got.step.of(v)
            said = _shown(end, unit, say)
        except ZeroDivisionError:
            return notes.tell(a, text, n, "sum", say("0으로 나눌 수 없습니다. 나누는 수를 확인해 주세요.", "That divides by zero. Please check the number."))
        except (ValueError, OverflowError):
            return None
        if unit in ("원", "won") and end.denominator != 1 and got.step.how(""):
            end = Fraction(round(end))
            said = _shown(end, unit, say)
        how = got.step.how(_n(v)) if unit != "day" else ""
        _log.info("req.%d goes on from the last sum", n)
        kept = f"{datetime.date.fromordinal(int(end)).isoformat()} day" if unit == "day" else f"{end} {unit}".strip()
        return tell(a, text, n, say(f"{said}입니다.{f' {how} = {_n(end)}' if how else ''}", f"That is {said}.{f' {how} = {_n(end)}' if how else ''}"), asks=f"{end.numerator if end.denominator == 1 else _n(end)}{unit if unit in ('원', '달러', '%') else ''}", value=kept, of=got.of)
    _log.info("req.%d asks the last question again as %r", n, got.asks)
    if not got.work:
        for reader in (daily.answer, household.answer, listask.once, calculator.answer, stats.answer, everyday.answer, instant.answer, sums.answer, plainsums.answer):
            said = reader(got.asks, a.lang)
            if said:
                return tell(a, text, n, said, asks=got.asks)
        return None
    from . import dialog
    a._now.chained = True   # the question written out is no follow-up itself
    try:
        a._now.asks = got.asks
        asked = Message(got.asks, whole(text), getattr(text, "redacted", False))
        return dialog.answer(a, asked, n)
    finally:
        a._now.chained = False
        a._now.asks = ""


def _shown(v: Fraction, unit: str, say: Any) -> str:
    if unit == "day":
        d = datetime.date.fromordinal(int(v))
        return f"{d.isoformat()} {calculator._DAYS_KO[d.weekday()]}요일" if say.ko else f"{d.isoformat()}, a {calculator._DAYS_EN[d.weekday()]}"
    if unit == "min":
        sign, (h, m) = "-" if v < 0 else "", divmod(abs(int(v)), 60)
        return sign + (" ".join(x for x in (f"{h}시간" if h else "", f"{m}분" if m or not h else "") if x) if say.ko else f"{h} h {m} min")
    unit = {"원": "won", "달러": "dollars"}.get(unit, unit) if not say.ko else unit
    return _n(v) + (f" {unit}" if unit.isascii() and unit.isalpha() else unit)


__all__ = ["Plan", "answer", "read", "tell", "worth"]
