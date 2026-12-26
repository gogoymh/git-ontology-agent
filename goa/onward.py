"""What people ask next about work that is done: "1인당 얼마야? 5명이야", "3개월 할부로 하면?", "계약금 30%면 얼마 먼저 내?",
"이거 계산 틀린 거 같은데", "합계를 40만원에 맞춰줘", "견적서 하나 더 만들어줘. 수량만 50개로".

A question is answered from the stored values and changes nothing. Three are orders: a price that covers VAT and a price in
steps correct the unit price, and a copy begins a piece of work of its own."""
from __future__ import annotations

import re
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Sequence, Tuple

from . import earlier, explain, i18n, inquiry, log, measure, notes, offers, plainsums, settled
from .ontology import CONFIRMED, Claim, State
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("onward")

_K = r"(?P<{0}>\d{{1,5}}|두|세|네|다섯|two|three|four|five)"
_KO = {"두": 2, "세": 3, "네": 4, "다섯": 5, "two": 2, "three": 3, "four": 4, "five": 5}
_SHARE = lazy(rf"(?:1 ?인당|인당|한 ?(?:사람|명)당|각자|각각|한 ?(?:사람|명)이)[^\d]{{0,24}}{_K.format('a')}\s?(?:명|사람)|{_K.format('b')}\s?(?:명|사람)(?:(?:이서|이|으로|에서|끼리)?\s*(?:똑같이\s*)?(?:나눠|나누|내면|부담|더치)|(?:이면|면)[^\d]{{0,12}}(?:인당|한 ?(?:사람|명)당|각자|각각))|\b(?:split|divide|share)\b (?:it|that|this|the total|the bill)?\s*(?:evenly )?(?:between|among|by|with) {_K.format('c')}(?: people| of us| ways| friends)?|\bper person\b.{{0,20}}\b{_K.format('d')} (?:people|of us)\b")
_MONTHS = lazy(rf"(?<!\d){_K.format('a')}\s?(?:개월|달)\s*(?:무이자\s*)?(?:할부|분할|(?:에 걸쳐|로|동안)\s*(?:나눠|나누))|\b(?:pay|paid|spread)\b.{{0,16}}\b(?:over|in) {_K.format('b')} (?:months?|monthly|installments)")
_YEAR = lazy(r"(?:매달|매월|달마다|한 ?달에 한 ?번)[^\d]{0,24}?(?:1 ?년|일 ?년|한 ?해|연간)|(?:이 ?|지금 ?)?(?:월급|급여|연봉|실수령액?)[^\d]{0,10}?(?:이?면|으로)\s*(?:1 ?년|일 ?년|한 ?해|연간|연봉)|\b(?:every|each|per) month\b.{0,30}\ba year\b|\ba year at this\b")
_FIRST = lazy(r"(?:계약금|착수금|선금|선수금|예약금|보증금)(?:을|를|은|이)?\s*(?P<p>\d{1,3}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로)|(?P<p2>\d{1,3}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로)(?:를|을)?\s*(?:먼저|선불|미리|우선)|\b(?P<p3>\d{1,3}(?:\.\d{1,2})?)\s?(?:%|percent) (?:deposit|up ?front|down)\b|\bdeposit of (?P<p4>\d{1,3})\s?(?:%|percent)")
_CHECK = lazy(r"^\W*(?:(?:이거|그거|이게|그게|아까)\s*)?(?:(?:이 ?계산|그 ?계산|계산|값|결과|합계)(?:은|는|이|가)?\s*)?(?:(?:정말|진짜|확실히|이거|이게)\s*)?(?:맞아|맞나|맞지|맞습니까|맞는 ?거|확실해|제대로|틀린|틀렸|잘못|이상한|이상해)[가-힣 ]*(?:거|것)?\s*(?:같은데|같아|아니야|아냐|아니지)?[가-힣 ]*\W*$|^\W*(?:다시\s*)?(?:검산|재확인|확인)\s?(?:좀\s*)?(?:해 ?줘|해 ?주세요|해 ?봐)\W*$|^\W*다시 ?계산해 ?(?:봐|줘)\W*$"
              r"|^\W*(?:please |can you |could you )*(?:double[- ]check|re-?check|verify|check)(?: (?:that|it|this|the (?:math|total|numbers?)))?(?: again)?(?: for me)?(?: please)?\W*$|^\W*(?:is (?:that|this|it) (?:right|correct)|are you sure|that (?:looks|seems) (?:wrong|off))\W*$")
_FIT = lazy(r"(?:합계|총액|총합|전체 ?(?:금액|가격)?|견적(?:가)?|금액|최종 ?(?:금액|가격)?)(?:을|를|이|가|은)?\s*(?:정확히\s*|딱\s*)?(?P<n>[\d][\d,.]*\s?(?:억|천만|백만|십만|만|천)?(?:\s?\d+\s?천)?)\s?원?\s*(?:에|으로|로|이|가)?\s*(?:딱\s*)?(?:맞춰|맞추|맞출|되게|되도록|되려면|나오게|나오려면)|\b(?:make|get|bring) (?:the )?(?:grand )?total (?:to |be |come to |exactly )*[₩$]?(?P<en>\d[\d,.]*)")
_STEPS = lazy(r"(?:첫|처음|최초)\s*(?P<k>\d{1,7})\s?(?:개|장|대|권|명|시간)(?:까지)?(?:는|은)?\s*(?:개당\s*)?(?P<a>[\d][\d,.]*\s?(?:만|천)?|만|천)\s?원?\s*(?:이고|이며|,|에|이야)?[\s,]*(?:그 ?다음(?:부터)?|나머지|이후|그 ?이상|초과분?)(?:는|은|부터는|부터)?\s*(?:개당\s*)?(?P<b>[\d][\d,.]*\s?(?:만\s?\d*\s?천?|천)?|만|천)\s?원?(?:이야|야|으로|로|입니다|이에요|에)?[가-힣 ]*\W*$"
              r"|\bfirst (?P<k2>\d{1,7})(?: units| pieces)? (?:are |cost |at |for )*[₩$]?(?P<a2>\d[\d,.]*)(?: won)?(?: each)?,? (?:and |then )*the (?:rest|others|remaining)(?: units| ones)? (?:are |cost |at |for )*[₩$]?(?P<b2>\d[\d,.]*)")
_COPY = lazy(r"(?:똑같|동일)[가-힣]*\s*[가-힣 ]{0,8}?(?:하나|한)|(?:하나|한 ?(?:개|부|장|건)|1 ?(?:개|부))\s*(?:더|추가)|복사|복제|똑같이\s*(?:하나|한)|같은 ?(?:걸로|조건으로) (?:하나|한)|\b(?:copy|duplicate|clone)\b|\b(?:another|one more)\b.{0,30}\b(?:but|with|same|identical|just like)\b")
_LIKE_IT = lazy(r"똑같[이은]|동일한|\bidentical\b|같은 ?(?:걸로|조건으로|내용으로)|그대로 ?복사|이거 ?복사|\b(?:the )?same (?:thing|one|again)\b|\bcopy (?:it|this|that)\b")
_BOTH = lazy(r"^\W*(?:(?P<k>둘|두 ?개|셋|세 ?개|전부|모두|다)(?:이|를|을)?\s*(?:다\s*)?(?:합치|합하|더하|합쳐|합해)\S*\s*(?:총\s*)?(?:얼마|몇|합계)[가-힣 ]*|(?:how much (?:is it |are they )?|what (?:is|are) )(?P<en>both|all three|all)(?: of them)? (?:together|combined|in total)|(?:how much )?together)\W*$")
_GIST = lazy(r"(?:지금까지|여태|이제까지|그동안|(?:전체|모든|전부) ?(?:작업|결과|한 ?(?:일|거|것)))(?![가-힣 ]*(?:계산식|수식|공식|표로))[가-힣 ]{0,14}(?:다|전부|모두|정리|요약|보여|알려)[가-힣 ]*\W*$|\b(?:show|list|sum up|summari[sz]e) (?:me )?(?:everything|all (?:the |my )?(?:work|results)|what (?:we|you)(?:['’]ve| have)? (?:done|did))\b")
_RATE = lazy(r"(?P<what>이익률|마진율?|영업이익률|순이익률|profit margin|margin)(?:도|은|는|을|를|이)?\s*(?:도\s*)?(?:계산|구해|알려|얼마|몇|추가|보여|\?|too|as well|$)|\b(?:what is|what['’]s|calculate|add) the (?P<en>profit margin|margin)\b")
_EXTRA = lazy(r"(?:매달|매월|한 ?달에|월)\s*(?P<n>[\d][\d,.]*\s?(?:억|천만|백만|십만|만|천)?)\s?원?(?:씩|을)?\s*(?:더|추가로)\s*(?:갚|내|상환|넣)|\b(?:pay|paid|add) (?:an )?(?:extra )?[₩$]?(?P<en>\d[\d,.]*)(?: won)? (?:more|extra)?\s*(?:a|per|each|every) month\b")
_ORDER = lazy(r"(?:how much|what) (?P<more>more)?.{0,24}\bif (?:i|we) (?:order|buy|get|take|need) (?P<n>\d[\d,]*)(?: (?:units|pieces|of them|instead))*\W*$|(?P<k>\d[\d,]*)\s?(?:개|대|장|권|명)(?:를|을)?\s*(?:주문|사|시키|구매)\S*면\s*(?P<gap>얼마나? ?(?:더|덜)|지금보다)[가-힣 ]*\W*$")


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = " ".join(text.lower().split())
    if len(t) > 200:
        return None
    jobs = [j for j in a._jobs() if isinstance(j.skill, SpecSkill)]
    if not jobs:
        return None
    named = [j for j in jobs if j.skill.owns(t)]
    for read in (_gist, _both, _copied, _withheld, _most, _steps, _checked, _margin, _more_paid, _ordered, _fit, _first, _shared, _installed, _year):
        got = read(a, t, text, n, named or jobs)
        if got is not None:
            _log.info("req.%d: %s", n, read.__name__.strip("_"))
            return got
    return None


_TAKEN = lazy(r"^\W*(?:(?:여기서|합계에서|총액에서|이 ?금액에서|그럼|그러면)\s*)?(?:(?:원천 ?징수(?:세)?|프리랜서 ?(?:세금|원천징수)|사업 ?소득세|세금|수수료|카드 ?수수료)(?:로|는|은|를|을)?\s*)?(?P<p>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로)(?:를|을)?\s*(?:원천 ?징수(?:를|을)?|세금|수수료)?\s*(?:를|을)?\s*(?:하고|하면|떼고|떼면|빼고|빼면|제하고|제하면|공제하면|공제하고|뗀)\s*(?:나면\s*)?(?:실제로|내가|제가|통장에)?\s*(?:얼마|받는 ?(?:돈|금액)|실수령)[가-힣 ]*\W*$"
              r"|^\W*(?:how much|what)(?: do (?:i|we)| would (?:i|we)| is)? ?(?:get|receive|keep|left|is left)? ?(?:after|with|minus|less) (?:an? |the )?(?P<p2>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|percent)(?: (?:withholding|tax|fee|withheld|taken off|deduction))*\W*$")
_ROOM = lazy(r"^\W*(?:예산(?:은|이)?\s*)?(?P<n>\d[\d,.]*\s?(?:억|천만|백만|십만|만|천)?)\s?원?\s*(?:짜리)?\s*(?:예산)?(?:에|안에서|이내로|이내에서|한도로|한도에서|까지)?\s*(?:딱\s*)?(?:맞게|맞춰서?|맞도록|되게|되도록|안에서|에서)?\s*(?:최대한\s*)?(?:수량|개수)(?:을|를|만)?\s*(?:최대한\s*)?(?:늘려|줄여|맞춰|조정해|정해|바꿔)\s*(?:줘|주세요|줄래)\W*$"
             r"|^\W*(?:please )?(?:raise|increase|adjust|change|set|fit|reduce|lower) the quantity (?:to (?:fit|match|use up)|so it fits|within|for) (?:an? |the |my |our )?(?:budget of )?[₩$]?(?P<en>\d[\d,]*)(?: won| dollars?)?(?: budget)?\W*$")


def _withheld(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"3.3% 떼면 얼마 받아?" about the total there is."""
    m = _TAKEN.match(t)
    got = _end(jobs) if m else None
    if not m or got is None:
        return None
    job, state, c = got
    p = float(m.group("p") or m.group("p2"))
    off = c.value * p / 100
    return _tell(a, text, n, f"{c.label} {_money(state, c.value)}에서 {i18n.number(p)}%인 {_money(state, off)}을 떼면 {_money(state, c.value - off)}입니다. 값은 바꾸지 않았습니다.",
                 f"{_money(state, c.value - off)}: the {c.label} of {_money(state, c.value)} less {i18n.number(p)}%, which is {_money(state, off)}. Nothing was changed.", job.ref)


def _most(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"50만원 예산에 맞게 수량 늘려줘": the largest quantity whose total stays within the amount."""
    m = _ROOM.match(t)
    got = _end(jobs) if m else None
    if not m or got is None:
        return None
    job, state, c = got
    qty = next((state.get(i["id"]) for i in job.skill.inputs if re.search(r"\.(?:qty|quantity)(?:@\d+)?$", i["id"])), None)
    goal = plainsums.amount(m.group("n") or m.group("en")).value
    lo, one = (_tried(job, qty.id, k, c.id) for k in (0, 1)) if qty is not None else (None, None)
    if lo is None or one is None or one <= lo or goal < one:
        return None
    k = int((goal - lo) / (one - lo) + 1e-9)
    while k > 1 and (_tried(job, qty.id, k, c.id) or 0) > goal + 0.5:
        k -= 1
    makes = _tried(job, qty.id, k, c.id)
    if makes is None or k == qty.value:
        return _tell(a, text, n, f"{_money(state, goal)} 안에서는 지금 {qty.label} {i18n.number(qty.value)}이 가장 많습니다. 값은 바꾸지 않았습니다.", f"The {qty.label} of {i18n.number(qty.value)} is already the most that fits in {_money(state, goal)}. Nothing was changed.", job.ref)
    say = inquiry._Words(a.lang)
    a._notices.append(say(f"{_money(state, goal)} 안에서 가장 많은 {qty.label}은 {k}이고 {i18n.josa(c.label, '은/는')} {_money(state, makes)}입니다.", f"{k} is the most that fits in {_money(state, goal)}: the {c.label} is {_money(state, makes)}."))
    claims, a._now.all_read = [Claim(qty.id, qty.type, k, "probe", label=qty.label)], True
    try:
        task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
        return a._correct_open(task, claims, text, n, {}) if task is not None else a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))
    finally:
        a._now.all_read = False


def _count(word: str) -> int:
    return _KO.get(word) or int(re.sub(r"\D", "", word) or 0)


def _end(jobs: Sequence["inquiry.Job"]) -> Optional[Tuple["inquiry.Job", State, Claim]]:
    """The newest work that ends in an amount, its state, and that amount."""
    for job in jobs:
        state = inquiry._finish(job.skill, job.state.copy())
        cid = measure._ends(job, state)
        c = state.get(cid) if cid else None
        if c is not None and type(c.value) in (int, float):
            return job, state, c
    return None


def _money(state: State, x: float) -> str:
    """An amount in the currency of the work, when it has one of its own."""
    cur = next((str(c.value) for c in state if c.id.partition("@")[0].endswith(".currency") and "#" not in c.id and c.value), "")
    unit = {"USD": "$", "EUR": "€", "JPY": "¥", "GBP": "£", "CNY": "¥"}.get(cur, "")
    if unit in ("$", "€", "£"):
        return f"{unit}{x:,.2f}" if abs(x - round(x)) > 0.004 else f"{unit}{round(x):,}"
    return unit + i18n.number(int(round(x)))


def _bare(t: str, *used: Any) -> bool:
    """Whether `t` holds no amount besides what `used` matched: "100만원을 5명이 나누면" is a sum of its own."""
    for m in used:
        t = t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]
    return not re.search(r"\d", re.sub(r"(?<!\d)1 ?(?:인당|년|달|명|명당)", " ", t))


def _tell(a: "Agent", text: str, n: int, ko: str, en: str, ref: str) -> List["Answer"]:
    return notes.tell(a, text, n, "onward", inquiry._Words(a.lang)(ko, en), ref)


def _part(a: "Agent", text: str, n: int, jobs: Sequence["inquiry.Job"], by: Callable[[float], float], ko: str, en: str) -> Optional[List["Answer"]]:
    got = _end(jobs)
    if got is None:
        return None
    job, state, c = got
    out = by(c.value)
    whole = _money(state, c.value)
    return _tell(a, text, n, ko.format(x=_money(state, out), whole=whole, what=c.label), en.format(x=_money(state, out), whole=whole, what=c.label), job.ref)


def _shared(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    m = _SHARE.search(t)
    k = _count(next(g for g in m.groups() if g)) if m else 0
    if not k or not m or not _bare(t, m) or settled.CHANGE.search(t):
        return None
    return _part(a, text, n, jobs, lambda x: x / k, f"한 사람당 {{x}}입니다({{what}} {{whole}} ÷ {k}명).", f"{{x}} each ({{what}} {{whole}} ÷ {k}).")


def _installed(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    m = _MONTHS.search(t)
    k = _count(m.group("a") or m.group("b")) if m else 0
    if not k or not m or not _bare(t, m) or not (inquiry._asks(t) or inquiry.supposes(t)):
        return None
    return _part(a, text, n, jobs, lambda x: x / k, f"한 달에 {{x}}입니다({{what}} {{whole}} ÷ {k}개월, 무이자 기준). 할부 수수료율이 있으면 ‘할부 계산: {{whole}}원, {k}개월, 수수료율 10%’처럼 알려 주세요.",
                 f"{{x}} a month ({{what}} {{whole}} ÷ {k} months, without interest).")


def _year(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    m = _YEAR.search(t)
    if not m or not _bare(t, m) or not inquiry._asks(t) and "얼마" not in t:
        return None
    return _part(a, text, n, jobs, lambda x: x * 12, "1년이면 {x}입니다({what} {whole} × 12개월).", "{x} a year ({what} {whole} × 12 months).")


def _first(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    m = _FIRST.search(t)
    if not m or not _bare(t, m) or not (inquiry._asks(t) or "얼마" in t):
        return None
    p = float(next(g for g in m.groups() if g))
    if not 0 < p <= 100:
        return None
    got = _end(jobs)
    if got is None:
        return None
    job, state, c = got
    x = c.value * p / 100
    return _tell(a, text, n, f"먼저 낼 돈은 {_money(state, x)}이고 나머지는 {_money(state, c.value - x)}입니다({c.label} {_money(state, c.value)}의 {i18n.number(p)}%).",
                 f"{_money(state, x)} first, and {_money(state, c.value - x)} after ({i18n.number(p)}% of the {c.label}, {_money(state, c.value)}).", job.ref)


def _checked(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """Work it out again from its conditions alone, and show the sums."""
    return checked(a, text, n, jobs) if _CHECK.match(t) and len(t) <= 60 else None


def checked(a: "Agent", text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """The sums of the newest work of `jobs`, worked out again from its inputs, and whether they came out the same."""
    if not jobs:
        return None
    job, say = jobs[0], inquiry._Words(a.lang)
    skill, held = job.skill, inquiry._finish(job.skill, job.state.copy())
    again = job.state.copy()
    again.invalidate([i["id"] for i in skill.inputs if again.get(i["id"]) is not None])
    for cid in skill.work:
        if again.get(cid) is not None:
            again.get(cid).status = "invalid"
    again = inquiry._finish(skill, again)
    off = [cid for cid in skill.work if held.get(cid) is not None and again.get(cid) is not None and held.get(cid).value != again.get(cid).value]
    rows = [f"- {again.get(cid).label}: {said}" for cid in skill.work if again.get(cid) is not None and again.get(cid).status == CONFIRMED
            and type(again.get(cid).value) in (int, float) for said in [explain.rule(skill, again, cid, say.ko)] if said]
    if not rows:
        return None
    given = ", ".join(say.named(skill, again, i["id"], again.get(i["id"]).value) for i in skill.inputs if again.get(i["id"]) is not None and again.get(i["id"]).value is not None)
    lead = say(f"다시 계산해도 같습니다. 쓴 조건은 {given}입니다.", f"I worked it out again and it is the same. It uses {given}.") if not off else \
        say(f"다시 계산하니 {', '.join(held.get(c).label for c in off)} 값이 다릅니다. 아래가 새로 계산한 값입니다.", f"Worked out again, {', '.join(held.get(c).label for c in off)} differ. These are the new values.")
    tail = say("\n조건이 잘못됐다면 ‘수량을 30으로 바꿔줘’처럼 알려 주세요.", "\nIf a condition is wrong, tell me the right one.") if not off else ""
    return notes.tell(a, text, n, "check", lead + "\n" + "\n".join(rows) + tail, job.ref)


# --- what changes something -------------------------------------------------------------------------------------------------------
def _price(job: "inquiry.Job", state: State) -> Any:
    return next((state.get(i["id"]) for i in job.skill.inputs if re.search(r"\.price(?:@\d+)?$", i["id"]) and state.get(i["id"]) is not None and type(state.get(i["id"]).value) in (int, float)), None)


def _tried(job: "inquiry.Job", cid: str, value: Any, end: str) -> Optional[float]:
    trial = job.state.copy()
    c = trial.get(cid).clone()
    c.value = value
    trial.put(c)
    trial.invalidate([cid])
    got = inquiry._finish(job.skill, trial).get(end)
    return got.value if got is not None and type(got.value) in (int, float) else None


def _fit(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """The unit price a total comes from. It is said, not stored: a lower price or a discount is the user's choice."""
    m = _FIT.search(t)
    got = _end(jobs) if m else None
    if not m or got is None or not _bare(t, m) or re.search(r"몇|수량|개수|how many|quantity", t) or re.search(r"할인율?(?:이|을|은|는|로)\s*(?:얼마|몇|어느|어떻)|\bwhat discount\b|\bdiscount (?:would|do|should|to)\b", t):
        return None   # a question of the discount itself is worked out backwards by `inquiry`
    job, state, c = got
    goal, price = plainsums.amount(m.group("n") or m.group("en")).value, _price(job, job.state)
    if price is None or not goal:
        return None
    lo, hi = _tried(job, price.id, 0, c.id), _tried(job, price.id, 1_000_000, c.id)
    if lo is None or hi is None or hi <= lo:
        return None
    x = (goal - lo) / (hi - lo) * 1_000_000
    if x < 0:
        return None
    near = int(round(x)) if x >= 100 else round(x, 2)
    makes = _tried(job, price.id, near, c.id)
    off = next((state.get(i["id"]).value for i in job.skill.inputs if i["id"].partition("@")[0].endswith(".discount") and state.get(i["id"]) is not None), 0)
    cut = f"할인율로 맞추려면 {i18n.number(round(100 - (goal / c.value) * 100, 2))}%입니다. " if not off and goal < c.value else ""
    word = i18n.josa(price.label, "을/를")
    offers.put(job.skill.name, job.ref, [(price.id, near)])
    return _tell(a, text, n, f"{word} {_money(state, near)}으로 하면 {c.label}이 {_money(state, makes or 0)}이 됩니다(목표 {_money(state, goal)}, 지금 {i18n.number(price.value)}). {cut}아직 바꾸지 않았습니다. ‘{word} {near}원으로 바꿔줘’라고 하면 바꿉니다.",
                 f"With a {price.label} of {_money(state, near)} the {c.label} is {_money(state, makes or 0)} (you want {_money(state, goal)}). Nothing was changed yet: say “change the {price.label} to {near}”.", job.ref)


def _steps(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"첫 10개는 만원이고 나머지는 9천원이야": the unit price is the average of the two over the quantity."""
    m = _STEPS.search(t)
    job = next((j for j in jobs if _price(j, j.state) is not None), None) if m else None
    if not m or job is None:
        return None
    qty = next((job.state.get(i["id"]) for i in job.skill.inputs if re.search(r"\.(?:qty|quantity)(?:@\d+)?$", i["id"])), None)
    k = _count(m.group("k") or m.group("k2"))
    a1, b1 = (plainsums.amount(x).value for x in (m.group("a") or m.group("a2"), m.group("b") or m.group("b2")))
    if qty is None or type(qty.value) not in (int, float) or not 0 < k < qty.value:
        return None
    mean = Fraction(k) * Fraction(str(a1)) + (Fraction(str(qty.value)) - k) * Fraction(str(b1))
    mean /= Fraction(str(qty.value))
    value: Any = int(mean) if mean.denominator == 1 else float(mean)
    price, rest = _price(job, job.state), i18n.number(qty.value - k)
    say = inquiry._Words(a.lang)
    a._notices.append(say(f"처음 {k}개는 {i18n.number(a1)}, 나머지 {rest}개는 {i18n.number(b1)}이라서 평균인 {i18n.number(round(value, 4))}을 단가로 씁니다.",
                          f"The first {k} at {i18n.number(a1)} and the other {rest} at {i18n.number(b1)} make an average unit price of {i18n.number(round(value, 4))}."))
    return _correct(a, text, n, job, [Claim(price.id, price.type, value, "probe", label=price.label)])


def _correct(a: "Agent", text: str, n: int, job: "inquiry.Job", claims: List[Claim]) -> List["Answer"]:
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, claims, text, n, {})
    return a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))


def _copied(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"견적서 하나 더 만들어줘. 수량만 50개로": a piece of work of its own, begun from the conditions of the last one."""
    if not _COPY.search(t) or re.search(r"[?？]", t) or not _LIKE_IT.search(t) and not re.search(r"만들|복사|복제|작성|뽑|써 ?줘|\b(?:make|copy|duplicate|clone|create|write|another)\b", t):
        return None
    job = next((j for j in jobs if (j.skill.owns(t) or _LIKE_IT.search(t) and not any(s.owns(t) for s in a.skills if not s.fallback)) and j.ref == "main" and not hasattr(j.skill, "items") and "@" not in j.skill.name), None)
    if job is None:
        return None
    left = _COPY.sub(" ", t)
    left = re.sub(r"(?<=[가-힣\d])(?:짜리)(?:로도|로|도)?|(?<=[가-힣])만(?=\s)|(?<=원|개|대|장)(?:으로|로)도?", " ", left)
    left = re.sub(r"(?<![\d가-힣])(만|천) ?원", r"1\1원", left)
    changed = {c.id: c for c in job.skill.interpret(left, "probe", job.state, 0)}
    if not changed and (not _LIKE_IT.search(t) or re.search(r"\d", t)):
        return None
    req = f"req.{n}"
    claims = []
    for i in job.skill.inputs:
        c = changed.get(i["id"]) or job.state.get(i["id"])
        if c is not None and c.value is not None:
            claims.append(Claim(c.id, i["type"], c.value, req, label=c.label, source_ref="" if i["id"] in changed else "copied"))
    kept = [x.label for x in claims if x.source_ref]
    for x in claims:
        x.source_ref = ""
    say = inquiry._Words(a.lang)
    a._notices.append(say(f"{', '.join(kept)}: 앞의 작업과 같은 값을 씁니다.", f"{', '.join(kept)}: the same as in the one before.") if kept else "")
    return a._start(text, n, bool(a.open_tasks()), job.skill, claims)[1]


# --- wider questions ----------------------------------------------------------------------------------------------------------------
def _gist(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    if not _GIST.search(t) or settled.CHANGE.search(t) or len(t) > 60:
        return None
    say, main, rows = inquiry._Words(a.lang), a.repo.read_state("main"), []
    for job in reversed(a._jobs()):
        if not isinstance(job.skill, SpecSkill):
            continue
        for p in ([p for p in earlier.pieces(a.repo, job.skill, main) if p.ref == "main"] if job.ref == "main" and not hasattr(job.skill, "items") else []) or [job]:
            state = inquiry._finish(p.skill, p.state.copy())
            cid = measure._ends(inquiry.Job(p.skill, p.state, job.ref), state)
            given = [say.named(p.skill, state, i["id"], state.get(i["id"]).value) for i in p.skill.inputs if state.get(i["id"]) is not None and state.get(i["id"]).value is not None]
            end = f" → {state.get(cid).label} {_money(state, state.get(cid).value)}" if cid else ""
            rows.append(f"- {p.skill.title_on('', main)}: {', '.join(given[:6])}{end}")
    if not rows:
        return None
    return notes.tell(a, text, n, "all", say(f"지금까지 한 작업은 {len(rows)}건입니다.\n", f"{len(rows)} pieces of work so far.\n") + "\n".join(rows[-20:]))


def _both(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"둘이 합치면 얼마야?": the last pieces of one kind of work, or the last pieces there are, added up."""
    m = _BOTH.match(t)
    if not m:
        return None
    main, rows = a.repo.read_state("main"), []  # type: Any, List[Tuple[str, float, State]]
    for job in jobs:
        many = [p for p in earlier.pieces(a.repo, job.skill, main) if p.ref == "main"] if job.ref == "main" and not hasattr(job.skill, "items") else []
        for k, p in enumerate(many or [job], 1):
            got = _end([inquiry.Job(p.skill, p.state, job.ref)])
            if got is not None:
                rows.append((earlier.titled(job.skill, main, p.n, k if len(many) > 1 else 0) if many else job.skill.title_on("", main), got[2].value, got[1]))
        if len(many) > 1:
            break
    want = {"둘": 2, "두": 2, "두개": 2, "셋": 3, "세개": 3}.get((m.group("k") or "").replace(" ", ""), {"both": 2, "all three": 3}.get(m.group("en") or "", 0))
    rows = rows[-want:] if want else rows
    if len(rows) < 2 or want and len(rows) != want or len({_money(s, 1) for _, _, s in rows}) > 1:
        return None
    parts = " + ".join(f"{name} {_money(s, v)}" for name, v, s in rows)
    whole = _money(rows[0][2], sum(v for _, v, _ in rows))
    return _tell(a, text, n, f"합치면 {whole}입니다({parts}).", f"{whole} together ({parts}).", "main")


_SALES = lazy(r"^(?:총 ?)?(?:매출(?:액)?|수입|판매액|revenue|sales|income)$")
_GAIN = lazy(r"^(?:영업 ?|순 ?)?(?:이익|이윤|수익|손익|profit|net profit|gain)$")


def _margin(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """The profit margin of work that holds a profit and the sales it is part of."""
    if not _RATE.search(t) or re.search(r"\d", t):
        return None
    for job in jobs:
        state = inquiry._finish(job.skill, job.state.copy())
        held = [c for c in state if "#" not in c.id and c.status == CONFIRMED and type(c.value) in (int, float) and job.skill.names(c.id)]
        gain, sales = (next((c for c in held if pat.match((c.label or "").lower().strip())), None) for pat in (_GAIN, _SALES))
        if gain is None or sales is None or not sales.value:
            continue
        x = i18n.number(round(gain.value / sales.value * 100, 2))
        return _tell(a, text, n, f"이익률은 {x}%입니다({gain.label} {i18n.number(gain.value)} ÷ {sales.label} {i18n.number(sales.value)}).", f"The profit margin is {x}% ({gain.label} {i18n.number(gain.value)} ÷ {sales.label} {i18n.number(sales.value)}).", job.ref)
    return None


def _more_paid(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """A loan paid back faster: how many months it takes, and the interest that saves."""
    m = _EXTRA.search(t)
    job = next((j for j in jobs if j.skill.name.partition("@")[0] == "loan"), None) if m else None
    if not m or job is None or settled.CHANGE.search(t) and not (inquiry.supposes(t) or re.search(r"면\W*$", t)):
        return None
    at = "@" + job.skill.name.partition("@")[2] if "@" in job.skill.name else ""
    state = inquiry._finish(job.skill, job.state.copy())
    held = [state.get(f"loan.{x}{at}") for x in ("amount", "rate", "months", "payment", "interest")]
    if any(c is None or type(c.value) not in (int, float) for c in held):
        return None
    p, rate, months, pay, was = (float(c.value) for c in held)
    more = plainsums.amount(m.group("n") or m.group("en")).value
    left, k, paid = p, 0, 0.0
    while left > 0.5 and k < months:
        due = left * (1 + rate / 1200)
        x = min(due, pay + more)
        left, paid, k = due - x, paid + x, k + 1
    y, mo = divmod(k, 12)
    won = lambda v: i18n.number(int(round(v)))  # noqa: E731
    return _tell(a, text, n, f"매달 {won(pay + more)}씩 갚으면 {k}개월({y}년{f' {mo}개월' if mo else ''}) 만에 끝납니다. {int(months) - k}개월 빨라지고, 이자는 {won(was)}에서 {won(paid - p)}으로 {won(was - paid + p)} 줄어듭니다. 저장된 값은 그대로입니다.",
                 f"Paying {won(pay + more)} a month ends it in {k} months, {int(months) - k} sooner. The interest falls from {won(was)} to {won(paid - p)}. Nothing stored was changed.", job.ref)


def _ordered(a: "Agent", t: str, text: str, n: int, jobs: Any) -> Optional[List["Answer"]]:
    """"How much more is it if I order 50?": the total at another quantity, beside the one there is."""
    m = _ORDER.search(t)
    got = _end(jobs) if m else None
    if not m or got is None:
        return None
    job, state, c = got
    qty = next((job.state.get(i["id"]) for i in job.skill.inputs if re.search(r"\.(?:qty|quantity)(?:@\d+)?$", i["id"]) and job.state.get(i["id"]) is not None), None)
    k = _count(m.group("n") or m.group("k"))
    x = _tried(job, qty.id, k, c.id) if qty is not None and k else None
    if x is None:
        return None
    gap = x - c.value
    return _tell(a, text, n, f"{_money(state, abs(gap))} {'더 듭니다' if gap >= 0 else '덜 듭니다'}. {qty.label} {i18n.number(k)}이면 {c.label} {_money(state, x)}, 지금은 {_money(state, c.value)}입니다.",
                 f"{_money(state, abs(gap))} {'more' if gap >= 0 else 'less'}: {_money(state, x)} for {i18n.number(k)}, against {_money(state, c.value)} for {i18n.number(qty.value)}.", job.ref)


__all__ = ["answer"]
