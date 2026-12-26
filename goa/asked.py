"""Questions with numbers of their own, answered from the state there is, or the one a change just led to.

    총액이 50만원 넘는지 / 예산 35만원에서 얼마 남는지 / 전보다 얼마 늘었는지 / 3명이 나누면 얼마인지
    원가 9000원이면 얼마 남는지 / 1월 25일 전에 끝나는지 / 할인 10%면 얼마고 20%면 얼마야?

`goa.worded` marks the names and numbers. Each reader looks for what it needs, and `_left` makes sure that nothing said was
passed over: a question with a word nobody read is not answered here. Nothing is stored."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import confirm, i18n, inquiry, lists, offers, onward, worded
from .patterns import later, lazy
from .worded import FIELD, ITEM, JOB, NUM, RESULT, TIMES

if TYPE_CHECKING:
    from .agent import Agent

listfollow, measure, several, spoken, tables = map(later, ("listfollow", "measure", "several", "spoken", "tables"))


class Reply(NamedTuple):
    text: str
    ref: str = "main"


# What may stand beside the names and numbers of a question without changing what it asks.
_FILL = lazy(rf"{JOB}|[\s,.?？!~‘’“”()·]+|(?:그럼|그러면|혹시|지금|현재|이제|그거|이거|이건|그건|그게|그래서|실제로|전부|모두|다|총|각각|좀|한 ?번|같이|또|다시|도대체|대략|딱|정도|결국|최종|거기서|여기서|우리|내|이|그|저)(?=[\s,.?]|$)"
             r"|(?:으로|로|이|가|은|는|을|를|의|도|만|에|에서|이면|면|이고|고|인데|원|과|와|이랑|랑|하면|라면|이라면|일 ?때|까지|씩|보다)(?=[\s,.?]|$|[\ue000-\uf8ff])"
             r"|(?:알려|말해|확인(?:해)?|봐|보여|계산(?:해)?|체크(?:해)?|따져|살펴|비교(?:해)?)\s?(?:줘요?|주세요|줄래요?|봐|주라|보자)?|궁금(?:해|하다|합니다)|부탁(?:해|드려요?)"
             r"|얼마(?:나|인지|나 ?되는지|야|예요|인가요?|지|죠|일까|가|를|로|씩)?|몇|뭐(?:야|지)?|되는지|되나요?|돼요?|되지|인지|이야|야|예요|이에요|입니까|일까|인가요?|나와|나오는지"
             r"|\b(?:please|can|could|you|tell|let|me|know|check|see|whether|if|the|is|are|does|do|will|would|it|that|this|there|be|a|an|of|to|for|in|on|with|and|so|then|now|how|much|what|say|have|has|we|i|my|our|show|total|amount|won|come|comes|out|get|each|at|from|by|too|still|actually|be)\b", re.IGNORECASE)
_BUDGET = r"(?:예산|한도|돈|budget|limit)"


class Case(NamedTuple):
    job: Any
    state: Any
    end: str

    @property
    def value(self) -> Any:
        return self.state.get(self.end).value


def _case(a: "Agent") -> Optional[Case]:
    found = onward._end([j for j in a._jobs() if hasattr(j.skill, "_items")])
    if found is None:
        return None
    job, state, c = found
    return Case(job, state, confirm._Q.main(job, state, c))


_SHORT = ((r"(?<![가-힣])이자(?!율|\s?\d)", "interest"), (r"(?<![가-힣])세금", "tax"))


def _all_named(said: Optional[worded.Said]) -> Optional[worded.Said]:
    """`said` with the short names of results marked too: "이자" for "총 이자", "세금" for "이자 세금"."""
    if said is None:
        return None
    text, at, names = said.text, list(said.at), dict(said.names)
    used = {ord(m) for m in names}
    for job in said.jobs[:3]:
        blank = re.sub(r"[\ue000-\uf8ff]", "\0", text)
        short = [inquiry.Said(m.start(), m.end(), f"{job.skill.name}.{end}") for word, end in _SHORT for m in re.finditer(word, blank) if f"{job.skill.name}.{end}" in job.skill.produces]
        for x in sorted({y.start: y for y in [*short, *inquiry._spoken(blank, job.skill, job.state)]}.values(), key=lambda y: y.start, reverse=True):
            if x.end > len(text) or "\ue000" <= text[x.end - 1] <= "\uf8ff":
                continue
            if x.cid not in job.skill.produces or "\ue000" <= text[x.start] <= "\uf8ff" or type(getattr(inquiry.done(job).get(x.cid), "value", None)) not in (int, float):
                continue
            mark = next((k for k in range(ord(RESULT[1]), ord(RESULT[3]) + 1) if k not in used), None)
            if mark is None:
                break
            used.add(mark)
            text, at = text[:x.start] + chr(mark) + text[x.end:], at[:x.start + 1] + at[x.end:]
            names[chr(mark)] = [worded.Name(job, x.cid)]
    return said._replace(text=text, at=at, names=names)


def standing(a: "Agent") -> Dict[str, Any]:
    """Every value of the work there is, before a change."""
    out: Dict[str, Any] = {}
    for job in a._jobs():
        if hasattr(job.skill, "_items"):
            out.update({c.id: c.value for c in inquiry.done(job) if "#" not in c.id})
    return out


class Asked:
    def __init__(self, a: "Agent", text: str, told: Sequence[str], last: Optional["Asked"] = None, before: Optional[Dict[str, Any]] = None, alone: bool = False) -> None:
        self.a, self.text, self.last, self.before, self.alone = a, text, last, before, alone   # alone: GOA has other readers for one question
        said = _all_named(worded.read(a, lists.dates(text)))
        self.said = said
        self.t = said.text if said is not None else ""
        self.q = confirm._Q(a, text, said) if said is not None else None
        self.say = inquiry._Words(a.lang)
        self.limit: Any = None      # (amount, whether it is a budget) said in this question, or in the one before
        self.told = " ".join(told).lower()
        self.used: List[str] = []

    def word(self, mark: str) -> str:
        """How the message says what `mark` stands for."""
        k = self.t.index(mark)
        return self.said.words(lists.dates(self.text), k, k + 1).lower()

    # --- what it names
    def marks(self, kind: str) -> List[str]:
        return re.findall(kind, self.t)

    def numbers(self) -> List[Tuple[str, Any]]:
        return [(m, self.said.numbers[m]) for m in self.marks(NUM)] if self.said is not None else []

    def money(self) -> List[Tuple[str, Any]]:
        return [(m, n) for m, n in self.numbers() if n.unit == "won" or not n.unit and n.value >= 1000]

    def case(self) -> Any:
        """The work and the amount it asks about: the result it names, else the one the work ends in."""
        names = [m for m in self.marks(RESULT) if self.said.names.get(m)]
        jobs = [m for m in self.marks(JOB) if self.said.names.get(m)]
        x = self.q.case(*names[:1], *jobs[:1])
        return x

    def fits(self, *more: str) -> bool:
        """Whether nothing is said besides what was read: `more` are the words this kind of question goes by."""
        t = self.t
        if re.search(TIMES, t):   # "합계의 절반", "수량이 두 배면"
            return False
        for pat in more:
            t = re.sub(pat, " ", t)
        for _ in range(3):   # a word between two that go may only stand alone then
            t = _FILL.sub(" ", t)
        t = re.sub(r"[\ue000-\uf8ff]", " ", t)
        t = re.sub(r"[^\w]+", "", t)
        return not t


def _money(q: Asked, x: Any, v: Any) -> str:
    return q.q.show(x, v)


_OVER = r"안 ?넘\S*|(?:못|안) ?(?:미치|되)\S*|넘\S*|초과\S*|이상\S*|이하\S*|미만\S*|이내\S*|(?:안|이내|범위)(?:에|으로)\s*(?:들어\S*|되\S*|가능\S*|맞\S*)|보다\s*(?:커|크|많|높|비싸|작|적|싸|낮)\S*|충분\S*|모자라\S*|부족\S*|\b(?:exceeds?|over|above|more than|greater than|under|below|less than|within|fits?|stays?|goes?|go|exceeding|higher than|lower than|inside|enough)\b"


def _verdict(how: str, now: float, top: float) -> Tuple[bool, bool]:
    """(whether what is asked holds, whether the amount is over)."""
    h = how.replace(" ", "")
    if re.match(r"이하|안넘|이내|안에|안으로|범위|충분|within|fit|stay|inside|enough", h):
        return now <= top, now > top
    if re.match(r"미만|못미치|안되|보다작|보다적|보다싸|보다낮|under|below|lessthan|lowerthan", h):
        return now < top, now > top
    if h.startswith("이상"):
        return now >= top, now > top
    return now > top, now > top


def _over(q: Asked) -> Optional[Tuple[bool, Reply]]:
    m = re.search(_OVER, q.t)
    if m is None or re.search(r"이면|으면|라면", m.group()) and not re.search(r"알려|말해|let me know|tell me", q.t):
        return None
    x = q.case()
    if x is None:
        return None
    say, cash = q.say, q.money()
    items = [y for i in q.marks(ITEM) for y in q.said.names.get(i, []) if y.job.skill.name == x.job.skill.name]
    counts = [(k, n) for k, n in q.numbers() if n.unit == "cnt" or not n.unit and n.value < 1000]
    fields = [y.cid for f in q.marks(FIELD) for y in q.said.names.get(f, []) if y.job.skill.name == x.job.skill.name]
    if len(items) == 1 and len(counts) == 1 and not cash:   # "노트가 10개 이하면"
        c = x.state.get(f"{x.job.skill.name}.q{items[0].item}") or x.state.get(f"{x.job.skill.name}.a{items[0].item}")
        now, top, label = c.value if c is not None else None, counts[0][1].value, dict(x.job.skill.items).get(items[0].item, "")
        shown = lambda v: i18n.number(v)  # noqa: E731
    elif len(cash) == 1 and len(q.numbers()) == 1:
        now, top, label = x.value if hasattr(x, "value") else x.state.get(x.end).value, cash[0][1].value, q.q.label(x)
        shown = lambda v: _money(q, x, v)  # noqa: E731
    elif not q.numbers() and (any(f.endswith(".budget") for f in fields) or re.search(_BUDGET, q.t)):
        cid = next((f for f in fields if f.endswith(".budget")), "")
        held = x.state.get(cid) if cid else None
        total = next((x.state.get(c) for c in x.job.skill.work if x.state.get(c) is not None and c.endswith((".total", ".spent"))), None)
        if held is None or total is None:
            return None
        now, top, label = _amount(total.value), held.value, total.label
        shown = lambda v: i18n.number(v)  # noqa: E731
    else:
        return None
    if type(now) not in (int, float) or not q.fits(_OVER, _BUDGET, r"때|경우"):
        return None
    q.limit = (top, bool(re.search(_BUDGET, q.t)))
    yes, over = _verdict(m.group(), now, top)
    gap = round(abs(now - top), 2)
    side = say(f"{i18n.josa(i18n.number(top), '와/과')} 같습니다" if not gap else f"{i18n.number(top)}보다 {i18n.number(gap)} {'많습니다' if over else '적습니다'}",
               f"exactly {i18n.number(top)}" if not gap else f"{i18n.number(gap)} {'more' if over else 'less'} than {i18n.number(top)}")
    word = say(("네, " if yes else "아니요, ") + ("넘습니다" if over else "넘지 않습니다"), ("Yes, " if yes else "No, ") + ("it is over" if over else "it is not over"))
    return yes, Reply(say(f"{word}. {i18n.josa(label, '은/는')} {shown(now)}이고 {side}.", f"{word}. The {label} is {shown(now)}, {side}."), x.job.ref)


def _amount(v: Any) -> Any:
    """The amount of a result, also of one told in words: "₩2,800,000(예산 ₩2,000,000 초과)"."""
    m = re.match(r"\D{0,3}(\d[\d,]*)", v) if isinstance(v, str) else None
    return int(m.group(1).replace(",", "")) if m else v


def holds(q: Asked) -> Optional[Tuple[bool, str]]:
    """Whether a condition on a result is met now, and how that is said."""
    got = _over(q) if q.said is not None else None
    if got is None:
        return None
    return got[0], re.sub(r"^[^.]*\. ", "", got[1].text)


_LEFT = r"남\S*|잔금\S*|잔액\S*|나머지\S*|여유\S*|\b(?:left(?: over)?|remain\w*|balance|still owed?|due)\b"
_PAID = r"선금|계약금|착수금|보증금|예약금|중도금|deposit|advance|down ?payment"
_GOT = r"받았\S*|받으면|받은|냈\S*|내면|입금\S*|들어왔\S*|있\S*|\b(?:got|received|paid|already)\b"


def _left_over(q: Asked) -> Optional[Reply]:
    if not re.search(_LEFT, q.t):
        return None
    x, cash, say = q.case(), q.money(), q.say
    if x is None:
        return None
    paid = bool(re.search(_PAID, q.t + " " + q.told))
    amount = cash[0][1].value if len(cash) == 1 else None
    if amount is None and q.told:
        said = worded.mark(q.told, q.said.jobs)
        money = [n for n in said.numbers.values() if n.unit == "won" or not n.unit and n.value >= 1000]
        amount = money[0].value if len(money) == 1 else None
    if amount is None and not cash and q.last is not None and q.last.limit is not None:
        amount = q.last.limit[0]
    if amount is None and not cash:
        fields = [y.cid for f in q.marks(FIELD) for y in q.said.names.get(f, []) if y.cid.endswith(".budget")]
        held = x.state.get(fields[0]) if fields else None
        amount = held.value if held is not None else None
        if amount is not None and any(c.endswith(".left") for c in x.job.skill.work):
            return None   # the work says itself what is left
    if amount is None:
        return None
    now, lead = x.state.get(x.end).value, ""
    name = x.job.skill.name
    changes = _supposed(q, x, [n for n in q.numbers() if n not in cash])
    if changes is None:
        return None
    if changes:
        now = q.q.tried(x, changes)
        if now is None:
            return None
        lead = say(f"{_named(q, x, changes)} 하면 ", f"With {_named(q, x, changes)}, ")
        offers.put(name, x.job.ref, list(changes.items()))
    if not q.fits(_LEFT, _PAID, _BUDGET, _GOT, r"하면|바꾸면|돈|금액|이미|먼저"):
        return None
    gap, label = round(now - amount if paid else amount - now, 2), q.q.label(x)
    a, b = i18n.number(amount), _money(q, x, now)
    tail = say(" 가정한 계산이라 저장된 값은 그대로입니다.", " Nothing stored was changed.") if changes else ""
    if paid:
        said = say(f"{lead}남은 금액은 {_money(q, x, gap)}입니다. {label} {b}에서 받은 {i18n.josa(a, '을/를')} 뺐습니다.{tail}", f"{lead}{_money(q, x, gap)} is left to pay: the {label} {b} minus the {a} already paid.{tail}") if gap >= 0 else \
            say(f"{lead}받은 금액이 {label} {b}보다 {i18n.number(-gap)} 많습니다.{tail}", f"{lead}What was paid is {i18n.number(-gap)} more than the {label} {b}.{tail}")
    else:
        said = say(f"{lead}{_money(q, x, gap)} 남습니다. 예산 {a}에서 {label} {i18n.josa(b, '을/를')} 뺀 금액입니다.{tail}", f"{lead}{_money(q, x, gap)} is left: the budget {a} minus the {label} {b}.{tail}") if gap >= 0 else \
            say(f"{lead}예산 {a}보다 {i18n.number(-gap)} 모자랍니다. {i18n.josa(label, '은/는')} {b}입니다.{tail}", f"{lead}The budget of {a} is {i18n.number(-gap)} short: the {label} is {b}.{tail}")
    return Reply(said, x.job.ref)


def _named(q: Asked, x: Any, changes: Dict[str, Any]) -> str:
    unit = lambda c: "%" if x.job.skill._items[c].get("unit") == "%" else ""  # noqa: E731
    rows = [f"{q.q.label(x, c)} {i18n.number(v)}{unit(c)}" for c, v in changes.items()]
    return i18n.josa(", ".join(rows), "으로/로") if q.say.ko else i18n.join(rows, "en")


def _supposed(q: Asked, x: Any, numbers: Sequence[Tuple[str, Any]]) -> Optional[Dict[str, Any]]:
    """The inputs a question gives other values ("수량이 40개고 할인이 10%면"); None when a number has no place."""
    out: Dict[str, Any] = {}
    skill = x.job.skill
    if re.search(r"(?:늘|줄|올리|내리|오르|더하|추가하|빼)\S*면|더\s*\S*면|까지|\b(?:more|fewer|less|extra|another|up to)\b", q.t):
        return None   # "4개 늘면" is no new quantity of 4
    for mark, n in numbers:
        at = q.t.index(mark)
        near = [(m.start(), y.cid) for m in re.finditer(FIELD, q.t) for y in q.said.names.get(m.group(), []) if y.job.skill.name == skill.name and len(y.cid) > 1]
        named = [c for s, c in sorted(near, key=lambda r: abs(r[0] - at)) if _unit_fits(skill, c, n)]
        cid = named[0] if named else _by_unit(skill, n)
        if not cid or cid in out:
            return None
        out[cid] = skill.in_full(cid, n.value, n.word)
    return out


def _unit_fits(skill: Any, cid: str, n: Any) -> bool:
    item = skill._items.get(cid, {})
    if n.unit == "pct":
        return item.get("unit") == "%"
    if item.get("unit") == "%":
        return False
    return bool(item.get("currency")) if n.unit == "won" else not item.get("currency") or not n.unit and n.value >= 1000


def _by_unit(skill: Any, n: Any) -> str:
    """The one input a bare number can be: "30개" of a quote is its quantity, "10%" its discount."""
    if skill.name == "invoice":
        return {"cnt": "invoice.qty", "pct": "invoice.discount", "won": "invoice.price"}.get(n.unit, "")
    if n.unit == "pct" and f"{skill.name}.discount" in skill._items:
        return f"{skill.name}.discount"
    word = re.sub(r"^[\d.,\s]+", "", n.word)
    near = [c for c, x in skill._items.items() if word and word in [str(w).lower() for w in [*x.get("units", ()), *x.get("keywords", ()), *x.get("convert", ())]]]
    return near[0] if len(near) == 1 else ""


_THAN_BEFORE = r"(?:전|아까|이전|원래|기존|처음|방금)(?:보다|에 ?비해|이랑|하고)?|차이\S*|늘\S*|줄\S*|올랐\S*|내렸\S*|올라\S*|더|덜|비싸\S*|싸\S*|변\S*|달라\S*|\b(?:more|less|before|than|earlier|previously|difference|changed?|went up|went down|increased?|decreased?|was)\b"


def _than_before(q: Asked) -> Optional[Reply]:
    if q.before is None or q.numbers() or not re.search(r"전보다|전에 ?비해|이전|아까|원래|기존|처음|차이|늘었|줄었|올랐|내렸|\bbefore\b|\bdifference\b|\bearlier\b", q.t):
        return None
    x = q.case()
    was = q.before.get(x.end) if x is not None else None
    if type(was) not in (int, float) or not q.fits(_THAN_BEFORE):
        return None
    now, say = x.state.get(x.end).value, q.say
    gap, label = round(now - was, 2), q.q.label(x)
    if not gap:
        return Reply(say(f"{i18n.josa(label, '은/는')} {_money(q, x, now)}으로 전과 같습니다.", f"The {label} is {_money(q, x, now)}, the same as before."), x.job.ref)
    return Reply(say(f"{i18n.josa(label, '이/가')} {_money(q, x, was)}에서 {_money(q, x, now)}으로 {_money(q, x, abs(gap))} {'늘었습니다' if gap > 0 else '줄었습니다'}.",
                     f"The {label} went from {_money(q, x, was)} to {_money(q, x, now)}: {_money(q, x, abs(gap))} {'more' if gap > 0 else 'less'}."), x.job.ref)


_SHARE = r"나누\S*|나눠\S*|나눌\S*|1/n|n분의 ?1|씩|인당|당|내면|내야\S*|부담\S*|더치\S*|명이서|명이|\b(?:split|divided?|between|among|per person|per head|each|share|people|persons?|ways)\b"
_COUNT_WORDS = {"두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}


def _shared(q: Asked) -> Optional[Reply]:
    if not re.search(r"나누|나눠|인당|명이|더치|n분의|\b(?:split|divide|per person|per head|each)\b", q.t + ("" if "인당" not in q.text else " 인당")):
        return None
    x = q.case()
    if x is None or re.search(r"번에|회에|개월|차례", q.t):
        return None
    found = re.findall(r"(\d{1,4}|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(?:명|사람|people|persons?)", f"{q.text.lower()} {q.told}")
    ways = {int(w) if w.isdigit() else _COUNT_WORDS[w] for w in found}
    k = ways.pop() if len(ways) == 1 else 0
    others = [n for _, n in q.numbers() if n.value not in (k, 1)]
    if k < 2 or others or not q.fits(_SHARE, r"명\S{0,2}|사람\S{0,2}|두|세|네|다섯"):
        return None
    now, say = x.state.get(x.end).value, q.say
    each = now / k
    whole_ = int(each) if x.state.get(x.job.skill.name + ".currency") is None or str(getattr(x.state.get(x.job.skill.name + ".currency"), "value", "") or "KRW") == "KRW" else round(each, 2)
    left = round(now - whole_ * k, 2)
    more = say(f" 나누고 {i18n.number(left)}이 남습니다.", f" {i18n.number(left)} is left over.") if left else ""
    return Reply(say(f"{k}명이 나누면 한 사람에 {_money(q, x, whole_)}입니다. {q.q.label(x)} {_money(q, x, now)} 기준입니다.{more}", f"Split {k} ways, it is {_money(q, x, whole_)} each, from the {q.q.label(x)} {_money(q, x, now)}.{more}"), x.job.ref)


_COST = r"원가|매입가|사입가|cost price|unit cost|cost"


def _margin(q: Asked) -> Optional[Reply]:
    if not re.search(_COST, q.t) or not re.search(r"남|이익|마진|벌|\b(?:profit|margin|make|left)\b", q.t):
        return None
    x, cash, say = q.case(), q.money(), q.say
    if x is None or len(cash) != 1 or x.job.skill.name != "invoice" or not q.fits(_COST, r"남\S*|이익\S*|마진\S*|벌\S*|개당|하나에|\b(?:profit|margin|make|left|unit)\b"):
        return None
    cost, net, qty = cash[0][1].value, x.state.get("invoice.net").value, x.state.get("invoice.qty").value
    gain = round(net - cost * qty, 2)
    return Reply(say(f"{_money(q, x, gap_(gain))} {'남습니다' if gain >= 0 else '손해입니다'}. 부가세를 뺀 공급가액 {_money(q, x, net)}에서 원가 {i18n.number(cost)} × {i18n.number(qty)}개를 뺐습니다.",
                     f"{_money(q, x, gap_(gain))} {'profit' if gain >= 0 else 'loss'}: the net amount {_money(q, x, net)} without VAT, minus a cost of {i18n.number(cost)} × {i18n.number(qty)}."), x.job.ref)


def gap_(v: Any) -> Any:
    return abs(v)


_ISO = lazy(r"\d{4}-\d{2}-\d{2}")


def _by_date(q: Asked) -> Optional[Reply]:
    """"1월 25일 전에 끝나는지"."""
    days = _ISO.findall(lists.dates(q.text))
    if len(days) != 1 or not re.search(r"끝|마치|완료|\b(?:finish\w*|end\w*|done|complete\w*)\b", q.text.lower()):
        return None
    found = next(((j, inquiry.done(j)) for j in q.said.jobs if getattr(j.skill, "kind", "") == lists.PLAN), None)
    end = found[1].get(found[0].skill.name + ".end") if found else None
    try:
        last, top = datetime.date.fromisoformat(str(end.value)), datetime.date.fromisoformat(days[0])   # type: ignore[union-attr]
    except (AttributeError, ValueError):
        return None
    t = q.text.lower()
    if re.search(r"려면|언제|며칠|얼마나|몇|\b(?:when|how|to (?:finish|end|be done))\b", t):
        return None   # "25일까지 끝내려면 언제 시작해?"
    strict = bool(re.search(r"전에|이전|\bbefore\b", t))
    if not strict and not re.search(r"까지|안에|\bby\b", t):
        return None
    yes, say, late = last < top if strict else last <= top, q.say, (last - top).days
    word = say("네, 끝납니다" if yes else "아니요, 못 끝냅니다", "Yes, it does" if yes else "No, it does not")
    gap = say(f"{abs(late)}일 {'늦습니다' if late > 0 else '빠릅니다'}" if late else "같은 날입니다", f"{abs(late)} days {'later' if late > 0 else 'earlier'}" if late else "the same day")
    return Reply(say(f"{word}. 종료일은 {last}이고 {top}보다 {gap}." if late else f"{word}. 종료일은 {last}로 {gap}.", f"{word}. It ends on {last}, {gap} than {top}." if late else f"{word}. It ends on {last}, {gap}."), found[0].ref)   # type: ignore[index]


_IFS = r"하면|바꾸면|되면|늘리면|줄이면|이면|면|할지|모르겠\S*|고민\S*|둘 ?중|중에?|어느|어떤|뭐가|나을\S*|좋을\S*|\b(?:or|and|if|versus|vs|not sure|units?|were)\b"


def _cases(q: Asked) -> Optional[Reply]:
    """"할인 10%면 얼마고 20%면 얼마야?", "수량 30개로 할지 40개로 할지 모르겠네": each case beside the others."""
    found = re.search(r"면|할지|\bor\b|\band\b", q.t)
    x, ns, say = q.case(), q.numbers(), q.say
    if x is None or not 2 <= len(ns) <= 6 or not found or len({n.unit for _, n in ns}) != 1:
        return None
    first = _supposed(q, x, ns[:1])
    if not first or not q.fits(_IFS):
        return None
    cid = next(iter(first))
    if not all(_unit_fits(x.job.skill, cid, n) for _, n in ns):
        return None
    said = q.q.table(x, cid, [x.job.skill.in_full(cid, n.value, n.word) for _, n in ns])
    return Reply(said, x.job.ref) if said else None


def _several_inputs(q: Asked) -> Optional[Reply]:
    """"수량이 40개고 할인이 10%면 얼마야?": more than one value supposed at once."""
    x, ns, say = q.case(), q.numbers(), q.say
    if x is None or not ns or len(ns) < 2 and q.alone or not re.search(r"면|\bif\b|\bwith\b|^(?:and )?(?:what|how) about\b|^at\b", q.t) or re.search(_COST, q.t):
        return None
    changes = _supposed(q, x, ns)
    kept = getattr(q.last, "supposed", None) or {}
    if len(ns) == 1 and len(kept) == 1 and _unit_fits(x.job.skill, next(iter(kept)), ns[0][1]) and not q.marks(FIELD):   # "10%면 얼마고 20%면?"
        changes = {next(iter(kept)): ns[0][1].value}
    if not changes or len(changes) != len(ns) or not q.fits(_IFS, r"고|이고"):
        return None
    now = q.q.tried(x, changes)
    if now is None:
        return None
    offers.put(x.job.skill.name, x.job.ref, list(changes.items()))
    q.supposed = changes   # type: ignore[attr-defined]
    return Reply(say(f"{_named(q, x, changes)} 하면 {i18n.josa(q.q.label(x), '은/는')} {_money(q, x, now)}입니다. 저장된 값은 그대로입니다.", f"With {_named(q, x, changes)}, the {q.q.label(x)} is {_money(q, x, now)}. Nothing stored was changed."), x.job.ref)


_NO_CUT = r"(?:빼|없|안 ?하|제외하)\S*|\b(?:without|no|taking off|remove[sd]?)\b"


def _without(q: Asked) -> Optional[Reply]:
    """"할인 빼면 얼마야?", "할인 없으면?"."""
    x, say = q.case(), q.say
    if x is None or not re.search(r"빼면|없으면|없이|안 ?하면|제외하면|\bwithout\b", q.t) or q.numbers():
        return None
    fields = [y.cid for f in q.marks(FIELD) for y in q.said.names.get(f, []) if y.job.skill.name == x.job.skill.name and x.job.skill._items.get(y.cid, {}).get("min", 1) == 0]
    if len(set(fields)) != 1 or not q.fits(_NO_CUT):
        return None
    changes = {**(getattr(q.last, "supposed", None) or {}), fields[0]: 0}
    now = q.q.tried(x, changes)
    if now is None:
        return None
    label = q.q.label(x, fields[0])
    return Reply(say(f"{label} 없이 계산하면 {i18n.josa(q.q.label(x), '은/는')} {_money(q, x, now)}입니다. 저장된 값은 그대로입니다.", f"Without the {label}, the {q.q.label(x)} is {_money(q, x, now)}. Nothing stored was changed."), x.job.ref)


def _saved(q: Asked) -> Optional[Reply]:
    """"할인으로 얼마 아꼈어?"."""
    if not re.search(r"아꼈|아낀|절약|덜 ?냈|이득|\bsaved?\b|\bsaving", q.t) or q.numbers():
        return None
    x, say = q.case(), q.say
    c = x.state.get(x.job.skill.name + ".discount_amount") if x is not None else None
    if c is None or type(c.value) not in (int, float) or not q.fits(r"아꼈\S*|아낀\S*|절약\S*|덜 ?냈\S*|이득\S*|할인\S*|\b(?:saved?|savings?|discount|did)\b"):
        return None
    p = x.job.skill.name + "."
    full = q.q.tried(x, {p + "discount": 0, **({p + "cut": 0} if x.state.get(p + "cut") is not None and x.state.get(p + "cut").value else {})})
    if not c.value or full is None:
        return Reply(say("지금 견적에는 할인이 없습니다.", "There is no discount in this quote."), x.job.ref)
    now = x.state.get(x.end).value
    return Reply(say(f"할인액은 {_money(q, x, c.value)}이고, {q.q.label(x)}은 할인이 없을 때보다 {_money(q, x, round(full - now, 2))} 적습니다.", f"The discount is {_money(q, x, c.value)}, and the {q.q.label(x)} is {_money(q, x, round(full - now, 2))} less than without it."), x.job.ref)


_SURE = r"맞(?:지|죠|아|나|습니까|는)\S*|거|것|바꾼|했\S*|바꿨\S*|된|한|로 ?한|\b(?:right|correct)\b"


def _sure(q: Asked) -> Optional[Reply]:
    """"단가 15000원에 수량 30개 맞죠?": each value said, beside the one there is."""
    x, ns, say = q.case(), q.numbers(), q.say
    if x is None or not ns or not re.search(r"맞(?:지|죠|아|나|습니까)|\b(?:right|correct)\b", q.t) or not q.marks(FIELD):
        return None
    got = _supposed(q, x, ns)
    if not got or len(got) != len(ns) or not q.fits(_SURE):
        return None
    unit = lambda c: "%" if x.job.skill._items[c].get("unit") == "%" else ""  # noqa: E731
    now = {c: (x.state.get(c).value if x.state.get(c) is not None else 0) for c in got}
    off = [c for c in got if now[c] != got[c]]
    rows = i18n.join([f"{q.q.label(x, c)} {i18n.number(now[c])}{unit(c)}" for c in got], "ko" if say.ko else "en")
    if not off:
        return Reply(say(f"네, 맞습니다. 지금 {rows}입니다.", f"Yes, that is right: {rows}."), x.job.ref)
    wrong = ", ".join(q.q.label(x, c) for c in off)
    return Reply(say(f"아니요, {i18n.josa(wrong, '이/가')} 다릅니다. 지금 {rows}입니다. 바꾼 것은 없습니다.", f"No, the {wrong} is different. It is {rows} now. Nothing was changed."), x.job.ref)


_VALUE = r"얼마\S*|몇 ?\S{0,3}|돼 ?있\S*|되어 ?있\S*|로|으로|값|금액"


def _values(q: Asked) -> Optional[Reply]:
    """"할인율은 얼마로 돼 있는지", "세액은 얼마고": the values it names, and nothing supposed."""
    marks = [m for m in re.findall(f"{RESULT}|{FIELD}", q.t)]
    if not marks or q.alone or q.numbers() or q.marks(ITEM) or not q.fits(_VALUE):
        return None
    say, rows, ref = q.say, [], "main"
    for m in marks[:4]:
        x = q.q.case(m, *q.marks(JOB)[:1])
        names = [y for y in q.said.names.get(m, []) if x is not None and y.job.skill.name == x.job.skill.name and len(y.cid) > 1]
        if not names:
            return None
        cid, skill, ref = names[0].cid, x.job.skill, x.job.ref
        if skill._items.get(cid, {}).get("unit") == "%" and re.fullmatch(r"부가세|부가가치세|세금|vat|tax", q.word(m)) and x.state.get(skill.name + ".tax") is not None and not re.search(r"몇\s?(?:%|퍼센트|프로)|율|\brate\b", q.t):
            cid = skill.name + ".tax"   # "부가세가 얼마야?" asks for the amount
        c = x.state.get(cid)
        value = c.value if c is not None and c.value is not None else 0 if skill._items.get(cid, {}).get("min") == 0 else None
        if type(value) not in (int, float):
            return None
        shown = f"{i18n.number(value)}%" if skill._items.get(cid, {}).get("unit") == "%" else say.exact(skill, cid, value)
        label = c.label if c is not None and c.label else skill.label(cid)
        rows.append(say(f"{i18n.josa(label, '은/는')} {shown}입니다.", f"The {label} is {shown}."))
    return Reply(" ".join(dict.fromkeys(rows)), ref)


_EARLY = r"중도 ?상환\S*|조기 ?상환\S*|(?:미리|먼저|일찍) ?갚\S*|\b(?:pay(?:ing)? (?:off|down)|prepay\w*|early|repay)\b"


def _prepaid(q: Asked) -> Optional[Reply]:
    """"5000만원 중도상환하면?": the loan without that part of its principal, over the same years."""
    if not re.search(_EARLY, q.t) or not re.search(r"면|\bif\b|\bwhat\b|\bhow\b", q.t):
        return None
    cash, say = q.money(), q.say
    found = next(((j, inquiry.done(j)) for j in q.said.jobs if j.skill.name == "loan"), None)
    if found is None or len(cash) != 1 or len(q.numbers()) != 1 or not q.fits(_EARLY, r"줄\S*|절약\S*|아끼\S*|아낄\S*|\b(?:less|save|interest|off)\b"):
        return None
    job, state = found
    p, cut = state.get("loan.amount"), cash[0][1].value
    if p is None or cut >= p.value:
        return None
    left = p.value - cut
    pay, cost = (q.q.tried(confirm._Case(job, state, c), {"loan.amount": left}) for c in ("loan.payment", "loan.interest"))
    if pay is None or cost is None:
        return None
    was = state.get("loan.interest").value
    return Reply(say(f"{i18n.josa(i18n.number(cut), '을/를')} 갚으면 남은 원금은 {i18n.number(left)}입니다. 기간이 그대로면 월 상환액은 {i18n.number(state.get('loan.payment').value)}에서 {i18n.number(pay)}로, 총 이자는 {i18n.number(was)}에서 {i18n.number(cost)}로 {i18n.number(was - cost)} 줄어듭니다. 중도상환 수수료는 넣지 않았고 저장된 값은 그대로입니다.",
                     f"Paying {i18n.number(cut)} leaves a principal of {i18n.number(left)}. Over the same years the monthly payment goes from {i18n.number(state.get('loan.payment').value)} to {i18n.number(pay)}, and the interest from {i18n.number(was)} to {i18n.number(cost)}: {i18n.number(was - cost)} less. No early repayment fee is counted, and nothing stored was changed."), job.ref)


def _less_by(q: Asked) -> Optional[Reply]:
    """"20년으로 하면 이자 얼마나 줄어?": how far a result moves with another value."""
    names, ns, x, say = q.marks(RESULT), q.numbers(), q.case(), q.say
    if x is None or not ns or not re.search(r"줄\S|늘\S|아끼|아낄|절약|싸지|비싸지|차이|\b(?:less|more|save|difference)\b", q.t) or not re.search(r"면|\bif\b|\bwith\b", q.t):
        return None
    changes = _supposed(q, x, ns)
    if not changes or not q.fits(_IFS, r"줄\S*|늘\S*|아끼\S*|아낄\S*|절약\S*|싸지\S*|비싸지\S*|차이\S*|더|덜|나|\b(?:less|more|save|difference|pay|over)\b"):
        return None
    now, was = q.q.tried(x, changes), x.state.get(x.end).value
    if now is None:
        return None
    offers.put(x.job.skill.name, x.job.ref, list(changes.items()))
    gap = round(now - was, 2)
    return Reply(say(f"{_named(q, x, changes)} 하면 {i18n.josa(q.q.label(x), '이/가')} {_money(q, x, was)}에서 {_money(q, x, now)}로 {_money(q, x, abs(gap))} {'늘어납니다' if gap > 0 else '줄어듭니다'}. 저장된 값은 그대로입니다.",
                     f"With {_named(q, x, changes)}, the {q.q.label(x)} goes from {_money(q, x, was)} to {_money(q, x, now)}: {_money(q, x, abs(gap))} {'more' if gap > 0 else 'less'}. Nothing stored was changed."), x.job.ref)


def _pay(q: Asked) -> Any:
    x = q.case()
    return x if x is not None and x.job.skill.name == "payroll" else None


HOURS = 209    # paid hours of a month at 40 hours a week, the weekly paid holiday included


def _payslip(q: Asked) -> Optional[Reply]:
    """"두 명이면 총 얼마?", "시급으로 환산하면?", "4월부터 5% 인상이면?" of a payslip."""
    x, say = _pay(q), q.say
    if x is None:
        return None
    base, net = x.state.get("payroll.base").value, x.state.get("payroll.net").value
    t = q.text.lower()
    m = re.search(r"(\d{1,4}|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s?(?:명|사람|people|employees|staff)", t)
    if m and re.search(r"면|\bfor\b|\bif\b", t) and len(q.numbers()) <= 1 and q.fits(r"명\S{0,3}|사람\S{0,3}|두|세|네|다섯|여섯|일곱|여덟|아홉|열|\b(?:people|employees|staff|two|three|if|were|had)\b"):
        k = int(m.group(1)) if m.group(1).isdigit() else _COUNT_WORDS[m.group(1)]
        return Reply(say(f"{k}명이면 실수령액은 모두 {i18n.number(net * k)}, 세전 급여는 모두 {i18n.number(x.state.get('payroll.gross').value * k)}입니다. 한 사람의 급여가 지금 명세와 같다고 본 값이고, 저장된 값은 그대로입니다.",
                         f"For {k} people the net pay is {i18n.number(net * k)} in all and the gross pay {i18n.number(x.state.get('payroll.gross').value * k)}, if each is paid like this payslip. Nothing stored was changed."), x.job.ref)
    if re.search(r"시급|시간당|\bhourly\b|\bper hour\b", t) and not q.numbers() and re.search(r"환산|바꾸면|계산|치면|따지면|\bhourly\b|\bper hour\b", t):
        return Reply(say(f"시급으로 환산하면 {i18n.number(round(base / HOURS))}원입니다. 기본급 {i18n.josa(i18n.number(base), '을/를')} 월 {HOURS}시간(주 40시간, 주휴시간 포함)으로 나눈 값입니다.",
                         f"That is {i18n.number(round(base / HOURS))} won an hour: the base pay {i18n.number(base)} over {HOURS} hours a month (40 hours a week and the paid weekly holiday)."), x.job.ref)
    pct = [n for _, n in q.numbers() if n.unit == "pct"]
    up = re.search(r"인상|오르|올리|올라|\brais|\bincreas", t)
    if len(pct) == 1 and re.search(r"면|\bif\b|\bwith\b|\bafter\b", t) and (up or re.search(r"삭감|깎|내리|내려|\bcut", t)) and not re.search(r"세율|소득세|보너스|상여|\btax\b", t):
        by = pct[0].value if up else -pct[0].value
        new = confirm.i18n_tidy(round(base * (100 + by) / 100, 2))
        got = q.q.tried(x, {"payroll.base": new})
        if got is None:
            return None
        when = re.search(r"\d{1,2}월|내년|다음 ?달|하반기|next (?:month|year)", t)
        offers.put("payroll", x.job.ref, [("payroll.base", new)])
        lead = say(f"{when.group()}부터 " if when else "", "")
        return Reply(say(f"{lead}기본급이 {i18n.number(base)}에서 {i18n.josa(i18n.number(new), '으로/로')} 바뀌고, 실수령액은 {i18n.number(got)}입니다. 가정한 계산이라 저장된 값은 그대로입니다.",
                         f"The base pay would go from {i18n.number(base)} to {i18n.number(new)}, and the net pay to {i18n.number(got)}. Nothing stored was changed."), x.job.ref)
    return None


_COIN = {"엔": ("엔", "¥"), "달러": ("달러", "$"), "유로": ("유로", "€"), "위안": ("위안", "¥"), "파운드": ("파운드", "£"), "yen": ("엔", "¥"), "dollar": ("달러", "$"), "euro": ("유로", "€"), "yuan": ("위안", "¥"), "pound": ("파운드", "£")}
_RATE = lazy(r"(?P<per>1,?000|100|10|1)?\s?(?P<coin>엔|달러|유로|위안|파운드|yen|dollar|euro|yuan|pound)s?(?:화)?(?:에|당|이|은|는|:| is| =)?\s*(?:약 )?(?P<won>\d[\d,]*(?:\.\d+)?)\s?(?:원|won)")


def _in_coin(q: Asked) -> Optional[Reply]:
    """"엔화로는? 100엔에 950원": the amount in another currency, at the rate the user gives."""
    said = f"{q.text.lower()} {q.told}"
    m, x, say = _RATE.search(said), q.case(), q.say
    if m is None or x is None or not re.search(rf"{m.group('coin')}(?:화)?\s?(?:로|으로|면)|\bin (?:\w+ )?{m.group('coin')}|얼마|몇", said):
        return None
    if re.search(rf"\d\s?(?:{'|'.join(_COIN)})", _RATE.sub(" ", said)):   # "1유로 1500원일 때 30유로는?" is a sum of its own
        return None
    c = x.state.get(x.job.skill.name + ".currency")
    won, per = float(m.group("won").replace(",", "")), int((m.group("per") or "1").replace(",", ""))
    if not won or c is not None and c.value not in (None, "KRW"):
        return None
    now = x.state.get(x.end).value
    got = now / won * per
    name, sign = _COIN[m.group("coin")]
    shown = f"{round(got):,}" if m.group("coin") in ("엔", "yen") else f"{got:,.2f}"
    return Reply(say(f"약 {shown}{name}입니다. {q.q.label(x)} {_money(q, x, now)}을 {per}{name}에 {m.group('won')}원으로 계산했습니다. 저장된 값은 그대로입니다.",
                     f"About {sign}{shown}: the {q.q.label(x)} {_money(q, x, now)} at {m.group('won')} won for {per}. Nothing stored was changed."), x.job.ref)


def _round_trip(q: Asked) -> Optional[Reply]:
    """"왕복이면?": twice the distance."""
    if not re.search(r"왕복|\bround ?trip\b|\bthere and back\b", q.t) or q.numbers() or not q.fits(r"왕복\S*|\b(?:round ?trip|there and back|cost)\b|기름값|비용"):
        return None
    for job in q.said.jobs:
        cid = job.skill.name + ".distance"
        c = job.state.get(cid)
        if c is None or type(c.value) not in (int, float):
            continue
        state = inquiry.done(job)
        end = next((w for w in job.skill.work if w.endswith(".cost") and confirm._is(getattr(state.get(w), "value", None))), "")
        x = confirm._Case(job, state, end)
        # the fuel for twice the way is twice the fuel, when the work counts the fuel and not how far a liter goes
        more = {cid: c.value * 2, **({job.skill.name + ".liters": job.state.get(job.skill.name + ".liters").value * 2} if job.state.get(job.skill.name + ".liters") is not None else {})}
        got = q.q.tried(x, more) if end else None
        if got is None:
            return None
        return Reply(q.say(f"왕복 {i18n.number(c.value * 2)}km면 {i18n.josa(state.get(end).label, '은/는')} {i18n.number(got)}입니다. 편도는 {i18n.number(state.get(end).value)}입니다. 저장된 값은 그대로입니다.",
                           f"There and back, {i18n.number(c.value * 2)} km, the {state.get(end).label} is {i18n.number(got)}; one way it is {i18n.number(state.get(end).value)}. Nothing stored was changed."), job.ref)
    return None


def _healthy(q: Asked) -> Optional[Reply]:
    """"정상 체중이 되려면 몇 kg이어야 해?"."""
    t = q.text.lower()
    found = next(((j, inquiry.done(j)) for j in q.said.jobs if j.skill.name == "bmi"), None)
    if found is None or not re.search(r"정상|표준|적정|\b(?:healthy|normal|ideal)\b", t) or not re.search(r"몇|얼마|어떻게|빼야|\b(?:what|how)\b", t):
        return None
    state = found[1]
    low, high, now = (state.get(c).value for c in ("bmi.low", "bmi.high", "bmi.weight"))
    gap = round(now - high, 1) if now > high else round(low - now, 1) if now < low else 0
    more = q.say(f" 지금 {i18n.number(now)}kg이라 {i18n.number(gap)}kg {'빼면' if now > high else '늘리면'} 됩니다." if gap else f" 지금 {i18n.number(now)}kg은 그 안에 있습니다.",
                 f" At {i18n.number(now)} kg now, that is {i18n.number(gap)} kg {'less' if now > high else 'more'}." if gap else f" {i18n.number(now)} kg is within it.")
    return Reply(q.say(f"정상 체중은 {i18n.number(low)}kg부터 {i18n.number(high)}kg까지입니다.{more}", f"A healthy weight is {i18n.number(low)} to {i18n.number(high)} kg.{more}"), found[0].ref)


def _who_pays(q: Asked) -> Optional[Reply]:
    """"누가 얼마 보내?" of a bill that is shared."""
    for job in q.said.jobs:
        said = listfollow.pays(q.text.lower(), job, q.say) if hasattr(job.skill, "items") else ""
        if said:
            return Reply(said, job.ref)
    return None


_SLIPS = r"(?:밀리|늦어지|늦춰지|지연되|늘어나|더 ?걸리)(?:면|게 되면)|\b(?:slips?|is delayed|is late|takes? longer|runs? over)\b"


def _slips(q: Asked) -> Optional[Reply]:
    """"개발이 3일 밀리면 언제 끝나?": the stage takes so many days more."""
    items, ns = q.marks(ITEM), q.numbers()
    if len(items) != 1 or len(ns) != 1 or not re.search(_SLIPS, q.t) or ns[0][1].unit not in ("time", ""):
        return None
    x = next((y for y in q.said.names.get(items[0], []) if getattr(y.job.skill, "kind", "") == lists.PLAN), None)
    c = x.job.state.get(f"{x.job.skill.name}.d{x.item}") if x is not None else None
    if c is None or type(c.value) is not int or re.search(r"주|week|달|month", ns[0][1].word) or type(ns[0][1].value) is not int or not q.fits(_SLIPS, r"언제|끝\S*|종료\S*|일정\S*|\b(?:when|finish|end|done|by|days?)\b"):
        return None
    trial, by, name = x.job.state.copy(), ns[0][1].value, x.job.skill.name
    trial.correct_all([type(c)(c.id, c.type, c.value + by, c.from_, c.status, [], c.label, c.at)])
    was, now = (inquiry._finish(x.job.skill, s.copy()).get(name + ".end") for s in (x.job.state, trial))
    if was is None or now is None:
        return None
    item = dict(x.job.skill.items)[x.item]
    return Reply(q.say(f"{i18n.josa(item, '이/가')} {by}일 밀리면 {now.value}에 끝납니다. 지금 일정은 {was.value}에 끝납니다. 저장된 일정은 그대로입니다.", f"If {item} slips {by} days, it ends on {now.value} instead of {was.value}. Nothing stored was changed."), x.job.ref)


def _two_items(q: Asked) -> Optional[Reply]:
    """"볼펜이 노트보다 몇 개 많고 합치면 몇 개야?": the difference of two items, and then their sum."""
    items = q.marks(ITEM)
    held = getattr(q.last, "pair", None) if q.last is not None else None
    more, both = re.search(rf"{ITEM}\S{{0,2}}\s+{ITEM}보다|\bthan {_THE}{ITEM}", q.t), re.search(r"합치|합하|더하|합은|둘 ?다|\b(?:together|altogether|in total|sum|both)\b", q.t)
    names = [y for m in items for y in q.said.names.get(m, [])[:1]] or held or []
    if len(items) < 2 and more is None:   # "컵이 접시보다": a name of one letter is not marked
        m = spoken._THAN.match(q.text)
        for job in q.said.jobs if m else ():
            if getattr(job.skill, "items", None):
                found = [spoken._stage(spoken._got(m, k), job.skill.items) for k in "xy"]
                if all(found) and found[0] != found[1]:
                    names, more = [worded.Name(job, "", x[0]) for x in found], m
    if both and not re.search(r"[?？]|몇|얼마|합치면|합하면|더하면|\b(?:how (?:many|much)|total|sum)\b", q.text.lower()):
        return None   # "do planning and design together" is an order
    if len(names) != 2 or names[0].job.skill.name != names[1].job.skill.name or bool(more) == bool(both) or q.numbers():
        return None
    if len(items) == 2 and not q.fits(r"보다|몇 ?\S{0,2}|많\S*|적\S*|더|덜|비싸\S*|싸\S*|크\S*|작\S*|합치면|합하면|더하면|합은|둘 ?다|\b(?:more|fewer|less|than|many|together|altogether|sum|both|in total)\b"):
        return None
    job = names[0].job
    amounts = {name: v for _, name, v in job.skill.amounts(inquiry.done(job))}
    labels = [dict(job.skill.items).get(y.item, "") for y in names]
    v, w = (amounts.get(x) for x in labels)
    if type(v) not in (int, float) or type(w) not in (int, float):
        return None
    q.pair = names   # type: ignore[attr-defined]
    unit = job.state.get(f"{job.skill.name}.y{names[0].item}")
    show = lambda k: i18n.number(round(k, 2)) + (str(unit.value) if unit is not None and unit.value else "")  # noqa: E731
    if both:
        return Reply(q.say(f"{i18n.josa(labels[0], '와/과')} {i18n.josa(labels[1], '을/를')} 합치면 {show(v + w)}입니다.", f"{labels[0]} and {labels[1]} come to {show(v + w)} together."), job.ref)
    return Reply(q.say(f"{i18n.josa(labels[0], '이/가')} {labels[1]}보다 {show(abs(v - w))} {'많습니다' if v >= w else '적습니다'}({labels[0]} {show(v)}, {labels[1]} {show(w)}).", f"{labels[0]} is {show(abs(v - w))} {'more' if v >= w else 'less'} than {labels[1]} ({show(v)}, {show(w)})."), job.ref)


_THE = r"(?:the )?"
_READERS = (_who_pays, _slips, _two_items, _by_date, _prepaid, _in_coin, _payslip, _round_trip, _healthy, _less_by, _than_before, _margin, _shared, _saved, _left_over, _sure, _cases, _several_inputs, _without, _values)


_SUPPOSING = (_without, _cases, _several_inputs)


def elsewhere(a: "Agent", clause: str) -> str:
    """The answer the readers of single questions give, none of which changes anything; "" when none does."""
    jobs = a._jobs()
    for found in (inquiry.answer(clause, jobs, a.skills, a.repo, a.lang), measure.answer(clause, jobs, a.skills, a.lang), tables.answer(clause, jobs, a.skills, a.lang), several.answer(clause, jobs, a.skills, a.lang)):
        if found is not None:
            return str(found.text)
    return ""


def reply(q: Asked) -> Optional[Reply]:
    """The answer to one question, or None when it asks something these readers do not know."""
    if q.said is None or q.q is None:
        return None
    for read in _READERS:
        got = read(q)
        if got is not None and q.alone and read in _SUPPOSING and elsewhere(q.a, q.text):
            return None   # one supposition GOA has a reader for already
        if got is not None:
            return got
    over = _over(q)
    return over[1] if over is not None else None


__all__ = ["Asked", "Reply", "elsewhere", "holds", "reply", "standing"]
