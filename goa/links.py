"""Values one piece of work takes from another: "지출 목록에 견적 합계를 추가해줘", "Set the quote price to the expenses total".

A link is one Constraint claim beside the input it feeds (`invoice.price.link`), whose `source_ref` is the id of the
result. The input then leans on that result through `depends_on` and is no copy: a correction of the other work computes
it again, and only what leans on it. Any `SpecSkill` finishes its own claims first and then those that lean on them
(`follow`), so why, what-if, limits, undo and merging need nothing of their own. A value said directly for a linked input
cuts the link in the same correction (`State.correct_all`), and an undo puts both back."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, log, quantity, rules, workunits
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, INVALID, IN_PROGRESS, Claim, State, link_id, same_value
from .patterns import later, lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("links")


_TIMES = lazy(r" × ([\d.]+)$")


def fed(cid: str) -> str:
    """The input a link claim feeds: `invoice.price.link@1` -> `invoice.price@1`; "" for any other claim."""
    head, at, n = cid.partition("@")
    return head[:-5] + at + n if head.endswith(".link") and "#" not in cid else ""


def beside(cid: str) -> str:
    """The input a claim that only says where its value comes from belongs to: a link, a rule, or the value a rule puts aside."""
    return fed(cid) or rules.input_of(cid)


def live(state: State) -> Dict[str, str]:
    """Input id -> the id of the result it takes its value from."""
    return {fed(c.id): c.source_ref for c in state if c.source_ref and c.type == CONSTRAINT and fed(c.id)}


def computed(state: State, c: Claim) -> bool:
    """Whether `c` got its value through a link that an earlier request made: nobody said that value."""
    link = state.get(link_id(c.id))
    rule = next((state.get(d) for d in c.depends_on if ".rule" in d), None)
    if rule is not None and rules.input_of(rule.id) == c.id:
        return rule.from_ != c.from_
    return link is not None and bool(link.source_ref) and link.from_ != c.from_


def times(state: State, cid: str) -> Any:
    """How many times its source a linked input is: 2 for a link that says "chairs unit price × 2"."""
    c = state.get(link_id(cid))
    m = _TIMES.search(str(c.value)) if c is not None else None
    return float(m.group(1)) if m else 1


def _taken(state: State, cid: str, value: Any) -> Any:
    by = times(state, cid)
    if by == 1:
        return value
    out = round(value * by, 4)
    return int(out) if out == int(out) else out


def transferred(skill: Any, state: State, cid: str, source_skill: Any, source_state: State, source: str, value: Any) -> Any:
    """A value in the input's storage unit, or None when its unit cannot be used."""
    if type(value) not in (int, float):
        return None
    got = workunits.convert(value, workunits.unit(source_skill, source_state, source), workunits.unit(skill, state, cid))
    return quantity.scalar(got) if got is not None else None


def within(a: "Agent", text: str, n: int, job: Any, to: str, source: str, by: Any) -> List["Answer"]:
    """"책상 단가는 항상 의자 단가의 두 배로": one input of a piece of work follows another one of it."""
    from . import inquiry, notes, settled
    say, skill, state = inquiry._Words(a.lang), job.skill, job.state
    label, name = (state.get(x).label if state.get(x) is not None and state.get(x).label else skill.label(x) for x in (to, source))
    ring = _ring(a, state, [to], source)
    if ring:
        return _refuse_ring(a, text, n, state, ring, say)
    link = Claim(link_id(to), CONSTRAINT, name + (f" × {i18n.number(by)}" if by != 1 else ""), "", CONFIRMED, [], label + say(" 출처", " source"), source_ref=source)
    value = transferred(skill, state, to, skill, state, source, state.get(source).value)
    if value is None:
        return notes.tell(a, text, n, "link", workunits.refusal(say.ko))
    trial = state.copy()
    trial.put(link)
    value = _taken(trial, to, value)
    why = skill._outside(to, value)
    if why:
        return notes.tell(a, text, n, "link", skill._why(to, i18n.number(value), *why))
    a._notices.append(say(f"{i18n.josa(label, '은/는')} 이제 {name}{'의 ' + i18n.number(by) + '배' if by != 1 else ''}{'를' if by != 1 else i18n.josa(name, '을/를')[len(name):]} 따라갑니다.",
                          f"The {label} now follows the {name}{' times ' + i18n.number(by) if by != 1 else ''}."))
    _log.info("req.%d links %s to %s x %s", n, to, source, by)
    return _commit(a, text, n, job, [Claim(to, skill._items[to]["type"], value, "", CONFIRMED, [source], label), link])


def _commit(a: "Agent", text: str, n: int, job: Any, claims: List[Claim]) -> List["Answer"]:
    """`claims` on the work of `job`: on the branch it runs on, or as a correction of what main holds."""
    from . import settled
    task = next((t for t in a.open_tasks() if t.branch == job.ref), None)
    if task is not None:
        return a._correct_open(task, claims, text, n, {})
    return a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))


def due(skill: Any, state: State) -> Tuple[List[Claim], List[Tuple[str, str]]]:
    """(the inputs of `skill` to take over again, [(input, why)] of those whose result is not there)."""
    out, off = [], []
    for cid, source in live(state).items():
        if cid not in skill._items:
            continue
        c, r = state.get(cid), state.get(source)
        if r is None or r.status != CONFIRMED or type(r.value) not in (int, float):
            off.append((cid, "gone"))
            continue
        owner = skill if source in skill._items or source in skill.work else _owner_of(source, skill.peers())
        value = transferred(skill, state, cid, owner, state, source, r.value)
        if value is None:
            off.append((cid, "unit"))
            continue
        value = _taken(state, cid, value)
        if skill._outside(cid, value):
            off.append((cid, "outside"))
        elif c is None or c.status != CONFIRMED or c.depends_on != [source] or not same_value(c.value, value):
            out.append(Claim(cid, skill._items[cid]["type"], value, "", CONFIRMED, [source], c.label if c is not None else skill.label(cid)))
    return out, off


def heal(skill: Any, state: State) -> None:
    """Mark the linked inputs of `skill` that no longer hold what their result says, and what is built on them."""
    rules.heal(skill, state)
    out, off = due(skill, state)
    for cid, why in off:
        if why == "unit":
            state.get(link_id(cid)).status = INVALID
    for c in out:
        state.get(link_id(c.id)).status = CONFIRMED
    stale = [cid for cid in [c.id for c in out] + [cid for cid, _ in off] if state.get(cid) is not None and state.get(cid).status == CONFIRMED]
    for cid in stale:
        state.get(cid).status = INVALID
    if stale:
        _log.debug("linked inputs to take over again: %s", stale)
        state.invalidate(stale)


def settle(state: State, skills: Sequence[Any]) -> None:
    """`heal` for every work there is: the result an input leans on may be gone with a correction of a third one."""
    if live(state) or any(".rule" in cid for cid in state.claims) or any(".rule" in d for c in state for d in c.depends_on):
        for s in skills:
            if hasattr(s, "_items"):
                heal(s, state)


# --- a source that still runs ------------------------------------------------------------------------------------------------
_TRIP = "trip.cost"     # the total of a trip, which only its plan can say (goa.trips)
trips = later("trips")


def awaited(skill: Any, state: State) -> List[Tuple[str, str]]:
    """(input, source) of every link of `skill` whose result `state` has not got yet."""
    return [(cid, source) for cid, source in live(state).items() if cid in getattr(skill, "_items", ())
            and (state.get(source) is None or state.get(source).status != CONFIRMED)]


def lent(skill: Any, state: State, others: Sequence[State], wait: Sequence[str] = ()) -> State:
    """`state` with the results its links wait for, as the work they come from has them now, and without the links whose
    work was stopped: to answer with, not to store. A trip that is still being planned
    (`wait`) has no total to lend."""
    want = [source for _, source in awaited(skill, state)]
    out = state
    for source in want:
        c = next((x.get(source) for x in others if x.get(source) is not None and x.get(source).status == CONFIRMED), None)
        if c is not None:
            out = state.copy() if out is state else out
            out.put(c.clone())
    for cid, source in awaited(skill, out):
        if source not in wait and all(x.get(source) is None for x in others):
            out = state.copy() if out is state else out
            _unlink(out, skill, cid)
    return out


def feed(a: "Agent", task: Any, state: State) -> Optional[List["Answer"]]:
    """What a request does that waits for results of other work; None when that is not what it waits for.

    The source is merged first, always, so two requests never wait for each other: a link that would go in a circle is
    refused when it is made. The result is then taken over from main, and what leans on it is computed on this branch.
    Nothing is kept in memory, so a restart goes on from the link claims alone. A source that was stopped is told, and the
    work is done without the link."""
    from . import inquiry
    want = awaited(task.skill, state)
    if not want:
        return None
    main, say = a.repo.read_state("main"), inquiry._Words(a.lang)
    planned = {s for _, s in want if s.startswith(_TRIP) and any(trips.source(a, t) == s for t in a.open_tasks())}
    for s in (s for _, s in want if s.startswith(_TRIP) and s not in planned):
        total = trips.total(a, main, s)
        if total is not None and main.get(s) is None:
            main = main.copy()
            main.put(total)
    running = {t.skill.name for t in a.open_tasks() if t is not task for cid in [s for _, s in want] if cid in t.skill.produces or cid in getattr(t.skill, "_items", ())}
    taken, off, bad_units, bad_range = [], [], [], []
    for cid, source in want:
        owner = _owner_of(source, a.skills)
        if source in planned or owner is not None and owner.name in running:
            continue
        r = main.get(source)
        if r is not None and r.status == CONFIRMED:
            value = transferred(task.skill, state, cid, owner, main, source, r.value)
            if value is None:
                bad_units.append(cid)
                continue
            why = task.skill._outside(cid, _taken(state, cid, value))
            if why:
                bad_range.append((cid, task.skill._why(cid, i18n.number(value), *why)))
                continue
            state.get(link_id(cid)).status = CONFIRMED
            currency = workunits.currency_id(source)
            todo = [source, currency] if main.get(currency) is not None else [source]
            while todo:   # with what it was worked out from, so the branch knows it as main does
                x = main.get(todo.pop())
                if x is not None and x.id not in taken and x.id not in task.skill.produces:
                    taken.append(x.id)
                    todo += x.depends_on
        elif r is None and state.get(link_id(cid)).from_ in task.requests:
            off.append((cid, str(state.get(link_id(cid)).value)))
    if not taken and not off and not bad_units and not bad_range:
        return [] if running or planned else None
    for x in taken:
        state.put(main.get(x).clone())
    dropped = [*(c for c, _ in [*off, *bad_range]), *bad_units]
    for cid in dropped:
        _unlink(state, task.skill, cid)
    a._notices.extend(why for _, why in bad_range)
    if bad_units:
        a._notices.append(workunits.refusal(say.ko))
    if off:
        names = i18n.join(list(dict.fromkeys(x for _, x in off)), i18n.template_lang(a.lang))
        a._notices.append(say(f"{i18n.josa(names, '을/를')} 구하던 작업이 멈춰서 연결하지 않고 마쳤습니다.", f"The work that was to give the {names} was stopped, so I finished without that link."))
    what = f"take over {', '.join(s for _, s in want if s in taken)}" if taken else f"drop the link of {', '.join(dropped)}"
    _log.info("%s: %s", task.branch, what)
    a.repo.commit_state(task.branch, state, f"{task.req}: {what}", {"Request": task.req, "Branch": task.branch, "Base": a.repo.short(task.base)})
    a._step(task.branch, f"{task.req}: {what}")
    task.skill = task.skill.on(state)
    a._progressed = True
    return []


def _owner_of(source: str, skills: Sequence[Any]) -> Any:
    """The skill whose input or result `source` is."""
    s = _owner(source, skills)
    if s is not None:
        return s
    head, at, n = source.partition("@")
    s = next((s for s in skills if head in getattr(s, "produces", ())), None)
    if s is not None and at:
        from . import earlier
        return earlier.renumbered(s, int(n))
    return s


def _unlink(state: State, skill: Any, cid: str) -> None:
    """Take a link out that never had a value: a list loses the item it was, an input has its own value again."""
    state.claims.pop(link_id(cid), None)
    c = state.get(cid)
    m = re.match(r"^(list\d+)\.a(\d+)$", cid)
    if m and c is not None and c.value is None:
        items = state.get(m.group(1) + ".items")
        kind, _, order = items.source_ref.partition(":")
        left = [(i, name) for i, name in zip(order.split(), str(items.value).split(", ")) if i != m.group(2)]
        items.value, items.source_ref = ", ".join(x for _, x in left), f"{kind}:{' '.join(i for i, _ in left)}"
        del state.claims[cid]
    elif c is not None and c.value is not None:
        c.status = CONFIRMED
    elif c is not None:
        del state.claims[cid]


def missing(skill: Any, state: State, cid: str, how: str) -> str:
    """Why the linked input `cid` has no value it can take."""
    link, r = state.get(link_id(cid)), state.get(live(state)[cid])
    if how == "unit":
        return workunits.refusal(skill.lang == "ko")
    if how == "outside":
        owner = skill if live(state)[cid] in skill._items or live(state)[cid] in skill.work else _owner_of(live(state)[cid], skill.peers())
        value = _taken(state, cid, transferred(skill, state, cid, owner, state, r.id, r.value))
        return skill._why(cid, i18n.number(value), *skill._outside(cid, value))
    label = skill.label(cid)
    if skill.lang == "ko":
        return f"{i18n.josa(label, '은/는')} {link.value}에서 가져오는데 그 값이 지금 없습니다."
    return f"The {label} is taken from the {link.value}, which has no value now."


def _owner(cid: str, skills: Sequence[Any]) -> Any:
    base, at, n = cid.partition("@")
    s = next((s for s in skills if base in getattr(s, "_items", ())), None)
    if s is not None and at:
        from . import earlier
        return earlier.renumbered(s, int(n))
    return s


def followers(skill: Any, state: State) -> List[Any]:
    """The skills whose inputs lean on a value of `skill`, directly or through another one, nearest first."""
    links = live(state)
    out: List[Any] = []
    todo = [skill]
    while todo and links:
        s = todo.pop(0)
        for cid, source in links.items():
            if source in s.work or source in getattr(s, "_items", ()):   # a trip has a total and no inputs of this kind
                t = _owner(cid, skill.peers())
                if t is not None and t.name != skill.name and all(t.name != x.name for x in out):
                    out.append(t)
                    todo.append(t)
    return out


def follow(skill: Any, state: State, req: str, at: int) -> Optional[List[Claim]]:
    """The next claim of the other work that leans on what `skill` has computed."""
    for s in followers(skill, state):
        s = s.on(state)
        got = s.own_step(state, req, at)
        if got:
            return got
    return None


def moved(state: State, ids: Sequence[str], n: int) -> None:
    """The results `ids` went to the shelf of request `n`: what leans on them goes on leaning on that piece."""
    from .earlier import shelf_id
    for c in list(state):
        if c.id.endswith(f"@{n}") and ".rule" in c.id and c.source_ref in ids:
            c.source_ref = shelf_id(c.source_ref, n)
        if fed(c.id) and c.source_ref in ids:
            old, c.source_ref = c.source_ref, shelf_id(c.source_ref, n)
            t = state.get(fed(c.id))
            if t is not None:
                t.depends_on = [c.source_ref if d == old else d for d in t.depends_on]


# --- what a message links -------------------------------------------------------------------------------------------------------
_PUT_KO = (lazy(r"^\W*(?P<to>[^\d,]{1,30}?)에(?:다가?)?\s+(?P<src>[^\d,]{2,40}?)(?:을|를|도|은|는)?\s*(?:항목으로\s*)?(?:추가|넣어|넣자|더해|포함|반영)[가-힣 ]*[.!]*$"),
           lazy(r"^\W*(?P<src>[^\d,]{2,40}?)(?:을|를|도|은|는)\s+(?P<to>[^\d,]{1,30}?)에(?:다가?)?\s*(?:항목으로\s*)?(?:추가|넣어|넣자|더해|포함|반영)[가-힣 ]*[.!]*$"))
_PUT_EN = (lazy(r"^\W*(?:please |can you )?(?:add|put|include|insert) (?:the )?(?P<src>[^\d,]{3,40}) (?:to|in|into|on) (?:the |my )?(?P<to>[^\d,]{3,30}?)(?: please)?\W*$", re.IGNORECASE),)
_SET_KO = (lazy(r"^\W*(?P<to>[^\d,]{2,40}?)(?:을|를|은|는|이|가)\s+(?P<src>[^\d,]{2,40}?)(?:으로|로|(?:과|와|이랑|랑) (?:똑?같게|같도록)|에(?:서)?)\s*(?:해|하자|바꿔|바꾸|변경|맞춰|맞추|설정|연결|써|사용|가져|정해|계산|연동|따라)[가-힣 ]*[.!]*$"),)
_SET_EN = (lazy(r"^\W*(?:please |can you )?(?:set|make|change|link|use|update|tie) (?:the )?(?P<to>[^\d,]{3,40}?) (?:to|equal to|the same as|as|from) (?:be )?(?:the )?(?:same as )?(?:the )?(?P<src>[^\d,]{3,40}?)(?: please)?\W*$", re.IGNORECASE),)


class _End(NamedTuple):
    job: Any
    cid: str


def _match(pats: Sequence[Any], text: str) -> List[Tuple[str, str]]:
    return [(m.group("to").strip().lower(), m.group("src").strip().lower()) for p in pats for m in [p.match(text.strip())] if m]


def _find(key: str, jobs: Sequence[Any], inputs: bool = False) -> List[_End]:
    """The numbers `key` names, the name of the work before it allowed; the ones of the work it calls by name first."""
    from . import dialog, inquiry, settled
    out = []
    for j in jobs:
        cid = dialog._value_named(key, j)
        if not cid and inputs:  # an input nobody gave a value yet
            said = [i["id"] for i in j.skill.inputs if i["parse"] == "number" and any(settled._at(x.lower(), key) for x in j.skill.names(i["id"]))]
            cid = said[0] if len(said) == 1 and j.skill.owns(key) else ""
        if cid and all(cid != e.cid for e in out):
            out.append(_End(j, cid))
    if len(out) > 1:
        called = [e for e in out if e.job.skill.owns(key) or settled.named(key, [e.job.skill], e.job.state)]
        out = called or out
    if len(out) > 1:  # an item that is a linked result itself goes by the same words
        first = [e for e in out if link_id(e.cid) not in e.job.state.claims]
        out = first or out
    return out


def _not_yet(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """A question for a result that waits for the total of a trip: what it waits for is said, and no part of it as the whole."""
    from . import i18n, inquiry, notes, settled
    t, say = text.lower(), inquiry._Words(a.lang)
    if settled.CHANGE.search(t) or not inquiry._asks(t):
        return None
    for j in a._jobs() if any(trips.source(a, x) for x in a.open_tasks()) else ():
        left = [(cid, s) for cid, s in awaited(j.skill, j.state) if s.startswith(_TRIP)]
        if not left:
            continue
        results = [cid for cid in j.skill.produces if j.state.get(cid) is None or j.state.get(cid).status != CONFIRMED]
        named = inquiry._TOTAL.search(t) or any(settled._at(x.lower(), t) for cid in results for x in [j.skill.label(cid)])
        if results and named and (j.skill.owns(t) or len(a._jobs()) == 1):
            what, of = j.skill.label(results[0]), j.skill.label(left[0][0])
            known = [f"{c.label or c.id} {i18n.number(c.value)}" for i in j.skill.inputs for c in [j.state.get(i["id"])] if c is not None and c.status == CONFIRMED and type(c.value) in (int, float)]
            return notes.tell(a, text, n, "link", say(f"{i18n.josa(what, '은/는')} {i18n.josa(of, '이/가')} 정해진 뒤에 계산합니다. 출장 일정은 아직 짜는 중입니다.", f"The {what} is worked out once the {of} is known; the trip is still being planned.")
                              + (say(f" 지금까지 정한 값은 {', '.join(known)}입니다.", f" Settled so far: {', '.join(known)}.") if known else ""), j.ref)
    return None


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    from . import inquiry, lists, settled
    waits = _not_yet(a, text, n) if len(text) <= 120 else None
    if waits is not None:
        return waits
    if len(text) > 120 or "=" in text or re.search(r"[?？]", text):
        return None
    puts, sets = _match([*_PUT_KO, *_PUT_EN], text), _match([*_SET_KO, *_SET_EN], text)
    if not puts and not sets:
        return None
    jobs = [j for j in a._jobs() if hasattr(j.skill, "_items")]
    say = inquiry._Words(a.lang)
    for to, key in puts:
        made = [j for j in jobs if isinstance(j.skill, lists.ListSkill) and j.skill.takes_amounts
                and (j.skill.owns(to) or settled.named(to, [j.skill], j.state) or re.fullmatch(r"(?:the |my )?(?:목록|리스트|list)", to))]
        if not made:
            continue
        job = max(made, key=lambda j: int(j.skill.name[4:]))
        hits = _find(key, jobs)
        if hits:
            return _several(a, text, n, key, hits, say) or _put(a, text, n, job, hits[0], key, say)
    for to, key in sets:
        ends, hits = _find(to, jobs, inputs=True), _find(key, jobs)
        ends = [e for e in ends if any(e.job.skill.name != h.job.skill.name for h in hits)]
        if ends and hits:
            hits = [h for h in hits if h.job.skill.name != ends[0].job.skill.name]
            return _several(a, text, n, to, ends, say) or _several(a, text, n, key, hits, say) or _set(a, text, n, ends[0], hits[0], say)
    return None


def _several(a: "Agent", text: str, n: int, key: str, ends: Sequence[_End], say: Any) -> Optional[List["Answer"]]:
    from . import notes
    if len(ends) < 2:
        return None
    titles = [e.job.skill.title_on("", e.job.state) for e in ends]
    return notes.tell(a, text, n, "which", say(f"‘{key}’에 맞는 값이 여러 작업에 있습니다: {', '.join(titles)}. 작업 이름을 함께 말씀해 주세요. 바꾼 것은 없습니다.",
                                               f"Several pieces of work have “{key}”: {i18n.join(titles, 'en')}. Name the work too. Nothing was changed."))


def _everything(a: "Agent") -> State:
    """Main and every open request in one state, to see what leans on what."""
    out = a.repo.read_state("main").copy()
    for j in a._jobs():
        if j.ref != "main":
            for c in j.state:
                if "#" not in c.id:
                    out.put(c)
    return out


def _name(end: _End) -> str:
    return f"{end.job.skill.kind_title} {end.job.state.get(end.cid).label or end.job.skill.label(end.cid)}"


def _ring(a: "Agent", state: State, start: Sequence[str], source: str) -> List[str]:
    """The ids on the way from `start` to `source`, when what `start` feeds leads back to it; else []."""
    before: Dict[str, str] = {}
    todo, seen = list(start), set(start)
    follows = live(state)
    while todo:
        cur = todo.pop(0)
        if cur == source:
            path = [cur]
            while path[0] in before:
                path.insert(0, before[path[0]])
            return path
        for c in state:
            if "#" not in c.id and (cur in c.depends_on or follows.get(c.id) == cur) and c.id not in seen:
                seen.add(c.id)
                before[c.id] = cur
                todo.append(c.id)
    return []


def _refuse_ring(a: "Agent", text: str, n: int, state: State, ring: Sequence[str], say: Any) -> List["Answer"]:
    from . import notes
    if len(set(ring)) < 2 or ring[0].partition(".")[0] == ring[-1].partition(".")[0] and len(ring) == 2:
        name = _called(a, state, ring[-1])
        return notes.tell(a, text, n, "link", say(f"{i18n.josa(name, '은/는')} 바로 그 작업에서 계산하는 값입니다. 다시 넣으면 스스로를 계산에 쓰며 돌고 돌게 되어 연결하지 않았습니다. 값은 그대로입니다.",
                                                  f"The {name} is worked out by that very work, so using it there would go in a circle. I linked nothing, and the values are unchanged."))
    names = [x for x in (_called(a, state, cid) for cid in ring) if x]
    path = " → ".join([*names[:1], *names[-1:]] if len(names) > 4 else names)
    _log.info("req.%d would link in a circle: %s", n, list(ring))
    return notes.tell(a, text, n, "link", say(f"이미 {path} 순서로 계산하고 있어서, 연결하면 서로가 서로를 계산에 쓰게 됩니다. 연결하지 않았고 값은 그대로입니다.",
                                              f"It already goes {path}, so linking them would go in a circle: each would need the other. I linked nothing, and the values are unchanged."))


def _called(a: "Agent", state: State, cid: str) -> str:
    s = _owner(cid, a.skills) or next((s for s in a.skills if cid in getattr(s, "work", ())), None)
    c = state.get(cid)
    return f"{s.kind_title} {c.label or s.label(cid)}" if s is not None and c is not None else ""


def _claims(a: "Agent", job: Any, end: _End, target: str, label: str, say: Any) -> List[Claim]:
    """The input that follows `end`, and its link. When the work `job` runs on does not hold that result yet, the input has
    no value until it is there (see `feed`)."""
    r = a.repo.read_state(job.ref).get(end.cid) if end.job.ref in ("main", job.ref) else None
    value = transferred(job.skill, job.state, target, end.job.skill, end.job.state, end.cid, r.value) if r is not None and r.status == CONFIRMED else None
    ready = value is not None
    if end.job.ref != "main":
        a._notices.append(say("그 작업의 결과가 나오면 넣어서 계산합니다.", "I'll put it in as soon as that work has its result."))
    return [Claim(target, ASSUMPTION, value, "", CONFIRMED, [end.cid], label) if ready else Claim(target, ASSUMPTION, None, "", IN_PROGRESS, [end.cid], label),
            Claim(link_id(target), CONSTRAINT, _name(end), "", CONFIRMED if ready else IN_PROGRESS, [], label + say(" 출처", " source"), source_ref=end.cid)]


def _set(a: "Agent", text: str, n: int, to: _End, end: _End, say: Any) -> List["Answer"]:
    from . import notes, settled
    skill, state = to.job.skill, to.job.state
    label = skill.label(to.cid)
    if to.cid not in skill._items:
        return notes.tell(a, text, n, "link", skill._why(to.cid, "", "computed", None))
    whole = _everything(a)
    ring = _ring(a, whole, [to.cid], end.cid)
    if ring:
        return _refuse_ring(a, text, n, whole, ring, say)
    value = transferred(skill, state, to.cid, end.job.skill, end.job.state, end.cid, end.job.state.get(end.cid).value)
    if value is None:
        return notes.tell(a, text, n, "link", workunits.refusal(say.ko))
    why = skill._outside(to.cid, value)
    if why:
        return notes.tell(a, text, n, "link", skill._why(to.cid, i18n.number(value), *why))
    if live(state).get(to.cid) == end.cid:
        return notes.tell(a, text, n, "link", say(f"{i18n.josa(label, '은/는')} 이미 {_name(end)}에서 가져온 값입니다: {i18n.number(state.get(to.cid).value)}.",
                                                  f"The {label} is taken from the {_name(end)} already: {i18n.number(state.get(to.cid).value)}."))
    item = skill._items[to.cid]
    first, link = _claims(a, to.job, end, to.cid, label, say)
    first.type = item["type"]
    if state.get(to.cid) is None:  # a value the work never had is one of its own now
        _log.debug("%s had no value before it was linked", to.cid)
    a._notices.append(say(f"{i18n.josa(label, '은/는')} 이제 {i18n.josa(_name(end), '을/를')} 따라갑니다.", f"The {label} now follows the {_name(end)}."))
    _log.info("req.%d links %s to %s", n, to.cid, end.cid)
    return _commit(a, text, n, to.job, [link] if first.value is None and state.get(to.cid) is not None else [first, link])


def _put(a: "Agent", text: str, n: int, job: Any, end: _End, key: str, say: Any) -> List["Answer"]:
    from . import listing, notes
    skill, state = job.skill, job.state
    whole = _everything(a)
    inside = [cid for cid in skill.work] if end.cid in skill.work or end.cid in skill._items else []
    ring = inside and [f"{skill.name}.total", end.cid] or _ring(a, whole, [f"{skill.name}.total"], end.cid)
    if ring:
        return _refuse_ring(a, text, n, whole, ring, say)
    first = listing.next_item(job)
    target = f"{skill.name}.a{first}"
    source = end.job.state.get(end.cid)
    if transferred(skill, state, target, end.job.skill, end.job.state, end.cid, source.value) is None:
        return notes.tell(a, text, n, "link", workunits.refusal(say.ko))
    held = {t for t, s in live(state).items() if s == end.cid and t.startswith(skill.name + ".") and any(t == f"{skill.name}.a{i}" for i, _ in skill.items)}
    if held:
        return notes.tell(a, text, n, "link", say(f"{i18n.josa(_name(end), '은/는')} 이미 {skill.kind_title}에 있습니다: {i18n.number(end.job.state.get(end.cid).value)}.", f"The {_name(end)} is in the {skill.kind_title} already."))
    name = " ".join((text.strip()[text.lower().find(key):][:len(key)] or key).replace(",", " ").split())[:30]
    if any(x.lower() == name.lower() for _, x in skill.items):
        return notes.tell(a, text, n, "link", say(f"‘{name}’ 항목이 이미 있어 추가하지 않았습니다.", f"There is an item “{name}” already, so I added nothing."))
    _log.info("req.%d puts %s in %s as item %d", n, end.cid, skill.name, first)
    a._notices.append(say(f"{i18n.josa(name, '은/는')} 이제 {i18n.josa(_name(end), '을/를')} 따라갑니다.", f"The item “{name}” now follows the {_name(end)}."))
    return listing._commit(a, text, n, job, [*skill.items, (first, name)], _claims(a, job, end, target, f"{name} {say('금액', 'amount')}", say))


__all__ = ["answer", "computed", "due", "fed", "follow", "followers", "heal", "live", "moved", "times", "within"]
