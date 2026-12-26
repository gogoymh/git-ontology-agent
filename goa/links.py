"""Values one piece of work takes from another: "지출 목록에 견적 합계를 추가해줘", "Set the quote price to the expenses total".

A link is one Constraint claim beside the input it feeds (`invoice.price.link`), whose `source_ref` is the id of the
result. The input then leans on that result through `depends_on` and is no copy: a correction of the other work computes
it again, and only what leans on it. Any `SpecSkill` finishes its own claims first and then those that lean on them
(`follow`), so why, what-if, limits, undo and merging need nothing of their own. A value said directly for a linked input
cuts the link in the same correction (`State.correct_all`), and an undo puts both back."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, log, rules
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, INVALID, Claim, State, link_id, same_value
from .patterns import lazy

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


def within(a: "Agent", text: str, n: int, job: Any, to: str, source: str, by: Any) -> List["Answer"]:
    """"책상 단가는 항상 의자 단가의 두 배로": one input of a piece of work follows another one of it."""
    from . import inquiry, notes, settled
    say, skill, state = inquiry._Words(a.lang), job.skill, job.state
    label, name = (state.get(x).label if state.get(x) is not None and state.get(x).label else skill.label(x) for x in (to, source))
    busy = _busy(a, text, n, [job], say)
    if busy is not None:
        return busy
    ring = _ring(a, state, [to], source)
    if ring:
        return _refuse_ring(a, text, n, state, ring, say)
    link = Claim(link_id(to), CONSTRAINT, name + (f" × {i18n.number(by)}" if by != 1 else ""), "", CONFIRMED, [], label + say(" 출처", " source"), source_ref=source)
    trial = state.copy()
    trial.put(link)
    value = _taken(trial, to, state.get(source).value)
    why = skill._outside(to, value)
    if why:
        return notes.tell(a, text, n, "link", skill._why(to, i18n.number(value), *why))
    a._notices.append(say(f"{i18n.josa(label, '은/는')} 이제 {name}{'의 ' + i18n.number(by) + '배' if by != 1 else ''}{'를' if by != 1 else i18n.josa(name, '을/를')[len(name):]} 따라갑니다.",
                          f"The {label} now follows the {name}{' times ' + i18n.number(by) if by != 1 else ''}."))
    _log.info("req.%d links %s to %s x %s", n, to, source, by)
    return a._correct_main(settled.Reading(skill, [Claim(to, skill._items[to]["type"], value, "", CONFIRMED, [source], label), link], []), text, n, bool(a.open_tasks()))


def due(skill: Any, state: State) -> Tuple[List[Claim], List[Tuple[str, str]]]:
    """(the inputs of `skill` to take over again, [(input, why)] of those whose result is not there)."""
    out, off = [], []
    for cid, source in live(state).items():
        if cid not in skill._items:
            continue
        c, r = state.get(cid), state.get(source)
        if r is None or r.status != CONFIRMED or type(r.value) not in (int, float):
            off.append((cid, "gone"))
        elif skill._outside(cid, _taken(state, cid, r.value)):
            off.append((cid, "outside"))
        elif c is None or c.status != CONFIRMED or c.depends_on != [source] or not same_value(c.value, _taken(state, cid, r.value)):
            out.append(Claim(cid, skill._items[cid]["type"], _taken(state, cid, r.value), "", CONFIRMED, [source], c.label if c is not None else skill.label(cid)))
    return out, off


def heal(skill: Any, state: State) -> None:
    """Mark the linked inputs of `skill` that no longer hold what their result says, and what is built on them."""
    rules.heal(skill, state)
    out, off = due(skill, state)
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


def missing(skill: Any, state: State, cid: str, how: str) -> str:
    """Why the linked input `cid` has no value it can take."""
    link, r = state.get(link_id(cid)), state.get(live(state)[cid])
    if how == "outside":
        return skill._why(cid, i18n.number(r.value), *skill._outside(cid, r.value))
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
_PUT_EN = (lazy(r"^\W*(?:please |can you )?(?:add|put|include|insert) (?:the )?(?P<src>[^\d,]{3,40}?) (?:to|in|into|on) (?:the |my )?(?P<to>[^\d,]{3,30}?)(?: please)?\W*$", re.IGNORECASE),)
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


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    from . import inquiry, lists, settled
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


def _busy(a: "Agent", text: str, n: int, ends: Sequence[Any], say: Any) -> Optional[List["Answer"]]:
    from . import notes
    if all(j.ref == "main" for j in ends):
        return None
    return notes.tell(a, text, n, "link", say("아직 끝나지 않은 작업이라 연결하지 않았습니다. 결과가 나온 뒤 다시 말씀해 주세요.", "That work is still open, so I linked nothing. Ask again once its result is in."))


def _name(end: _End) -> str:
    return f"{end.job.skill.kind_title} {end.job.state.get(end.cid).label or end.job.skill.label(end.cid)}"


def _ring(a: "Agent", state: State, start: Sequence[str], source: str) -> List[str]:
    """The ids on the way from `start` to `source`, when what `start` feeds leads back to it; else []."""
    before: Dict[str, str] = {}
    todo, seen = list(start), set(start)
    while todo:
        cur = todo.pop(0)
        if cur == source:
            path = [cur]
            while path[0] in before:
                path.insert(0, before[path[0]])
            return path
        for c in state:
            if "#" not in c.id and cur in c.depends_on and c.id not in seen:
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


def _claims(end: _End, target: str, label: str, say: Any) -> List[Claim]:
    r = end.job.state.get(end.cid)
    return [Claim(target, ASSUMPTION, r.value, "", CONFIRMED, [end.cid], label),
            Claim(link_id(target), CONSTRAINT, _name(end), "", CONFIRMED, [], label + say(" 출처", " source"), source_ref=end.cid)]


def _set(a: "Agent", text: str, n: int, to: _End, end: _End, say: Any) -> List["Answer"]:
    from . import notes, settled
    skill, state = to.job.skill, to.job.state
    busy = _busy(a, text, n, [to.job, end.job], say)
    if busy is not None:
        return busy
    label = skill.label(to.cid)
    if to.cid not in skill._items:
        return notes.tell(a, text, n, "link", skill._why(to.cid, "", "computed", None))
    if live(state).get(to.cid) == end.cid:
        return notes.tell(a, text, n, "link", say(f"{i18n.josa(label, '은/는')} 이미 {_name(end)}에서 가져온 값입니다: {i18n.number(state.get(to.cid).value)}.",
                                                  f"The {label} is taken from the {_name(end)} already: {i18n.number(state.get(to.cid).value)}."))
    ring = _ring(a, state, [to.cid], end.cid)
    if ring:
        return _refuse_ring(a, text, n, state, ring, say)
    value = end.job.state.get(end.cid).value
    why = skill._outside(to.cid, value)
    if why:
        return notes.tell(a, text, n, "link", skill._why(to.cid, i18n.number(value), *why))
    item = skill._items[to.cid]
    first, link = _claims(end, to.cid, label, say)
    first.type = item["type"]
    if state.get(to.cid) is None:  # a value the work never had is one of its own now
        _log.debug("%s had no value before it was linked", to.cid)
    a._notices.append(say(f"{i18n.josa(label, '은/는')} 이제 {i18n.josa(_name(end), '을/를')} 따라갑니다.", f"The {label} now follows the {_name(end)}."))
    _log.info("req.%d links %s to %s", n, to.cid, end.cid)
    return a._correct_main(settled.Reading(skill, [first, link], []), text, n, bool(a.open_tasks()))


def _put(a: "Agent", text: str, n: int, job: Any, end: _End, key: str, say: Any) -> List["Answer"]:
    from . import listing, notes
    skill, state = job.skill, job.state
    busy = _busy(a, text, n, [job, end.job], say)
    if busy is not None:
        return busy
    inside = [cid for cid in skill.work] if end.cid in skill.work or end.cid in skill._items else []
    ring = inside and [f"{skill.name}.total", end.cid] or _ring(a, state, [f"{skill.name}.total"], end.cid)
    if ring:
        return _refuse_ring(a, text, n, state, ring, say)
    held = {t for t, s in live(state).items() if s == end.cid and t.startswith(skill.name + ".") and any(t == f"{skill.name}.a{i}" for i, _ in skill.items)}
    if held:
        return notes.tell(a, text, n, "link", say(f"{i18n.josa(_name(end), '은/는')} 이미 {skill.kind_title}에 있습니다: {i18n.number(end.job.state.get(end.cid).value)}.", f"The {_name(end)} is in the {skill.kind_title} already."))
    name = " ".join((text.strip()[text.lower().find(key):][:len(key)] or key).replace(",", " ").split())[:30]
    if any(x.lower() == name.lower() for _, x in skill.items):
        return notes.tell(a, text, n, "link", say(f"‘{name}’ 항목이 이미 있어 추가하지 않았습니다.", f"There is an item “{name}” already, so I added nothing."))
    first = listing.next_item(job)
    _log.info("req.%d puts %s in %s as item %d", n, end.cid, skill.name, first)
    a._notices.append(say(f"{i18n.josa(name, '은/는')} 이제 {i18n.josa(_name(end), '을/를')} 따라갑니다.", f"The item “{name}” now follows the {_name(end)}."))
    return listing._commit(a, text, n, job, [*skill.items, (first, name)], _claims(end, f"{skill.name}.a{first}", f"{name} {say('금액', 'amount')}", say))


__all__ = ["answer", "computed", "due", "fed", "follow", "followers", "heal", "live", "moved", "times", "within"]
