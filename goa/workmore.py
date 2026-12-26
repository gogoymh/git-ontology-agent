"""More that people say of work there is: a loan paid faster, a payslip before tax, a category of spending, a stage put
between two others, stock set to another item's, a to-do no longer needed.

A change becomes the plain messages GOA reads ("테스트를 8일 늦춰줘"); a question is worked out from the values there are and
stores nothing; what GOA has no rule for is kept as a fact and said not to be part of the sum."""
from __future__ import annotations

import datetime
import math
import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Tuple, Union

from . import i18n, inquiry, lists, log, notes, plainsums, todo
from .ontology import ASSUMPTION, Claim, State
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("workmore")
facts = later("facts")
MAX_CHARS = 140
_WON = r"[₩$]?\d[\d,.]{0,15}\s?(?:억|천만|백만|십만|만|천)?(?:\s?\d{1,4}\s?천)?\s?(?:원|won|dollars?)?"
_KO_N = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "일주일": 7, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5, "one": 1, "a": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_LONG = r"(?:하루|이틀|사흘|나흘|닷새|일주일|\d{1,3}\s?일)"
_LONG_EN = r"(?:a|one|two|three|four|five|\d{1,3}) days?"


class Say(NamedTuple):
    ko: str
    en: str


class Keep(NamedTuple):
    """A fact to be kept: its name and value, and what is said of it."""
    name: str
    value: str
    said: Say


Got = Union[Say, Keep, List[str], None]


def _n(x: Any, places: int = 0) -> str:
    x = round(float(x), places)
    return i18n.number(int(x) if float(x).is_integer() else x)


def _amount(text: str) -> float:
    return plainsums.amount(text).value


def _days(word: str) -> int:
    w = word.strip()
    return _KO_N.get(w) or _KO_N.get(w.split()[0]) or int(re.sub(r"\D", "", w) or 0)


def _held(a: "Agent", name: str) -> Tuple[Any, Dict[str, Any]]:
    """The newest work of `name`, and its values by their short names."""
    for j in a._jobs():
        if j.skill.name.partition("@")[0] == name and isinstance(j.skill, SpecSkill):
            state = inquiry._finish(j.skill, j.state.copy())
            at = j.skill.name.partition("@")[2]
            return j, {c.id.partition("@")[0]: c.value for c in state if "#" not in c.id and c.id.partition("@")[2] == at}
    return None, {}


def _list(a: "Agent", *kinds: Any) -> Tuple[Any, List[Tuple[int, str]], Dict[str, Any]]:
    for j in a._jobs():
        if isinstance(j.skill, lists.ListSkill) and j.skill.kind in kinds:
            state = inquiry._finish(j.skill, j.state.copy())
            p, at = j.skill._prefix, j.skill.name.partition("@")[2]
            return j, list(j.skill.items), {c.id[len(p):].partition("@")[0]: c.value for c in state if c.id.startswith(p) and "#" not in c.id and c.id.partition("@")[2] == at}
    return None, [], {}


def _item(items: List[Tuple[int, str]], said: str) -> Optional[Tuple[int, str]]:
    w = re.sub(r"^the ", "", " ".join(said.lower().split()))
    hit = [x for x in items if x[1].lower() == w] or [x for x in items if x[1].isascii() and x[1].lower().rstrip("s") == w.rstrip("s")]
    return hit[0] if len(hit) == 1 else None


# --- a loan ------------------------------------------------------------------------------------------------------------------------
_PAY = lazy(rf"(?:매달|매월|한 ?달에|월)\s*(?P<n>{_WON})씩?\s*(?:을\s*)?(?:갚|상환|내|넣)[가-힣]{{0,4}}\s*[,]?\s*(?:몇 ?(?:년|개월|달)|얼마나|언제)|\bhow (?:long|many (?:years|months))\b[a-z' ]{{0,50}}?(?:at|with|paying|pay|if i pay) (?P<n2>{_WON}) (?:a|per|each|every) month|\b(?:pay|paying|paid) (?P<n3>{_WON}) (?:a|per|each|every) month\b.{{0,30}}\bhow (?:long|many)\b")
_EVENLY = lazy(r"원금 ?균등(?:\s?상환)?(?:으로|로)?\s*(?:바꿔|변경|해|갚을|하자|할게|할래)|\b(?:switch|change|make it|use|go) (?:it )?(?:to |with )?(?:an? )?equal[- ]principal\b")
_GRACE = lazy(r"거치(?: ?기간)?(?:은|을|이|를)?\s*(?P<y>\d{1,2})\s?(?P<u>년|개월)|(?P<y2>\d{1,2})\s?(?P<u2>년|개월)\s*거치|\b(?P<y3>\d{1,2})[- ](?P<u3>year|month)s?(?: of)? (?:grace period|interest[- ]only)|\bgrace period (?:of|to|is) (?P<y4>\d{1,2}) (?P<u4>year|month)")


def _loan(a: "Agent", t: str) -> Got:
    pay, even, grace = _PAY.search(t), _EVENLY.search(t), _GRACE.search(t)
    if not (pay or even or grace):
        return None
    job, v = _held(a, "loan")
    p, rate, years = (v.get(f"loan.{x}") for x in ("amount", "rate", "years"))
    if job is None or any(type(x) not in (int, float) for x in (p, rate, years)):
        return None
    r, months = rate / 1200, int(round(years * 12))
    if pay:
        x = _amount(next(g for g in pay.groups() if g))
        if x <= p * r:
            return Say(f"매달 이자만 {_n(p * r)}이라 {_n(x)}씩 갚으면 원금이 줄지 않습니다. 저장된 값은 그대로입니다.", f"The interest alone is {_n(p * r)} a month, so {_n(x)} never pays the loan off. Nothing was changed.")
        k = math.ceil((-math.log(1 - p * r / x) / math.log(1 + r) if r else p / x) - 1e-9)
        y, m = divmod(k, 12)
        long_ = " ".join(w for w in (f"{y}년" if y else "", f"{m}개월" if m else "") if w)
        return Say(f"매달 {_n(x)}씩 갚으면 {long_}({k}개월) 걸립니다. 대출금 {_n(p)}, 금리 {_n(rate, 2)}% 기준이고 저장된 값은 그대로입니다.",
                   f"At {_n(x)} a month it takes {y} years and {m} months ({k} payments), for {_n(p)} at {_n(rate, 2)}%. Nothing was changed.")
    if even:
        part = p / months
        return Keep("상환 방식" if a.lang == "ko" else "repayment method", "원금균등" if a.lang == "ko" else "equal principal",
                    Say(f"원금균등이면 첫 달에 {_n(part + p * r)}, 마지막 달에 {_n(part + part * r)}을 내고 총 이자는 {_n(p * r * (months + 1) / 2)}입니다. 상환 방식은 적어 두었고, 저장된 상환 계획은 원리금균등 계산 그대로입니다.",
                        f"With equal principal the first payment is {_n(part + p * r)}, the last {_n(part + part * r)}, and the total interest {_n(p * r * (months + 1) / 2)}. I noted the method; the stored plan still shows equal payments."))
    g = [x for x in grace.groups() if x]
    k = int(g[0]) * (12 if g[1] in ("년", "year") else 1)
    if not 0 < k < months:
        return Say(f"거치기간이 전체 기간 {months}개월보다 짧아야 합니다. 바꾼 것은 없습니다.", f"The grace period has to be shorter than the {months} months of the loan. Nothing was changed.")
    rest = months - k
    after = p * r / (1 - (1 + r) ** -rest) if r else p / rest
    return Keep("거치기간" if a.lang == "ko" else "grace period", f"{k}개월" if a.lang == "ko" else f"{k} months",
                Say(f"거치기간 {k}개월 동안은 이자만 매달 {_n(p * r)}, 그 뒤 {rest}개월은 매달 {_n(after)}을 냅니다. 총 이자는 {_n(p * r * k + after * rest - p)}입니다. 거치기간은 적어 두었고, 저장된 상환 계획은 거치 없이 계산한 값 그대로입니다.",
                    f"For the first {k} months you pay the interest only, {_n(p * r)}, then {_n(after)} for {rest} months; the total interest is {_n(p * r * k + after * rest - p)}. I noted the grace period; the stored plan is still without it."))


# --- a payslip ----------------------------------------------------------------------------------------------------------------------
_BEFORE_TAX = lazy(r"(?:세금|원천징수|공제)(?:을|를)?\s*(?:떼기|빼기|공제하기|공제)\s*전|세전(?:으로|은|에는)?\s*(?:얼마|몇)|\bbefore (?:tax(?:es)?|deductions?|withholding)\b")
_WORKED = lazy(r"(?:이번 ?달|이달|지난달)?(?:은|는|에는?)?\s*(?P<d>\d{1,2})\s?일(?:만|밖에)?\s*(?:일했|근무했|출근했|나왔)|\b(?:i |they |she |he )?(?:only )?worked (?:only )?(?P<d2>\d{1,2}) days\b")
_NOT_COUNTED = lazy(r"^\W*(?P<name>부양 ?가족|4대 ?보험|국민연금|건강보험|고용보험|산재보험|비과세|자녀 ?세액 ?공제|상여금?|dependents?)(?:은|는|이|가|도)?\s*(?P<v>[^?？]{0,30}?)\s*(?:이야|야|있어요?|입니다|이에요|예요|가입했어|적용(?:해 ?줘)?|반영해 ?줘|넣어 ?줘|포함해 ?줘)?\W*$|^\W*(?:i have |they have |there are )(?P<v2>\d{1,2}|one|two|three|four|five) (?P<name2>dependents?|children|kids)\W*$")


def _pay(a: "Agent", t: str) -> Got:
    before, worked, other = _BEFORE_TAX.search(t), _WORKED.search(t), _NOT_COUNTED.match(t)
    if not (before or worked or other):
        return None
    job, v = _held(a, "payroll")
    if job is None:
        return None
    base, gross, net = (v.get(f"payroll.{x}") for x in ("base", "gross", "net"))
    if before and re.search(r"[?？]|얼마|몇|\b(?:what|how much)\b", t) and gross is not None:
        return Say(f"세금을 떼기 전 급여는 {_n(gross)}입니다. 실수령액은 {_n(net)}입니다.", f"Before tax the pay is {_n(gross)}; the net pay is {_n(net)}.")
    if worked and base:
        d = int(worked.group("d") or worked.group("d2"))
        today = datetime.date.today()
        whole = (today.replace(day=28) + datetime.timedelta(4)).replace(day=1) - datetime.timedelta(1)
        if not 0 < d <= 31:
            return None
        return Say(f"{d}일치 기본급은 한 달을 30일로 보면 {_n(base * d / 30)}, 이달 {whole.day}일로 나누면 {_n(base * min(d, whole.day) / whole.day)}입니다. 회사마다 기준이 달라 값은 바꾸지 않았습니다. 쓰실 금액을 ‘기본급 {round(base * d / 30)}원으로 바꿔줘’처럼 말씀해 주세요.",
                   f"For {d} days the base pay is {_n(base * d / 30)} over a 30-day month, or {_n(base * min(d, whole.day) / whole.day)} over this month's {whole.day} days. Companies differ, so I changed nothing: say “change the base pay to {round(base * d / 30)}” to use one.")
    if other and not re.search(r"[?？]", t):
        name, value = (other.group("name") or other.group("name2")).strip(), (other.group("v") or other.group("v2") or "").strip() or ("있음" if a.lang == "ko" else "yes")
        if _amount_like(value):
            return None
        return Keep(name, value, Say(f"{i18n.josa(name, '은/는')} {i18n.josa(value, '으로/로')} 적어 두었습니다. 간이세액표나 보험 요율 자료가 없어 급여 계산에는 넣지 못했습니다. 소득세율을 알려 주시면 그 값으로 계산합니다.",
                                     f"I noted {name}: {value}. I have no tax tables or insurance rates, so it is not in the payslip. Tell me the tax rate and I will use that."))
    return None


def _amount_like(v: str) -> bool:
    return bool(re.search(r"\d[\d,.]*\s?(?:만|천|억)?\s?(?:원|won)", v))


# --- an event ----------------------------------------------------------------------------------------------------------------------
_PER_HEAD = lazy(r"(?:1 ?인당|인당|한 ?(?:사람|명)당|한 ?(?:사람|명)에)\s*(?:비용|금액|가격)?(?:은|는|이)?\s*(?:얼마|몇)|\bhow much (?:is (?:it|that) )?(?:per|a|each) (?:person|head|guest)\b|\bcost per (?:person|head|guest)\b")
_ABSENT = lazy(r"^\W*(?P<k>\d{1,4})\s?명(?:은|이)?\s*(?:빼고\s*(?:다|모두|전부)\s*(?:와|온대|참석|올)|(?:못 ?(?:와|온|옴)|안 ?(?:와|온)|불참|빠[져진]))[가-힣 ]{0,10}\W*$|^\W*(?:all|everyone|everybody) but (?P<k2>\d{1,4}) (?:are |is )?(?:coming|can come|will come)\W*$|^\W*(?P<k3>\d{1,4}) (?:people |guests )?(?:can['’]?t|cannot|won['’]?t|are not) (?:come|coming|make it)\W*$")
_SOME_ARE = lazy(r"^\W*(?:(?P<of>\d{1,4})\s?명\s*(?:중에?서?|가운데)\s*)?(?P<k>\d{1,4})\s?명(?:은|이)?\s*(?P<what>채식(?:주의자)?|비건|할랄|알레르기|글루텐 ?프리|어린이|아이|휠체어[가-힣 ]{0,6}|외국인|vip)[가-힣 ]{0,8}\W*$|^\W*(?P<k2>\d{1,4}) (?:of (?:the |them )?(?:\d{1,4} )?(?:guests |people )?)?(?:are |is )?(?P<what2>vegetarians?|vegans?|halal|children|kids|allergic[a-z ]{0,16})\W*$")


def _event(a: "Agent", t: str) -> Got:
    each, absent, some = _PER_HEAD.search(t), _ABSENT.match(t), _SOME_ARE.match(t)
    if not (each or absent or some):
        return None
    job, v = _held(a, "event")
    guests = v.get("event.guests")
    if job is None or not guests:
        return None
    if some:
        k, what = some.group("k") or some.group("k2"), (some.group("what") or some.group("what2")).strip()
        if int(k) > guests:
            return Say(f"참석 인원이 {_n(guests)}명이라 {k}명은 맞지 않습니다. 바꾼 것은 없습니다.", f"There are {_n(guests)} guests, so {k} does not fit. Nothing was changed.")
        return Keep(what, f"{k}명" if a.lang == "ko" else k, Say(f"참석 인원 {_n(guests)}명 가운데 {what} {k}명으로 적어 두었습니다. 비용 계산에는 넣지 않았습니다.", f"Noted: {k} of the {_n(guests)} guests, {what}. It is not part of the cost."))
    if absent:
        k = int(next(g for g in absent.groups() if g))
        return [f"참석 인원을 {guests - k}명으로 바꿔줘" if a.lang == "ko" else f"change guests to {guests - k}"] if k < guests else None
    m = re.search(r"\d[\d,]*", str(v.get("event.total") or ""))
    if not m:
        return None
    total = int(m.group().replace(",", ""))
    return Say(f"한 명당 {_n(total / guests)}입니다(합계 {_n(total)} ÷ {_n(guests)}명).", f"{_n(total / guests)} per person: the total of {_n(total)} over {_n(guests)} guests.")


# --- spending ----------------------------------------------------------------------------------------------------------------------
_KINDS = ((r"교통비|교통|transport(?:ation)?|travel", r"택시|버스|지하철|기차|열차|ktx|전철|주유|기름|톨게이트|통행료|주차|비행기|항공|taxi|cab|bus|subway|metro|train|gas|fuel|parking|flight|toll|uber"),
          (r"식비|먹는 ?(?:데|거)|밥값|음식|food|meals?|eating", r"아침|점심|저녁|커피|간식|식사|밥|회식|카페|음료|치킨|빵|장보기|breakfast|lunch|dinner|coffee|snacks?|groceries|meal"),
          (r"주거비|housing", r"월세|관리비|전기|가스|수도|인터넷|rent|electricity|water|internet|utilities"))
_OF_KIND = lazy(r"^\W*(?:how much (?:did i spend|was spent|is|was) (?:on |for )?)?(?P<w>[가-힣]{2,4}?|[a-z]{4,14})(?:는|은|로|에|만)?\s*(?:(?:총|모두|다 ?해서|합치면|합해서)\s*)*(?:얼마[가-힣 ]{0,10}|in total)?\W*$")
_A_DAY = lazy(r"(?:하루\s*(?:평균|에 ?평균)|일 ?평균|평균\s*하루)|\b(?:a|per|average) day\b")
_OVER_DAYS = lazy(r"(?P<d>\d{1,3})\s?일(?:치|간|동안)?|\b(?P<d2>\d{1,3}) days\b")
_REFUND = lazy(r"^\W*(?P<w>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:값|비|비용)?(?:은|는|이|가)?\s*(?:전부\s*|다\s*)?(?:환불(?:받|됐|했)|취소(?:됐|했|돼서)|돌려받)[가-힣 ]{0,8}\W*$|^\W*(?:the )?(?P<w2>[a-z ]{2,16}?) (?:was|were|got) (?:fully )?refunded\W*$|^\W*i got (?:a )?refund(?:ed)? (?:for|on) the (?P<w3>[a-z ]{2,16}?)\W*$|^\W*(?:i|we) (?:got|had) the (?P<w4>[a-z ]{2,16}?) (?:fully )?refunded\W*$|^\W*(?:i|we) got (?:the |my )?money back (?:for|on) the (?P<w5>[a-z ]{2,16}?)\W*$")
_HALF = lazy(r"^\W*(?P<w>[가-힣][가-힣 ]{0,12}?)(?:값|비|비용)?(?:은|는|의)?\s*(?:절반|반)(?:은|을|는)?\s*[가-힣]{1,6}(?:이|가)\s*(?:냈|부담|계산했|내기로|줬)[가-힣 ]{0,8}\W*$|^\W*(?P<who>[a-z]{2,12}) paid (?:for )?half (?:of )?(?:the )?(?P<w2>[a-z ]{2,16}?)\W*$")
_SHARED = lazy(r"^\W*(?P<w>[가-힣][가-힣 ]{0,12}?)(?:값|비|비용)?(?:은|는|을|를)?\s*(?P<k>둘|셋|넷|다섯|두 ?명|세 ?명|네 ?명|\d{1,2} ?명)(?:이서|이|으로)?\s*(?:똑같이\s*)?(?:나눠|나누어|갈라|더치)\s*(?:서\s*)?(?:냈|내기로|계산|부담|페이)[가-힣 ]{0,8}\W*$|^\W*(?:the )?(?P<w2>[a-z ]{2,16}?) was split (?:between|among|by) (?P<k2>two|three|four|five|\d{1,2})(?: (?:of us|people|ways))?\W*$|^\W*(?:we )?split (?:the )?(?P<w3>[a-z ]{2,16}?) (?:between |among )?(?P<k3>two|three|four|five|\d{1,2}) ways\W*$")
_NO_BIGGEST = lazy(r"(?:가장|제일)\s*(?:큰|비싼|많이 ?쓴)\s*(?:거|것|항목|지출)?(?:을|를|만)?\s*(?:빼|제외하|말고)[가-힣]{0,3}\s*(?:면\s*)?(?:얼마|합계|총|모두)|\bwithout the (?:biggest|largest|most expensive)\b")
_USED = lazy(rf"(?:예산|한도)\s*(?P<b>{_WON})\s*(?:에서|중에?|의|가운데)?\s*(?:지금까지\s*)?몇\s?(?:%|퍼센트|프로)|(?P<b2>{_WON})\s*(?:예산|한도)\s*(?:에서|중에?|의)?\s*몇\s?(?:%|퍼센트|프로)|\bwhat (?:percent(?:age)?|share) of (?:a |the |my )?(?P<b3>{_WON})(?: budget)?\b")


def _spend(a: "Agent", t: str) -> Got:
    job, items, v = _list(a, lists.SPENT)
    if job is None:
        return None
    ko = a.lang == "ko"
    amounts = {i: v.get(f"a{i}") for i, _ in items}
    if any(type(x) not in (int, float) for x in amounts.values()):
        return None
    total = sum(amounts.values())
    asks = re.search(r"[?？]|얼마|몇|\b(?:how much|what)\b", t)
    m = _OF_KIND.match(t) if asks else None
    if m and _item(items, m.group("w")) is None:
        words = next((of for name, of in _KINDS if re.fullmatch(name, m.group("w"))), "")
        some = [(i, n) for i, n in items if words and re.search(words, n.lower())]
        if some:
            x = sum(amounts[i] for i, _ in some)
            rows = ", ".join(f"{n} {_n(amounts[i])}" for i, n in some)
            return Say(f"{m.group('w')}는 모두 {_n(x)}입니다({rows}).", f"{m.group('w').capitalize()}: {_n(x)} ({rows}).")
        if words:
            return Say(f"목록에 {m.group('w')}로 볼 항목이 없습니다. 지금 있는 항목은 {', '.join(n for _, n in items)}입니다.", f"Nothing on the list counts as {m.group('w')}: there are {', '.join(n for _, n in items)}.")
    if asks and _A_DAY.search(t) and _OVER_DAYS.search(t):
        d = int(next(g for g in _OVER_DAYS.search(t).groups() if g))   # type: ignore[union-attr]
        return Say(f"{d}일로 나누면 하루 평균 {_n(total / d)}입니다(합계 {_n(total)}).", f"Over {d} days that is {_n(total / d)} a day (total {_n(total)}).") if d else None
    if asks and _NO_BIGGEST.search(t):
        i, name = max(items, key=lambda x: amounts[x[0]])
        return Say(f"가장 큰 {name} {_n(amounts[i])}을 빼면 {_n(total - amounts[i])}입니다. 목록은 그대로입니다.", f"Without the {name}, {_n(amounts[i])}, it is {_n(total - amounts[i])}. The list stays as it is.")
    m = _USED.search(t)
    if m:
        b = _amount(next(g for g in m.groups() if g))
        return Say(f"예산 {_n(b)} 가운데 {_n(total)}을 써서 {_n(total / b * 100, 1)}%입니다. {_n(abs(b - total))} {'남습니다' if b >= total else '넘었습니다'}.",
                   f"{_n(total)} of {_n(b)} is {_n(total / b * 100, 1)}%, with {_n(abs(b - total))} {'left' if b >= total else 'over'}.") if b else None
    if asks:
        return None
    for pattern in (_REFUND, _HALF, _SHARED):
        m = pattern.match(t)
        g = m.groupdict() if m else {}
        hit = _item(items, g.get("w") or g.get("w2") or g.get("w3") or g.get("w4") or g.get("w5") or "") if m else None
        if hit is None:
            continue
        k = 0 if pattern is _REFUND else 2 if pattern is _HALF else _days((g.get("k") or g.get("k2") or g.get("k3") or "").replace("명", "").strip())
        now = amounts[hit[0]] / k if k else 0
        now = round(now) if amounts[hit[0]] >= 100 else round(now, 2)
        return [f"{hit[1]} 금액을 {now}원으로 바꿔줘" if ko else f"change {hit[1]} amount to {now}"]
    return None


# --- a schedule ----------------------------------------------------------------------------------------------------------------------
_BETWEEN = lazy(r"^\W*(?P<new>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)\s*(?P<d>\d{1,3})\s?일(?:짜리|간)?(?:을|를)?\s*(?P<a>[가-힣A-Za-z]{1,12}?)(?:이?랑|하고|과|와)\s*(?P<b>[가-힣A-Za-z]{1,12}?)\s*사이에\s*(?:넣|추가|끼워)[가-힣 ]{0,8}\W*$|^\W*(?:add|put|insert) (?:a )?(?P<d2>\d{1,3})[- ]days? (?P<new2>[a-z ]{2,20}?) (?:stage |step )?between (?:the )?(?P<a2>[a-z ]{2,16}?) and (?:the )?(?P<b2>[a-z ]{2,16}?)\W*$")
_BEFORE_END = lazy(rf"^\W*(?P<a>[가-힣A-Za-z]{{1,12}}?)(?:은|는|을|를)?\s*(?P<b>[가-힣A-Za-z]{{1,12}}?)(?:이|가)?\s*끝나기\s*(?P<d>{_LONG})\s*전(?:에|부터)?\s*시작[가-힣 ]{{0,10}}\W*$|^\W*start (?:the )?(?P<a2>[a-z ]{{2,16}}?) (?P<d2>{_LONG_EN}) before (?:the )?(?P<b2>[a-z ]{{2,16}}?) (?:ends|is done|finishes)\W*$")
_BEGIN_ON = lazy(r"^\W*(?P<a>[가-힣A-Za-z][가-힣A-Za-z ]{0,12}?)(?:은|는|을|를)?\s*(?:(?P<y>\d{4})(?:년|-)\s?)?(?P<m>\d{1,2})(?:월|-)\s?(?P<d>\d{1,2})일?(?:에|부터|로)?\s*시작[가-힣 ]{0,10}\W*$|^\W*start (?:the )?(?P<a2>[a-z ]{2,16}?) on (?P<y2>\d{4})-(?P<m2>\d{1,2})-(?P<d2>\d{1,2})\W*$")
_ENDED = lazy(rf"^\W*(?P<a>[가-힣A-Za-z]{{1,12}}?)(?:이|가|은|는)?\s*(?:예정보다\s*)?(?P<d>{_LONG})\s*(?P<how>일찍|빨리|먼저|늦게|더 ?걸려)\s*(?:끝났|마쳤|완료됐|끝냈|서 ?끝났)[가-힣 ]{{0,6}}\W*$|^\W*(?:the )?(?P<a2>[a-z ]{{2,16}}?) (?:finished|ended|was done) (?P<d2>{_LONG_EN}) (?P<how2>early|late|earlier|later)\W*$")


def _plan(a: "Agent", t: str) -> Got:
    ms = [p.match(t) for p in (_BETWEEN, _BEFORE_END, _BEGIN_ON, _ENDED)]
    if not any(ms):
        return None
    job, items, v = _list(a, lists.PLAN)
    if job is None:
        return None
    ko = a.lang == "ko"
    g = next(m for m in ms if m).groupdict()   # type: ignore[union-attr]
    pick = lambda k: g.get(k) or g.get(k + "2") or ""  # noqa: E731
    if ms[0]:
        one, two = _item(items, pick("a")), _item(items, pick("b"))
        if one is None or two is None or _item(items, pick("new")) is not None:
            return None
        order = [i for i, _ in items]
        late = max(one, two, key=lambda x: order.index(x[0]))
        new = pick("new").strip()
        return [f"{new} {pick('d')}일 추가해줘", f"{i18n.josa(new, '을/를')} {late[1]}보다 먼저 해줘"] if ko else [f"add {new} {pick('d')} days", f"do {new} before {late[1]}"]
    one = _item(items, pick("a"))
    if one is None:
        return None
    i, name = one
    begins = v.get(f"b{i}")
    if ms[3]:
        d, now = _days(pick("d")), v.get(f"d{i}")
        early = bool(re.match(r"일찍|빨리|먼저|earl", pick("how")))
        if type(now) not in (int, float) or early and d >= now:
            return None
        return [f"{name} 기간을 {now + (-d if early else d)}일로 바꿔줘" if ko else f"change {name} duration to {now + (-d if early else d)}"]
    if not isinstance(begins, str):
        return None
    begins = datetime.date.fromisoformat(begins[:10])
    if ms[1]:
        two = _item(items, pick("b"))
        ends = v.get(f"e{two[0]}") if two is not None else None
        if not isinstance(ends, str):
            return None
        to = datetime.date.fromisoformat(ends[:10]) - datetime.timedelta(_days(pick("d")))
    else:
        year = int(pick("y") or 0) or begins.year
        try:
            to = datetime.date(year, int(pick("m")), int(pick("d")))
        except ValueError:
            return None
    basis = str(v.get("basis") or "")
    gap = (to - begins).days
    if basis in ("평일", "weekdays"):   # a delay counts the days that are worked
        step = 1 if gap > 0 else -1
        gap = step * sum((begins + datetime.timedelta(step * k)).weekday() < 5 for k in range(1, abs(gap) + 1))
    if not gap:
        return Say(f"{i18n.josa(name, '은/는')} 이미 {to.isoformat()}에 시작합니다. 바꾼 것은 없습니다.", f"The {name} already starts on {to.isoformat()}. Nothing was changed.")
    if ko:
        return [f"{i18n.josa(name, '을/를')} {abs(gap)}일 {'늦춰' if gap > 0 else '앞당겨'}줘"]
    return [f"delay {name} by {gap} days" if gap > 0 else f"move {name} {-gap} days earlier"]


# --- stock --------------------------------------------------------------------------------------------------------------------------------
_SOLD_BACK = lazy(r"^\W*(?P<w>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:을|를|은|는)?\s*(?P<k>\d{1,7})\s?[가-힣]{1,2}(?:를|을)?\s*(?:팔았|팔렸|판매했|나갔|출고했|썼)[가-힣]{0,3}\s*(?:그중(?:에)?|그 ?가운데|,)?\s*(?P<b>\d{1,7})\s?[가-힣]{1,2}(?:는|은|가|이)?\s*(?:반품|환불|돌아왔|돌려받|취소)[가-힣 ]{0,8}\W*$|^\W*(?:we )?sold (?P<k2>\d{1,7}) (?P<w2>[a-z ]{2,16}?)(?:,| and| but)+ (?P<b2>\d{1,7}) (?:of them )?(?:were |was |came |got )?(?:returned|back|refunded|sent back)\W*$")
_SAME_AS = lazy(r"^\W*(?P<w>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:(?:을|를|은|는|도)\s*|\s+)(?P<b>[가-힣A-Za-z][가-힣A-Za-z ]{0,14}?)(?:만큼(?:으로)?|(?:이?랑|하고|과|와)\s*(?:똑)?같(?:게|이|은 ?(?:수량|개수)(?:로|으로)))\s*(?:맞춰|해|바꿔|만들어|늘려|줄여|채워)\s*(?:줘|주세요)?\W*$|^\W*(?:make|set|bring) (?:the )?(?P<w2>[a-z ]{2,16}?) (?:the same as|equal to|to match) (?:the )?(?P<b2>[a-z ]{2,16}?)\W*$")


def _stock(a: "Agent", t: str) -> Got:
    sold, same = _SOLD_BACK.match(t), _SAME_AS.match(t)
    if not (sold or same):
        return None
    job, items, v = _list(a, "stock")
    if job is None:
        return None
    g = (sold or same).groupdict()   # type: ignore[union-attr]
    one = _item(items, g["w"] or g["w2"])
    if one is None:
        return None
    if sold:
        now = v.get(f"a{one[0]}") - int(g["k"] or g["k2"]) + int(g["b"] or g["b2"])
        if now < 0 or int(g["b"] or g["b2"]) > int(g["k"] or g["k2"]):
            return None
    else:
        two = _item(items, g["b"] or g["b2"])
        if two is None:
            return None
        now = v.get(f"a{two[0]}")
    return [f"{one[1]} 재고를 {now}개로 바꿔줘" if a.lang == "ko" else f"change {one[1]} stock to {now}"]


# --- to-dos ----------------------------------------------------------------------------------------------------------------------------
_REL = r"(?P<rel>오늘|내일|모레|글피|이번 ?주|today|tomorrow|this week)"
_BY = lazy(rf"^\W*(?P<w>.{{2,40}}?)(?:은|는|을|를)?\s*{_REL}\s*까지(?:야|이야|입니다|해야 ?(?:해|돼)|끝내야 ?(?:해|돼))?\W*$|^\W*(?P<w2>.{{2,40}}?) (?:is |must be done )?(?:due|by|due by) (?P<rel2>today|tomorrow|this week)\W*$")
_DUE_BY = lazy(rf"^\W*{_REL}\s*(?:까지|안에|중에)?\s*(?:할 ?일|해야 ?(?:할|하는) ?(?:일|거|것)|마감(?:인 ?(?:일|거|것))?|끝낼 ?(?:일|거))(?:은|는|이|가)?\s*(?:뭐|무엇|있|몇|알려|보여)[가-힣 ]{{0,8}}\W*$|^\W*what(?: is|['’]s| do i have) (?:due |to do )(?:by )?(?P<rel2>today|tomorrow|this week)\W*$")
_NEEDLESS = lazy(r"^\W*(?P<w>.{2,40}?)(?:은|는|을|를)?\s*(?:이제\s*)?(?:안 ?해도 ?(?:돼|된대|됩니다|되겠)|할 ?필요(?:가)? ?없|하지 ?않아도 ?(?:돼|됩니다)|필요 ?없(?:어졌|게 ?됐|어))[가-힣 ]{0,6}\W*$|^\W*(?:i |we )?(?:don['’]?t|no longer) (?:need|have) to (?P<w2>.{2,40}?)(?: any ?more)?\W*$")


def _by(word: str) -> datetime.date:
    today, w = datetime.date.today(), word.replace(" ", "")
    if w in ("이번주", "thisweek"):
        return today + datetime.timedelta(6 - today.weekday())
    return today + datetime.timedelta({"오늘": 0, "today": 0, "내일": 1, "tomorrow": 1, "모레": 2}.get(w, 3))


def _to_dos(a: "Agent", t: str, text: str) -> Got:
    state = a.repo.read_state("main")
    rows = [c for c in todo._items(state) if todo._done(state, c) is None]
    if not rows:
        return None
    whom = lambda w: next((c for c in rows if str(c.value).lower() == w.strip().lower()), None) or (lambda f: f[0] if len(f) == 1 else None)(todo._find(state, w.strip()))  # noqa: E731
    m = _DUE_BY.match(t)
    if m:
        day = _by(m.group("rel") or m.group("rel2")).isoformat()
        due = sorted((todo._due(state, c), str(c.value)) for c in rows if todo._due(state, c) and todo._due(state, c) <= day)
        if not due:
            return Say(f"{day}까지 마감인 할 일이 없습니다.", f"Nothing is due by {day}.")
        return Say(f"{day}까지 할 일은 {', '.join(f'{w}({d})' for d, w in due)}입니다.", f"Due by {day}: {', '.join(f'{w} ({d})' for d, w in due)}.")
    if re.search(r"[?？]", t):
        return None
    m = _BY.match(t)
    c = whom(m.group("w") or m.group("w2")) if m else None
    if m and c is not None:
        day = _by(m.group("rel") or m.group("rel2")).isoformat()
        return [f"{i18n.josa(str(c.value), '은/는')} {day}까지야" if a.lang == "ko" else f"{c.value} is due by {day}"]
    m = _NEEDLESS.match(t)
    c = whom(m.group("w") or m.group("w2")) if m else None
    return ([f"{c.value} 지워줘" if a.lang == "ko" else f"remove {c.value}"]) if c is not None else None


# --- who owes whom ------------------------------------------------------------------------------------------------------------------------
_LESS = lazy(rf"^\W*(?P<w>[가-힣A-Za-z]{{1,10}}?)(?:은|는|이|가)?\s+(?:[가-힣A-Za-z,'][가-힣A-Za-z ,']{{0,28}}?\s)?(?P<n>{_WON}|만 ?원|천 ?원)(?:을|만|씩)?\s*(?P<how>빼|덜|적게|깎아)[가-힣 ]{{0,8}}\W*$")


def _settle(a: "Agent", t: str) -> Got:
    m = _LESS.match(t)
    if not m:
        return None
    job, items, v = _list(a, lists.SPLIT)
    one = _item(items, m.group("w")) if job is not None else None
    if one is None or len(items) < 2:
        return None
    x, paid = _amount(m.group("n")), {i: v.get(f"a{i}") or 0 for i, _ in items}
    total = sum(paid.values())
    mine = total / len(items) - x
    if mine < 0:
        return None
    rest = (total - mine) / (len(items) - 1)
    rows = [(n, paid[i] - (mine if i == one[0] else rest)) for i, n in items]
    ko = ", ".join(f"{n} {_n(abs(d))} {'받음' if d > 0 else '보냄'}" for n, d in rows if abs(d) >= 1) or "주고받을 돈 없음"
    en = ", ".join(f"{n} {'gets' if d > 0 else 'pays'} {_n(abs(d))}" for n, d in rows if abs(d) >= 1) or "nobody owes anything"
    return Keep(f"{one[1]} 부담" if a.lang == "ko" else f"{one[1]}'s share", f"{_n(x)} 덜 냄" if a.lang == "ko" else f"{_n(x)} less",
                Say(f"{one[1]}의 몫을 {_n(x)} 줄여 {_n(mine)}으로 하고 나머지는 {_n(rest)}씩 나누면 {ko}입니다. 이 조건은 적어 두었고, 저장된 정산표는 똑같이 나눈 값 그대로입니다.",
                    f"With {one[1]}'s share {_n(x)} lower at {_n(mine)} and {_n(rest)} for each of the others: {en}. I noted it; the stored split is still even."))


# --- two pieces of work, and what was said of one ----------------------------------------------------------------------------------------
_MINUS = lazy(r"(?:견적|청구)\s*(?:총액|합계|금액)?(?:에서|이랑|하고)?\s*(?:급여|월급)\s*(?:실수령액?|총액|금액)?(?:을|를)?\s*빼(?:면|고)|\bquote (?:total )?minus the (?:net )?pay\b|\b(?:take|subtract) the (?:net )?pay from the quote\b")
_CUT = lazy(r"^\W*할인(?:은|을|율은|율을)?\s*(?:얼마나|얼마|몇 ?(?:퍼센트|프로|%))?\s*(?:해 ?(?:줬|준)|들어갔|적용(?:했|됐)|했|받았)[가-힣 ]{0,8}\W*$|^\W*(?:how much|what) (?:of a )?discount (?:did (?:i|we) (?:give|apply)|was (?:given|applied)|is there)\W*$")
_AGAIN = lazy(r"^\W*(?:근데|그런데|참)?\s*(?P<w>[가-힣][가-힣 ]{0,16}?)(?:이|가|은|는)?\s*(?:언제|누구|뭐|무엇|얼마|어디|며칠)(?:이)?(?:라고|랬지|라 ?그랬|라고 ?했)[가-힣 ]{0,6}\W*$")
_THIS_IS = lazy(r"^\W*(?:이|그|저|우리)\s*(?:견적서?|청구서|급여|대출|행사|일정|목록|작업|건|일)(?:의)?\s*(?P<w>마감(?:일)?|납기(?:일)?|기한|담당자?|고객|거래처|승인자|제출처|제출일|발송일|유효 ?기간)(?:은|는|이|가)?\s*(?P<v>[^?？\d][^?？]{0,30}?|\d[^?？]{0,30}?(?:일|월|시|까지))\s*(?:이야|야|입니다|이에요|예요)\W*$|^\W*(?:this|the) (?:quote|invoice|payslip|loan|event|schedule)(?:['’]s)? (?P<w2>deadline|due date|client|contact|owner|approver) is (?P<v2>[^?]{2,30}?)\W*$")


def _besides(a: "Agent", t: str, text: str) -> Got:
    if _MINUS.search(t):
        quote, pay = _held(a, "invoice")[1].get("invoice.total") or _list(a, lists.QUOTE)[2].get("total"), _held(a, "payroll")[1].get("payroll.net")
        if quote is not None and pay is not None:
            x = quote - pay
            return Say(f"견적 {_n(quote)}에서 실수령액 {_n(pay)}을 빼면 {'-' if x < 0 else ''}{_n(abs(x))}입니다." + (f" {_n(-x)} 모자랍니다." if x < 0 else ""), f"The quote of {_n(quote)} less the net pay of {_n(pay)} is {'-' if x < 0 else ''}{_n(abs(x))}.")
    if _CUT.match(t):
        v = _held(a, "invoice")[1]
        p, cut = v.get("invoice.discount"), v.get("invoice.discount_amount")
        if p is None:
            v = _list(a, lists.QUOTE)[2]
            p, cut = v.get("discount"), v.get("off")
        if p is not None and cut is not None:
            return Say(f"할인은 {_n(p, 2)}%이고 금액으로 {_n(cut)}입니다." if p else "넣은 할인이 없습니다(0%).", f"The discount is {_n(p, 2)}%, which takes off {_n(cut)}." if p else "There is no discount (0%).")
    m = _THIS_IS.match(t)
    if m and a._jobs():
        name, value = m.group("w") or m.group("w2"), m.group("v") or m.group("v2")
        at = text.lower().find(value)
        value = text[at:at + len(value)] if at >= 0 else value
        return Keep(name, value, Say(f"기억해 두겠습니다. {i18n.josa(name, '은/는')} {value}입니다. 계산에는 넣지 않았습니다.", f"I'll remember that the {name} is {value}. It is not part of any calculation."))
    m = _AGAIN.match(t)
    if m:
        c = facts._find(a.repo.read_state("main"), m.group("w"))
        if c is not None and "[REDACTED" not in str(c.value):
            nth = inquiry._Words(a.lang).nth(c.from_)
            return Say(f"{i18n.josa(c.label, '은/는')} {c.value}입니다({nth}).", f"The {c.label} is {c.value} (from {nth}).")
    return None


def _got(a: "Agent", text: str) -> Got:
    t = " ".join(text.lower().split())
    if not a.n or not t or len(t) > MAX_CHARS:
        return None
    for read in (_loan, _pay, _event, _spend, _plan, _stock, _settle):
        got = read(a, t)
        if got:
            return got
    return _to_dos(a, t, text) or _besides(a, t, text)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    from .intake import Message, whole
    got = _got(a, text)
    if not got:
        return None
    say = inquiry._Words(a.lang)
    if isinstance(got, list):
        _log.info("read as: %s", got)
        out: List["Answer"] = []
        for i, line in enumerate(got):
            if i:
                out += a.run()   # the next one is about what this one made
            out += a._read(Message(line, whole(text) if i == 0 else line, getattr(text, "redacted", False)))
        return out
    a.n += 1
    if isinstance(got, Say):
        return notes.tell(a, text, a.n, "worked", say(got.ko, got.en))
    old = next((c for c in notes.kept(a.repo.read_state("main"), facts.PREFIX) if facts._key(c.label) == facts._key(got.name)), None)
    return notes.keep(a, text, a.n, "facts", say(got.said.ko, got.said.en), [Claim(old.id if old else f"{facts.PREFIX}{a.n}", ASSUMPTION, got.value, label=old.label if old else got.name)])


def reads(a: "Agent", text: str) -> bool:
    return bool(_got(a, text))


__all__ = ["answer", "reads"]
