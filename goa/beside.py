"""Questions that bring one number of their own and work it out with a value there is, storing nothing.

    원가가 개당 9000원이면 얼마 남아?        what is quoted less what it costs
    10개 단위로 포장하면 몇 박스야?          the quantity by what goes into one box
    매일 볼펜 4개씩 나가면 며칠 버텨?         the stock by what goes out a day

The number is a cost, a pack or a daily use: never a new unit price, quantity or stock."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, listask, listkinds, lists, log, notes, numerals
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("beside")
MAX_CHARS = 160
_N = rf"[₩$]?(?P<n>{arith.AMOUNT})"
_COST = lazy(r"원가|매입가|매입 ?단가|사입가|떼 ?오|떼온|들여오는|\bcosts? (?:me|us|price)\b|\bcost (?:is|was|of)\b|\bpurchase price\b|\bbuy(?:ing)? (?:it|them) (?:at|for)\b")
_MAKES = lazy(r"남|이익|이윤|마진|벌|수익|\b(?:profit|margin|make|earn|left|keep)\b")
_IN_ALL = lazy(r"총|모두|전체|합쳐|통틀어|\b(?:total|in all|altogether)\b")
_AMOUNT = lazy(rf"(?<![\d.,]){_N}\s?(?P<u>원|won|krw|개|자루|권|병|장|통|팩|kg|그램|리터|명|대|잔|캔|봉지|박스|상자|units?|pcs|pieces)?", re.IGNORECASE)
_PACK = lazy(r"단위로|씩\s*(?:\S{0,6}\s*)?(?:포장|담|묶|넣|나눠|박스)|들이|\b(?:boxes?|packs?|crates?|cartons?|bundles?) of\b|\b(?:per|to an?|in (?:an?|each)|an?) (?:box|pack|crate|carton|bundle)\b")
_BOXES = lazy(r"몇\s?(?P<ko>박스|상자|묶음|봉지|세트|팩|통|번|다발|줄)|\bhow many (?P<en>box(?:es)?|packs?|crates?|cartons?|bundles?)\b")
_RATE = lazy(r"(?P<day>매일|하루(?:에|당)?|날마다|1일(?:에)?)|(?P<week>매주|(?:일|한) ?주일?(?:에|당)?|1주(?:에)?)|(?P<month>매달|매월|(?:한|1) ?달(?:에|당)?)|\b(?:a|per|each|every) (?:(?P<d>day)|(?P<w>week)|(?P<m>month))\b|\b(?P<d2>daily)\b")
_GOES = lazy(r"나가|나간|팔|쓰|써|쓴|사용|소비|먹|마시|빠지|줄어|출고|\b(?:go(?:es)? out|sell|sold|use[sd]?|ship|leave|consume|eat)\b")
_LASTS = lazy(r"며칠|몇 ?(?:일|주|달)|언제|얼마나 ?(?:버|가|오래)|버텨|버틸|\b(?:how long|how many (?:days|weeks|months)|when|last)\b")


class _Of(NamedTuple):
    """The value there is that a question works with."""
    ref: str
    name: str
    value: Any
    net: Any       # what it sells for before VAT; None when it has no price


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = numerals.plain(" ".join(text.lower().split()))
    if len(t) > MAX_CHARS or not re.search(r"\d", t) or not (inquiry._asks(t) or "?" in t):
        return None
    for read in (_profit, _boxes, _until):
        got = read(a, t)
        if got is not None:
            _log.info("req.%d asks %s of what there is", n, read.__name__.strip("_"))
            return notes.tell(a, text, n, "sum", got[0] + inquiry._Words(a.lang)(" 저장된 값은 바꾸지 않았습니다.", " Nothing stored was changed."), got[1])
    return None


def _counted(a: "Agent", t: str) -> List[_Of]:
    """What the work there is holds a number of: the item `t` names, else the quantity of a quote, else every item."""
    out: List[_Of] = []
    for job in a._jobs():
        state = inquiry.done(job)
        p = job.skill.name
        if isinstance(job.skill, lists.ListSkill) and job.skill.kind in (lists.QUOTE, listkinds.STOCK):
            rows = [listask.Row(*r) for r in job.skill.amounts(state) if type(r[2]) in (int, float)]
            said = {r.name for r in listask._named(t, rows)[0]}
            for (i, name), r in zip(job.skill.items, rows):
                q, own = state.get(f"{p}.q{i}"), state.get(f"{p}.n{i}")
                if said and name not in said or job.skill.kind == lists.QUOTE and q is None:
                    continue
                off = state.get(f"{p}.discount")
                net = (own.value if own is not None else r.value) * (100 - (off.value if off is not None else 0)) / 100 if q is not None else None
                out.append(_Of(job.ref, name, q.value if q is not None else r.value, net))
        elif p.partition("@")[0] == "invoice":
            q, net = state.get(job.skill.inputs[0]["id"]), next((state.get(c) for c in job.skill.produces if c.partition("@")[0] == "invoice.net"), None)
            if q is not None and q.value and net is not None:
                out.append(_Of(job.ref, q.label, q.value, net.value))
    return out


def _one(t: str) -> Optional[Tuple[Any, str]]:
    found = list(_AMOUNT.finditer(re.sub(r"(?<!\d)1\s?(?:일|주|달)(?:일)?(?:에|당)", " ", t)))
    return (arith.amount(found[0].group("n")), (found[0].group("u") or "").lower()) if len(found) == 1 else None


def _profit(a: "Agent", t: str) -> Optional[Tuple[str, str]]:
    if not _COST.search(t) or not _MAKES.search(t):
        return None
    if any("원가" in x or "cost" in x for j in a._jobs() for i in getattr(j.skill, "inputs", ()) for x in map(str.lower, j.skill.names(i["id"]))):
        return None   # a cost of that work: its own what-if
    got, rows = _one(t), [x for x in _counted(a, t) if x.net is not None]
    if got is None or not rows:
        return None
    say = inquiry._Words(a.lang)
    if len(rows) > 1:
        names = ", ".join(x.name for x in rows)
        return say(f"어느 항목의 원가인가요? {names} 가운데 하나를 함께 말씀해 주세요.", f"Which item costs that? Name one of {names}."), rows[0].ref
    x, cost = rows[0], got[0]
    whole = bool(_IN_ALL.search(t)) and not re.search(r"개당|\beach\b", t)
    spent = cost if whole else cost * x.value
    left, share = arith.tidy(arith.exact(x.net) - arith.exact(spent)), ""
    if x.net:
        share = f"{i18n.number(round(left / x.net * 100, 1))}%"
    how = f"{i18n.number(arith.tidy(arith.exact(x.net)))} − {i18n.number(spent)}" + ("" if whole else f"({i18n.number(cost)} × {i18n.number(x.value)})")
    if left < 0:
        return say(f"{i18n.number(-left)} 손해입니다. 부가세를 뺀 판매 금액에서 원가를 뺀 값입니다({how}).", f"That is a loss of {i18n.number(-left)}: sales before VAT less the cost ({how})."), x.ref
    return say(f"{i18n.number(left)} 남습니다" + (f"(이익률 {share})" if share else "") + f". 부가세를 뺀 판매 금액에서 원가를 뺀 값입니다({how}).",
               f"You keep {i18n.number(left)}" + (f", a margin of {share}" if share else "") + f": sales before VAT less the cost ({how})."), x.ref


def _boxes(a: "Agent", t: str) -> Optional[Tuple[str, str]]:
    m, got = _BOXES.search(t), _one(t)
    if not m or not _PACK.search(t) or got is None or not got[0]:
        return None
    rows = _counted(a, t)
    if not rows:
        return None
    say, size, out = inquiry._Words(a.lang), got[0], []
    unit = m.group("ko") or m.group("en")
    for x in rows:
        full, rest = divmod(x.value, size)
        many = int(full) + bool(rest)
        said = say(f"{many}{unit}입니다({i18n.number(x.value)} ÷ {i18n.number(size)}).", f"{many} ({i18n.number(x.value)} ÷ {i18n.number(size)}).")
        if rest:
            said += say(f" 마지막 하나에는 {i18n.number(rest)}개만 들어갑니다.", f" The last one holds only {i18n.number(rest)}.")
        out.append((say(f"{i18n.josa(x.name, '은/는')} ", f"{x.name}: ") if len(rows) > 1 else "") + said)
    return " ".join(out), rows[0].ref


def _until(a: "Agent", t: str) -> Optional[Tuple[str, str]]:
    m, got = _RATE.search(t), _one(t)
    if not m or not _GOES.search(t) or not _LASTS.search(t) or got is None or not got[0] or got[1] in ("원", "won", "krw"):
        return None
    rows = _counted(a, t)
    if not rows:
        return None
    say = inquiry._Words(a.lang)
    if len(rows) > 1:
        names = ", ".join(x.name for x in rows)
        return say(f"어느 것이 그만큼 나가나요? {names} 가운데 하나를 함께 말씀해 주세요.", f"Which one goes out at that rate? Name one of {names}."), rows[0].ref
    x, by = rows[0], got[0]
    g = m.groupdict()
    unit, size = (("주", 7) if g["week"] or g["w"] else ("달", 30) if g["month"] or g["m"] else ("일", 1))
    full, rest = divmod(x.value, by)
    en = {"일": "days", "주": "weeks", "달": "months"}[unit]
    ends = datetime.date.today() + datetime.timedelta(int(full) * size)
    lead = say(f"{full:g}{unit} 갑니다", f"It lasts {full:g} {en}")
    more = say(f" 그 뒤에는 {i18n.number(rest)}개가 남아 하루치가 안 됩니다." if unit == "일" else f" 그 뒤에는 {i18n.number(rest)}개가 남습니다.", f" After that {i18n.number(rest)} are left, less than one more round.") if rest else ""
    return say(f"{lead}({i18n.josa(x.name, '이/가')} {i18n.number(x.value)}개, {'하루' if unit == '일' else '한 ' + unit}에 {i18n.number(by)}개). 오늘부터 나가면 {ends}쯤 떨어집니다.{more}",
               f"{lead} ({i18n.number(x.value)} of {x.name}, {i18n.number(by)} at a time). Starting today it runs out around {ends}.{more}"), x.ref


__all__ = ["answer"]
