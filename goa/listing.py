"""What a message does with a list (see goa.lists): begin one, put an item in or take one out, or ask about its items.

Values of the items are corrected like the inputs of any work; only what changes the list itself is here."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, List, Optional, Sequence, Tuple

from . import i18n, inquiry, listask, listkinds, listmore, lists, log, notes, numerals, settled, stages, unplaced
from .patterns import later, lazy
from .intake import Message, whole
from .ontology import CONFIRMED, CONSTRAINT, INVALID, Claim
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("listing")
comparing, listfollow, moves, priced, schedule, terms, unnamed = map(later, ("comparing", "listfollow", "moves", "priced", "schedule", "terms", "unnamed"))

_ADD = lazy(r"추가|하나 ?더|넣어|더해|포함해|끼워|\b(?:add|include|insert|append)\b")
_REMOVE = lazy(r"(?:해지|구독 ?취소|끊)(?:했|하|었|을|해)|\b(?:cancel(?:l?ed)?|unsubscribed?)\b|(?:빼|제외|삭제|지워|없애|제거|취소)(?:해|하고)?\s?(?:줘|주세요|버려|자|고|$)|\b(?:remove|delete|drop|take (?:out|off)|exclude|without)\b")
_ASK_ALL = lazy(r"목록|항목(?:들)?(?:은|이|을)?\s*(?:뭐|무엇|보여|알려|전부|모두)|\b(?:list|show)\b.*\b(?:items?|stages?|list)\b|\bwhat(?:'s| is) on the list\b")
_MOST = lazy(r"(?:제일|가장|최고로?)\s*(?P<ko>크|큰|비싼|비싸|많|작|작은|싼|적|긴|길|짧)|\b(?P<en>biggest|largest|highest|most expensive|costliest|longest|smallest|cheapest|lowest|shortest)\b")
_WHEN = lazy(r"언제|며칠|몇 ?일|날짜|\bwhen\b|\bwhat (?:day|date)\b")
_ENDS = lazy(r"끝|완료|종료|마감|마무리|\b(?:end|ends|finish|finishes|finished|done|complete|over)\b")
_BEGINS = lazy(r"시작|착수|\b(?:start|starts|begin|begins)\b")
_AFTER = lazy(r"^\W*(?P<name>.{1,40}?)\s*(?P<at>다음에?|뒤에?|후에?|앞에?|전에?|이전에?)\s+(?P<rest>.*)$")
_AFTER_EN = lazy(r"^(?P<rest>.*?)\s+(?P<at>after|before)\s+(?:the )?(?P<name>[a-z][a-z -]*?)\W*$", re.IGNORECASE)
_EACH = lazy(r"^\W*(?:(?:한|하나|1)?\s?(?:개|대|명|장|권)?당|각각|각자|하나에|한 ?개에|씩|단가|each|per (?:unit|item|one)|unit price|apiece)")
_ALL = lazy(r"^\W*(?:모두|전부|다 ?합|합쳐|합해|합계|총|통틀어|(?:the )?total|all together|altogether|in total|together|for all)")


_QUOTED = lazy(r"견적|청구서|인보이스|\b(?:quot|invoice|estimate)", re.IGNORECASE)


def begins(text: str, skills: Sequence[Any]) -> bool:
    """Whether `text` begins a list: it is read whole then, never cut into several requests."""
    known = _known(text, skills)
    return _read(text, known) is not None or _QUOTED.search(text) is not None and bool(priced.bare(text, known))


def _read(text: str, known: Sequence[str]) -> Any:
    """The list `text` is, with its own heading or the one goa.unnamed finds for it."""
    return lists.read(text, known) or (unnamed.read(text) if not known and len(text) <= unnamed.MAX_CHARS else None)


def _unnamed(a: "Agent", text: str) -> Any:
    """A list with no heading, unless its amounts are values of the work there is."""
    r = unnamed.read(text)
    return None if r is not None and any(j.skill.interpret(text, "probe", j.state, 0) for j in a._jobs()) else r


def _known(text: str, skills: Sequence[Any]) -> List[str]:
    """The words the specs that own `text` have for their inputs."""
    own = [s for s in settled.owners(skills, text) if isinstance(s, SpecSkill) and not isinstance(s, lists.ListSkill)]
    return [w for s in own for i in s.inputs for w in [*i.get("keywords", ()), *s.names(i["id"])]]


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    got = _settled(a, text, n)
    if got is not None:
        return got
    known = _known(text, a.skills)
    if _QUOTED.search(text):
        got = _priced(a, text, text, n, known)
        if got is not None:
            return got
    r = lists.read(text, known) or (_unnamed(a, text) if (not known or len(_EACH_MONTH.findall(text)) > 1) and len(text) <= unnamed.MAX_CHARS else None)
    if r is not None:
        return _begin(a, r, text, text, n)
    jobs = [j for j in a._jobs() if isinstance(j.skill, lists.ListSkill)]
    if not jobs or len(text) > 400:
        return None
    t = text.lower()
    got = _rename(a, text, n, jobs)
    if got is not None:
        return got
    got = comparing.answer(a, t, text, n, [j for j in _about(t, jobs) if j.skill.kind == listkinds.COMPARE]) if any(j.skill.kind == listkinds.COMPARE for j in jobs) else None
    if got is not None:
        return got
    got = terms.answer(a, text, n, _about(t, jobs))
    if got is not None:
        return got
    got = moves.answer(a, text, n, _about(t, jobs))   # before anything reads a number in it as a new value
    if got is not None:
        return got
    got = None if _others(a, t, text, jobs) else listfollow.answer(a, t, text, n, _about(t, jobs))
    if got is not None:
        return got
    got = listmore.answer(a, t, text, n, _about(t, jobs))
    if got is not None:
        return got
    if not _others(a, t, text, jobs):
        got = schedule.answer(a, text, n, _about(t, jobs))
        if got is not None:
            return got
        about, change = _about(t, jobs), inquiry._asks(t) and not re.search(r"해\s?줘|해 ?주세요|해라", t)
        got = (listask.answer(a, t, text, n, about) if not inquiry.supposes(t) or not re.search(r"\d", t) else None) or (
            None if change else listask.categorize(a, t, text, n, about) or listask.every(a, t, text, n, about) or listask.moved(a, t, text, n, about))
        if got is not None:
            return got
    return _ask(a, t, text, n, jobs) or _change(a, t, text, n, jobs)


_EACH_MONTH = lazy(r"(?<!\d)\d{1,2}월\s+[₩$]?\d")   # amounts month by month are a table, whatever work their name belongs to
_RENAME = lazy(r"^\W*(?P<old>.{1,40}?)(?:을|를|의|은|는)?\s+(?:이름을\s+)?(?P<new>[^\s].{0,29}?)(?:으로|로|이라고|라고)\s*(?:항목 ?)?(?:이름|명칭)?(?:을|를|만)?\s*(?:바꿔|변경해|고쳐|수정해|불러|해)\s?(?:줘|주세요|줄래)?\W*$")
_RENAME_EN = lazy(r"^\W*(?:please )?(?:rename (?:the )?(?P<old>.{1,40}?) (?:to|as)|change the name of (?:the )?(?P<old2>.{1,40}?) to|call (?:the )?(?P<old3>[a-z ]{1,40}?)) (?P<new>[a-z][a-z -]{0,29}?)\W*$", re.IGNORECASE)


_SWAPPED = lazy(r"^\W*(?P<old>[^\s,].{0,30}?)(?:을|를)\s+(?P<new>[^\s\d,][^\d,]{0,20}?)(?:으로|로)\s*(?:바꾸|변경하|교체하|대체하)고\W+(?P<rest>.*\d.*)$")
_SWAPPED_EN = lazy(r"^\W*(?:please )?(?:change|replace|swap) (?:the )?(?P<old>[a-z][a-z -]{0,30}?) (?:to|with|for|into) (?:the )?(?P<new>[a-z][a-z -]{0,20}?),? and (?:change |set |make )?(?:the |its |their )?(?P<rest>.*\d.*)$", re.IGNORECASE)


def swapped(text: str, jobs: Sequence["inquiry.Job"]) -> List[str]:
    """"의자를 스툴로 바꾸고 단가는 5만원으로" as a new name and a change of the item by that name; [] for anything else."""
    m = _SWAPPED.match(text) or _SWAPPED_EN.match(text) if len(text) < 160 and not re.search(r"[?？]", text) else None
    if not m:
        return []
    old, new, rest = m.group("old").strip(), m.group("new").strip(), m.group("rest").strip()
    names = [x.lower() for j in jobs if isinstance(j.skill, lists.ListSkill) for _, x in j.skill.items]
    was = next((x for x in names if old.lower() in (x, lists._singular(x))), "")
    if not was or new.lower() in names or any(x in rest.lower() for x in names):
        return []
    if text.isascii():
        return [f"rename {was} to {new}", f"change the {new} {rest}"]
    rest = re.sub(r"(?:으로|로)\W*$", lambda x: x.group().rstrip(" .!~") + " 바꿔줘", rest)
    return [f"{was} 이름을 {new}{i18n.josa(new, '으로/로')[len(new):]} 바꿔줘", f"{new} {rest}"]


def _rename(a: "Agent", text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """"점심을 저녁으로 이름 바꿔줘": the item keeps its number and its values."""
    if not re.search(r"이름|명칭|라고|\b(?:rename|name|call)\b", text.lower()) or re.search(r"[?？]", text):
        return None
    m = _RENAME.match(text) or _RENAME_EN.match(text)
    if not m:
        return None
    g = m.groupdict()
    old, new = (g["old"] or g.get("old2") or g.get("old3") or "").strip(), re.sub(r"\s*이름$", "", g["new"].strip())
    old = re.sub(r"\s*(?:항목|이름|의 이름)$", "", old)
    hits = [(j, i, x) for j in _about(old.lower(), jobs) for i, x in j.skill.items if x.lower() == old.lower()]
    if not hits:
        return None
    return rename(a, text, n, hits[0][0], hits[0][1], new)


def rename(a: "Agent", text: str, n: int, job: "inquiry.Job", i: int, new: str) -> List["Answer"]:
    """Call item `i` of the list `new`: its number and values stay, and what is told with the name of an item is told anew."""
    say, skill = inquiry._Words(a.lang), job.skill
    was = dict(skill.items)[i]
    if any(x.lower() == new.lower() for _, x in skill.items) or "," in new:
        return notes.tell(a, text, n, "list", say(f"‘{new}’ 항목이 이미 있어 이름을 바꾸지 않았습니다.", f"There is an item “{new}” already, so I renamed nothing."))
    head, items = job.state.get(skill.name + ".items"), [(k, new if k == i else x) for k, x in skill.items]
    own = re.compile(re.escape(skill.name) + rf"\.[a-z]+{i}(?:x\d+)?(?:\.link|\.own|\.rule\d+(?:x\d+)?)?")
    label = lambda c: new + c.label[len(was):] if own.fullmatch(c.id) and c.label.startswith(was) else c.label  # noqa: E731
    _log.info("req.%d renames item %d of %s", n, i, skill.name)
    if skill.kind == listkinds.LEDGER and listkinds.income(was) != listkinds.income(new) or skill.kind == lists.SPENT and lists.refund(was) != lists.refund(new):
        kept = [job.state.get(f"{skill.name}.a{i}")]   # money that came in and not out: the sums change with the name
        return _commit(a, text, n, job, items, [Claim(c.id, c.type, c.value, label=label(c)) for c in kept if c is not None])

    def rewrite(state: Any) -> None:
        for c in state:
            c.label = label(c)
        told_anew(state, skill)
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    said = say(f"‘{was}’ 이름을 ‘{new}’{i18n.josa(new, '으로/로')[len(new):]} 바꿨습니다. 값은 그대로입니다.", f"I renamed “{was}” to “{new}”. Its values are the same.")
    renamed = [Claim(head.id, CONSTRAINT, ", ".join(x for _, x in items), label=head.label, source_ref=head.source_ref)]
    if task is not None:
        return notes.on_branch(a, task, text, n, "name", said, renamed, rewrite)
    return notes.keep(a, text, n, "name", said, renamed, rewrite=rewrite, snap=True)


def told_anew(state: Any, skill: lists.ListSkill) -> None:
    """The results of a list that are words ("영희 90, 철수 80") again, with the names it has now; no number is computed again."""
    now = lists.ListSkill(state, skill.name, skill.lang, skill.more)
    texts = [cid for cid in now.produces if state.get(cid) is not None and state.get(cid).status == CONFIRMED and isinstance(state.get(cid).value, str)]
    trial = state.copy()
    for cid in texts:
        trial.get(cid).status = INVALID
    done = inquiry._finish(now, trial)
    for cid in texts:
        if done.get(cid) is not None and done.get(cid).status == CONFIRMED:
            state.get(cid).value = done.get(cid).value


def _others(a: "Agent", t: str, text: str, jobs: Sequence["inquiry.Job"]) -> bool:
    """Whether `t` calls other work by name and none of the lists: "견적 평균은?" beside a list of expenses."""
    if any(j.skill.owns(t) or any(settled._at(x.lower(), t) for _, x in j.skill.items) for j in jobs):
        return False
    return any(j.skill.owns(t) for j in a._jobs() if not isinstance(j.skill, lists.ListSkill)) or bool(settled.owners(a.skills, text))


def _begin(a: "Agent", r: lists.Read, source: str, text: str, n: int) -> List["Answer"]:
    """Open the list as a request of its own, or ask for what it cannot be computed without."""
    say = inquiry._Words(a.lang)
    if len(r.items) > lists.MAX_ITEMS:
        return notes.tell(a, text, n, "list", say(f"한 목록에는 항목을 {lists.MAX_ITEMS}개까지 넣을 수 있는데 {len(r.items)}개라서 만들지 않았습니다. 나눠서 보내 주세요.",
                                                  f"A list takes {lists.MAX_ITEMS} items at most and this has {len(r.items)}, so I made none. Please send it in parts."))
    unclear = [x for x in r.items if x.unclear]
    if unclear:
        x = unclear[0]
        shown = i18n.number(x.u)
        return notes.tell(a, text, n, "list", say(f"‘{x.unclear}’에서 {shown}은 하나당 값인가요, 모두 합친 값인가요? ‘개당’ 또는 ‘모두 합쳐서’로 답해 주세요.",
                                                  f"In “{x.unclear}”, is {shown} for each one or for all of them? Reply “each” or “in total”."), Unclear=json.dumps(["each", source]))
    abroad = _currencies(source) if r.kind != lists.PLAN else []
    if abroad:
        _log.info("req.%d mixes won with %s: the rate is asked for", n, abroad)
        if len(abroad) > 1:
            return notes.tell(a, text, n, "list", say(f"{', '.join(abroad)} 금액이 섞여 있어 더하지 않았습니다. 원으로 바꾼 금액으로 다시 보내 주세요.",
                                                      "The amounts are in several currencies, so I added nothing up. Please send them all in won."))
        name = say(abroad[0], {"달러": "dollar", "유로": "euro", "엔": "yen", "위안": "yuan", "파운드": "pound"}[abroad[0]])
        return notes.tell(a, text, n, "list", say(f"원과 {name} 금액이 섞여 있어 아직 더하지 않았습니다. 1{name}에 몇 원으로 계산할까요? ‘1400원’처럼 답해 주세요.",
                                                  f"The amounts are in won and {name}s, so I added nothing up yet. How many won is one {name}? Reply like “1400 won”."), Unclear=json.dumps(["rate", source]))
    if r.kind == lists.PLAN and not r.options.get("start") and not r.options.get("finish"):
        names = ", ".join(f"{x.name} {x.d}" + ("일" if say.ko else " days") for x in r.items)
        return notes.tell(a, text, n, "list", say(f"언제 시작하나요? 시작일을 알려 주시면 일정을 짜겠습니다: {names}.", f"When does it start? Tell me the start date and I'll lay out the schedule: {names}."), Unclear=json.dumps(["start", source]))
    name, state = f"list{n}", a.repo.read_state("main")
    claims = lists.claims_for(r, name, f"req.{n}", a.lang)
    for c in claims:
        state.put(c.clone())
    a._relink([state])
    skill = next((s for s in a.skills if s.name == name), None)
    if skill is None:
        raise RuntimeError(f"{name} could not be read back")
    if r.unread:
        a._notices.append(say(f"읽지 못해 넣지 않은 부분이 있습니다: {', '.join(r.unread[:3])}.", f"I could not read this part, so it is not in: {', '.join(r.unread[:3])}."))
    if r.kind == lists.PLAN and r.options.get("start") and r.options.get("finish"):
        a._notices.append(schedule.margin(skill, state, r.options["finish"], say))
    if r.kind == lists.TABLE:
        a._notices.append("\n" + _grid(skill, state, say))
    _log.info("req.%d begins a %s of %d items", n, r.kind, len(r.items))
    return a._start(text, n, bool(a.open_tasks()), skill, claims)[1]


def _currencies(source: str) -> List[str]:
    """The other currencies in a list that has amounts in won, or in none, beside them."""
    if unplaced.rate_in(source)[0]:
        return []
    _, body = lists._body(source)
    parts = [p for p in lists._PART.split(body) if p and re.search(r"\d", p)]
    found = [unplaced._ABROAD.search(p) for p in parts]
    names = list(dict.fromkeys(unplaced.currency(m.group("s") or m.group("c")) for m in found if m))
    return names if names and (len(names) > 1 or not all(found)) else []


def _grid(skill: lists.ListSkill, state: Any, say: "inquiry._Words") -> str:
    from . import tables
    rows = []
    for i, name in skill.items:
        q, u, x = (state.get(f"{skill.name}.{f}{i}") for f in "qua")
        cost = x.value if x is not None else q.value * u.value
        rows.append([name, tables._exact(q.value) if q else "", tables._exact(u.value) if u else "", tables._exact(cost)])
    return tables._grid(say(("항목", "수량", "단가", "금액"), ("Item", "Quantity", "Unit price", "Amount")), rows, (False, True, True, True))


def _priced(a: "Agent", source: str, text: str, n: int, known: Sequence[str]) -> Optional[List["Answer"]]:
    """The question for the prices the quote `source` leaves out; None when it leaves out none."""
    missing = priced.bare(source, known)
    if not missing:
        return None
    _log.info("req.%d quotes %d items without a price: nothing computed", n, len(missing))
    return notes.tell(a, text, n, "list", priced.ask(missing, inquiry._Words(a.lang).ko), Unclear=json.dumps(["price", source]))


def _with_more(a: "Agent", source: str, rest: str) -> str:
    """`source` with the items and rates a reply adds to its answer ("개당이야. 그리고 책상 2개 개당 30만원 추가해줘")."""
    items, unread = priced.more(rest)
    if unread:
        a._notices.append(inquiry._Words(a.lang)(f"답에 함께 적은 이 부분은 넣지 않았습니다: {', '.join(unread[:3])}.", f"I left out this part of your reply: {', '.join(unread[:3])}."))
    return ", ".join([source.rstrip(" .,"), *items])


def _settled(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """The reply to what `_begin` asked: read the message it was asked about with it."""
    if len(text) > 300:
        return None
    try:
        need, source = json.loads(notes.last(a).get("Unclear", "null") or "null") or ("", "")
    except (ValueError, TypeError):
        return None
    if not source or len(text) > 80 and need not in ("each", "price"):
        return None
    t, known = text.lower(), _known(source, a.skills)
    left = Message(source, f"{source} ({whole(text)})", getattr(text, "redacted", False))
    if need == "start":
        day = lists._ISO.search(lists.dates(text))
        r = lists.read(f"{source}, 시작일 {day.group()}", known) if day else None
        if r is not None and lists._WEEKDAYS.search(text):
            r.options["basis"] = "weekdays"
    elif need == "rate":
        m = re.search(r"(?<![\d.,])(\d[\d,]{0,12}(?:\.\d{1,6})?)\s?(?:원|won\b|krw\b)", numerals.digits(t)) or re.fullmatch(r"\W*(\d[\d,]{0,12}(?:\.\d{1,6})?)\W*", t)
        if not m:
            return None
        source, said = unplaced._in_won(f"{source}, 환율 {m.group(1)}원", re.search(r"[가-힣]", source) is not None)
        a._notices += said
        r = lists.read(source, known)
    elif need == "price":
        if re.search(r"몰라|모르|나중에|미정|아직|\b(?:don['’]?t know|not sure|later|not yet)\b", t) and not re.search(r"\d", t):
            return _priced(a, source, text, n, known)
        with_, rest = priced.filled(source, text, priced.bare(source, known)) if not inquiry._asks(t) else (source, "")
        if with_ == source:
            return None
        source = _with_more(a, with_, rest)
        return _priced(a, source, left, n, known) or _read_begin(a, source, left, n, known)
    else:
        m = _EACH.search(t) or _ALL.search(t)
        each = ("each" if _EACH.search(t) else "all") if m else ""
        rest = re.sub(r"^[^\s,.]*", "", text[m.end():]) if m else ""   # "개당이야"
        if each and re.search(r"\d", rest):
            source = _with_more(a, source, rest)
        r = lists.read(source, known, each) if each else None
    return _begin(a, r, source, left, n) if r is not None else None


def _read_begin(a: "Agent", source: str, left: str, n: int, known: Sequence[str]) -> Optional[List["Answer"]]:
    r = lists.read(source, known, "each")
    return _begin(a, r, source, left, n) if r is not None else None


# --- questions -------------------------------------------------------------------------------------------------------------------
def _ask(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    if inquiry.supposes(t) or settled.CHANGE.search(t) or inquiry._WHY.search(t):
        return None
    say = inquiry._Words(a.lang)
    m = _MOST.search(t)
    for job in _about(t, jobs):
        skill, state = job.skill, inquiry.done(job)
        rows = skill.amounts(state)
        if m and rows and re.search(r"항목|뭐|무엇|어떤|어느|누가|누구|\b(?:item|what|which|who|stage|expense)\b", t):
            small = (m.group("ko") or "").startswith(("작", "싼", "적", "짧")) or (m.group("en") or "") in ("smallest", "cheapest", "lowest", "shortest")
            best = (min if small else max)(x[2] for x in rows)
            names = ", ".join(x[1] for x in rows if x[2] == best)
            unit = say("일", " days") if skill.kind == lists.PLAN else ""
            return notes.tell(a, text, n, "list", say(f"가장 {'작은' if small else '큰'} 항목은 {names}이고 {i18n.number(best)}{unit}입니다.", f"The {'smallest' if small else 'largest'} is {names}: {i18n.number(best)}{unit}."), job.ref)
        if skill.kind == lists.PLAN and _WHEN.search(t) and (_ENDS.search(t) or _BEGINS.search(t)):
            name = next(((i, x) for i, x in sorted(skill.items, key=lambda y: -len(y[1])) if settled._at(x.lower(), t)), None)
            field = "e" if _ENDS.search(t) else "b"
            cid = f"{skill.name}.{field}{name[0]}" if name else f"{skill.name}.end" if field == "e" else f"{skill.name}.b{skill.items[0][0]}"
            c = state.get(cid)
            if c is not None and c.value:
                what = name[1] if name else say("전체 일정", "the schedule")
                off = ", ".join(stages.holidays(stages.held(state, skill.name + ".rest")))
                verb = say("끝납니다" if field == "e" else "시작합니다", "ends" if field == "e" else "starts")
                return notes.tell(a, text, n, "list", say(f"{i18n.josa(what, '은/는')} {c.value}에 {verb}. " + (f"쉬는 날 {off}은 뺐습니다." if off else "공휴일은 반영하지 않았습니다."),
                                                              f"{what[:1].upper() + what[1:]} {verb} on {c.value}. " + (f"Days off passed over: {off}." if off else "Public holidays are not considered.")), job.ref)
        if _ASK_ALL.search(t) and inquiry._asks(t) and not re.search(r"표|csv|table", t):
            lines = [f"- {x}: {i18n.number(v)}" + (say("일", " days") if skill.kind == lists.PLAN else "") for _, x, v in rows]
            return notes.tell(a, text, n, "list", f"{skill.title('')}\n" + "\n".join(lines), job.ref)
    return None


def _about(t: str, jobs: Sequence["inquiry.Job"]) -> List["inquiry.Job"]:
    """The lists `t` can mean: the ones it calls by name, or that have an item it names; else all, the newest first."""
    jobs = sorted(jobs, key=lambda j: -int(j.skill.name[4:]))
    named = [j for j in jobs if j.skill.owns(t)] or [j for j in jobs if any(settled._at(x.lower(), t) for _, x in j.skill.items)]
    return named or list(jobs)


def of_item(a: "Agent", t: str) -> bool:
    """Whether `t` ("cancel the taxi") is said of one item of a list there is, and not of the list."""
    if not a.offline:
        return False
    held = [j.skill for j in a._jobs() if isinstance(j.skill, lists.ListSkill)]
    if any(s.owns(t) for s in held):
        return False
    for name in (x.lower() for s in held if len(s.items) > 1 for _, x in s.items):
        if any(settled._at(y, t) for y in (name, lists._singular(name))) if name.isascii() else re.search(rf"(?<![가-힣]){re.escape(name)}(?=\s|은|는|이|가|을|를|도|만|값|비|$)", t):
            return True
    return False


# --- the list itself ---------------------------------------------------------------------------------------------------------------
def _change(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    basis = bool(lists._WEEKDAYS.search(t) or re.search(r"주말|달력|calendar", t))
    if inquiry._asks(t) and not (basis and "?" not in t) or inquiry.supposes(t):
        return None
    about = _about(t, jobs)
    if _REMOVE.search(t):
        hits = [(j, i, x) for j in about for i, x in j.skill.items
                if any(settled._at(y, t) for y in (x.lower(), lists._singular(x.lower()))) and _only(t, x)]
        if hits:
            longest = max(len(x) for _, _, x in hits)
            job = next(h for h in hits if len(h[2]) == longest)[0]
            return _take_out(a, text, n, job, [i for j, i, _ in hits if j is job])
    if _ADD.search(t):
        got = _put_in(a, text, n, about[0])
        if got is not None:
            return got
    if _ADD.search(t) or basis:  # "의자 2개 더 추가해줘", "주말 빼고 계산해줘"
        for job in about:
            claims = job.skill.interpret(text, "probe", job.state, 0)
            if claims:
                task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
                return a._correct_open(task, claims, text, n, {}) if task else a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))
    return None


def _only(t: str, name: str) -> bool:
    """Whether `t` takes out the item itself, not a part of its value ("노트북 2대 빼줘", "커피 단가 빼줘")."""
    after = t[t.find(lists._singular(name.lower())) + len(lists._singular(name.lower())):]
    return not re.match(r"s?(?:의)?\s*(?:수량|단가|가격|금액|할인|\d|quantity|price)", after) and not re.search(r"\d", after)


def _take_out(a: "Agent", text: str, n: int, job: "inquiry.Job", gone: List[int]) -> List["Answer"]:
    say, skill = inquiry._Words(a.lang), job.skill
    left = [(i, x) for i, x in skill.items if i not in gone]
    if not left:
        return notes.tell(a, text, n, "list", say("마지막 항목이라 빼지 않았습니다. 목록에는 항목이 하나는 있어야 합니다.", "That is the last item, so I kept it: a list needs one."), job.ref)
    return _commit(a, text, n, job, left, [])


def next_item(job: "inquiry.Job") -> int:
    """The number of an item no item of the list ever had."""
    used = [int(m.group(1)) for c in job.state.claims for m in [re.match(re.escape(job.skill.name) + r"\.[a-z]+(\d+)$", c)] if m]
    return max(used, default=0) + 1


def item_in(part: str, skill: lists.ListSkill) -> Optional[lists.Item]:
    """The one new item `part` puts into the list, or None."""
    part = _ADDS.sub("", part.strip().rstrip(".!")).strip()
    if skill.kind == lists.SPLIT and not re.search(r"\d", part):   # someone who paid nothing
        name = re.sub(r"(?<=[가-힣]{2})이$", "", re.sub(r"(?<=[가-힣]{2})(?:도|을|를)$", "", part))
        return lists.Item(name, a=0) if re.fullmatch(r"[^\W\d_]{1,12}(?: [^\W\d_]{1,12})?", name) else None
    if re.match(r"\W*(?:remind|call|text|email|tell|ask) (?:me|us|him|her|them)\b", part, re.IGNORECASE):   # "remind me at 3"
        return None
    x = lists.item(part, skill.kind)
    return x if x is not None or skill.kind != lists.SPENT else None


_ADDS = lazy(r"\s*(?:도|을|를)?\s*(?:하나 )?(?:더\s?)?(?:추가|넣어|더해|포함해|끼워)(?:해|서)?\s?(?:줘|주세요|줄래|둬|자)?\s*$|^\W*(?:please |also |can you )*(?:add|include|insert|append)\s+(?:an?\s+(?=[a-z])|the\s+)?|"
             r"\s+(?:to|on|in) (?:the|my|this) (?:list|quote|schedule|expenses|agenda|recipe|roster)\s*$|(?<=[a-z\d]) (?:too|as well)\s*$", re.IGNORECASE)


def new_items(said: str, skill: lists.ListSkill) -> Optional[List[lists.Item]]:
    """The items `said` puts into the list, one a part, or None when a part of it is none. One with `unclear` words needs a question."""
    strip = lambda part: re.sub(r"\s*(?:도|을|를)?\s*(?:하나 )?(?:더\s?)?(?:추가|넣어|더해|포함해|끼워)(?:해|서)?\s?(?:줘|주세요|줄래|둬|자)?\s*$|^\W*(?:please |also |can you )*(?:add|include|insert|append)\s+(?:an?\s+(?=[a-z])|the\s+)?|\s+(?:to|in|into|on) (?:the |my )?(?:list|quote|invoice|expenses|schedule|table)$|\s+please$",
                  "", part.strip(), flags=re.IGNORECASE).strip()  # noqa: E731
    kind, new = skill.kind, []
    for part in lists._PART.split(said):
        x = lists.item(strip(part or ""), kind)
        if x is None and kind == lists.SPLIT and part and not re.search(r"\d", said):
            x = item_in(part, skill)   # someone who paid nothing
        if x is None:
            if strip(part or ""):
                return None
            continue
        new.append(x)
    return new


def _put_in(a: "Agent", text: str, n: int, job: "inquiry.Job") -> Optional[List["Answer"]]:
    skill = job.skill
    said, spot = str(text).strip().rstrip(".!"), len(skill.items)
    m = _AFTER.match(said) if not said.isascii() else _AFTER_EN.match(said)
    if m:
        k = next((k for k, (_, x) in enumerate(skill.items) if x.lower() == m.group("name").strip().lower()), None)
        if k is not None:
            spot, said = k + (0 if re.match(r"앞|전|이전|before", m.group("at").lower()) else 1), m.group("rest")
    said = re.sub(r"^(?:견적|견적서|목록|지출|일정|구독|안건|근무표|레시피)에\s*|^(?:하나 ?더|추가)\s*[:：]?\s*|^(?:one more|also)\s*[:：]\s*", "", said, flags=re.IGNORECASE)
    new = new_items(said, skill)
    if not new or any(x.name.lower() == y.lower() for x in new for _, y in skill.items):
        return None  # "모니터 2대 추가해줘": more of what is there, a relative change of its quantity
    return put_in(a, text, n, job, new, spot)


def put_in(a: "Agent", text: str, n: int, job: "inquiry.Job", new: List[lists.Item], spot: int, gone: Sequence[int] = (), more: Sequence[Claim] = ()) -> List["Answer"]:
    """Put `new` into the list before the item at `spot`, with the items numbered `gone` taken out and the values `more` in the same change."""
    say, skill = inquiry._Words(a.lang), job.skill
    unclear = [x for x in new if x.unclear and skill.kind != lists.PLAN]
    if unclear:
        x = unclear[0]
        return notes.tell(a, text, n, "list", say(f"‘{x.unclear}’ 값이 하나당 값인지 모두 합친 값인지 확실하지 않아 넣지 않았습니다. ‘{x.name} {x.q}개 개당 {i18n.number(x.u)}원 추가해줘’처럼 알려 주세요.",
                                                  f"I can't tell whether “{x.unclear}” is for each or for all, so I did not add it. Say it like “add {x.q} {x.name} at {i18n.number(x.u)} each”."), job.ref)
    if len(skill.items) + len(new) - len(gone) > lists.MAX_ITEMS:
        return notes.tell(a, text, n, "list", say(f"한 목록에는 항목을 {lists.MAX_ITEMS}개까지 넣을 수 있어 추가하지 않았습니다.", f"A list takes {lists.MAX_ITEMS} items at most, so I added nothing."), job.ref)
    items, claims = with_new(job, new, spot, gone, f"req.{n}", a.lang)
    return _commit(a, text, n, job, items, [*more, *claims])


def with_new(job: "inquiry.Job", new: List[lists.Item], spot: int, gone: Sequence[int], req: str, lang: str) -> Tuple[List[Tuple[int, str]], List[Claim]]:
    """The items of the list with `new` in and `gone` out, and the claims of the new ones."""
    skill = job.skill
    if skill.kind == lists.PLAN:
        skill._seen(job.state)
        new = [x._replace(d=int(x.d / 7 * 5) if skill._weekdays and re.match(r"주|week", x.unclear.lower()) else x.d, unclear="") for x in new]
    claims: List[Claim] = []
    added: List[Tuple[int, str]] = []
    for i, x in enumerate(new, next_item(job)):
        claims += lists.item_claims(x, skill.name, i, req, lang, skill.kind)
        added.append((i, x.name))
    return [x for x in [*skill.items[:spot], *added, *skill.items[spot:]] if x[0] not in gone], claims


def _commit(a: "Agent", text: str, n: int, job: "inquiry.Job", items: Sequence[Tuple[int, str]], claims: List[Claim]) -> List["Answer"]:
    skill = job.skill
    old = job.state.get(skill.name + ".items")
    head = Claim(old.id, CONSTRAINT, ", ".join(x for _, x in items), f"req.{n}", label=old.label, source_ref=f"{skill.kind}:{' '.join(str(i) for i, _ in items)}")
    task = next((x for x in a.open_tasks() if x.branch == job.ref), None)
    _log.info("req.%d makes %s: %s", n, skill.name, head.value)
    if task is not None:
        return a._correct_open(task, [head, *claims], text, n, {})
    return a._correct_main(settled.Reading(skill, [head, *claims], []), text, n, bool(a.open_tasks()))


__all__ = ["answer", "begins"]
