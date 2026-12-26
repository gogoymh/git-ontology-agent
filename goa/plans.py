"""Values kept under a name to come back to: "지금 값을 A안으로 저장해줘", "A안이랑 B안 비교해줘", "A안으로 돌아가줘".

A plan is one Assumption claim (`plan.<n>`) that holds its name and the commit of main it stands for, and the head of each
request that was open ("a1b2+c3d4"); the values stay in those commits, and what was not worked out yet comes from them. Going back is one new k2 correction of the inputs that differ, so only what depends on them is computed
again, and history keeps both. Plans belong to their conversation, like everything else in its Git."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, List, Optional, Sequence, Tuple

from . import history, i18n, inquiry, log, notes, ownformula, settled
from .patterns import lazy
from .ontology import ASSUMPTION, CONFIRMED, PROGRESS, REQUEST, Claim, State, same_value
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("plans")

PREFIX = "plan."
MAX_PLANS = 20
MAX_SHOWN = 4       # plans one comparison puts side by side
_KO = r"(?P<name>[^\W_]{1,12}안)"
_EN = r"(?:plan|option|version|scenario) [\"“'‘]?(?P<en>[a-z0-9]{1,12})[\"”'’]?"
_SAVE = lazy(rf"(?<![^\W_]){_KO}(?:으로|로|이라고|라고)\s*(?:이름 ?붙여\s*)?(?:저장|기억|보관|남겨|적어)|\b(?:save|store|keep|remember|call|name)\b.*?\b{_EN}\W*(?:please)?\W*$")
_BACK = lazy(rf"(?<![^\W_]){_KO}(?:으로|로|을|를)\s*(?:다시\s*)?(?:돌아가|되돌|돌려|바꿔|바꾸|변경|전환|적용|복구|해 ?줘|하자|갈게|가자|진행|선택)|\b(?:go back|return|revert|switch|change|restore|apply|use|back|go with)\b.*?\b{_EN}\W*(?:please)?\W*$")
_COMPARE = lazy(r"비교|차이|뭐가 ?달라|\bcompar|\bvs\b|\bversus\b|\bdifferen")
_ANY_KO = lazy(r"(?<![^\W_])([^\W_]{1,12}안)(?=이랑|하고|랑|과|와|의|은|는|이|을|를|,|\s|$)")
# "plan a Daegu trip" names no plan A
_ANY_EN = lazy(rf"\b{_EN.replace('?P<en>', '')}(?!\s+(?!(?:and|or|vs|versus|with|to|from|please|now)\b)\w)")
_SHORT = lazy(r"(?:[a-z0-9]|[가나다라마갑을병정]|\d{1,2})안|[a-z0-9]")
_ALL = lazy(r"저장(?:해 ?둔|한) ?(?:안|것|값)|(?:모든|전체) ?안|안들|\b(?:the|my|all|saved) (?:plans|options|versions|scenarios)\b")
_DROP = lazy(r"지워|삭제|없애|\b(?:delete|remove|drop)\b")


def _key(name: str) -> str:
    return name.lower()


def _held(state: State) -> List[Claim]:
    return notes.kept(state, PREFIX)


def _find(state: State, name: str) -> Optional[Claim]:
    return next((c for c in _held(state) if _key(c.label) in (_key(name), "plan " + _key(name)) or _key(c.label) == _key(name) + "안"), None)


def _named(m: "re.Match[str]") -> str:
    return m.groupdict().get("name") or m.groupdict().get("en") or ""


def _state_of(a: "Agent", c: Claim) -> State:
    main, *open_ = str(c.value).split("+")
    return _over(a, a.repo.read_state(main), [a.repo.read_state(x) for x in open_])


def _over(a: "Agent", main: State, open_: Sequence[State]) -> State:
    """`main` with the work of open requests on it as it will be with the conditions they hold: one state to save, to
    compare and to go back to, whether the work is done or not."""
    if not open_:
        return main
    out = main.copy()
    for state in open_:
        for c in state:
            old = main.get(c.id)
            if c.type not in (REQUEST, PROGRESS) and (old is None or old.status != c.status or not same_value(old.value, c.value)):
                out.put(c.clone())
        mine = {c.from_ for c in state}
        for c in list(out):   # an item the request took out
            if c.id.startswith("list") and state.get(c.id) is None and c.from_ in mine:
                del out.claims[c.id]
    for s in a.skills:
        if s.settled and any(out.get(cid) is not None for cid in getattr(s, "_items", ())):
            out = inquiry._finish(s, out)
    return out


def _now(a: "Agent", main: State) -> State:
    return _over(a, main, [a.repo.read_state(t.branch) for t in a.open_tasks()])


def _known(state: State, say: "inquiry._Words") -> str:
    names = [c.label for c in _held(state)]
    return say(f"저장한 안은 {', '.join(names)}입니다.", f"Saved: {', '.join(names)}.") if names else \
        say("저장한 안이 없습니다. ‘지금 값을 A안으로 저장해줘’라고 하면 저장합니다.", "Nothing is saved yet. Say “save this as plan A” to save one.")


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower().strip()
    if len(t) > 160 or re.search(r"만약|\bif\b", t):
        return None
    say = inquiry._Words(a.lang)
    main = a.repo.read_state("main")
    m = _SAVE.search(t)
    if m:
        return _save(a, text, n, _title(text, m), main, say)
    held = _held(main)
    said = list(dict.fromkeys(x for x in [*_ANY_KO.findall(t), *_ANY_EN.findall(t)] if _find(main, x) or _SHORT.fullmatch(x)))
    if _COMPARE.search(t) and (said or held and _ALL.search(t)):
        missing = [x for x in said if _find(main, x) is None]
        if missing:
            return _unknown(a, text, n, missing, main, say)
        plans = [_find(main, x) for x in said] if said else held
        return _compare(a, text, n, [p for p in plans if p is not None][:MAX_SHOWN], main, say)
    m = _BACK.search(t)
    if m and (_find(main, _named(m)) or _SHORT.fullmatch(_named(m))):
        c = _find(main, _named(m))
        return _go(a, text, n, c, main, say) if c is not None else _unknown(a, text, n, [_named(m)], main, say)
    if len(said) == 1 and _DROP.search(t):
        c = _find(main, said[0])
        if c is None:
            return _unknown(a, text, n, said, main, say)
        return notes.keep(a, text, n, "plans", say(f"{i18n.josa(c.label, '을/를')} 지웠습니다. 지금 값은 그대로입니다.", f"I deleted {c.label}. The values now are unchanged."), drop=[c.id])
    if _ALL.search(t) and re.search(r"뭐|보여|알려|있|목록|\b(?:what|which|show|list)\b", t):
        return notes.tell(a, text, n, "plans", _known(main, say))
    return None


def _title(text: str, m: "re.Match[str]") -> str:
    if m.group("name"):
        i = m.start("name")
        return text.strip()[i:i + len(m.group("name"))].upper() if _SHORT.fullmatch(m.group("name")) else m.group("name")
    return "plan " + m.group("en").upper() if len(m.group("en")) == 1 else "plan " + m.group("en")


def _unknown(a: "Agent", text: str, n: int, names: Sequence[str], main: State, say: "inquiry._Words") -> List["Answer"]:
    shown = ", ".join((x.upper() if x.endswith("안") else "plan " + x.upper()) if _SHORT.fullmatch(x) else x for x in names)
    return notes.tell(a, text, n, "plans", say(f"{i18n.josa(shown, '은/는')} 저장한 적이 없습니다. {_known(main, say)} 값은 바꾸지 않았습니다.",
                                               f"There is no saved {shown}. {_known(main, say)} Nothing was changed."))


def _save(a: "Agent", text: str, n: int, name: str, main: State, say: "inquiry._Words") -> List["Answer"]:
    now, open_ = _now(a, main), a.open_tasks()
    jobs = settled.jobs(a.skills, now)
    if not jobs:
        return notes.tell(a, text, n, "plans", say("저장할 값이 아직 없습니다.", "There are no values to save yet."))
    old = _find(main, name)
    if old is None and len(_held(main)) >= MAX_PLANS:
        return notes.tell(a, text, n, "plans", say(f"안은 {MAX_PLANS}개까지 저장할 수 있습니다. 쓰지 않는 안을 지운 뒤 다시 말씀해 주세요.", f"At most {MAX_PLANS} can be saved. Delete one first."))
    values = ", ".join(_inputs(jobs, now, say)[:inquiry.MAX_ROWS])
    claim = Claim(old.id if old else f"{PREFIX}{n}", ASSUMPTION, "+".join([a.repo.rev("main") or "", *(a.repo.rev(t.branch) or "" for t in open_)]), label=name)
    again = say(" 전에 저장한 같은 이름의 안은 지금 값으로 바뀌었습니다.", " It replaces the one saved under that name.") if old else ""
    return notes.keep(a, text, n, "plans", say(f"지금 값을 {i18n.josa(name, '으로/로')} 저장했습니다: {values}.{again}", f"Saved as {name}: {values}.{again}"), [claim])


def _inputs(jobs: Sequence[Any], state: State, say: "inquiry._Words") -> List[str]:
    return [say.named(s, state, i["id"], state.get(i["id"]).value) for s in jobs if isinstance(s, SpecSkill) for i in s.inputs
            if state.get(i["id"]) is not None and state.get(i["id"]).value is not None]


def _go(a: "Agent", text: str, n: int, plan: Claim, main: State, say: "inquiry._Words") -> List["Answer"]:
    open_ = [t for t in a.open_tasks() if t.skill.settled]
    busy = {t.skill.name for t in open_}
    then, own = _state_of(a, plan), {s.name for s in settled.owners(a.skills, text)}
    had = {s.name for s in settled.jobs(a.skills, then)}
    found = []
    for s, state, ref in [*((t.skill.on(st), st, t.branch) for t in open_ for st in [a.repo.read_state(t.branch)]), *((s, main, "main") for s in settled.jobs(a.skills, main) if s.name not in busy)]:
        if s.name in had and (not own or s.name in own):
            back = history.first_values(a.repo, s, state, then, ref)
            if back is not None and s.name == ownformula.NAME:  # a formula made since stays
                rows = [r for r in back.before if r[1] is not None]
                back = back._replace(before=rows) if rows else None
            if back is not None:
                found.append(back)
    if not found and had and not had & ({s.name for s in settled.jobs(a.skills, main)} | busy):
        s = next(s for s in a.skills if s.name in had) if any(s.name in had for s in a.skills) else settled.jobs(a.skills, then)[0]
        ko, en = (next((w for w in getattr(s, "triggers", ()) if w.isascii() is plain), s.title_on("", then)) for plain in (False, True))
        return notes.tell(a, text, n, "plans", say(f"{plan.label}을 저장한 작업은 지금 없습니다. 멈춘 작업이면 ‘{ko} 다시 살려줘’라고 말씀해 주세요. 바꾼 것은 없습니다.",
                                                   f"The work {plan.label} was saved from is not there now. If it was stopped, say “bring back the {en}”. Nothing was changed."))
    if not found:
        return notes.tell(a, text, n, "plans", say(f"지금 값이 이미 {i18n.josa(plan.label, '과/와')} 같습니다. 바꾼 것은 없습니다.", f"The values are those of {plan.label} already, so nothing was changed."))
    if len(found) > 1:
        titles = [b.skill.title_on("", then) for b in found]
        return notes.tell(a, text, n, "which", say(f"{plan.label}과 다른 작업이 여럿입니다: {', '.join(titles)}. ‘{titles[0]} {plan.label}으로 바꿔줘’처럼 하나를 말씀해 주세요. 바꾼 것은 없습니다.",
                                                   f"Several pieces of work differ from {plan.label}: {i18n.join(titles, 'en')}. Name one, like “{titles[0]}: go back to {plan.label}”. Nothing was changed."))
    back = found[0]
    _log.info("req.%d goes back to %s: %s", n, plan.id, [cid for cid, _ in back.before])
    claims = [c.clone() for _, c in back.before if c is not None and c.value is not None]
    task = next((t for t in open_ if t.branch == back.branch), None)
    if task is not None:
        return a._correct_open(task, claims, text, n, {}, back)
    return a._correct_main(settled.Reading(back.skill, claims, []), text, n, bool(a.open_tasks()), back)


def _compare(a: "Agent", text: str, n: int, plans: Sequence[Claim], main: State, say: "inquiry._Words") -> List["Answer"]:
    now = _now(a, main)
    cols: List[Tuple[str, State]] = [(p.label, _state_of(a, p)) for p in plans]
    if len(cols) < 2:
        cols.append((say("지금", "now"), now))
    rows, words, same = [], [], []
    for s in settled.jobs(a.skills, now):
        if not isinstance(s, SpecSkill):
            continue
        for cid in [*(i["id"] for i in s.inputs), *s.produces]:
            cells = [st.get(cid) for _, st in cols]
            if all(c is None or c.status != CONFIRMED for c in cells) or cid in {r[0] for r in rows}:
                continue
            first = cells[0].value if cells[0] is not None else None
            if any((c.value if c is not None else None) is not first and not same_value(c.value if c is not None else None, first) for c in cells[1:]):
                label = next(c.label for c in cells if c is not None) or s.label(cid)
                shown = [say.exact(s, cid, c.value) if c is not None else say("없음", "none") for c in cells]
                (rows if inquiry._number(first) or cid in s._items else words).append((cid, label, shown))
        last = next((c for c in reversed(s.produces) if cols[0][1].get(c) is not None and inquiry._number(cols[0][1].get(c).value)), "")
        if last and any(r[0] in s._items or r[0] in s.produces for r in rows) and all(r[0] != last for r in rows):  # what the work comes to is told either way
            same.append(say(f"{i18n.josa(cols[0][1].get(last).label or last, '은/는')} {i18n.josa(say.exact(s, last, cols[0][1].get(last).value), '으로/로')} 같습니다.",
                            f"The {cols[0][1].get(last).label or last} is the same: {say.exact(s, last, cols[0][1].get(last).value)}."))
    names = [name for name, _ in cols]
    if not rows and not words:
        return notes.tell(a, text, n, "plans", say(f"{', '.join(names)}의 값이 모두 같습니다.", f"{i18n.join(names, 'en')} hold the same values."))
    lines = [f"- {label}: " + ", ".join(f"{name} {v}" for name, v in zip(names, shown)) for _, label, shown in (rows or words)]
    return notes.tell(a, text, n, "plans", "\n".join([say(f"{', '.join(names)}에서 서로 다른 값입니다.", f"What differs between {i18n.join(names, 'en')}:"), *lines, *same, say("저장된 값은 그대로입니다.", "Nothing stored was changed.")]))
