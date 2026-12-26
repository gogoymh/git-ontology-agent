"""Changes that wait for something: "고객이 승인하면 수량 30개로 바꿔줘", then "고객이 승인했어".

A condition only the user can say has come true is kept with its change as two claims on main, `wait.<n>` (the condition) and
`wait.<n>.do` (the change, in the user's words). Nothing computed depends on them. The message that says the condition came true
applies the change as one ordinary correction, read against the values there are then. Whether a message waits, fulfils a
condition, or tells something not decided is judged in goa.speech; this module only keeps and applies.

To know what a change would set without setting it, it is read as usual with `a._now.waits` on: the first step that would write
or answer raises `Caught` instead, before anything is written (see `stop`)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Sequence

from . import i18n, inquiry, limits, lists, log, notes, speech, unread
from .intake import Message, whole
from .ontology import CONSTRAINT, Claim
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("waiting")
PREFIX = "wait."
_NOW = lazy(r"^\W*(?:이제|지금|그냥|바로|조건 ?없이)\s*(?:그거|그 ?변경|조건부 ?변경)?(?:을|를)?\s*(?:적용|반영|진행)해?\s?(?:줘|주세요)\W*$|^\W*(?:apply|do) it now\W*$")


class Caught(Exception):
    """What a message was about to do: the claims it would set, or none when it would do something else."""

    def __init__(self, skill: Any = None, claims: Sequence[Claim] = (), strange: Sequence[str] = (), writes: bool = False) -> None:
        super().__init__("caught")
        self.skill, self.claims, self.strange, self.writes = skill, list(claims), list(strange), writes


def stop(a: "Agent", skill: Any = None, claims: Sequence[Claim] = (), strange: Sequence[str] = (), writes: bool = False) -> None:
    """Called where something is about to be written or answered: nothing happens after it while a change is only being read."""
    if getattr(a._now, "waits", False):
        raise Caught(skill, claims, strange, writes)


def _would(a: "Agent", text: str) -> Caught:
    """What `text` would do now, with nothing done."""
    kept = (a.n, list(a._notices), a._incoming, a.pending)
    a._now.waits = True
    try:
        a._read(text)
        return Caught()
    except Caught as e:
        return e
    finally:
        a._now.waits = False
        a.n, a._notices, a._incoming, a.pending = kept


def _open(a: "Agent") -> List[Claim]:
    return [c for c in notes.kept(a.repo.read_state("main"), PREFIX) if not c.id.endswith(".do")]


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """The answer to a message that waits, says that something came true, or tells a value that is not decided."""
    if getattr(a._now, "waits", False) or not a.n or len(text) > 400:
        return None
    rows = _open(a)
    for c in reversed(rows):
        come = True if len(rows) == 1 and _NOW.match(text) else speech.fulfils(text, str(c.value))
        if come is not None:
            return _come(a, text, c, come)
    got = speech.waiting(text)
    if got is not None and not _stage(a, got.until):
        return _keep(a, text, got)
    got_ = _weighed(a, text)
    if got_ is not None:
        return got_
    if limits.caps(text) and a._jobs():
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        got_ = limits.answer(a, text, a.n)
        if got_ is not None:
            return got_
        a.n -= 1
        a._incoming = None
    if speech.open_still(text.lower()).kind and _one(text) and not _dated(a) and a._jobs():
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        from . import heard
        got_ = heard.answer(a, text, a.n)
        if got_ is not None:
            return got_
        a.n -= 1
        a._incoming = None
    return None


_TWO = lazy(r"^(?P<a>.*\d.*?(?:[가-힣]고|이랑|,))\s+(?P<b>.*\d.*?)(?P<stem>[가-힣]+?)(?:으)?면\s*(?P<q>[^\d]{0,40})[?？]\W*$")


def _weighed(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """"단가 10% 올리고 수량 10% 줄이면 이득이야?": both changes supposed together, none of them made."""
    from . import orders, together
    m = _TWO.match(text)
    ends = {k: v for k, v in orders._ENDS}
    if not m or m.group("stem") not in ends:
        return None
    claims: List[Claim] = []
    skill = None
    for part in [*together.split(m.group("a") + " ."), f"{m.group('b')}{ends[m.group('stem')]}"]:
        if not part.strip(" ."):
            continue
        would = _would(a, Message(part.strip(" ."), part, False))
        if not would.claims or skill is not None and would.skill is not skill:
            return None
        skill = would.skill
        claims += would.claims
    job = next((j for j in a._jobs() if j.skill is skill or j.skill.name == skill.name), None)
    said = inquiry.suppose(text.lower(), job, claims, [], inquiry._Words(a.lang)) if job is not None else None
    if not said:
        return None
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    return notes.tell(a, text, a.n, "advice", said, job.ref)


def _one(text: str) -> bool:
    from . import together
    return len(together.split(text)) == 1


def _dated(a: "Agent") -> bool:
    """Whether the only work there is counts days, where "다음 주부터" is a value and no later time."""
    jobs = a._jobs()
    return bool(jobs) and all(getattr(j.skill, "kind", "") == lists.PLAN or j.skill.name == "trip" for j in jobs)


def _stage(a: "Agent", until: str) -> bool:
    """Whether the condition is the end of a stage of a schedule: "기획 끝나면 바로 디자인 5일" says where it goes."""
    return any(getattr(j.skill, "kind", "") == lists.PLAN and any(x in until for _, x in j.skill.items) for j in a._jobs())


def _keep(a: "Agent", text: str, got: "speech.Waiting") -> Optional[List["Answer"]]:
    say = inquiry._Words(a.lang)
    order = Message(got.then, got.then, getattr(text, "redacted", False))
    would = _would(a, order)
    if not would.claims and not would.writes:
        return None
    a.n += 1
    n = a.n
    a._incoming = (f"req.{n}", text)
    if would.strange:
        return unread.hold(a, text, n, would.strange, say("그 말을 빼고 조건부 변경으로 적어 두려면", "To keep the change without it,"), str(text))
    skill = would.skill
    main = {c.id: c for j in a._jobs() if j.skill is skill for c in j.state}
    rows = [((main[c.id].label if c.id in main else c.label) or c.id, say.value(skill, c.id, c.value)) for c in would.claims if c.value is not None and not isinstance(c.value, bool)]
    what = ", ".join(f"{k} {v}" for k, v in rows[:4])
    now = ", ".join(f"{main[c.id].label or c.id} {say.value(skill, c.id, main[c.id].value)}" for c in would.claims[:4] if c.id in main and main[c.id].value is not None)
    claims = [Claim(f"{PREFIX}{n}", CONSTRAINT, got.until, label=say("조건", "condition")),
              Claim(f"{PREFIX}{n}.do", CONSTRAINT, got.then, label=what or say("조건부 변경", "change that waits"), depends_on=[f"{PREFIX}{n}"])]
    _log.info("req.%d waits for %r: %s", n, got.until, [(c.id, c.value) for c in would.claims])
    return notes.keep(a, text, n, "a change that waits", say(
        f"‘{got.until}’이라는 조건이 있어 지금은 바꾸지 않았습니다. 조건이 이루어졌다고 알려 주시면 {i18n.josa(what, '을/를') + ' 반영하겠습니다' if what else '말씀대로 하겠습니다'}." + (f" 지금은 {now}입니다." if now else ""),
        f"That waits for “{got.until}”, so I changed nothing yet. Tell me when it has happened and I will {'set ' + what if what else 'do it'}." + (f" It is {now} now." if now else "")), claims)


def _come(a: "Agent", text: str, c: Claim, come: bool) -> Optional[List["Answer"]]:
    """The condition `c` came true: its change, as one correction. It will not: the change is dropped."""
    say = inquiry._Words(a.lang)
    do = a.repo.read_state("main").get(c.id + ".do")
    if do is None:
        return None
    if not come:
        a.n += 1
        a._incoming = (f"req.{a.n}", text)
        return notes.keep(a, text, a.n, "a change that waits", say(f"그렇다면 조건부로 적어 둔 변경({do.value})은 하지 않겠습니다. 값은 그대로입니다.",
                                                                   f"Then the change that waited for it ({do.value}) is dropped. Every value stays."), drop=[c.id, do.id])
    _log.info("what %s waited for has happened: %s", c.from_, do.value)
    a._notices.append(say(f"{say.nth(c.from_)}에서 ‘{c.value}’ 하기로 한 변경입니다.", f"This is the change of {say.nth(c.from_)} that waited for “{c.value}”."))
    a._now.all_read, a._now.fulfils = True, (c.id, do.id)
    try:
        out = a._read(Message(str(do.value), f"{whole(text)} ({do.value})", getattr(text, "redacted", False)))
        if a._now.fulfils == "elsewhere":   # it went into open work, whose branch began before the condition was said
            notes.store(a, text, a.n, "a change that waited", drop=[c.id, do.id])
        return out
    finally:
        a._now.all_read, a._now.fulfils = False, ()


def settle(a: "Agent", state: Any) -> None:
    """Take the change that is being applied off the list of `state`, in the commit that applies it."""
    ids = getattr(a._now, "fulfils", ()) or ()
    if ids and ids != "elsewhere":
        there = [i for i in ids if state.get(i) is not None]
        notes.put(state, (), there)
        a._now.fulfils = () if there else "elsewhere"


__all__ = ["Caught", "PREFIX", "answer", "settle", "stop"]
