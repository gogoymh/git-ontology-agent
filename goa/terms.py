"""Terms of one item of a quote: "의자만 10% 할인해줘", "배송비는 부가세 빼줘", "책상 하나는 서비스로 줄게".

A term is a claim beside its item: `list1.cut2` (its own discount, %), `list1.novat2` (whether VAT is left out of it) and
`list1.free2` (how many of it cost nothing). What the item costs then is `list1.n2`, which leans on them, so a change of a
term computes again only what follows it. The discount of the whole quote comes after the discounts of the items."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from . import i18n, inquiry, lists, log, notes, numerals
from .ontology import ASSUMPTION, CONSTRAINT, Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("terms")
MAX_CHARS = 200
FIELDS = ("cut", "novat", "free")
EXEMPT = {"ko": "부가세 제외", "en": "no VAT"}
TAXED = {"ko": "부가세 포함", "en": "with VAT"}
WORDS = {"cut": {"en": "discount", "ko": "할인율"}, "novat": {"en": "VAT", "ko": "과세"}, "free": {"en": "free of charge", "ko": "무료 수량"}}


def held(state: State, prefix: str, field: str, i: int) -> Any:
    """The term of item `i` there is, or None: a discount of 0% and an item with VAT are no terms."""
    c = state.get(f"{prefix}{field}{i}")
    return c.value if c is not None and c.value and c.value not in TAXED.values() else None


def shape(state: State, prefix: str, items: Sequence[Tuple[int, str]]) -> List[str]:
    return [f"{f}{i}" for i, _ in items for f in FIELDS if held(state, prefix, f, i) is not None]


def names(field: str, i: int, items: Sequence[Tuple[int, str]]) -> Dict[str, str]:
    name = dict(items)[i]
    return {k: f"{name} {w}" for k, w in WORDS[field].items()}


# --- what the message says ----------------------------------------------------------------------------------------------------
_CUT = lazy(r"할인|세일|깎아|깎고|깎자|빼|디씨|\bdc\b|\bdiscount|\boff\b")
_OFF = lazy(r"취소|없애|빼(?!고)|지워|없던|해제|제거|삭제|\b(?:cancel|remove|drop|undo|take off|no)\b")
_VAT = lazy(r"부가세|vat|면세|과세|세금|\btax\b")
_NO_VAT = lazy(r"면세|비과세|(?:부가세|vat|세금|과세)(?:은|는|를|을|가|이|도)?\s*(?:빼|제외|없이|없(?:어|음|애|는)|안 ?(?:붙|받|내|매)|면제|미포함|대상 ?(?:이 )?아니)|\b(?:no|without|excluding|except|exclude|remove|drop|skip) (?:the )?(?:vat|tax)\b|\b(?:vat|tax)[ -]?(?:free|exempt)\b|\bexempt\b")
_WITH_VAT = lazy(r"(?:부가세|vat|세금)(?:은|는|를|을|가|이|도)?\s*(?:다시 )?(?:붙|넣|포함|적용|매겨|받)|과세(?:로|해|야)|\b(?:add|charge|include|put) (?:the )?(?:vat|tax)\b")
_FREE = lazy(r"서비스로|무료로?|공짜로?|덤으로|무상(?:으로)?|\b(?:for free|free of charge|on the house|free|complimentary|no charge)\b")
_PRICE = lazy(r"단가|개당|가격|\bprice\b")
_ONLY_FILL = lazy(r"\x02|[\s,.!~]|(?:은|는|만|에만|에는|에|의|도|을|를|이|가|한테|으로|로|하고|이랑|랑|와|과)(?=[\s,.!~]|$)|(?:할인율?|세일|품목|항목|상품|제품|적용|추가|반영|설정|부탁|좀|그리고|각각|만|율)(?:을|를|은|는|만|에만|에)?|(?:해|넣어|깎아|빼|적용해|처리해|부탁해|드려|줄여)?\s?(?:줘요?|주세요|주자|줄게요?|주라|주실래요?|하자|할게요?|합시다|해요?|드려|요)(?=[\s,.!~]|$)|깎아|깎고|깎자|빼고|하고|로 ?하자"
                   r"|\b(?:please|the|a|an|only|just|on|to|for|of|by|give|take|apply|put|discount(?:ed)?|and|off|each|item|items|at|with|get|gets)\b")
_WORD_N = lazy(r"(?<![가-힣])(하나|둘|셋|넷)(?=는|은|만|를|을|\s)|\b(one|two|three|four)\b")
_COUNTS = {"하나": 1, "둘": 2, "셋": 3, "넷": 4, "one": 1, "two": 2, "three": 3, "four": 4}
_EVERY = lazy(r"전부|모두|모든|전체|전 ?품목|각각|\b(?:all|every|each|everything)\b")
_TIMES = lazy(r"(?:(?P<n>\d+(?:\.\d+)?)\s?배|(?P<w>두|세|네) ?배|(?P<half>절반|반)(?=으로|만))|\b(?P<en>double|triple|halve)\b")
_QTY = lazy(r"수량|개수|\b(?:quantit(?:y|ies)|units)\b")


def answer(a: "Agent", text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """The correction that gives items of a quote the terms `text` says, or None."""
    from . import listask, moves
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or re.search(r"[?？]|얼마|몇 ", t) or inquiry.supposes(t):
        return None
    for job in jobs:
        if job.skill.kind != lists.QUOTE:
            continue
        marked, at = moves._marked(t, [x for _, x in job.skill.items])
        for read in (_cuts, _vat, _free) if at else (_scaled,):
            claims = read(numerals.plain(marked), at, job, a)
            if claims:
                _log.info("req.%d gives terms to items of %s: %s", n, job.skill.name, [(c.id, c.value) for c in claims])
                return listask._correct(a, text, n, job, claims)
    return None


def _claim(a: "Agent", job: "inquiry.Job", field: str, k: int, value: Any) -> Claim:
    i = job.skill.items[k][0]
    return Claim(f"{job.skill.name}.{field}{i}", CONSTRAINT if field == "novat" else ASSUMPTION, value,
                 label=names(field, i, job.skill.items)["ko" if inquiry._Words(a.lang).ko else "en"])


def _cuts(t: str, at: List[int], job: "inquiry.Job", a: "Agent") -> List[Claim]:
    """"의자는 10%, 책상은 5% 할인해줘": each percentage belongs to the items named beside it."""
    p = job.skill.name + "."
    if not _CUT.search(t) or _VAT.search(t) or _PRICE.search(t):
        return []
    rates = list(re.finditer(r"(\d+(?:\.\d+)?)\s?(?:%|퍼센트|프로|percent\b)", t))
    if not rates:   # "의자 할인은 취소해줘"
        gone = [k for k in at if held(job.state, p, "cut", job.skill.items[k][0]) is not None]
        return [_claim(a, job, "cut", k, 0) for k in gone] if gone and re.search(r"할인|세일|\bdiscount", t) and _OFF.search(re.sub(r"할인", " ", t)) and not re.search(r"\d", t) else []
    if re.search(r"\d", re.sub(r"\d+(?:\.\d+)?\s?(?:%|퍼센트|프로|percent\b)", " ", t)) or _ONLY_FILL.sub("", re.sub(r"\d+(?:\.\d+)?\s?(?:%|퍼센트|프로|percent\b)", " ", t)).strip():
        return []
    marks = [m.start() for m in re.finditer("\x02", t)]
    first = marks[0] < rates[0].start()   # "의자 10%" or "10% off the chairs"
    out: Dict[int, float] = {}
    for spot, k in zip(marks, at):
        near = [r for r in rates if r.start() > spot] if first else [r for r in rates if r.start() < spot][::-1]
        if not near or k in out:
            return []
        x = float(near[0].group(1))
        out[k] = int(x) if x.is_integer() else x
    used = {v for v in out.values()}
    if len(rates) != len({r.group(1) for r in rates}) and len(rates) > len(out) or len(used) < len({float(r.group(1)) for r in rates}) or max(out.values()) > 100:
        return []
    return [_claim(a, job, "cut", k, v) for k, v in out.items()]


def _vat(t: str, at: List[int], job: "inquiry.Job", a: "Agent") -> List[Claim]:
    word = "ko" if inquiry._Words(a.lang).ko else "en"
    if not _VAT.search(t) or re.search(r"\d", t):
        return []
    if _NO_VAT.search(t):
        return [_claim(a, job, "novat", k, EXEMPT[word]) for k in dict.fromkeys(at)]
    back = [k for k in dict.fromkeys(at) if held(job.state, job.skill.name + ".", "novat", job.skill.items[k][0]) is not None]
    return [_claim(a, job, "novat", k, TAXED[word]) for k in back] if _WITH_VAT.search(t) else []


def _free(t: str, at: List[int], job: "inquiry.Job", a: "Agent") -> List[Claim]:
    """"책상 하나는 서비스로 줄게": that many of what is quoted cost nothing; "하나 더" puts one more in for nothing."""
    m = _FREE.search(t)
    if not m or len(at) != 1 or re.search(r"배송|\bshipping\b", t):
        return []
    i = job.skill.items[at[0]][0]
    p = job.skill.name + "."
    q = job.state.get(f"{p}q{i}")
    t = _WORD_N.sub(lambda w: str(_COUNTS[w.group(1) or w.group(2)]), t)
    found = re.findall(r"\d+", t)
    if q is None or len(found) > 1:
        return []
    was, many = held(job.state, p, "free", i) or 0, int(found[0]) if found else q.value
    if re.search(r"(?<![가-힣])더(?![가-힣])|추가|덤으로|\b(?:extra|more|another|add)\b", t) and found:
        return [Claim(q.id, ASSUMPTION, q.value + many, label=q.label), _claim(a, job, "free", at[0], was + many)]
    return [_claim(a, job, "free", at[0], many)] if many <= q.value else []


def _scaled(t: str, at: List[int], job: "inquiry.Job", a: "Agent") -> List[Claim]:
    """"전부 수량 두 배로": every quantity, not the prices."""
    m = _TIMES.search(t)
    if not m or not _QTY.search(t) or not (_EVERY.search(t) or re.search(r"\bquantities\b", t)) or re.search(r"\d", t[:m.start()] + t[m.end():]):
        return []
    k = float(m.group("n") or 0) or {"두": 2, "세": 3, "네": 4, "double": 2, "triple": 3}.get(m.group("w") or m.group("en") or "", 0.5)
    out = []
    for i, _ in job.skill.items:
        c = job.state.get(f"{job.skill.name}.q{i}")
        if c is not None:
            value = round(c.value * k, 4)
            out.append(Claim(c.id, ASSUMPTION, int(value) if float(value).is_integer() else value, label=c.label))
    return out


__all__ = ["EXEMPT", "FIELDS", "answer", "held", "names", "shape"]
