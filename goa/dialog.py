"""What an offline message can ask besides new work and a correction of it, in the order it is looked for.

`forbidden` runs before anything else reads a message, with or without a model: "바꾸지 마" changes nothing. `answer` tries
the rest one after another: small talk, going back to the first values, a redo, a formula of the user's own, a sum over
several pieces of work, an earlier piece, tables, and sums. Each returns answers, or None for the next one to look."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from . import calculator, derive, earlier, facts, finished, heard, history, i18n, inquiry, language, limits, links, listask, listing, lists, log, measure, negation, notes, orders, ownformula, places, plans, removal, rounding, rules, settled, smalltalk, speech, tables, todo
from .intake import Message, whole
from .ontology import CONFIRMED, PROGRESS, REQUEST, Claim, State
from .skills import TripSkill
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("dialog")

across, adopt, beside, chain, daily, everyday, handover, household, instant, loans, onward, plainsums, rewind, several, stats, sums, unitask = map(later, (
    "across", "adopt", "beside", "chain", "daily", "everyday", "handover", "household", "instant", "loans", "onward", "plainsums", "rewind", "several", "stats", "sums", "unitask"))


_tell = notes.tell


# --- what must not change ---------------------------------------------------------------------------------------------------
def _known(a: "Agent") -> Dict[str, Tuple[str, Any]]:
    """Name of a value -> (its label, its value) for the work there is, open work first."""
    out: Dict[str, Tuple[str, Any]] = {}
    states = [(t.skill, a.repo.read_state(t.branch)) for t in a.open_tasks()] + [(None, a.repo.read_state("main"))]
    for own, state in states:
        for c in state:
            if c.type in (REQUEST, PROGRESS) or "#" in c.id or "@" in c.id or c.value is None:
                continue
            skills = [own] if own is not None else a.skills
            names = {c.label, *(n for s in skills for n in s.names(c.id))}
            shown = next((s.shown(c.id, c.value) for s in skills if isinstance(s, SpecSkill) and s.names(c.id)), c.value)
            for name in names:
                if name and len(name) > 1:
                    out.setdefault(name.lower(), (c.label or c.id, shown))
            tail = c.id.rpartition(".")[2]
            if c.id.startswith("trip.") and c.label.lower().endswith(" " + tail):  # "the city" is the trip city
                out.setdefault(tail, (c.label, shown))
    return out


def _would_change(a: "Agent", text: str) -> bool:
    """Whether some work there is would read a new value out of `text` ("대구로 바꾸지 마" names a city). No model is asked:
    the trip is read by its own offline reader."""
    states = [a.repo.read_state(ref) for ref in [*(t.branch for t in a.open_tasks()), "main"]]
    readers = [s for s in a.skills if not s.fallback]
    if any(state.get(c.id) is not None for s in readers for state in states for c in s.interpret(text, "probe", state, 0)):
        return True
    return any(TripSkill(a.lang).interpret(text, "probe", state, 0) for state in states if state.get("trip.city") is not None)


def forbidden(a: "Agent", text: str) -> Tuple[str, Optional[List["Answer"]]]:
    """(what is left to read, None), or the message with the answer to one that only forbids, or can mean both."""
    if len(text) > 400 or a.n and rewind.keeps_whole(text):   # what is kept there is said beside what goes back
        return text, None
    text, told = heard.without(text)
    if told:
        _log.info("read without %d sentences that only tell something heard", len(told))
        a._notices.append(inquiry._Words(a.lang)(f"‘{' '.join(told)[:80]}’ 부분은 정해진 값이 아니라서 쓰지 않았습니다.", f"I took “{' '.join(told)[:80]}” as no decided value and used nothing from it."))
    left, back = orders.called_off(text)
    if back:
        say = inquiry._Words(a.lang)
        if not left:
            a.n += 1
            _log.info("req.%d takes back its own order: nothing changed", a.n)
            return text, _tell(a, text, a.n, "keep", say("말씀하신 변경은 거두신 것으로 보고 반영하지 않았습니다. 값은 그대로입니다.", "You took that back, so I changed nothing. Everything stays as it is."))
        a._notices.append(say(f"거두신 말은 빼고 ‘{left[:60]}’만 반영했습니다.", f"I left out what you took back and did only “{left[:60]}”."))
        text = Message(left, whole(text), getattr(text, "redacted", False))
    if re.search(r"랑|과|와|하고|,|\band\b|&", text) and settled.CHANGE.search(text.lower()):
        said = orders.spread(text, _known(a))
        if said != text:
            text = Message(said, whole(text), getattr(text, "redacted", False))
    first = negation.read(text)
    if limits.states(text):
        return text, None  # "합계는 40만원을 넘기지 마" sets a limit
    if not first.kind and not any(w in text.lower() for w in ("말고", "아니", "not ", "instead of", "rather than")):
        return text, None
    known = _known(a)
    names = set(known)
    offline = a.offline
    if offline:
        for s in settled.owners(a.skills, text):
            names.update(n.lower() for i in getattr(s, "inputs", ()) for n in s.names(i["id"]))
    got = negation.read(text, names)
    if got.kind == negation.EDIT:
        said = " ".join(got.kept).lower()
        if (not offline or not known) and got.kept and not any(settled._at(n, said) for n in names) and not _would_change(a, said):
            return text, None  # "refactor it but don't touch the tests": a condition of the work, not a value there is
        _log.info("read without what must stay: %r", got.text)
        return Message(got.text, whole(text), getattr(text, "redacted", False)), None
    if got.kind not in (negation.KEEP, negation.UNSURE):
        return text, None
    t = text.lower()
    hit: Dict[str, Any] = {}
    for name in sorted(known, key=len, reverse=True):
        span = settled._at(name, t)
        if span is not None:
            hit.setdefault(known[name][0], known[name][1])
            t = t[:span[0]] + " " * (span[1] - span[0]) + t[span[1]:]
    if not hit and not (known and (offline or not a.open_tasks() or _would_change(a, text))):
        return text, None  # nothing there is that it could be about
    a.n += 1
    say = inquiry._Words(a.lang)
    now_ko = ", ".join(f"{i18n.josa(k, '은/는')} {_shown(v)}" for k, v in list(hit.items())[:4])
    now_en = i18n.join([f"{k} is {_shown(v)}" for k, v in list(hit.items())[:4]], "en")
    if got.kind == negation.KEEP:
        _log.info("req.%d forbids a change of %s", a.n, sorted(hit) or "anything")
        return text, _tell(a, text, a.n, "keep", say(
            f"바꾸지 않고 그대로 두었습니다. {now_ko}입니다." if hit else "아무것도 바꾸지 않았습니다. 지금 값 그대로입니다.",
            f"I left it as it is: the {now_en}." if hit else "I changed nothing. Everything stays as it is."))
    name = next(iter(hit), say("그 값", "that value"))
    _log.info("req.%d can mean a change or none: asked back", a.n)
    return text, _tell(a, text, a.n, "unsure", say(
        f"바꾸라는 말씀인지 그대로 두라는 말씀인지 확실하지 않아 아직 바꾸지 않았습니다. {'지금 ' + now_ko + '입니다. ' if hit else ''}"
        f"바꾸려면 ‘{i18n.josa(name, '을/를')} 30으로 바꿔줘’처럼, 그대로 두려면 ‘{i18n.josa(name, '은/는')} 그대로 둬’라고 보내 주세요.",
        f"I can't tell whether you want a change or none, so I changed nothing yet. {'The ' + now_en + ' now. ' if hit else ''}"
        f"To change it, say “change the {name} to 30”; to keep it, say “keep the {name} as it is”."))


def _shown(v: Any) -> str:
    return i18n.number(v) if inquiry._number(v) else ", ".join(map(str, v)) if isinstance(v, list) else str(v)


# --- the rest ---------------------------------------------------------------------------------------------------------------
def _open_pieces(a: "Agent") -> List[Tuple[int, str, State, str]]:
    return [(t.n, t.branch, a.repo.read_state(t.branch), t.skill.name) for t in a.open_tasks() if t.skill.settled and not t.corrects]


def kept(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """What is read the same way with or without a model: the value asked for, limits, finished work, and facts."""
    if len(text) > 2000:
        return None
    got = adopt.answer(a, text, n) if n > 1 and len(text) <= 60 else None
    if got is not None:
        return got
    if smalltalk.only_thanks(text):
        return _tell(a, text, n, *smalltalk.answer(text, a.skills, a._jobs, a.lang))  # type: ignore[misc]
    got = rewind.change(a, text, n) or rewind.ask(a, text, n) if n > 1 else None
    if got is not None:
        return got
    for read in (unitask.answer, language.answer, places.answer, heard.answer, finished.given_value, rules.answer, limits.answer, finished.answer, finished.ask_value):
        got = read(a, text, n)
        if got is not None:
            return got
    return None if a.offline else facts.answer(a, text, n)


_HEADED = lazy(r"\W*(?!which|what)[^\d:：?？]{1,30}[:：]\s", re.IGNORECASE)   # "견적서: ..." begins work: no sum has a heading


def cross_work(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """Read an entire calculation before other readers split up its operands."""
    said = across.cross(a, text)
    if said is None:
        return None
    a.n += 1
    return notes.tell(a, text, a.n, "across", said)


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    if len(text) > 2000:
        return None
    talk = smalltalk.answer(text, a.skills, a._jobs, a.lang) if a.llm.offline else None   # a model talks for itself
    if talk is not None:
        return _tell(a, text, n, *talk)
    got = chain.answer(a, text, n) if n > 1 else None
    if got is not None:
        return got
    said = None if _HEADED.match(text) else daily.answer(text, a.lang) or household.answer(text, a.lang)
    if said is not None:
        return chain.tell(a, text, n, said)
    got = (across.answer(a, text, n) or handover.answer(a, text, n)) if a._jobs() else None
    if got is not None:
        return got
    got = todo.answer(a, text, n)
    if got is not None:
        return got
    got = removal.answer(a, text, n) or removal.undo(a, text, n)
    if got is not None:
        return got
    got = beside.answer(a, text, n) or onward.answer(a, text, n) if a._jobs() else None
    if got is not None:
        return got
    got = rounding.answer(a, text, n) or derive.tax(a, text, n) or (loans.answer(a, text, n) if a._jobs() else None) or derive.answer(a, text, n)
    if got is not None:
        return got
    got = links.answer(a, text, n) or (plans.answer(a, text, n) if lists.compared(text) is None else None) or listing.answer(a, text, n)
    if got is not None:
        return got
    said = listask.once(text, a.lang)
    if said:
        return chain.tell(a, text, n, said)
    if history.times_asked(text):
        return _back_times(a, text, n, history.times_asked(text))
    if history.first_asked(text):
        got = _back_to_first(a, text, n)
        if got is not None:
            return got
    if history.redo_asked(text):
        return _redo(a, text, n)
    if inquiry.undo_asked(text):
        return None
    made = ownformula.read(text)
    if made is not None:
        got = _define(a, made, text, n)
        if got is not None:
            return got
    main = a.repo.read_state("main")
    got = _earlier_piece(a, text, n, main)
    if got is not None:
        return got
    jobs = a._jobs()
    found = earlier.compare(text, a.skills, a.repo, main, _open_pieces(a), a.lang)
    if found is not None:
        return _tell(a, text, n, "compare", *found)
    found = measure.answer(text, jobs, a.skills, a.lang)
    if found is not None:
        return _tell(a, text, n, found.kind, found.text, found.ref)
    found = tables.answer(text, jobs, a.skills, a.lang) or several.answer(text, jobs, a.skills, a.lang)
    if found is not None:
        return _tell(a, text, n, found.kind, found.text, found.ref)
    said = calculator.answer(text, a.lang) or stats.answer(text, a.lang) or everyday.answer(text, a.lang) or instant.answer(text, a.lang) or sums.answer(text, a.lang) or (
        None if ":" in text and settled.owners(a.skills, text) else plainsums.answer(text, a.lang))   # "견적서: ..." begins work
    if said is not None:
        return chain.tell(a, text, n, said)
    found = tables.derived(text, jobs, a.lang)
    if found is not None:
        return _tell(a, text, n, found.kind, found.text, found.ref)
    return facts.answer(a, text, n) or removal.missing(a, text, n)


_TO = lazy(r"\d\s?(?:천만|백만|십만|만|천|억)?\s?[가-힣%]{0,3}?(?:으로|로)(?: ?(?:해|부탁)[가-힣 ]*)?\W*$")   # "B사 견적 수량을 50개로"


def _changes(t: str) -> bool:
    return bool(settled.CHANGE.search(t) or _TO.search(t) and "?" not in t)


def _earlier_piece(a: "Agent", text: str, n: int, main: State) -> Optional[List["Answer"]]:
    """A question about, or a correction of, one of several pieces of the same kind of work."""
    p = earlier.pick(text, a.skills, a.repo, main, _open_pieces(a))
    if p is None:
        return None
    named = earlier.named_pieces(text, a.skills, a.repo, main, _open_pieces(a))
    if named and p.job.ref and not (_changes(text.lower()) and not speech.supposes(text.lower())):
        got = _of_named(a, text, n, p, named[-1][3])
        if got is not None:
            return got
    t = (p.text if p.job.ref else text).lower()  # without a piece to point at, `text` only says how many there are
    say = inquiry._Words(a.lang)
    title = p.job.skill.title_on("", main)
    change = _changes(t) and not speech.supposes(t)
    if not p.job.ref:
        if not change and not any(x.skill.name == p.job.skill.name for x in a.open_tasks()):
            return None  # `inquiry` says how many there are
        if not p.text:
            return _tell(a, text, n, "which", say(f"{title}은 마지막 것만 고칠 수 있습니다. 바꾼 것은 없습니다. 순서를 빼고 말씀하시면 마지막 것을 바꿉니다.",
                                                  f"Only the last {title} can be changed, so nothing was. Leave out which one to change that."))
        return _tell(a, text, n, "which", say(f"{title} 작업은 {p.text}건이라 말씀하신 작업이 없습니다. 바꾼 것은 없습니다.",
                                              f"There are {p.text} pieces of that work ({title}), so I can't find the one you mean. Nothing was changed.") if change else say(
            f"{title} 작업은 {p.text}건이라 말씀하신 작업이 없습니다.", f"There are {p.text} pieces of that work ({title}), so I can't find the one you mean."))
    left = Message(p.text, whole(text), getattr(text, "redacted", False))
    if not change:
        beside = any(x.skill.name == p.job.skill.name.partition("@")[0] for x in a.open_tasks())  # `inquiry` counts finished work only
        if not (beside or speech.supposes(t) or inquiry._WHY.search(t) or inquiry._COMPARE.search(t) or tables._TABLE.search(t) or tables._CSV.search(t) or tables._IMPACT.search(t)):
            return None
        job = inquiry.Job(p.job.skill, p.job.state, p.job.ref)
        got = tables.answer(p.text, [job], [job.skill], a.lang) or several.answer(p.text, [job], [job.skill], a.lang) or inquiry.answer(p.text, [job], [job.skill], a.repo, a.lang)
        nth = i18n.ordinal(p.order, "ko" if say.ko else "en")
        called = earlier.name_of(p.job.state, earlier.piece_number(p.job))
        lead = f"{called} {re.sub('^' + re.escape(nth) + ' ', '', title)}: " if called else "" if "@" in job.skill.name else say(f"{nth} {title}: ", f"The {nth} {title}: ")
        if got is None and beside:
            value = earlier.asked(t, job)
            got = value and inquiry.Reply("value", say(f"{value[0]} {_shown(value[1])}입니다. 작업이 끝나지 않아 지금 조건으로 계산한 값입니다.",
                                                       f"{value[0]} {_shown(value[1])}, worked out from the conditions so far: the work is not done."), job.ref)
        return _tell(a, text, n, got.kind, lead + got.text, got.ref) if got else None
    task = next((x for x in a.open_tasks() if x.branch == p.job.ref), None)
    if task is not None:
        return a._apply("k2", 1.0, left, n, task)
    skill = p.job.skill
    claims, refused = skill.interpret(p.text, "probe", p.job.state, 0), skill.refused(p.text, p.job.state)
    if not claims and not refused:
        return None
    return a._correct_main(settled.Reading(skill, claims, refused), text, n, bool(a.open_tasks()), state=p.job.state.copy())


def _of_named(a: "Agent", text: str, n: int, p: "earlier.Pick", span: Tuple[int, int]) -> Optional[List["Answer"]]:
    """A question about a piece of work called by its name, asked of that piece alone."""
    job = inquiry.Job(p.job.skill, p.job.state, p.job.ref)
    title = re.sub(r"^\S+ 번째 |^(?:\w+(?:st|nd|rd|th|ond)|first|third) ", "", job.skill.title_on("", p.job.state))
    got = tables.answer(p.text, [job], [job.skill], a.lang) or several.answer(p.text, [job], [job.skill], a.lang)
    if got is None:
        value = None if any(x.search(p.text.lower()) for x in (inquiry._WHY, inquiry._COMPARE)) or speech.supposes(p.text.lower()) or not inquiry._asks(p.text.lower()) else earlier.asked(p.text.lower(), job)
        got = inquiry.Reply("value", f"{value[0]} {_shown(value[1])}" + ("입니다." if inquiry._Words(a.lang).ko else "."), job.ref) if value else inquiry.answer(p.text, [job], [job.skill], a.repo, a.lang)
    return _tell(a, text, n, got.kind, f"{text[span[0]:span[1]]} {title}: {got.text}", got.ref) if got else None


# --- going back and forth ----------------------------------------------------------------------------------------------------
def _redo(a: "Agent", text: str, n: int) -> List["Answer"]:
    got = removal.redo(a, text, n)
    if got is not None:
        return got
    open_ = a.open_tasks()
    skills = a.skills
    found = history.last_undone(a.repo, [(t.branch, t.base, t.skill) for t in open_], skills)
    if found is None:  # a formula taken back is no skill of the conversation any more
        found = history.last_undone(a.repo, [(t.branch, t.base, t.skill) for t in open_], [*skills, ownformula.ANY])
    say = inquiry._Words(a.lang)
    if found is None:
        return _tell(a, text, n, "redo", say("다시 적용할 되돌리기가 없습니다. 값은 그대로입니다.", "There is nothing undone to put back, so nothing was changed."))
    claims = [c.clone() for _, c in found.values if c is not None]
    skill = found.skill
    if skill is ownformula.ANY:
        state = a.repo.read_state(found.branch)
        for c in claims:
            state.put(c)
        a._relink([state])
        skill = next(s for s in a.skills if s.name == ownformula.NAME)
    _log.info("req.%d puts back what %s took back: %s", n, found.undo, [c.id for c in claims])
    if found.branch == "main":
        return a._correct_main(settled.Reading(skill, claims, []), text, n, bool(open_), redoes=found.undo)
    task = next(t for t in open_ if t.branch == found.branch)
    return a._correct_open(task, claims, text, n, {"Redoes": found.undo})


def _back_times(a: "Agent", text: str, n: int, times: int) -> List["Answer"]:
    """The last `times` corrections taken back at once, with one new correction; all of them when there are fewer."""
    say = inquiry._Words(a.lang)
    open_ = a.open_tasks()
    taken = history.in_effect(a.repo, [(t.branch, t.base, t.skill) for t in open_], a.skills)
    own = {s.name for s in settled.owners(a.skills, text)}
    if own:
        taken = [x for x in taken if x.skill.name in own]
    if not taken:
        return _tell(a, text, n, "undo", say("되돌릴 정정이 없습니다. 값은 그대로입니다.", "There is no correction to take back, so nothing was changed."))
    last = taken[:times]
    if len({(x.ref, x.skill.name) for x in last}) > 1:
        main = a.repo.read_state("main")
        titles = list(dict.fromkeys(x.skill.title_on("", main) for x in last))
        return _tell(a, text, n, "which", say(f"말씀하신 정정이 여러 작업에 걸쳐 있습니다: {', '.join(titles)}. ‘{titles[0]} 한 번 전으로 되돌려줘’처럼 작업을 하나씩 말씀해 주세요. 바꾼 것은 없습니다.",
                                              f"Those corrections belong to several pieces of work: {i18n.join(titles, 'en')}. Name one, like “{titles[0]}: undo the last one change”. Nothing was changed."))
    first = last[-1]
    back = history.first_values(a.repo, first.skill, a.repo.read_state(first.ref), a.repo.read_state(f"{first.sha}^"), first.ref,
                                request=", ".join(x.request for x in last))
    if back is None:
        return _tell(a, text, n, "undo", say("그때의 값이 지금과 같습니다. 바꾼 것은 없습니다.", "The values were the same then, so nothing was changed."))
    if times > len(taken):
        a._notices.append(say(f"바꾼 적이 {len(taken)}번뿐이라 처음 상태로 되돌렸습니다.", f"There were only {len(taken)} corrections, so this is the first state."))
    _log.info("req.%d takes back %s", n, back.request)
    claims = [c.clone() for _, c in back.before if c is not None and c.value is not None]
    if first.ref == "main":
        return a._correct_main(settled.Reading(back.skill, claims, []), text, n, bool(open_), back)
    return a._correct_open(next(t for t in open_ if t.branch == first.ref), claims, text, n, {"Undoes": back.request}, back)


def _back_to_first(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """Every value back to what it was when the work was first done, with one new correction."""
    say = inquiry._Words(a.lang)
    own = {s.name for s in settled.owners(a.skills, text)}
    found = []
    only = {cid for j in a._jobs() for cid in _inputs_named(text.lower(), j)}  # "수량만": the rest stays as it is now
    for t in a.open_tasks():
        if t.skill.settled and not t.corrects and (not own or t.skill.name in own):
            commits = a.repo.log(f"{t.base}..refs/heads/{t.branch}", n=inquiry.MAX_COMMITS)
            back = history.first_values(a.repo, t.skill, a.repo.read_state(t.branch), a.repo.read_state(commits[-1][0]), t.branch, sorted(only)) if commits else None
            if back:
                found.append((back, t))
    busy = {t.skill.name for t in a.open_tasks()}
    main = a.repo.read_state("main")
    held = [s for s in settled.jobs(a.skills, main) if s.name not in busy and (not own or s.name in own)]
    for s in held:
        first = _first_state(a, s)
        back = history.first_values(a.repo, s, main, first, "main", sorted(only)) if first is not None else None
        if back:
            found.append((back, None))
    if not found:
        if not held and not a.open_tasks():
            return None
        return _tell(a, text, n, "first", say("이미 처음 값 그대로입니다. 바꾼 것은 없습니다.", "Everything is as it was at first, so nothing was changed."))
    if len(found) > 1:
        titles = [b.skill.title_on("", main) for b, _ in found]
        return _tell(a, text, n, "which", say(f"처음 값으로 되돌릴 작업이 여럿입니다: {', '.join(titles)}. ‘{titles[0]} 처음 상태로 되돌려줘’처럼 하나를 말씀해 주세요.",
                                              f"Several pieces of work have changed: {i18n.join(titles, 'en')}. Name one, like “reset the {titles[0]} to the first values”."))
    back, task = found[0]
    claims = [c.clone() for _, c in back.before if c is not None and c.value is not None]
    if task is None:
        return a._correct_main(settled.Reading(back.skill, claims, []), text, n, bool(a.open_tasks()), back)
    return a._correct_open(task, claims, text, n, {}, back)


def _inputs_named(t: str, job: "inquiry.Job") -> List[str]:
    """The inputs of `job` that `t` names, by their labels or else by another name of two letters or more."""
    items = {i["id"]: job.skill.label(i["id"]).lower() for i in getattr(job.skill, "inputs", ())}
    full = [cid for cid, label in items.items() if label and settled._at(label, t)]
    return full or [s.cid for s in inquiry._spoken(t, job.skill, job.state) if s.cid in items and s.end - s.start > 1]


def _first_state(a: "Agent", skill: Any) -> Optional[State]:
    """The state main had right after the current piece of `skill`'s work was first merged."""
    commits = a.repo.first_parents("main", inquiry.MAX_COMMITS)
    prefix = "own." if skill.name == ownformula.NAME else skill.name + "." if skill.name.startswith("list") else ""
    if prefix:  # each value as it first came to main
        out = State()
        for sha, _ in reversed(commits):
            for c in a.repo.read_state(sha):
                if c.id.startswith(prefix) and "#" not in c.id and out.get(c.id) is None and c.value is not None:
                    out.put(c)
        return out
    n = earlier.current(skill, a.repo.read_state("main"), a.repo)
    for sha, parent in commits:
        opened = inquiry._opening(a.repo, sha, parent)
        if opened is not None and opened[1].get("Request") == f"req.{n}" and not opened[1].get("Corrects"):
            return a.repo.read_state(sha)
    return None


# --- formulas of the user's own -----------------------------------------------------------------------------------------------
_TROUBLE = {
    "syntax": ("괄호나 기호의 짝이 맞지 않아 계산식을 읽지 못했습니다. ‘이익 = 매출 - 원가’처럼 + - * / 와 괄호, %만 써 주세요.",
               "I can't read that formula: a bracket or a sign is missing. Use + - * /, brackets and %, like “profit = revenue - cost”."),
    "long": ("계산식이 너무 깁니다. 둘로 나눠 이름을 붙여 주세요.", "That formula is too long. Split it in two and give each part a name."),
    "deep": ("괄호가 너무 여러 겹입니다. 둘로 나눠 이름을 붙여 주세요.", "That formula has too many brackets inside each other. Split it in two."),
    "big": ("숫자가 너무 커서 계산할 수 없습니다. 1,000조 이하로 알려 주세요.", "A number in it is too large. Keep it under 10^15."),
    "root": ("음수의 제곱근이나 소수 제곱은 실수로 계산할 수 없습니다.", "A fractional power of a negative number is no real number."),
    "twice": ("같은 이름의 계산식이 두 개입니다. 이름을 다르게 정해 주세요.", "Two formulas have the same name. Give them different names."),
    "many": (f"계산식은 한 번에 {ownformula.MAX_FORMULAS}개까지 만들 수 있습니다.", f"I take at most {ownformula.MAX_FORMULAS} formulas at a time."),
}


def _define(a: "Agent", made: "ownformula.Definition", text: str, n: int) -> Optional[List["Answer"]]:
    """Keep the formulas of a message as claims and compute them; ask when one goes in a circle or names nothing known."""
    say = inquiry._Words(a.lang)
    if made.trouble:
        return _tell(a, text, n, "formula", say(*_TROUBLE[made.trouble]))
    own = next((s for s in a.skills if s.name == ownformula.NAME), None)
    ring = ownformula.circle(made, own)
    if ring:
        path = " → ".join(ring)
        return _tell(a, text, n, "formula", say(f"{path} 순서로 서로를 계산에 써서 값을 정할 수 없습니다. ‘{ring[0]}’, ‘{ring[1]}’ 중 하나의 값을 숫자로 알려 주세요.",
                                                f"These need each other to be worked out: {path}. Give me one of them as a number."))
    taken: Dict[str, str] = {}
    refs: Dict[str, str] = {}    # id -> the ref that holds it
    if own is not None:
        for cid in [*own._items, *own.work]:
            taken[ownformula._key(own.label(cid))] = cid
    jobs = [j for j in a._jobs() if j.skill.name != ownformula.NAME]
    defined = {ownformula._key(f.name) for f in made.formulas}
    for name in dict.fromkeys([x for f in made.formulas for x in (f.name, *f.names)]):
        key = ownformula._key(name)
        if key in taken:
            continue
        hits = [(j, cid) for j in jobs for cid in [_value_named(key, j)] if cid]
        if not hits:
            continue
        if key in defined:
            j, cid = hits[0]
            return _tell(a, text, n, "formula", say(f"{i18n.josa(name, '은/는')} 이미 {j.skill.title_on('', j.state)}의 값 이름입니다. 다른 이름으로 정해 주세요.",
                                                    f"“{name}” is already the name of a value of the {j.skill.title_on('', j.state)}. Please pick another name."))
        if any(ownformula._key(v) == key for v in made.values):
            continue
        if len({cid for _, cid in hits}) > 1:
            titles = [j.skill.title_on("", j.state) for j, _ in hits]
            return _tell(a, text, n, "formula", say(f"{i18n.josa(name, '이/가')} 여러 작업에 있습니다: {', '.join(titles)}. ‘{titles[0].split()[0]} {name}’처럼 어느 쪽인지 함께 적어 주세요.",
                                                    f"Several pieces of work have a “{name}”: {i18n.join(titles, 'en')}. Say which, like “{titles[0]} {name}”."))
        taken[key], refs[hits[0][1]] = hits[0][1], hits[0][0].ref
    claims = ownformula.claims_for(made, taken, n, f"req.{n}", 0, a.lang)
    branches = {r for r in refs.values() if r != "main"}
    task = next((t for t in a.open_tasks() if t.branch in branches), None)
    state = a.repo.read_state(task.branch if task else "main")
    for c in claims:
        state.put(c.clone())
    a._relink([state])
    skill = next((s for s in a.skills if s.name == ownformula.NAME), None)
    if skill is None:
        return _tell(a, text, n, "formula", say(*_TROUBLE["syntax"]))
    if task is not None:
        return a._correct_open(task, claims, text, n, {}, relation="k1")
    open_ = [t for t in a.open_tasks() if t.skill.name == ownformula.NAME]
    if open_:  # a formula that still waits for a value: this belongs to the same work
        return a._correct_open(open_[-1], claims, text, n, {}, relation="k1")
    return a._correct_main(settled.Reading(skill, claims, []), text, n, bool(a.open_tasks()))


def _value_named(key: str, job: "inquiry.Job") -> str:
    """The number of `job` that `key` names in full, the name of the work before it allowed ("견적 합계"), or ""."""
    state = inquiry._finish(job.skill, job.state.copy())
    said = [s for s in inquiry._spoken(key, job.skill, state) if inquiry._number(state.get(s.cid).value) and state.get(s.cid).status == CONFIRMED]
    if len({s.cid for s in said}) != 1:
        return ""
    left = (key[:said[0].start] + " " + key[said[0].end:]).split()
    title = job.skill.title_on("", state).lower().split()
    words = {w for t in getattr(job.skill, "triggers", ()) for w in t.split()} | set(title)
    return said[0].cid if all(w in words or w.rstrip("의") in words for w in left) else ""
