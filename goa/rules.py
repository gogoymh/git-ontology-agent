"""Rules a value follows: "수량이 100개 이상이면 할인 10% 적용해줘", "If the quantity is 100 or more, give a 10% discount".

A rule is one Constraint claim beside the input it sets (`invoice.discount.rule3`, of request 3): its value is what the input
becomes and when ("10 when >= 100"), its `source_ref` the value it looks at. The input then depends on the rule and on that
value, so a correction of the quantity computes the discount again through `depends_on` and nothing else is needed for
what-ifs, limits, undo and merging. The value the user had given stays in `invoice.discount.own` with the request that said it,
and comes back when no rule applies. Of several rules that apply the narrowest one counts. A value said directly while a rule
applies wins: the rules of that input are cut in the same correction (`direct`), and an undo puts them back."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, log
from .ontology import CONFIRMED, CONSTRAINT, INVALID, Claim, State, same_value
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("rules")

_ID = lazy(r"^(?P<cid>[^#@]+)\.(?P<part>rule\d+(?:x\d+)?|own)(?P<at>@\d+)?$")
_VALUE = lazy(r"^(?P<v>.+) when (?P<op>>=|<=|==|>|<) (?P<x>-?[\d.e+]+)(?: and (?P<op2>>=|<=|>|<) (?P<x2>-?[\d.e+]+))?$")
_INF = float("inf")
OPS = {">=": ("이상", "or more"), ">": ("초과", "or more, not counting it"), "<=": ("이하", "or less"), "<": ("미만", "or less, not counting it"), "==": ("", "")}


class Rule(NamedTuple):
    id: str
    target: str                       # the input it sets
    value: Any
    source: str                       # the value it looks at
    bounds: Tuple[Tuple[str, Any], ...]
    request: str

    def applies(self, x: Any) -> bool:
        return all({">=": x >= b, ">": x > b, "<=": x <= b, "<": x < b, "==": x == b}[op] for op, b in self.bounds)

    @property
    def span(self) -> Tuple[float, float]:
        low = max([b for op, b in self.bounds if op in (">=", ">", "==")], default=-_INF)
        return low, min([b for op, b in self.bounds if op in ("<=", "<", "==")], default=_INF)


def input_of(cid: str) -> str:
    """The input a claim of this module belongs to: `invoice.discount.rule3@1` -> `invoice.discount@1`; "" for any other."""
    if ".rule" not in cid and ".own" not in cid:
        return ""
    m = _ID.match(cid)
    return m.group("cid") + (m.group("at") or "") if m else ""


def _part(cid: str, part: str) -> str:
    head, at, n = cid.partition("@")
    return f"{head}.{part}{at}{n}"


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _tidy(x: str) -> Any:
    f = float(x)
    return int(f) if f.is_integer() else f


def of(c: Claim) -> Optional[Rule]:
    if ".rule" not in c.id or "#" in c.id or not c.source_ref or c.type != CONSTRAINT:
        return None
    target, m = input_of(c.id), _VALUE.match(str(c.value or ""))
    if not target or not m:
        return None
    bounds = [(m.group("op"), _tidy(m.group("x")))] + ([(m.group("op2"), _tidy(m.group("x2")))] if m.group("op2") else [])
    try:
        # the request that set it is in its id: an undo that brings it back is not the one that said it
        return Rule(c.id, target, json.loads(m.group("v")), c.source_ref, tuple(bounds), "req." + re.search(r"\.rule(\d+)", c.id).group(1))  # type: ignore[union-attr]
    except ValueError:
        return None


def live(state: State) -> Dict[str, List[Rule]]:
    """Input id -> the rules it follows, the oldest first."""
    out: Dict[str, List[Rule]] = {}
    for c in state:
        r = of(c) if ".rule" in c.id else None
        if r is not None:
            out.setdefault(r.target, []).append(r)
    return out


def _value(state: State, cid: str) -> Any:
    c = state.get(cid)
    return c.value if c is not None and c.status == CONFIRMED and _number(c.value) else None


def pick(rules: Sequence[Rule], value: Any) -> Optional[Rule]:
    """The rule that applies: the narrowest, and the newest of two as narrow. `value` gives the value of an id."""
    found: Optional[Rule] = None
    for r in rules:
        x = value(r.source)
        if x is None or not r.applies(x):
            continue
        if found is None or found.source != r.source or (r.span[0] >= found.span[0] and r.span[1] <= found.span[1]):
            found = r
    return found


def _wanted(skill: Any, state: State, cid: str, rules: Sequence[Rule]) -> Optional[Claim]:
    """What the ruled input `cid` has to be now; None while a value a rule looks at is not there yet."""
    if any(_value(state, r.source) is None for r in rules):
        return None
    hit = pick(rules, lambda x: _value(state, x))
    label = skill.label(cid)
    if hit is not None:
        return Claim(cid, skill._items[cid]["type"], hit.value, "", CONFIRMED, [hit.id, hit.source], label)
    own = state.get(_part(cid, "own"))
    if own is None:
        return None
    req, _, ref = own.source_ref.partition("|")
    deps = [*(r.id for r in rules), *dict.fromkeys(r.source for r in rules)]
    return Claim(cid, skill._items[cid]["type"], own.value, req, CONFIRMED, deps, label, source_ref=ref)


def due(skill: Any, state: State) -> Tuple[List[Claim], List[str]]:
    """(the inputs of `skill` to set again, the inputs that wait for a value their rules look at)."""
    out: List[Claim] = []
    wait: List[str] = []
    for cid, rules in live(state).items():
        if cid not in skill._items:
            continue
        c, want = state.get(cid), _wanted(skill, state, cid, rules)
        if want is None:
            if c is None or c.status != CONFIRMED:
                wait.append(cid)
        elif c is None or c.status != CONFIRMED or c.depends_on != want.depends_on or not same_value(c.value, want.value):
            out.append(want)
    return out, wait


def heal(skill: Any, state: State) -> None:
    """Mark the inputs that no longer hold what their rules say; an input whose rules are gone stands by itself."""
    ruled = None
    for cid in skill._items:
        c = state.get(cid)
        if c is not None and any(".rule" in d for d in c.depends_on):
            ruled = live(state) if ruled is None else ruled
            if cid not in ruled:
                c.depends_on = []
    if not any(".rule" in cid for cid in state.claims):
        return
    stale = [c.id for c in due(skill, state)[0] if state.get(c.id) is not None and state.get(c.id).status == CONFIRMED]
    for cid in stale:
        state.get(cid).status = INVALID
    if stale:
        _log.debug("inputs their rules set again: %s", stale)
        state.invalidate(stale)


def direct(state: State, claim: Claim, beside: Dict[str, Claim]) -> List[Claim]:
    """What goes with a value said for a ruled input: while a rule applies the rules are cut, else it is the value to come back to.
    `beside` is the rest of the same correction."""
    if any(".rule" in d for d in claim.depends_on):
        return []
    rules = [r for r in live(state).get(claim.id, []) if r.id not in beside]
    if not rules or state.restated(claim):
        return []
    hit = pick(rules, lambda x: beside[x].value if x in beside and _number(beside[x].value) else _value(state, x))
    if hit is None and not claim.depends_on:
        return [Claim(_part(claim.id, "own"), claim.type, claim.value, claim.from_, label=claim.label, at=claim.at, source_ref=f"{claim.from_}|")]
    return [Claim(r.id, CONSTRAINT, "", claim.from_, label=state.get(r.id).label, at=claim.at) for r in rules]


def governs(state: State, cid: str) -> Optional[Rule]:
    """The rule the value of `cid` comes from now."""
    c = state.get(cid)
    return next((r for d in c.depends_on for r in [of(state.get(d)) if state.get(d) is not None else None] if r is not None
                 and same_value(r.value, c.value) and len(c.depends_on) == 2 and r.applies(_value(state, r.source) or 0)), None) if c is not None else None


# --- saying a rule -----------------------------------------------------------------------------------------------------------------
def _amount(skill: Any, cid: str, v: Any) -> str:
    unit = "%" if getattr(skill, "_items", {}).get(cid, {}).get("unit") == "%" else ""
    return (i18n.number(v) if _number(v) else str(skill.shown(cid, v))) + unit


def when(skill: Any, r: Rule, say: Any) -> str:
    """"수량 100 이상", "quantity 100 or more"."""
    label = skill.label(r.source)
    if say.ko:
        return f"{label} " + " ".join(f"{_amount(skill, r.source, b)} {OPS[op][0]}".strip() for op, b in r.bounds)
    en = {">=": "at least", ">": "more than", "<=": "at most", "<": "less than", "==": "exactly"}
    return f"{label} " + " and ".join(f"{en[op]} {_amount(skill, r.source, b)}" for op, b in r.bounds)


def shown(skill: Any, r: Rule, say: Any) -> str:
    return say(f"{i18n.josa(when(skill, r, say), '이면/면')} {skill.label(r.target)} {_amount(skill, r.target, r.value)}",
               f"{when(skill, r, say)} → {skill.label(r.target)} {_amount(skill, r.target, r.value)}")


def why(skill: Any, state: State, cid: str, say: Any) -> str:
    """Why a ruled input is what it is; "" when no rule set it."""
    r = governs(state, cid)
    if r is None:
        return ""
    label, now = skill.label(cid), _amount(skill, cid, state.get(cid).value)
    at = _amount(skill, r.source, _value(state, r.source))
    nth = say.nth(r.request)
    return say(f"{i18n.josa(label, '은/는')} {now}입니다. {nth}에서 정한 규칙({shown(skill, r, say)})이 적용됐습니다. 지금 {i18n.josa(skill.label(r.source), '은/는')} {at}입니다.",
               f"The {label} is {now} by the rule from {nth} ({shown(skill, r, say)}). The {skill.label(r.source)} is {at} now.")


def ended(skill: Any, base: State, state: State, say: Any) -> List[str]:
    """The inputs a rule set again only once a result it looks at was there, for the final answer."""
    return [say(f"{say.nth(r.request)}의 규칙({shown(skill, r, say)})에 따라 {i18n.josa(skill.label(cid), '은/는')} {_amount(skill, cid, r.value)}입니다.", f"By the rule from {say.nth(r.request)} ({shown(skill, r, say)}), the {skill.label(cid)} is {_amount(skill, cid, r.value)}.")
            for cid in live(state) for r in [governs(state, cid)] if r is not None and r.source in skill.produces and base.get(cid) is not None and not same_value(base.get(cid).value, r.value)]


def turned(skill: Any, state: State, before: Dict[str, Any], say: Any) -> List[str]:
    """What the rules change with a correction, said with it: `before` holds the values there were."""
    out = []
    for c in due(skill, state)[0]:
        was = before.get(c.id)
        if was is None or same_value(was, c.value):
            continue
        r = next((r for r in live(state)[c.id] if r.id == c.depends_on[0] and len(c.depends_on) == 2 and same_value(r.value, c.value)), None)
        label, new = skill.label(c.id), _amount(skill, c.id, c.value)
        out.append(say(f"{say.nth(r.request)}의 규칙({shown(skill, r, say)})에 따라 {i18n.josa(label, '은/는')} {new}입니다.", f"By the rule from {say.nth(r.request)} ({shown(skill, r, say)}), the {label} is {new}.")
                   if r is not None and r.applies(_value(state, r.source) or 0) else
                   say(f"맞는 규칙이 없어 {i18n.josa(label, '은/는')} 원래 값 {i18n.josa(new, '으로/로')} 돌아갑니다.", f"No rule applies, so the {label} goes back to {new}."))
    return out


# --- reading a rule -----------------------------------------------------------------------------------------------------------------
_UNIT = r"\s?(?:%|퍼센트|프로|[가-힣]{0,3}?|(?:won|units?|pcs|years?|months?|people|hours?|days?|weeks?|percent)(?![a-z]))"
_OPS_KO = (("<=", r"(?:을|를|이|가|은|는)?\s*(?:넘지|넘기지|초과하지) ?않|이하|이내|까지"), (">=", r"이상|(?:에|이|가)? ?(?:도달|달)하|부터"),
           (">", r"초과|(?:을|를|이|가)?\s*넘|보다 ?(?:더 ?)?(?:크|커|많|높|길)"), ("<", r"미만|(?:이|가|도)?\s*(?:안 ?(?:되|돼)|못 ?되|못 ?미치)|(?:에|이|가)?\s*못 ?미치|보다 ?(?:더 ?)?(?:작|적|낮|짧)"))
_BOUND_KO = tuple((op, lazy(rf"{_UNIT}\s*(?:{p})")) for op, p in _OPS_KO)
_CLOSE_KO = lazy(r"[가-힣]{0,4}?(?:면|(?:일|을|될|할|인|는|은|된) ?(?:때|경우)|때|경우|부터|에는|에|은|는)(?:에는|에|은|는|엔|마다)?(?=[\s,:]|$)|(?=\s*[,:→]|\s*$|\s)")
_EXACT_KO = lazy(rf"{_UNIT}(?:이라면|라면|이면|면|일 ?때|일 ?경우)(?:은|는|에는|에)?(?=[\s,])")
_AFTER_EN = ((">=", lazy(r"\s?[a-z]{0,8}\s?(?:or (?:more|above|over|higher|greater)|and (?:up|above|over|more)|\+)")), ("<=", lazy(r"\s?[a-z]{0,8}\s?(?:or (?:less|fewer|below|under|lower)|and (?:under|below))")))
_BEFORE_EN = ((">=", lazy(r"(?:at least|no (?:less|fewer) than|reach(?:es)?|hits?|from|>=)\s*[₩$]?$")), ("<=", lazy(r"(?:at most|up to|no more than|within|(?:does not|doesn['’]t) exceed|<=)\s*[₩$]?$")),
              (">", lazy(r"(?:more than|over|above|exceeds?|greater than|higher than|>)\s*[₩$]?$")), ("<", lazy(r"(?:less than|fewer than|under|below|lower than|<)\s*[₩$]?$")))
_LEAD_EN = lazy(r"\b(?:if|when(?:ever)?|once|for|where|as soon as)\b")
_SETS = lazy(r"(?:줘|주세요|줄래|주라|하자|할게|합니다|한다|됩니다|된다|돼|해|할인|적용|으로|로|입니다|이야|야|%|원)[.!\s]*$|\b(?:give|apply|set|make|use|take|change|charge|offer|add|get|gets|is|becomes?|drops? to|goes? to|off|discount)\b")
_NOT = lazy(r"[?？]|얼마|몇|왜|만약|만일|안 ?(?:돼|된|됩)|\b(?:what|how|why|would|must|should i|suppose)\b")


class Group(NamedTuple):
    said: str                                    # the words that name what is looked at
    bounds: Tuple[Tuple[str, Any, str], ...]     # (direction, amount, the amount as said)
    then: str                                    # what is set
    start: int


def _groups(t: str) -> List[Group]:
    from .specskill import _tokens
    numbers = [n for n in _tokens(t) if n.value is not None]
    return _groups_en(t, numbers) if t.isascii() or not re.search("[가-힣]", t) else _groups_ko(t, numbers)


def _amount_said(t: str, n: Any) -> str:
    m = re.match(r"\s?(?:개월|개|명|인분|인|원|년|시간|일|주|건|박스|퍼센트|프로|%|won|units?|pcs|years?|months?|people|hours?|days?|weeks?|percent)", t[n.end:])
    return t[n.start:n.end] + (m.group() if m else "")


def _groups_ko(t: str, numbers: Sequence[Any]) -> List[Group]:
    found: List[Tuple[int, int, List[Tuple[str, Any, str]]]] = []   # (start of its first amount, end, bounds)
    open_ = False
    for n in numbers:
        hit = next(((op, m) for op, p in _BOUND_KO for m in [p.match(t, n.end)] if m), None)
        if hit is None:
            m = _EXACT_KO.match(t, n.end)
            if m and not open_:
                found.append((n.start, m.end(), [("==", n.value, _amount_said(t, n))]))
            continue
        bound = (hit[0], n.value, _amount_said(t, n))
        close = _CLOSE_KO.match(t, hit[1].end())
        end = close.end() if close else hit[1].end()
        closed = bool(close and close.group().strip())
        if open_ and len(found[-1][2]) < 2 and n.start - found[-1][1] < 12 and "," not in t[found[-1][1]:n.start]:
            found[-1] = (found[-1][0], end, [*found[-1][2], bound])
        else:
            found.append((n.start, end, [bound]))
        open_ = not closed
    out, begin = [], 0
    for i, (start, end, bounds) in enumerate(found):
        stop = len(t) if i + 1 == len(found) else found[i + 1][0]
        then = t[end:stop]
        cut = max(then.rfind(","), then.rfind("."), then.rfind("\n"), then.rfind("고 ")) if i + 1 < len(found) else -1
        lead = t[begin:start]
        lead = lead[max(lead.rfind(","), lead.rfind(". "), lead.rfind("\n"), lead.rfind(":")) + 1:]
        begin = end + cut + 1 if cut >= 0 else stop
        out.append(Group(lead, tuple(bounds), then[:cut] if cut >= 0 else then, start - len(lead)))
    return out


def _groups_en(t: str, numbers: Sequence[Any]) -> List[Group]:
    found: List[Tuple[int, int, str, List[Tuple[str, Any, str]]]] = []   # (its "if", end, words, bounds)
    leads = [m for m in _LEAD_EN.finditer(t)]
    for i, lead in enumerate(leads):
        stop = leads[i + 1].start() if i + 1 < len(leads) else len(t)
        bounds, end, first = [], lead.end(), 0
        for n in numbers:
            if not lead.end() <= n.start < stop or bounds and not re.fullmatch(r"\s*[a-z ]{0,12}(?:and|but)\s+[a-z ]{0,14}[₩$]?", t[end:n.start]) or len(bounds) == 2:
                continue
            after = next(((op, m) for op, p in _AFTER_EN for m in [p.match(t, n.end)] if m), None)
            before = next((op for op, p in _BEFORE_EN if p.search(t[max(0, n.start - 20):n.start])), None)
            if not after and not before:
                if not bounds and re.search(r"\b(?:is|are|equals?)\s*[₩$]?$", t[lead.end():n.start]):
                    before = "=="
                else:
                    break
            bounds.append((after[0] if after else before, n.value, _amount_said(t, n)))
            end, first = after[1].end() if after else n.end + len(_amount_said(t, n)) - (n.end - n.start), first or n.start
        if bounds:
            found.append((lead.start(), end, t[lead.end():first] + " " + re.split(r"[,;.]", t[end:end + 20])[0], bounds))
    if not found:
        return []
    ahead = bool(re.search(r"\d", t[:found[0][0]])) and not re.search(r"[.;:]", t[:found[0][0]])   # "10% off for 100 or more"
    out = []
    for i, (start, end, words, bounds) in enumerate(found):
        then = t[found[i - 1][1] if i else 0:start] if ahead else t[end:found[i + 1][0] if i + 1 < len(found) else len(t)]
        out.append(Group(words, tuple(bounds), then, 0 if ahead else start))
    return out


class Parsed(NamedTuple):
    rules: List[Rule]          # ids and requests are not set yet
    refused: List[str]
    start: int


def _source(skill: Any, state: State, g: Group) -> str:
    from . import inquiry
    said = inquiry._spoken(g.said.lower(), skill, state)
    if said:
        return said[-1].cid
    for words in (g.bounds[0][2], f"{g.bounds[0][2]} {(g.said.split() or [''])[-1]}"):
        got = skill.interpret(words, "probe", State(), 0)
        if len(got) == 1:
            return got[0].id
    return ""


def parse(text: str, skill: Any, state: State, say: Any) -> Optional[Parsed]:
    """The rules `text` gives for the work of `skill`; None when it gives none."""
    t = text.lower()
    groups = _groups(t)
    if not groups:
        return None
    sources: List[str] = []
    for g in groups:
        sources.append(_source(skill, state, g) or (sources[-1] if sources else ""))
    if not all(sources):
        return None
    refused: List[str] = []
    sets: List[List[Tuple[str, Any]]] = []
    for g, source in zip(groups, sources):
        if skill._numbers(g.then).changes:
            c = skill._numbers(g.then).changes[0]
            refused.append(say(f"‘{c.words}’처럼 지금 값에서 더하거나 빼는 규칙은 저장하지 않습니다. ‘단가를 13000원으로’처럼 정해진 값으로 말씀해 주세요.",
                               f"I don't keep a rule that adds to or takes from the value there is (“{c.words}”). Give the value it becomes, like “set the price to 13000”."))
            sets.append([])
            continue
        got = [(c.id, c.value) for c in skill.interpret(g.then, "probe", state, 0) if c.id != source and c.value is not None]
        refused += skill._numbers(g.then).refused and [skill._why(*r) for r in skill._numbers(g.then).refused] or []
        sets.append(got)
    named = next((s[0][0] for s in reversed(sets) if s), "")
    from .specskill import _tokens
    out: List[Rule] = []
    for g, source, got in zip(groups, sources, sets):
        if not got and named and not refused:
            amount = next((_amount_said(g.then, n) for n in _tokens(g.then) if n.value is not None), "")
            got = [(c.id, c.value) for c in skill.interpret(f"{skill.label(named)} {amount}", "probe", state, 0) if c.id == named] if amount else []
        bounds = []
        for op, x, said in g.bounds:
            if source in skill._items:
                x = next((c.value for c in skill.interpret(f"{skill.label(source)} {said}", "probe", State(), 0) if c.id == source and _number(c.value)), x)
            bounds.append((op, x))
        if not got and not refused:
            return None
        out += [Rule("", cid, v, source, tuple(bounds), "") for cid, v in got]
    return Parsed(out, refused, groups[0].start) if out or refused else None


# --- what a message does with rules --------------------------------------------------------------------------------------------------
_LIFT = lazy(r"(?:규칙|조건|룰)(?:들)?(?:은|는|을|를|도|만)?\s*(?:이제\s*|모두\s*|전부\s*|다\s*)*(?:없애|풀어|해제|지워|삭제|취소|빼|철회|제거|그만|필요 ?없|무시)"
             r"|\b(?:remove|lift|drop|delete|clear|cancel|forget|stop using)\b.*\b(?:rules?|conditions?)\b")
_LIST = lazy(r"(?:규칙|룰)[가-힣 ]*(?:뭐|무엇|있|알려|보여|목록|정리)|(?:적용|걸린|정한|정해 ?둔|걸어 ?둔)[가-힣 ]{0,6}(?:규칙|조건)|(?:조건)(?:이|은|을|를)?\s*(?:뭐|보여|알려|있)|\b(?:what|which|list|show)\b.*\b(?:rules?|conditions?)\b")
_ALL = lazy(r"모두|모든|전부|(?<![가-힣])다(?![가-힣])|\b(?:all|every)\b")


def _jobs(a: "Agent") -> List[Any]:
    from .specskill import SpecSkill
    return [j for j in a._jobs() if isinstance(j.skill, SpecSkill) and j.skill.inputs and j.skill.name != "own"]


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    from . import inquiry, limits, notes
    t = text.lower()
    if len(t) > 300:
        return None
    say = inquiry._Words(a.lang)
    if _LIFT.search(t) and "?" not in t or _LIST.search(t):
        jobs = _jobs(a)
        held = [(j, r) for j in jobs for rs in live(j.state).values() for r in rs]
        if held and _LIFT.search(t):
            return _lift(a, text, n, held, say)
        if held:
            rows = [f"- {shown(j.skill, r, say)}({say.nth(r.request)})" + (say(", 지금 적용 중", ", applies now") if governs(j.state, r.target) == r else "") for j, r in held]
            return notes.tell(a, text, n, "rules", "\n".join([say("정해 둔 규칙입니다.", "Rules in use:"), *rows, *limits.rows(a, a.repo.read_state("main"), say)]))
        if re.search(r"규칙|룰|\brules?\b", t) and jobs:
            return notes.tell(a, text, n, "rules", say("정해 둔 규칙이 없습니다. ‘수량이 100개 이상이면 할인 10% 적용해줘’처럼 정할 수 있습니다.", "There are no rules. Set one like “if the quantity is 100 or more, give a 10% discount”."))
        return None
    if not re.search(r"\d", t) or _NOT.search(t) or not _SETS.search(t) or not _groups(t):
        return None
    for job in sorted(_jobs(a), key=lambda j: not j.skill.owns(t)):
        state = inquiry._finish(job.skill, job.state.copy())
        got = parse(text, job.skill, state, say)
        if got is not None and not _begins(text, job.skill, got):
            return _set(a, text, n, job, state, got, say)
    return _with_start(a, text, n, say) if a.llm.offline else None


def _begins(text: str, skill: Any, got: Parsed) -> bool:
    """Whether the message gives values of new work before its rule: "견적서: 수량 20개, 100개 이상이면 10% 할인"."""
    head = text[:got.start]
    return skill.owns(head) and bool(re.search(r"\d", head))


def _with_start(a: "Agent", text: str, n: int, say: Any) -> Optional[List["Answer"]]:
    """New work told together with its rule: the work is begun first, and the rule is a request of its own."""
    from . import settled
    from .specskill import SpecSkill
    for s in settled.owners(a.skills, text):
        if not isinstance(s, SpecSkill) or s.name == "own":
            continue
        start = State(s.interpret(re.split(r"[,.\n]", text)[0], f"req.{n}", State(), 0))
        got = parse(text, s, start, say)
        if got is None or not _begins(text, s, got) or not got.rules:
            continue
        head, rule = text[:got.start].rstrip(" ,.\n그리고"), text[got.start:].strip()
        _log.info("req.%d begins %s with a rule: %s", n, s.name, rule[:80])
        first = a._submit_one(head, n)
        a.n += 1
        return first + a._submit_one(rule, a.n)
    return None


def _set(a: "Agent", text: str, n: int, job: Any, state: State, got: Parsed, say: Any) -> List["Answer"]:
    from . import links, notes, settled
    skill, ref = job.skill, job.ref
    if got.refused:
        return notes.tell(a, text, n, "rules", " ".join(dict.fromkeys(got.refused)) + say(" 규칙은 저장하지 않았습니다.", " I kept no rule."), ref)
    for r in got.rules:
        label, source = skill.label(r.target), skill.label(r.source)
        if r.source in state.dependents([r.target]):
            other = _before(skill, state, r)
            hint = say(f" {i18n.josa(label, '을/를')} 쓰기 전에 나오는 {i18n.josa(other, '으로/로')} 정하면 됩니다: ‘{i18n.josa(other, '이/가')} {i18n.number(r.bounds[0][1])} {i18n.josa(OPS[r.bounds[0][0]][0] or '이상', '이면/면')} {label} {_amount(skill, r.target, r.value)} 적용해줘’.",
                       f" Use the {other}, which comes before it: “if the {other} is {i18n.number(r.bounds[0][1])} or more, set the {label} to {_amount(skill, r.target, r.value)}”.") if other else ""
            _log.info("req.%d gives a rule that would feed itself: %s on %s", n, r.target, r.source)
            return notes.tell(a, text, n, "rules", say(f"{i18n.josa(source, '은/는')} {i18n.josa(label, '이/가')} 바뀌면 함께 바뀌는 값이라, 그 값으로 {i18n.josa(label, '을/를')} 정하면 스스로를 계산에 쓰게 됩니다. 규칙은 저장하지 않았고 값은 그대로입니다.",
                                                       f"The {source} moves with the {label}, so a rule from one to the other would go in a circle. I kept no rule, and the values are unchanged.") + hint, ref)
        if links.live(state).get(r.target):
            return notes.tell(a, text, n, "rules", say(f"{i18n.josa(label, '은/는')} 다른 작업의 값을 따라가고 있어 규칙을 저장하지 않았습니다. 먼저 {label} 값을 직접 정해 주세요.",
                                                       f"The {label} follows other work, so I kept no rule. Set the {label} itself first."), ref)
        if state.get(r.target) is None or state.get(r.target).value is None or _value(state, r.source) is None:
            missing = source if _value(state, r.source) is None else label
            return notes.tell(a, text, n, "rules", say(f"{i18n.josa(missing, '이/가')} 아직 정해지지 않아 규칙을 저장하지 않았습니다. 먼저 {missing} 값을 알려 주세요.", f"The {missing} has no value yet, so I kept no rule. Tell me the {missing} first."), ref)
    held = live(state)
    claims: List[Claim] = []
    made: List[Rule] = []
    for k, r in enumerate(got.rules):
        old = next((x for x in held.get(r.target, []) if x.source == r.source and x.bounds == r.bounds), None)
        r = r._replace(id=old.id if old else _part(r.target, f"rule{n}" + (f"x{k}" if k else "")), request=f"req.{n}")
        made.append(r)
        terms = " and ".join(f"{op} {b}" for op, b in r.bounds)
        claims.append(Claim(r.id, CONSTRAINT, f"{json.dumps(r.value, ensure_ascii=False)} when {terms}", label=f"{skill.label(r.target)} " + say("규칙", "rule"), source_ref=r.source))
    for cid in dict.fromkeys(r.target for r in made):
        c = state.get(cid)
        if cid not in held:
            claims.append(Claim(_part(cid, "own"), c.type, c.value, label=f"{skill.label(cid)} " + say("원래 값", "own value"), source_ref=f"{c.from_}|{c.source_ref}"))
    trial = state.copy()
    for c in claims:
        trial.put(c.clone())
    wants = {cid: _wanted(skill, trial, cid, live(trial)[cid]) for cid in dict.fromkeys(r.target for r in made)}
    rows = ", ".join(shown(skill, r, say) for r in made)
    moved = [w for w in wants.values() if w is not None and not same_value(w.value, state.get(w.id).value)]
    _log.info("req.%d keeps %d rules of %s: %s", n, len(made), skill.name, [c.value for c in claims])
    if moved or ref != "main":
        a._notices.append(say(f"규칙을 기억했습니다: {rows}.", f"I'll follow the rule: {rows}."))
        both = [*moved, *claims]
        task = next((x for x in a.open_tasks() if x.branch == ref), None)
        if task is not None:
            return a._correct_open(task, both, text, n, {})
        return a._correct_main(settled.Reading(skill, both, []), text, n, bool(a.open_tasks()))

    def rewrite(main: State) -> None:
        for w in wants.values():
            if w is not None and main.get(w.id) is not None:
                main.get(w.id).depends_on = list(w.depends_on)

    now = ", ".join(dict.fromkeys(f"{skill.label(r.source)} {_amount(skill, r.source, _value(state, r.source))}" for r in made))
    kept = ", ".join(f"{skill.label(cid)} {_amount(skill, cid, state.get(cid).value)}" for cid in wants)
    return notes.keep(a, text, n, "rules", say(f"규칙을 기억했습니다: {rows}. 지금은 {i18n.josa(now, '이라/라')} {i18n.josa(kept, '은/는')} 그대로입니다.",
                                                f"I'll follow the rule: {rows}. It is {now} now, so the {kept} stays."), claims, rewrite=rewrite, snap=True)


def _before(skill: Any, state: State, r: Rule) -> str:
    """A result of the kind `r` looks at that does not move with the input it sets: the subtotal for the total."""
    moves = set(state.dependents([r.target]))
    built = set()
    todo = [r.source]
    while todo:
        c = state.get(todo.pop())
        for d in c.depends_on if c is not None else ():
            if d not in built:
                built.add(d)
                todo.append(d)
    return next((skill.label(cid) for cid in reversed(skill.order) if cid in built and cid not in moves and _value(state, cid) is not None and "rate" not in cid), "")


def _lift(a: "Agent", text: str, n: int, held: List[Tuple[Any, Rule]], say: Any) -> Optional[List["Answer"]]:
    from . import inquiry, limits, notes, settled
    t = text.lower()
    main = a.repo.read_state("main")
    if limits.kept(main) and not re.search(r"규칙|룰|\brules?\b", t) and notes.last(a).get("Keeps") != "rules" and notes.last(a).get("Inquiry") != "rules":
        return None   # "조건": a limit is one too, and nothing says a rule is meant
    numbers = {x for x in (n_.value for n_ in _tokens_of(t)) if x is not None}
    named = [(j, r) for j, r in held if r.target in {s.cid for s in inquiry._spoken(t, j.skill, j.state)} or numbers and numbers & {b for _, b in r.bounds}]
    gone = named or (held if len({r.request for _, r in held}) == 1 or _ALL.search(t) else [])
    if not gone and re.search(r"그|방금|\b(?:that|this|last)\b", t):
        newest = max((inquiry._num(r.request) for _, r in held))
        gone = [(j, r) for j, r in held if inquiry._num(r.request) == newest]
    if not gone:
        return notes.tell(a, text, n, "rules", say(f"어느 규칙을 없앨까요? {', '.join(shown(j.skill, r, say) for j, r in held)}.", f"Which rule? There is {'; '.join(shown(j.skill, r, say) for j, r in held)}."))
    job = gone[0][0]
    gone = [(j, r) for j, r in gone if j.skill.name == job.skill.name]
    skill, state = job.skill, job.state
    said = say(f"규칙을 없앴습니다: {', '.join(shown(skill, r, say) for _, r in gone)}.", f"I removed the rule: {', '.join(shown(skill, r, say) for _, r in gone)}.")
    ids = {r.id for _, r in gone}
    left = {cid: [r for r in rs if r.id not in ids] for cid, rs in live(state).items() if any(r.id in ids for r in rs)}
    back: List[Claim] = []
    for cid, rs in left.items():
        w = _wanted(skill, state, cid, rs) if rs else _own(skill, state, cid)
        if w is not None:
            back.append(w)
    if job.ref == "main" and all(same_value(w.value, state.get(w.id).value) for w in back):
        def rewrite(s: State) -> None:
            for w in back:
                s.get(w.id).depends_on = list(w.depends_on)
        return notes.keep(a, text, n, "rules", said, drop=[*ids, *(_part(cid, "own") for cid, rs in left.items() if not rs)], rewrite=rewrite, snap=True)
    a._notices.append(said)
    cut = [Claim(i, CONSTRAINT, "", label=state.get(i).label) for i in ids]
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, [*back, *cut], text, n, {})
    return a._correct_main(settled.Reading(skill, [*back, *cut], []), text, n, bool(a.open_tasks()))


def _tokens_of(t: str) -> Iterable[Any]:
    from .specskill import _tokens
    return _tokens(t)


def _own(skill: Any, state: State, cid: str) -> Optional[Claim]:
    own = state.get(_part(cid, "own"))
    return Claim(cid, skill._items[cid]["type"], own.value, "", CONFIRMED, [], skill.label(cid)) if own is not None else None


__all__ = ["Rule", "answer", "direct", "due", "ended", "governs", "heal", "input_of", "live", "parse", "turned", "why"]
