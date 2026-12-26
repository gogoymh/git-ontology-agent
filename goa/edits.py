"""A whole message of changes to work there is, however many pieces of work and items it names.

    견적 수량 30개로 하고 급여는 기본급 350만원으로      two pieces of work, one correction for each
    책상 단가를 의자 단가의 두 배로                   a value said through another one
    책상은 됐고 의자만 10개 / 의자 10 책상 5             several changes to one list
    30개까지는 정가, 초과분은 10% 할인               a price by step
    수량 30개로 바꾸고 급여도 계산해줘 기본급 300만원    a change, and a new piece of work

`goa.worded` marks the names and numbers; each rule here reads one clause where the one before it ended. A message is taken only
when the rules read every character of it, or when what is left is a request of its own: otherwise nothing is done here, and the
readers after this one get the message as it was."""
from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from . import facts, i18n, inquiry, limits, lists, log, notes, opening, settled, specskill, speech, taking, worded
from .intake import Message, whole
from .ontology import ASSUMPTION, CONSTRAINT, Claim
from .patterns import later, lazy
from .worded import FIELD, ITEM, JOB, NUM, RESULT, TIMES

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("edits")
terms = later("terms")
MAX_ORDERS = 12

_J = r"(?:은|는|이|가|을|를|도|만|의|에|에서|에는|에도)?"
_END = r"(?=[\s,.!]|~+(?:\s|$)|$)"
_GIVE = r"(?:\s?(?:줘요?|주세요|주시겠어요\?*|주실래요\?*|줄래요?\?*|줄 ?수 ?있(?:어요?|나요|을까요)\?*|주고|주시고|둬|놔))?"
_FIN = _GIVE + r"(?:고요?|자|요|어요?|습니다|다|서|는데|며|면서|라|야|게요?|네요?|대요?|되)?"
_SET = r"(?:바꿔|바꾸|바뀌었|바뀌|변경 ?(?:해|하|됐|할)|수정 ?(?:해|하|할)|고쳐|고치|정정 ?(?:해|하|할)|맞춰|맞추|넣어|넣|적용 ?(?:해|하)|잡아|잡|설정 ?(?:해|하)|부탁 ?(?:해|드려|합니)|됐|되었|해|하|할)"
_UP = r"(?:올려|올리|올랐|늘려|늘리|늘었|늘어났|높여|높이|인상 ?(?:해|하|됐)|추가(?: ?(?:해|하|됐|할))?|더 ?(?:해|하|줘)|키워)"
_DOWN = r"(?:내려|내리|내렸|낮춰|낮추|줄여|줄이|줄었|줄어들었|깎아|깎|깍아|빼|인하 ?(?:해|하|됐)|할인 ?(?:해|하))"
_VERB = rf"(?:\s*(?:(?:더(?!\s?(?:해|하|줘|넣))|다시|좀|그냥)\s*){{0,2}}(?:(?P<up>{_UP})|(?P<down>{_DOWN})|{_SET}){_FIN})?"
_DOES = _VERB.replace("?P<up>", "?:").replace("?P<down>", "?:")
_BY = r"(?:씩|만)?(?P<to>\s?(?:으로|로|에(?=\s*(?:줘|주|해|팔|드))))?(?:만|씩)?"
_GONE = r"(?:됐고|빼|삭제 ?(?:해|하)|지워|지우|제외 ?(?:해|하)|취소 ?(?:해|하)|필요 ?없(?:고|어|으니)|없애|안 ?(?:사|해|할))"
_MORE = r"(?P<how>비싸|높|많|크|길|싸|저렴하|낮|적|작|짧)"
_THE = r"(?:the |a |an |my |our |its |their )?"
_EN_SET = r"(?:(?:set|change|make|update|put|move|adjust|bump|raise|increase|lower|reduce|drop|cut) )?"
_EN_NOW = r"(?: (?:each|now|instead|please|a piece|apiece|units?))?"

_BETWEEN = lazy(r"(?:[\s,.!;]|~+(?=\s|$)|그리고|또한?(?=\s)|및(?=\s)|이고(?=[\s,])|인데(?=[\s,])|하고(?=\s)|\band\b|\bthen\b|\balso\b|\bplease\b|\bcan you\b|\bcould you\b|\bi want to\b|(?:좀|그럼|이제|다시|혹시)(?=\s))+", re.IGNORECASE)


class _Work:
    """What is changed of one piece of work, on top of what it holds."""

    def __init__(self, job: Any) -> None:
        self.job, self.skill = job, job.skill
        self.claims: Dict[str, Claim] = {}
        self.items: Optional[List[Tuple[int, str]]] = None      # the items there are now, when one came or went
        self.at: List[int] = []                                 # the stretch of the message it was said in
        self.asks = ""                                          # what a new item still needs

    def now(self, cid: str) -> Any:
        c = self.claims.get(cid) or self.job.state.get(cid)
        if c is not None:
            return c.value if c.status != "superseded" else None
        return None

    def rows(self) -> List[Tuple[int, str]]:
        return self.items if self.items is not None else list(self.skill.items)

    def put(self, cid: str, value: Any, label: str = "", type_: str = "") -> bool:
        item = self.skill._items.get(cid)
        if item is not None and (value is None or not isinstance(value, str) and self.skill._outside(cid, value)):
            return False
        old = self.job.state.get(cid)
        if type(value) is float and value.is_integer():
            value = int(value)
        self.claims[cid] = Claim(cid, type_ or (old.type if old is not None else item["type"] if item else ASSUMPTION), value,
                                 label=label or (old.label if old is not None and old.label else self.skill.label(cid)))
        return True


class _Spot(NamedTuple):
    work: _Work
    cid: str


class _Reader:
    def __init__(self, a: "Agent", message: str, said: worded.Said) -> None:
        self.a, self.message, self.said = a, message, said
        self.works: Dict[str, _Work] = {}
        self.likes: List[Tuple[_Spot, _Spot, Any]] = []   # (what is set, from what, how many times it), None when by an amount
        self.job: Any = None               # the work the clauses are about, once it is named
        self.item: int = 0                 # the item named last
        self.last: Optional[_Spot] = None  # the value changed last
        self.orders = 0
        self.plain = True                  # whether all that was said is one new value for a named input
        self.named = False
        self.rest = ""
        self.gone = False                  # whether an item was taken out: "나머지" is what is left then

    # what a mark stands for ------------------------------------------------------------------------------------------------
    def work(self, job: Any) -> _Work:
        return self.works.setdefault(job.skill.name, _Work(job))

    def pick(self, mark: str) -> Optional[worded.Name]:
        names = self.said.names.get(mark, [])
        mine = [x for x in names if self.job is not None and x.job.skill.name == self.job.skill.name]
        return (mine or names)[0] if len({x.job.skill.name for x in mine or names}) == 1 else None

    def spot(self, item: Optional[str], field: Optional[str]) -> Optional[_Spot]:
        """The input an item and a field word name together."""
        if item:
            x = self.pick(item)
            if x is None:
                return None
            work = self.work(x.job)
            letter = ""
            if field:
                f = next((y.cid for y in self.said.names.get(field, []) if y.job.skill.name == x.job.skill.name and len(y.cid) == 1), "")
                if not f:
                    return None
                letter = f
            held = [y for y in ((letter,) if letter else "quadg") if work.now(f"{work.skill.name}.{y}{x.item}") is not None]
            if letter == "u" and not held:   # an item that is an amount has it for its price
                held = [y for y in "a" if work.now(f"{work.skill.name}.a{x.item}") is not None]
            if not held:
                return None
            self.item = x.item
            return _Spot(work, f"{work.skill.name}.{held[0]}{x.item}")
        y = self.pick(field or "")
        if y is None or not y.cid:
            return None
        work = self.work(y.job)
        if len(y.cid) > 1:
            return _Spot(work, y.cid)
        i = self.item if any(k == self.item for k, _ in work.rows()) else work.rows()[0][0] if len(work.rows()) == 1 else 0
        cid = f"{work.skill.name}.{y.cid}{i}"
        return _Spot(work, cid) if i and work.now(cid) is not None else None

    def quote(self) -> Optional[_Work]:
        """The quote the message is about: the one named, or the only one."""
        if self.job is not None:
            return self.work(self.job) if worded.quote(self.job) else None
        found = [j for j in self.said.jobs if worded.quote(j)]
        return self.work(found[0]) if len(found) == 1 else None

    def fits(self, spot: _Spot, n: worded.Number) -> bool:
        """Whether a number of this unit can be the value of that input."""
        item = spot.work.skill._items.get(spot.cid, {})
        letter = re.search(r"\.([a-z])\d+$", spot.cid)
        cash = bool(item.get("currency")) or bool(letter and letter.group(1) in "ua") or any(w in ("원", "won") for w in item.get("keywords", ()))
        if item.get("unit") == "%":
            return n.unit in ("pct", "")
        if n.unit == "pct":
            return False
        if cash:
            return n.unit == "won" or not n.unit and (n.value >= 1000 or n.value == 0)
        if n.unit == "won":
            return False
        if n.unit == "time":
            word = re.sub(r"^[\d.,\s]+", "", n.word)
            return bool(letter and letter.group(1) == "d") and word.startswith(("일", "day", "하루", "이틀", "사흘")) or word in [*item.get("units", ()), *item.get("keywords", ())]
        if n.unit == "cnt":
            return bool(letter and letter.group(1) == "q") or any(w in ("수량", "quantity", "units") for w in item.get("keywords", ()))
        return True

    def done(self, m: "re.Match[str]", spot: _Spot, plain: bool = False) -> bool:
        self.orders += 1
        self.plain = self.plain and plain and self.orders == 1
        self.last = spot
        a = m.start()
        b = m.end()
        spot.work.at = [min([a, *spot.work.at]), max([b, *spot.work.at])]
        return True

    def number(self, mark: Optional[str]) -> Any:
        return self.said.numbers.get(mark or "")

    # one clause ------------------------------------------------------------------------------------------------------------
    def value(self, m: "re.Match[str]") -> bool:
        """A named input gets a value, is multiplied, or moves by an amount."""
        g = m.groupdict()
        spot = self.spot(g.get("item"), g.get("field")) if g.get("item") or g.get("field") else self.last
        if spot is None:
            return False
        named = bool(g.get("item") or g.get("field"))
        now = spot.work.now(spot.cid)
        if g.get("was") and self.number(g["was"]).value != now:
            return False
        if g.get("times"):
            by = self.said.factors[g["times"]]
            return type(now) in (int, float) and spot.work.put(spot.cid, _times(now, by)) and self.done(m, spot)
        n = self.number(g.get("n"))
        letter = re.search(r"\.([quad])(\d+)$", spot.cid)
        if g.get("item") and not g.get("field") and letter:   # "의자 10개", "의자 5만원"
            if re.search(r"넣", m.group()):   # that many more, or that many in all: another reader asks
                return False
            want = "q" if n.unit == "cnt" or not n.unit and n.value < 1000 else "u" if n.unit == "won" or not n.unit else "d" if n.unit == "time" else ""
            cid = f"{spot.work.skill.name}.{want}{letter.group(2)}"
            if spot.work.now(cid) is None and want == "u":
                cid = f"{spot.work.skill.name}.a{letter.group(2)}"
            if not want or spot.work.now(cid) is None:
                return False
            spot = _Spot(spot.work, cid)
            now = spot.work.now(cid)
        if n is not None and not n.unit:
            n = n._replace(value=spot.work.skill.in_full(spot.cid, n.value, n.word))
        up, down = g.get("up"), g.get("down")
        if (up or down) and not g.get("to"):   # by that much
            if now is None or now == 0 and up:
                return bool(up) and self.fits(spot, n) and spot.work.put(spot.cid, n.value) and self.fee(spot) and self.done(m, spot)
            pct = spot.work.skill._items.get(spot.cid, {}).get("unit") == "%"
            if type(now) not in (int, float) or pct or not (n.unit == "pct" or self.fits(spot, n)):
                return False
            move = Decimal(str(now)) * Decimal(str(n.value)) / 100 if n.unit == "pct" else Decimal(str(n.value))
            return spot.work.put(spot.cid, _tidy(Decimal(str(now)) + (move if up else -move))) and self.done(m, spot)
        if not self.fits(spot, n):
            return False
        return spot.work.put(spot.cid, n.value) and self.fee(spot) and self.done(m, spot, plain=named)

    def fee(self, spot: _Spot) -> bool:
        """Say how a cost beside the goods is counted: VAT is put on the goods alone."""
        if spot.cid in _FEES and spot.work.claims[spot.cid].value:
            label = spot.work.skill.label(spot.cid)
            self.a._notices.append(inquiry._Words(self.a.lang)(f"{i18n.josa(label, '은/는')} 부가세를 붙이지 않고 합계에 그대로 더했습니다.", f"The {label} is added to the total as it is, without VAT."))
        return True

    def like(self, m: "re.Match[str]") -> bool:
        """A named input gets its value from another one."""
        g = m.groupdict()
        to = self.spot(g.get("item"), g.get("field"))
        if to is None:
            return False
        letter = re.search(r"\.([a-z])\d+$", to.cid)
        kept = self.item
        if g.get("of_field") or not letter:
            of = self.spot(g.get("of"), g.get("of_field"))
        else:
            x = self.pick(g["of"]) if g.get("of") else None
            of = _Spot(self.work(x.job), f"{x.job.skill.name}.{letter.group(1)}{x.item}") if x is not None else None
        self.item = kept
        if of is None or of == to:
            return False
        base = of.work.now(of.cid)
        if type(base) not in (int, float):
            return False
        if g.get("times"):
            base = _times(base, self.said.factors[g["times"]])
        elif g.get("n"):
            n = self.number(g["n"])
            less = bool(re.match(r"싸|저렴|낮|적|작|짧|cheap|less|low|few", g["how"]))
            if n.unit == "pct":
                base = _tidy(Decimal(str(base)) * (100 + (-1 if less else 1) * Decimal(str(n.value))) / 100)
            elif not self.fits(to, n):
                return False
            else:
                base = base - n.value if less else base + n.value
        self.likes.append((to, of, None if g.get("n") else self.said.factors[g["times"]] if g.get("times") else 1))
        say = inquiry._Words(self.a.lang)
        if not to.work.put(to.cid, base):
            return False
        label = lambda s: s.work.job.state.get(s.cid).label if s.work.job.state.get(s.cid) is not None else s.work.skill.label(s.cid)  # noqa: E731
        self.a._notices.append(say(f"{i18n.josa(label(of), '을/를')} 기준으로 {i18n.josa(label(to), '을/를')} {i18n.number(base)}{i18n.josa(str(base), '으로/로')[len(str(base)):]} 계산했습니다. 이 값은 한 번만 계산한 것입니다.",
                                   f"From the {label(of)}, the {label(to)} is {i18n.number(base)}. It was worked out this once."))
        return self.done(m, to)

    def topic(self, m: "re.Match[str]") -> bool:
        x = self.pick(m.group("item")) if m.groupdict().get("item") else self.pick(m.group("job"))
        if x is None:
            return False
        self.job, self.named = x.job, True
        self.item = 0
        return True

    def drop(self, m: "re.Match[str]") -> bool:
        x = self.pick(m.group("item"))
        if x is None:
            return False
        work = self.work(x.job)
        left = [r for r in work.rows() if r[0] != x.item]
        if not left or len(left) == len(work.rows()):
            return False
        work.items, self.gone = left, True
        return self.done(m, _Spot(work, ""))

    def others(self, m: "re.Match[str]") -> bool:
        """"책상 빼고 나머지 할인 10%": what is left is the whole quote."""
        return self.gone

    def later_start(self, m: "re.Match[str]") -> bool:
        """"기획을 하루 늦게 시작해": the first stage begins when the schedule does, so that is what moves."""
        x, n = self.pick(m.group("item")), self.number(m.group("n"))
        if x is None or not isinstance(x.job.skill, lists.ListSkill) or x.job.skill.kind != lists.PLAN or n.unit not in ("time", "") or re.search(r"주|달|월|week|month", n.word) or type(n.value) is not int:
            return False
        work = self.work(x.job)
        cid = f"{work.skill.name}.start"
        if not work.rows() or work.rows()[0][0] != x.item:   # a later stage begins when the one before it ends
            return False
        try:
            day = datetime.date.fromisoformat(str(work.now(cid)))
        except ValueError:
            return False
        early = re.search(r"일찍|빨리|앞당|earlier|sooner", m.group())
        return work.put(cid, (day + datetime.timedelta(-n.value if early else n.value)).isoformat()) and self.done(m, _Spot(work, cid))

    def slipped(self, m: "re.Match[str]") -> bool:
        """"개발이 3일 밀렸어": the stage takes so many days more, and what follows it moves along."""
        x, n = self.pick(m.group("item")), self.number(m.group("n"))
        if x is None or not isinstance(x.job.skill, lists.ListSkill) or x.job.skill.kind != lists.PLAN or n.unit not in ("time", "") or re.search(r"주|달|월|week|month", n.word) or type(n.value) is not int:
            return False
        work = self.work(x.job)
        cid = f"{work.skill.name}.d{x.item}"
        now = work.now(cid)
        return type(now) is int and work.put(cid, now + n.value) and self.done(m, _Spot(work, cid))

    def one_more(self, m: "re.Match[str]") -> bool:
        """"의자 하나 더, 책상 하나 빼줘"."""
        g, x, n = m.groupdict(), self.pick(m.group("item")), self.number(m.groupdict().get("n"))
        if x is None or n is not None and n.unit != "cnt":
            return False
        work = self.work(x.job)
        cid = f"{work.skill.name}.q{x.item}"
        now, by = work.now(cid), n.value if n is not None else 1
        return type(now) in (int, float) and (g.get("up") is not None or now > by) and work.put(cid, now + by if g.get("up") else now - by) and self.done(m, _Spot(work, cid))

    def first(self, m: "re.Match[str]") -> bool:
        """"항목 순서 바꿔서 책상 먼저 보여줘": the items in another order."""
        x = self.pick(m.group("item"))
        if x is None or x.job.skill.kind == lists.PLAN:
            return False
        work = self.work(x.job)
        work.items = [*(r for r in work.rows() if r[0] == x.item), *(r for r in work.rows() if r[0] != x.item)]
        return self.done(m, _Spot(work, ""))

    def item_off(self, m: "re.Match[str]") -> bool:
        """"의자는 10%, 책상은 5만원씩 깎아줘": a discount of one item, in percent or in money for each."""
        x, n = self.pick(m.group("item")), self.number(m.group("n"))
        if x is None or not worded.quote(x.job) or not m.group("off") and not _OFF_WORD.search(self.message[self.said.at[m.end() - 1]:]):
            return False
        work = self.work(x.job)
        p = work.skill.name + "."
        if n.unit == "pct":
            words = terms.names("cut", x.item, work.rows())
            return n.value <= 100 and work.put(f"{p}cut{x.item}", n.value, words["ko" if inquiry._Words(self.a.lang).ko else "en"], ASSUMPTION) and self.done(m, _Spot(work, f"{p}cut{x.item}"))
        now = work.now(f"{p}u{x.item}")
        if n.unit not in ("won", "") or type(now) not in (int, float) or n.value >= now:
            return False
        return work.put(f"{p}u{x.item}", now - n.value) and self.done(m, _Spot(work, f"{p}u{x.item}"))

    def one_quote(self) -> Optional[_Work]:
        """The quote of a single quantity and price."""
        work = self.quote()
        return work if work is not None and work.skill.name == "invoice" else None

    def part_off(self, m: "re.Match[str]") -> bool:
        """"20개 중 5개만 20% 할인해줘": so many of the units have a discount of their own, and the quantity stays."""
        g, work = m.groupdict(), self.one_quote()
        k, n, every = self.number(g["k"]), self.number(g["n"]), self.number(g.get("all"))
        qty = work.now("invoice.qty") if work is not None else None
        if work is None or type(qty) not in (int, float) or k.unit not in ("cnt", "") or n.unit != "pct" or not 0 < k.value < qty or every is not None and every.value != qty:
            return False
        self.a._notices.append(inquiry._Words(self.a.lang)(f"{i18n.number(qty)}개 가운데 {i18n.number(k.value)}개만 {i18n.number(n.value)}% 할인하고 나머지 {i18n.number(qty - k.value)}개는 정가로 계산했습니다.",
                                                           f"{i18n.number(k.value)} of the {i18n.number(qty)} units are {i18n.number(n.value)}% off; the other {i18n.number(qty - k.value)} are at the full price."))
        return work.put("invoice.part", k.value) and work.put("invoice.part_cut", n.value) and self.done(m, _Spot(work, "invoice.part"))

    def more_off(self, m: "re.Match[str]") -> bool:
        """"할인 5% 더 해줘": points on top of the discount there is."""
        n, work = self.number(m.group("n")), self.quote()
        if work is None or n.unit != "pct" or m.groupdict().get("field") and not self.is_discount(m.group("field")):
            return False
        cid = work.skill.name + ".discount"
        now = work.now(cid) or 0
        both = _tidy(Decimal(str(now)) + Decimal(str(n.value)))
        if now:
            twice = _tidy(100 - (100 - Decimal(str(now))) * (100 - Decimal(str(n.value))) / 100)
            self.a._notices.append(inquiry._Words(self.a.lang)(f"할인율 {i18n.number(now)}%에 {i18n.number(n.value)}%p를 더해 {i18n.number(both)}%로 했습니다. 할인된 금액에서 {i18n.number(n.value)}%를 또 빼는 것이라면 ‘할인율 {i18n.number(twice)}%로’라고 보내 주세요.",
                                                               f"I added {i18n.number(n.value)} points to the {i18n.number(now)}% discount, which makes {i18n.number(both)}%. If you meant {i18n.number(n.value)}% off what is left, say “discount {i18n.number(twice)}%”."))
        return work.put(cid, both) and self.done(m, _Spot(work, cid))

    def extra(self, m: "re.Match[str]") -> bool:
        """"give them an extra 5% discount" adds to the discount there is; "take 5% off" says what it is."""
        return bool(re.search(r"\b(?:extra|additional|further|another|more|on top)\b", m.group())) and self.more_off(m)

    def free(self, m: "re.Match[str]") -> bool:
        """"3개는 무료로 줘": so many of the units cost nothing."""
        n, work = self.number(m.group("n")), self.one_quote()
        qty = work.now("invoice.qty") if work is not None else None
        if work is None or n.unit not in ("cnt", "") or type(qty) not in (int, float) or not 0 < n.value <= qty:
            return False
        self.a._notices.append(inquiry._Words(self.a.lang)(f"{i18n.number(qty)}개 가운데 {i18n.number(n.value)}개는 무료라 {i18n.number(qty - n.value)}개 값만 계산했습니다.", f"{i18n.number(n.value)} of the {i18n.number(qty)} units are free, so {i18n.number(qty - n.value)} are charged."))
        return work.put("invoice.free", n.value) and self.done(m, _Spot(work, "invoice.free"))

    def returned(self, m: "re.Match[str]") -> bool:
        """"반품 2개 들어왔어": the quantity goes down by what came back."""
        n, work = self.number(m.group("n")), self.one_quote()
        qty = work.now("invoice.qty") if work is not None else None
        return work is not None and n.unit in ("cnt", "") and type(qty) in (int, float) and 0 < n.value < qty and work.put("invoice.qty", qty - n.value) and self.done(m, _Spot(work, "invoice.qty"))

    def rename(self, m: "re.Match[str]") -> bool:
        x = self.pick(m.group("item"))
        new = m.group("new").strip()
        work = self.work(x.job) if x is not None else None
        if work is None or work.job.ref != "main" or any(new == y.lower() for _, y in work.rows()):
            return False
        old = dict(work.rows())[x.item]
        work.items = [(i, new if i == x.item else y) for i, y in work.rows()]
        for c in work.job.state:   # what is called after the item is called by the new name, with the values there are
            if re.fullmatch(re.escape(work.skill.name) + rf"\.[a-z]+{x.item}", c.id) and c.label.startswith(old) and c.id in work.skill._items:
                work.claims[c.id] = Claim(c.id, c.type, c.value, label=new + c.label[len(old):])
        return self.done(m, _Spot(work, ""))

    def every(self, m: "re.Match[str]") -> bool:
        work, n = self.listed(), self.number(m.group("n"))
        if work is None or n.unit not in ("cnt", ""):
            return False
        ids = [f"{work.skill.name}.q{i}" for i, _ in work.rows() if work.now(f"{work.skill.name}.q{i}") is not None]
        return bool(ids) and all(work.put(cid, n.value) for cid in ids) and self.done(m, _Spot(work, ids[-1]))

    def listed(self) -> Optional[_Work]:
        jobs = [self.job] if self.job is not None else self.said.jobs
        found = [j for j in jobs if isinstance(j.skill, lists.ListSkill) and j.skill.kind == lists.QUOTE]
        return self.work(found[0]) if len(found) == 1 else None

    def some(self, m: "re.Match[str]") -> bool:
        """"의자 4개 중 1개는 10만원으로": some of an item cost something else, and are an item of their own."""
        x, all_, k, price = self.pick(m.group("item")), *(self.number(m.group(g)) for g in ("all", "k", "n"))
        if x is None or price.unit not in ("won", "") or price.value < 100 or not isinstance(x.job.skill, lists.ListSkill) or x.job.skill.kind != lists.QUOTE:
            return False
        work = self.work(x.job)
        q = f"{work.skill.name}.q{x.item}"
        if work.now(q) != all_.value or not 0 < k.value < all_.value:
            return False
        name = dict(work.rows())[x.item]
        return work.put(q, all_.value - k.value) and self.add(m, work, f"{name} {i18n.number(price.value)}" + ("원" if self.a.lang == "ko" else " won"), k.value, price.value)

    def add(self, m: "re.Match[str]", work: _Work, name: str, q: Any, price: Any) -> bool:
        from . import listing
        rows = work.rows()
        if len(rows) >= lists.MAX_ITEMS or any(name.lower() == y.lower() for _, y in rows):
            return False
        name = name.replace(",", "")
        i = max([listing.next_item(work.job), *(k + 1 for k, _ in rows)])
        row = lists.Item(name, q=q, u=price) if q is not None else lists.Item(name, a=price)
        for c in lists.item_claims(row, work.skill.name, i, "", self.a.lang, work.skill.kind):
            work.claims[c.id] = c
        work.items = [*rows, (i, name)]
        return self.done(m, _Spot(work, ""))

    def new_item(self, m: "re.Match[str]") -> bool:
        g, work = m.groupdict(), self.listed()
        name = g["name"].strip()
        if work is None or worded_marks(name) or _NOT_ITEM.search(name):
            return False
        x, y = self.number(g.get("k")), self.number(g.get("n"))
        if x is not None and y is None and (x.unit == "won" or not x.unit and x.value >= 1000):
            x, y = None, x
        if y is not None and (y.unit not in ("won", "") or x is not None and x.unit not in ("cnt", "")):
            return False
        if y is None:   # its price is still to be said
            if self.orders or self.message.count(" ") > 6:
                return False
            work.asks = name
            return self.done(m, _Spot(work, ""))
        return self.add(m, work, name, x.value if x is not None else None, y.value)

    def off(self, m: "re.Match[str]") -> bool:
        """A discount of the whole quote, in percent or in money."""
        g, n = m.groupdict(), self.number(m.group("n"))
        total = g.get("result") or g.get("result2")
        if g.get("field") and not self.is_discount(g["field"]) or total and not self.is_total(total):
            return False
        x = self.pick(g["field"]) if g.get("field") else None
        work = self.work(x.job) if x is not None else self.quote()
        if work is None or not worded.quote(work.job):
            return False
        p, one = work.skill.name + ".", work.skill.name == "invoice"
        if n.unit == "pct":
            return work.put(p + "discount", n.value) and self.done(m, _Spot(work, p + "discount"), plain=bool(g.get("field")))
        if n.unit != "won" and not (not n.unit and n.value >= 1000):
            return False
        cid = p + (("cut_total" if one else "lesstotal") if total else ("cut" if one else "less"))
        base = worded.state_of(work.job).get(p + ("total" if total else "net"))
        if base is not None and type(base.value) in (int, float) and n.value > base.value:
            return False
        say = inquiry._Words(self.a.lang)
        self.a._notices.append(say(f"{i18n.number(n.value)}원은 부가세를 포함한 합계에서 뺐습니다.", f"{i18n.number(n.value)} is taken off the total with VAT.") if total else
                               say(f"{i18n.number(n.value)}원은 부가세를 더하기 전 공급가액에서 뺐습니다.", f"{i18n.number(n.value)} is taken off before VAT."))
        instead = re.match(r"(?:으로|로)\s*(?:바꿔|바꾸|변경|수정|고쳐)", m.string[m.end("n"):])
        rate = worded.state_of(work.job).get(p + "discount")
        if instead and rate is not None and rate.value and not work.put(p + "discount", 0):   # the money takes the place of the percentage
            return False
        if one:
            return work.put(cid, n.value) and self.done(m, _Spot(work, cid))
        label = say("합계 할인", "discount on the total") if total else say("금액 할인", "money discount")
        return work.put(cid, n.value, label, CONSTRAINT) and self.done(m, _Spot(work, cid))

    def each_off(self, m: "re.Match[str]") -> bool:
        """"개당 500원 할인해줘", "하나에 300원씩 더 받자": the unit price moves, and the 1 of "1개당" counts nothing."""
        g, n, work = m.groupdict(), self.number(m.group("n")), self.quote()
        one = self.number(g.get("one"))
        if work is None or n.unit not in ("won", "") or one is not None and (one.value != 1 or one.unit not in ("cnt", "")):
            return False
        by = n.value if g.get("more") is not None else -n.value
        ids = [work.skill.name + ".price"] if work.skill.name == "invoice" else [f"{work.skill.name}.u{i}" for i, _ in work.rows() if work.now(f"{work.skill.name}.u{i}") is not None]
        return bool(ids) and all(work.now(c) is not None and work.now(c) + by >= 0 and work.put(c, work.now(c) + by) for c in ids) and self.done(m, _Spot(work, ids[0]))

    def is_discount(self, mark: str) -> bool:
        return any(x.cid.endswith((".discount", ".cut")) for x in self.said.names.get(mark, []))

    def is_total(self, mark: str) -> bool:
        return any(x.cid.endswith(".total") for x in self.said.names.get(mark, []))

    def step(self, m: "re.Match[str]") -> bool:
        """"30개까지는 정가, 초과분은 10% 할인": the units after the first ones have a price of their own."""
        g, work = m.groupdict(), self.quote()
        first, n, more = self.number(g["first"]), self.number(g["n"]), self.number(g.get("more"))
        if work is None or work.skill.name != "invoice" or first.unit not in ("cnt", "") or n.unit not in ("pct", "won"):
            return False
        if more is not None and not work.put("invoice.qty", first.value + more.value):
            return False
        ok = work.put("invoice.step", first.value) and (work.put("invoice.step_cut", n.value) if n.unit == "pct" else work.put("invoice.step_price", n.value))
        other = "invoice.step_price" if n.unit == "pct" else "invoice.step_cut"
        if ok and work.now(other):
            work.put(other, 0)
        return ok and self.done(m, _Spot(work, "invoice.step"))

    def untaxed(self, m: "re.Match[str]") -> bool:
        g = m.groupdict()
        if g.get("field") and not any(x.cid.endswith(".vat") for x in self.said.names.get(g["field"], [])):
            return False
        work = self.quote()
        cid = work.skill.name + ".vat" if work is not None else ""
        return work is not None and work.put(cid, 0) and self.done(m, _Spot(work, cid))

    def nothing(self, m: "re.Match[str]") -> bool:
        """"배송비는 무료로", "할인은 취소해줘"."""
        x = self.pick(m.group("field"))
        if x is None or len(x.cid) < 2:
            return False
        work = self.work(x.job)
        p = work.skill.name + "."
        if self.is_discount(m.group("field")):
            ids = [c for c in (p + k for k in ("discount", "cut", "cut_total", "less", "lesstotal")) if work.now(c)]
            old = {c: work.job.state.get(c) for c in ids}
            return bool(ids) and all(work.put(c, 0, old[c].label if old[c] else "") for c in ids) and self.done(m, _Spot(work, ids[0]))
        if not work.skill._items.get(x.cid, {}).get("currency") or "default" in work.skill._items[x.cid] or not work.now(x.cid):
            return False
        return work.put(x.cid, 0) and self.done(m, _Spot(work, x.cid))

    def free_meal(self, m: "re.Match[str]") -> bool:
        x, n = self.pick(m.group("field")), self.number(m.group("n"))
        return x is not None and x.cid == "payroll.meal" and n.unit in ("won", "") and self.work(x.job).put(x.cid, n.value) and self.done(m, _Spot(self.work(x.job), x.cid))

    def count(self, m: "re.Match[str]") -> bool:
        """A bare count is the quantity of the only quote there is: "30개로 늘어났어"."""
        g, n, work = m.groupdict(), self.number(m.group("n")), self.quote()
        again = g.get("again")
        if again and self.last is not None and self.last.cid:
            return self.fits(self.last, n) and self.last.work.put(self.last.cid, n.value) and self.done(m, self.last)
        if work is None or work.skill.name != "invoice" or n.unit != "cnt" and not (g.get("en") and not n.unit and n.value == int(n.value) and n.value < 1000):
            return False
        if g.get("some"):
            part = self.number(g["some"])
            if work.now("invoice.qty") != n.value or part.unit not in ("cnt", "") or part.value >= n.value:
                return False
            return work.put("invoice.qty", n.value - part.value) and self.done(m, _Spot(work, "invoice.qty"))
        now = work.now("invoice.qty")
        by = -1 if g.get("down") and not g.get("to") else 1 if g.get("up") and not g.get("to") else 0
        return type(now) in (int, float) and work.put("invoice.qty", now + by * n.value if by else n.value) and self.done(m, _Spot(work, "invoice.qty"))

    # the whole message -----------------------------------------------------------------------------------------------------
    def read(self) -> bool:
        t, pos = self.said.text, 0
        while True:
            m = _BETWEEN.match(t, pos)
            pos = m.end() if m else pos
            if pos >= len(t):
                break
            if self.orders >= MAX_ORDERS:
                return False
            for pat, name in _RULES:
                m = pat.match(t, pos)
                if m and m.end() > pos and getattr(self, name)(m):
                    pos = m.end()
                    break
            else:
                self.rest = self.message[self.said.at[pos]:].strip()
                if not self.orders or not self.own(self.rest):
                    return False
                break
        return self.orders > 0

    def unsure(self, w: _Work) -> bool:
        """"할인을 0.15로" is 15% or 0.15%, and "2박스" is no number of pieces: the work asks about both itself."""
        for cid, c in w.claims.items():
            for n in self.said.numbers.values():
                if n.value == c.value and (n.unit != "pct" and type(c.value) is float and 0 < c.value < 1 and w.skill._items.get(cid, {}).get("unit") == "%"
                                           or cid.endswith(".qty") and re.search(rf"(?:{specskill._PACKS})$", n.word)):
                    return True
        return False

    def own(self, rest: str) -> bool:
        """Whether what is left is a request of its own: new work, a limit, or a fact to keep."""
        held = {j.skill.name for j in self.said.jobs}
        if limits.states(rest) or limits._TELL_ME.search(rest.lower()) or all(facts.told(rest)) and not self.a.open_tasks():
            return True
        new = [s for s in settled.owners(self.a.skills, rest) if s.name not in held]
        if len(new) != 1 or not hasattr(new[0], "unread"):
            return False
        return taking.starts(rest, new[0]) or bool(_MAKE.search(rest) and opening._reads(new[0], rest) and not new[0].unread(rest))


def worded_marks(t: str) -> bool:
    return any("\ue000" <= c <= "\uf8ff" for c in t)


def _tidy(x: Decimal) -> Any:
    whole = x.quantize(Decimal("0.0001")).normalize()
    return int(whole) if whole == whole.to_integral_value() else float(whole)


def _times(now: Any, by: Any) -> Any:
    return _tidy(Decimal(str(now)) * Decimal(str(by)))


_MAKE = lazy(r"계산|만들|작성|뽑|\b(?:do|make|create|write|calculate|work out|prepare)\b", re.IGNORECASE)
_NOT_ITEM = lazy(r"^(?:그|이|저|더|좀|하나|항목|새|다른|할인|부가세|세금|값|것|거|날짜|표|it|them|that|this|one|more|another|discount|tax|vat|a?\s?note)$|비고|메모|[?？\d]")
_T = rf"(?:(?P<item>{ITEM})(?:의)?\s*)?(?P<field>{FIELD})"
_LIKE = rf"(?P<item>{ITEM})(?:의)?\s*(?P<field>{FIELD}){_J}\s*(?P<of>{ITEM})(?:의)?\s*(?P<of_field>{FIELD})?"
_EN_T = rf"{_THE}(?:{JOB} )?(?:(?P<item>{ITEM}) )?(?P<field>{FIELD})"
_EN_OF = rf"(?:that of |as much as )?{_THE}(?P<of>{ITEM})(?:['’]s?)?(?: (?P<of_field>{FIELD}))?"
_EACH = rf"(?:(?:{FIELD}|가격)?{_J}\s*)?(?:개당|하나당|하나에|한 ?개(?:에|당)|단위당|각각|(?P<one>{NUM})(?:당|에))"
_FEES = ("invoice.install", "invoice.visit", "invoice.packing", "invoice.other")
_OFF_WORD = lazy(r"할인|깎|깍|세일|싸게|빼|\boff\b|\bdiscount", re.IGNORECASE)
_FULL = r"(?:정가|원래 ?가격|기존 ?가격|제 ?값|그대로|할인 ?(?:없이|없음|안 ?(?:해|함)))(?:대로|으로|로)?(?:만)?"
_RULES: List[Tuple[Any, str]] = [
    # --- Korean
    (lazy(rf"(?P<item>{ITEM}){_J}\s*(?P<n>{NUM})(?:만큼|만)?\s*(?:더\s*)?(?:늦게|일찍|빨리)\s*시작[가-힣 ]{{0,8}}{_END}"), "later_start"),
    (lazy(rf"(?P<item>{ITEM}){_J}\s*(?P<n>{NUM})(?:이|가)?\s*(?:밀렸|늦어졌|지연 ?됐|지연되었|더 ?걸렸|더 ?걸려){_FIN}{_END}"), "slipped"),
    (lazy(rf"(?:{FIELD}{_J}\s*)?(?:(?P<all>{NUM})\s*중(?:에서?|에)?\s*)?(?P<k>{NUM})(?:는|은|만|에만|에는|에 ?대해서만)\s*(?:{FIELD}{_J}\s*)?(?P<n>{NUM})(?:로|을|를|만|씩)?\s*(?:{FIELD}|할인|깎아|빼)?{_J}{_DOES}(?:[\s,]*나머지(?:는|은|에는|만)?\s*(?:{_FULL}|{NUM}\s*{_FULL}){_DOES}(?:이고|이야|야|입니다)?)?{_END}"), "part_off"),
    (lazy(rf"(?P<all>{NUM})\s*중(?:에서?|에)?\s*(?P<k>{NUM})\s*(?P<n>{NUM})\s*{FIELD}{_J}{_DOES}{_END}"), "part_off"),
    (lazy(rf"(?:추가(?:로)?|더)\s*(?P<field>{FIELD}){_J}\s*(?P<n>{NUM})(?:로|을|를|만)?{_DOES}{_END}"), "more_off"),
    (lazy(rf"(?P<field>{FIELD}){_J}\s*(?P<n>{NUM})(?:을|를|만)?\s*(?:더|추가(?:로)?)(?:\s*(?:{_SET}|넣어|받|추가){_FIN})?{_END}"), "more_off"),
    (lazy(rf"(?P<n>{NUM})(?:을|를|만)?\s*(?:더|추가(?:로)?)\s*(?P<field>{FIELD}){_J}{_DOES}{_END}"), "more_off"),
    (lazy(rf"(?:그중\s*|그 ?중에?\s*)?(?P<n>{NUM})(?:는|은|만)\s*(?:무료|공짜|서비스|덤|무상)(?:으로|로)?\s*(?:{_DOES}|(?:줘|주|드려|드리|제공|처리)\S{{0,6}}|이야|야|예요|이에요|입니다|이고){_END}"), "free"),
    (lazy(rf"(?:반품(?:이|은)?\s*(?P<n>{NUM})(?:이|가)?\s*(?:들어왔|들어옴|있었|있어|받았|됐|나왔|생겼|처리)?\S{{0,4}}){_END}"), "returned"),
    (lazy(rf"(?P<n>{NUM})(?:이|가|는|은)?\s*(?:반품|환불)\s?(?:됐|되었|들어왔|왔|받았|처리)\S{{0,4}}{_END}"), "returned"),
    (lazy(rf"(?P<item>{ITEM})(?:은|는|만|에만|에)?\s*(?:(?:{FIELD}|개당|하나당|각각){_J}\s*)?(?P<n>{NUM})(?:씩|을|를|만)?(?P<off>\s*(?:{FIELD}|할인|세일|깎아|깎|깍아|빼|싸게)\s*(?:해|하)?{_FIN})?{_END}"), "item_off"),
    (lazy(rf"(?P<item>{ITEM})(?:은|는|을|를|도)?\s*(?:하나|한 ?개|(?P<n>{NUM}))(?:만)?\s*(?:(?P<up>더(?:\s*(?:추가|넣|줘|해|사|주)\S{{0,5}})?|추가\S{{0,4}})|(?:빼|취소|줄여|줄이)\s?(?:해|하)?{_FIN}){_END}"), "one_more"),
    (lazy(rf"(?:(?:항목|품목)?\s*순서(?:를|만)?\s*(?:바꿔서?|바꾸고|변경해서?)\s*)?(?P<item>{ITEM})(?:을|를|부터)?\s*(?:제일\s*|가장\s*|맨\s*)?(?:먼저|앞(?:에|으로)|위(?:에|로))\s*(?:보여|나오게|놓|옮겨|둬|두|올려|적어){_FIN}{_END}"), "first"),
    (lazy(r"나머지(?:는|은|에|에는|만|를)?(?=\s)"), "others"),
    (lazy(rf"(?P<item>{ITEM})(?:은|는|이|가)\s*[^\d,.?!\ue000-\uf8ff]{{1,16}}?(?:이라서?|라서|니까|어서|해서|아서)\s*{_GONE}{_FIN}{_END}"), "drop"),
    (lazy(rf"{_LIKE}{_J}(?:보다)?\s*(?P<times>{TIMES}){_BY}{_VERB}{_END}"), "like"),
    (lazy(rf"{_LIKE}(?:이랑|랑|과|와|하고)?\s*(?:똑같이|똑같게|같게|동일하게|같은 ?(?:값|수|금액)으로|만큼(?:으로)?|에 ?맞춰서?){_VERB}{_GIVE}{_END}"), "like"),
    (lazy(rf"{_LIKE}보다\s*(?P<n>{NUM})\s*(?:더\s*)?{_MORE}(?:게|이){_VERB}{_END}"), "like"),
    (lazy(rf"(?P<item>{ITEM})\s*(?P<all>{NUM})\s*중(?:에서?)?\s*(?P<k>{NUM}){_J}\s*(?:(?:개당|단가|가격){_J}\s*|{FIELD}{_J}\s*)?(?P<n>{NUM}){_BY}{_VERB}{_END}"), "some"),
    (lazy(rf"(?:{FIELD}{_J}\s*)?(?P<n>{NUM})\s*중(?:에서?)?\s*(?P<some>{NUM}){_J}\s*(?:취소|반품|빼|제외|안)\s?\S{{0,6}}{_END}"), "count"),
    (lazy(rf"(?:{FIELD}{_J}\s*)?(?:앞의|처음|첫)?\s*(?P<first>{NUM})(?:까지)?(?:는|은|만)?\s*(?:정가|원래 ?가격|기존 ?가격|그대로)(?:으로|로)?(?:만)?(?:이고|{_DOES})[\s,]*"
          rf"(?:(?:추가|나머지|그 ?다음|초과)\s*(?P<more>{NUM})|(?:그 ?)?(?:이상|초과분|초과 ?수량|초과|넘는 ?(?:것|거|건|수량|분|만큼)|나머지)(?:부터)?){_J}\s*(?P<n>{NUM})(?:에|으로|로|을|를)?\s*(?:{FIELD}|할인)?{_J}\s*(?:줘|주세요)?{_DOES}{_END}"), "step"),
    (lazy(rf"{_EACH}\s*(?P<n>{NUM})(?:씩|을|를)?\s*(?:더\s*)?(?P<more>{_UP}|비싸게\s*(?:해|하)?|(?<=더\s)받|(?<=더)받){_FIN}{_END}"), "each_off"),
    (lazy(rf"{_EACH}\s*(?P<n>{NUM})(?:씩|을|를)?\s*(?:더\s*)?(?:(?:{FIELD}|싸게|깎아|깍아|빼|내려|낮춰|할인)\s*(?:해|하)?{_FIN}){_END}"), "each_off"),
    (lazy(rf"(?P<field>{FIELD}){_J}\s*(?P<n>{NUM}){_J}\s*비과세(?:로)?{_VERB}{_END}"), "free_meal"),
    (lazy(rf"비과세\s*(?P<field>{FIELD}){_J}\s*(?P<n>{NUM}){_J}{_VERB}{_END}"), "free_meal"),
    (lazy(rf"(?P<field>{FIELD}){_J}\s*(?:(?:무료|공짜|0원){_BY}{_VERB}|(?:취소|없던 ?걸로|없애|빼|삭제|안 ?받을게)\s*(?:해|하)?{_FIN}){_END}"), "nothing"),
    (lazy(rf"(?P<item>{ITEM})\s*(?:의\s*)?(?P<job>{JOB})(?:서)?(?:은|는|의|에는|에서|에도|에|만)?(?=\s)"), "topic"),
    (lazy(rf"(?P<job>{JOB})(?:서|표)?(?:은|는|의|에는|에서|에도|에|만)?(?=\s)(?!\s*(?:되돌|취소|원래))"), "topic"),
    (lazy(rf"(?P<field>{FIELD}){_J}\s*(?P<n>{NUM})(?:을|를|으로|로|만)?\s*(?:할인|깎아|깍아|빼)?{_VERB}{_END}"), "off"),
    (lazy(rf"(?:(?:전체|전부|모두|일괄|총)(?:에서|에)?\s*)?(?P<n>{NUM})(?:을|를|만|씩)?\s*(?:더\s*)?(?:(?P<field>{FIELD}){_VERB}|(?:에누리|깎아|깍아){_FIN}){_END}"), "off"),
    (lazy(rf"(?P<result>{RESULT})(?:에서|에)\s*(?P<n>{NUM})(?:을|를|만)?\s*(?:더\s*)?(?:(?P<field>{FIELD})\s*(?:해|하)?|깎아|깍아|빼|덜어|할인 ?(?:해|하)|에누리 ?(?:해|하)){_FIN}{_END}"), "off"),
    (lazy(rf"(?:이거(?:는)?\s*|이건\s*|이 ?건(?:은)?\s*)?(?:전부\s*|모두\s*)?(?:면세|영세율|비과세)(?:\s*(?:상품|품목|제품|거래|대상))?(?:로|으로|을|를)?\s*(?:이야|이에요|입니다|야|예요|임|{_SET}{_FIN})?{_END}"), "untaxed"),
    (lazy(rf"(?P<field>{FIELD})(?:는|은|를|을)?\s*(?:면제|안 ?붙어|없어|없이){_VERB}{_END}"), "untaxed"),
    (lazy(rf"{_T}{_J}\s*(?:(?P<was>{NUM})(?:에서)\s*)?(?:(?P<n>{NUM})|(?P<times>{TIMES}))(?:을|를|만|도)?{_BY}{_VERB}(?:이야|야|이에요|입니다|이고|인데|이었어|였어)?{_END}"), "value"),
    (lazy(rf"(?P<item>{ITEM})(?:은|는|이|가|을|를|만|도)?\s*(?:(?P<n>{NUM})|(?P<times>{TIMES}))(?:을|를|만)?{_BY}{_VERB}(?:이야|야|이에요|입니다|이고|인데|이었어|였어)?{_END}"), "value"),
    (lazy(rf"(?P<item>{ITEM})(?:은|는|을|를|이|가|도)?\s*{_GONE}{_FIN}{_END}"), "drop"),
    (lazy(rf"(?P<item>{ITEM})\s*대신(?:에)?\s*(?P<new>[가-힣a-z]{{1,12}}?)(?:으로|로){_VERB}{_END}"), "rename"),
    (lazy(rf"(?:전부|모두|각각|(?:모든 ?)?(?:항목|품목)(?:을|은)?)(?:\s*다)?\s*(?P<n>{NUM}){_BY}{_VERB}{_END}"), "every"),
    (lazy(rf"(?:아\s*|앗\s*)?(?P<again>잠깐만?|아니(?:다|야|요)?|아참|정정|다시)[\s,.]*(?:그냥\s*)?(?P<n>{NUM}){_BY}{_VERB}{_END}"), "count"),
    (lazy(rf"(?P<n>{NUM}){_BY}{_VERB}{_END}"), "count"),
    (lazy(rf"(?P<name>[가-힣][가-힣a-z ]{{0,11}}?)(?:은|는|을|를|도)?\s+(?P<k>{NUM})(?:에|을|를|씩|짜리(?:로)?)?\s*(?:(?P<n>{NUM})(?:에|을|를|씩|짜리로?)?\s*)?(?:{_UP}|넣어|넣|더 ?해){_FIN}{_END}"), "new_item"),
    (lazy(rf"(?P<name>[가-힣][가-힣a-z]{{0,11}}?)(?:을|를|도)\s*(?:추가 ?(?:해|하)|넣어|넣){_FIN}{_END}"), "new_item"),
    # --- English
    (lazy(rf"start {_THE}(?P<item>{ITEM}) (?P<n>{NUM}) (?:later|earlier|sooner){_END}"), "later_start"),
    (lazy(rf"{_THE}(?P<item>{ITEM}) (?:slipped|is delayed|was delayed|slips)(?: by)? (?P<n>{NUM}){_END}"), "slipped"),
    (lazy(rf"(?:put |give )?(?P<k>{NUM})(?: of them| {FIELD})? (?:at|get|with) (?:a )?(?P<n>{NUM}) (?:off|{FIELD})(?:,? (?:and |but )?(?:the )?(?:rest|others|remainder)(?: (?:stay|are|is|remain))? (?:at )?(?:the )?(?:(?:full|regular|normal|list|original) (?:price|{FIELD})|as (?:they|it) (?:are|is)))?{_END}"), "part_off"),
    (lazy(rf"(?:take |give |put )?(?:a )?(?P<n>{NUM}) (?:off|{FIELD}) (?:on |for )?(?:only |just )?(?P<k>{NUM})(?: of (?:the |them)?(?P<all>{NUM})?(?: (?:{FIELD}|units?|pieces?|items?))?)?{_END}"), "part_off"),
    (lazy(rf"(?:(?:give|get|offer) (?:them|him|her|us|it|the (?:customer|client|buyer)) |add |apply |take |knock )?(?:an |a |another )?(?:extra |additional |further |more )?(?P<n>{NUM}) (?:(?P<field>{FIELD})|off)(?: more| on top)?{_END}"), "extra"),
    (lazy(rf"(?:raise|increase|bump|lift) (?:the price of )?(?:each|every)(?: (?:one|unit|item|piece|{FIELD}))?(?: price)? by (?P<n>{NUM})(?P<more>){_END}"), "each_off"),
    (lazy(rf"(?:charge |add )(?P<n>{NUM}) (?:more )?(?:for|to|per) (?:each|every)?(?: ?(?:one|unit|item|piece))(?P<more>){_END}"), "each_off"),
    (lazy(rf"(?:make |give (?:them |us )?)?(?P<n>{NUM})(?: of (?:them|those))?(?: (?:are|is))? (?:for free|free(?: of charge)?|on the house|complimentary){_END}"), "free"),
    (lazy(rf"(?:(?:we )?(?:got|had|received) )?(?P<n>{NUM}) (?:(?:were|was|got|have been) returned|returns?|came back|(?:were |was )?sent back){_END}"), "returned"),
    (lazy(rf"(?:remove|drop|cancel|delete|take (?:out|off|away)|no|without|waive) {_THE}(?P<field>{FIELD})(?: fee| cost| charge)?{_END}"), "nothing"),
    (lazy(rf"add (?:a |an )?(?P<n>{NUM}) (?:for|as) {_THE}(?P<field>{FIELD})(?: fee| cost| charge)?{_END}"), "value"),
    (lazy(rf"add {_THE}(?P<field>{FIELD})(?: fee| cost| charge)?(?: of| for| at)? (?P<n>{NUM}){_END}"), "value"),
    (lazy(rf"{_THE}(?P<item>{ITEM}) (?:at |get )?(?P<n>{NUM})(?P<off> (?:off|{FIELD})){_END}"), "item_off"),
    (lazy(rf"(?:make|set|change) {_THE}(?P<item>{ITEM})(?: to)? (?P<n>{NUM}){_END}"), "value"),
    (lazy(rf"{_EN_SET}{_EN_T} (?:to|=|at|is|be)?\s*(?P<times>{TIMES}) {_EN_OF}{_END}"), "like"),
    (lazy(rf"{_EN_SET}{_EN_T} (?:to )?(?:be )?(?:the same as|equal to|match|to match) {_EN_OF}{_END}"), "like"),
    (lazy(rf"{_EN_SET}{_THE}(?P<field>{FIELD}) (?:of )?{_THE}(?P<item>{ITEM}) (?:to )?(?:be )?(?:the same as|equal to|match|to match) {_EN_OF}{_END}"), "like"),
    (lazy(rf"{_EN_SET}{_EN_T} (?P<n>{NUM}) (?P<how>more|cheaper|less|higher|lower)(?: expensive)? than {_EN_OF}{_END}"), "like"),
    (lazy(rf"{_EN_SET}{_EN_T} (?P<n>{NUM})(?P<to>\b\B)? (?:(?P<up>higher|more expensive|more)|(?P<down>cheaper|lower|less)){_END}"), "value"),
    (lazy(rf"{_EN_SET}{_EN_T}(?: (?P<to>to|=|at|is|of|be))? ?(?:(?P<n>{NUM})|(?P<times>{TIMES})){_EN_NOW}{_END}"), "value"),
    (lazy(rf"(?:make|change|set|i want|we need|give me|let['’]s do)(?: it| that)?(?: to)? (?P<n>{NUM}) (?P<item>{ITEM}){_END}"), "value"),
    (lazy(rf"(?:drop|remove|delete|take out|skip|leave out|lose) {_THE}(?P<item>{ITEM}){_END}"), "drop"),
    (lazy(rf"(?:take|knock|get|give|apply)?\s*{_THE}(?P<n>{NUM}) (?:off|(?P<field>{FIELD}))(?: (?:everything|it all|all of it|the lot|the price|{_THE}(?P<result>{RESULT}))| from {_THE}(?P<result2>{RESULT}))?{_END}"), "off"),
    (lazy(rf"(?:take|knock) (?P<n>{NUM}) off{_END}"), "off"),
    (lazy(rf"(?:no|without|skip|remove|drop) {_THE}(?:(?P<field>{FIELD})|tax(?:es)?)(?: on (?:this|it)(?: one)?)?{_END}"), "untaxed"),
    (lazy(r"(?:it(?:['’]s| is)|this is) (?:tax[- ]exempt|zero[- ]rated|tax[- ]free)" + _END), "untaxed"),
    (lazy(rf"add {_THE}(?P<n>{NUM}) (?P<field>{FIELD}){_END}"), "value"),
    (lazy(rf"add {_THE}(?P<k>{NUM}) (?:for |as )?{_THE}(?P<name>[a-z][a-z ]{{1,20}}?)(?: fee| costs?)?(?: (?:at|for) (?P<n>{NUM})(?: each)?)?{_END}"), "new_item"),
    (lazy(rf"(?P<again>no,?(?: wait)?|wait|actually|sorry|i mean|make that)[\s,]*(?:no\s*,?\s*)?(?:make (?:it|that) )?(?P<n>{NUM}){_END}"), "count"),
    (lazy(rf"(?:bump it to|make (?:it|that)|change it to|set it to|(?:the )?(?:customer|client|buyer|they|he|she|we|i) (?:now )?(?:wants?|needs?)) (?P<n>{NUM}) (?P<field>{FIELD}){_EN_NOW}{_END}"), "value"),   # "make it 25 units"
    (lazy(rf"(?P<en>bump it to|make it|change it to|set it to|(?:the )?(?:customer|client|buyer|they|he|she|we) (?:now )?(?:wants?|needs?)) (?P<n>{NUM}){_EN_NOW}{_END}"), "count"),
]


# --- taking back what is named ----------------------------------------------------------------------------------------------
_BACK = lazy(rf"^\s*(?P<job>{JOB})(?:서|표)?(?:은|는|의|만|도|를|을)?\s*(?:방금|아까|마지막(?:으로)?|지금)?\s*(?:정정|수정|변경)?\s*(?:한|된)?\s*(?:바꾼|고친)?\s*(?:거|것|내용|값|사항)?(?:만|은|는|을|를|도)?\s*"
             rf"(?:좀\s*)?(?:다시\s*)?(?:되돌려|되돌리자|취소 ?(?:해)?|원래대로(?:\s*(?:돌려|해|되돌려))?|원상 ?복구(?: ?해)?|전으로 ?(?:돌려|되돌려)|이전으로 ?(?:돌려|되돌려)){_FIN}[\s.!~]*$"
             rf"|^\s*(?:please )?(?:undo|revert|take back|roll back) (?:the |my )?(?:last )?(?P<job2>{JOB})(?: change| correction| edit)?s?[\s.!]*$"
             rf"|^\s*(?:please )?(?:undo|revert) the (?:last )?(?:change|correction) (?:to|of|on) (?:the )?(?P<job3>{JOB})[\s.!]*$")


def taken_back(a: "Agent", text: str) -> Optional[Any]:
    """The skill whose last correction `text` takes back by naming it: "견적만 되돌려줘"."""
    said = worded.read(a, text)
    m = _BACK.match(said.text) if said is not None else None
    if not m:
        return None
    names = {x.job.skill.name: x.job.skill for x in said.names[m.group("job") or m.group("job2") or m.group("job3")]}
    if len(names) != 1:
        return None
    _log.info("takes back the last correction of %s", next(iter(names)))
    return next(iter(names.values()))


def reader(a: "Agent", text: str) -> Optional[_Reader]:
    """What the whole of `text` changes, or None when it is not all changes."""
    if len(text) > worded.MAX_CHARS or re.search(r"항상|연동|자동으로|\balways\b|\blinked?\b", text.lower()) or speech.wavers(text.lower()) or _COLON.match(text):
        return None
    said = worded.read(a, text)
    if said is None:
        return None
    noted = len(a._notices)
    r = _Reader(a, text, said)
    if not r.read() or not any(w.claims or w.items is not None or w.asks for w in r.works.values()) or any(map(r.unsure, r.works.values())):
        del a._notices[noted:]
        return None
    return r


_COLON = lazy(r"^[^\d,]{1,20}:(?!\d)")


_ALWAYS = lazy(r"항상 ?|언제나 ?|늘 |\balways (?:keep )?", re.IGNORECASE)
_TIED = lazy(r"^(?P<to>[^\d]{2,40}?)(?:을|를|은|는)\s{1,3}(?P<of>[^\d]{2,40}?)(?:에|와|과|이랑|랑|하고)\s*연동(?:해|시켜|하자|되게 해)?\s?(?:줘|주세요)?[\s.!~]*$|^(?:please )?(?:link|tie) (?P<to2>[^\d]{2,40}?) to (?P<of2>[^\d]{2,40}?)[\s.!]*$", re.IGNORECASE)


def _lasting(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """"책상 단가는 항상 의자 단가의 두 배로": a link that stays, between two inputs of one piece of work."""
    if len(text) > worded.MAX_CHARS:
        return None
    m = _TIED.match(text)
    once = (f"{m.group('to')}를 {m.group('of')}랑 똑같이 해줘" if m.group("to") else f"set {m.group('to2')} to the same as {m.group('of2')}") if m else _ALWAYS.sub("", text, count=1)
    if once == text:
        return None
    noted = len(a._notices)
    r = reader(a, once if re.search("[가-힣]", once) or re.match("(?:set|make|change)", once.lower()) else "set " + once)
    del a._notices[noted:]
    if r is None or len(r.likes) != 1 or r.orders != 1 or r.rest:
        return None
    from . import links
    (to, of, by), say = r.likes[0], inquiry._Words(a.lang)
    if to.work.skill.name != of.work.skill.name:
        return None
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    if by is None or to.cid not in to.work.skill._items or of.cid not in of.work.skill._items:
        return notes.tell(a, text, a.n, "link", say("계속 따라가게 하는 것은 같은 값이나 몇 배일 때만 됩니다. 바꾼 것은 없습니다. ‘항상’을 빼고 말씀하시면 지금 한 번만 계산해 넣겠습니다.",
                                                    "A value can only follow another as the same or so many times it, so I changed nothing. Leave out “always” and I'll work it out once."), to.work.job.ref)
    return links.within(a, text, a.n, to.work.job, to.cid, of.cid, by)


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """Make the changes `text` says, one request for each piece of work; None when it is another kind of message."""
    kept = _lasting(a, text)
    if kept is not None:
        return kept
    r = reader(a, text)
    if r is None:
        return None
    from . import listask, listing, onward
    out: List["Answer"] = []
    if r.rest and all(facts.told(r.rest)):   # what is no part of any work is kept before the work begins again
        a.n += 1
        a._incoming = (f"req.{a.n}", r.rest)
        out += facts.answer(a, Message(r.rest, whole(text)), a.n) or []
        r.rest = "" if out else r.rest
    notices, a._notices = a._notices, []
    works = [w for w in r.works.values() if w.claims or w.items is not None or w.asks]
    for k, w in enumerate(sorted(works, key=lambda x: x.at)):
        if k:
            a._relink()
        a.n += 1
        n, said = a.n, r.said.words(text, *w.at) if len(works) > 1 or r.rest else text
        part = Message(said, whole(text), getattr(text, "redacted", False)) if said != text else text
        a._incoming = (f"req.{n}", part)
        a._now.decider = ""
        a._notices += notices
        notices = []
        job = next((j for j in a._jobs() if j.skill.name == w.skill.name), w.job)
        _log.info("req.%d changes %s: %s", n, w.skill.name, {c.id: c.value for c in w.claims.values()})
        if w.asks:
            out += _ask_price(a, part, n, w)
        elif w.items is not None:
            keep = {i for i, _ in w.items}
            claims = [c for c in w.claims.values() if not re.search(r"\.[a-z]\d+$", c.id) or int(re.search(r"(\d+)$", c.id).group()) in keep]  # type: ignore[union-attr]
            out += listing._commit(a, part, n, job, w.items, claims)
        else:
            correct: Callable[..., List["Answer"]] = listask._correct if isinstance(w.skill, lists.ListSkill) else onward._correct
            out += correct(a, part, n, job, list(w.claims.values()))
    if r.rest:
        a._relink()
        from .apart import Piece
        out += a._handled(Piece(r.rest, whole(text)))
    return out


def _ask_price(a: "Agent", text: str, n: int, w: _Work) -> List["Answer"]:
    say, x = inquiry._Words(a.lang), w.asks
    return notes.tell(a, text, n, "list", say(f"{i18n.josa(x, '은/는')} 몇 개이고 단가는 얼마인가요? ‘{x} 2개 3만원 추가해줘’처럼 수량과 단가를 함께 말씀해 주시면 넣겠습니다. 아직 바꾼 것은 없습니다.",
                                             f"How many of the {x}, and at what unit price? Say it like “add 2 {x} at 30000 won each”. Nothing was changed yet."), w.job.ref)


__all__ = ["answer", "reader", "taken_back"]
