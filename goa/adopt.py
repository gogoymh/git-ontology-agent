"""Taking up what an answer worked out: "그걸로 하자", "적용해줘", "세 번째 걸로 해줘", "go with that".

The values come from the trailer of the last answer that offered some (goa.offers), however many questions were asked in
between, and go in as one ordinary correction: from the request that accepts them, with only what depends on them computed
again. When the work was changed since the offer the user is asked first, and with nothing on offer nothing is guessed.
This is the only place such words are read."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional

from . import earlier, i18n, inquiry, log, notes, settled, timeline, unread
from .ontology import ASSUMPTION, CONSTRAINT, Claim, same_value
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("adopt")
MAX_CHARS = 48
LOOK_BACK = 40       # how many answers are looked through for an offer
_YES = r"(?:(?:응+|어|네+|넵|예|그래요?|좋아요?|좋네요?|좋습니다|오케이|오키|ㅇㅋ|ok(?:ay)?|그럼|그러면|자|일단|아|음)[\s,.!~]+)*"
_WHICH = rf"(?:(?P<o>{'|'.join(inquiry._ORDINAL_KO)}|\d{{1,2}})\s?(?:번째|번)|(?P<last>마지막|맨 ?끝))\s*(?:거|것|걸|값|안|조건|경우|결과)?"
_THAT = r"(?:아까\s*|방금\s*|위에\s*|말한\s*|그\s*)*(?:그걸|그거|그것|그렇게|그대로|이걸|이거|이대로|이렇게|요걸|저걸|(?:그|이|방금|아까)\s*(?:값|조건|수량|단가|가격|금액|안|계산|결과|거|것|걸))(?:으로|로|대로)?"
_DO = r"(?:하자|합시다|하죠|해\s?(?:줘요?|주세요|줄래요?|요|라)|할게요?|하겠습니다|갈게요?|가자|가죠|가 ?줘|바꿔\s?(?:줘요?|주세요|줄래)?|바꾸자|변경\s?(?:해\s?(?:줘|주세요)|하자)?|수정해\s?(?:줘|주세요)|확정(?:해\s?(?:줘|주세요)|할게요?|하자|이요|이야)?|진행\s?(?:해\s?(?:줘|주세요)|하자|할게요?|시켜\s?줘)?|적용\s?(?:해\s?(?:줘|주세요)|하자|할게요?|부탁해요?)?|반영\s?(?:해\s?(?:줘|주세요)|하자|할게요?|부탁해요?)?|저장\s?해\s?(?:줘|주세요)|부탁해요?|부탁드려요|결정(?:할게요?|하자)?)"
_KO = lazy(rf"^\W*{_YES}(?:(?:{_THAT}|{_WHICH}(?:으로|로))\s*(?:그냥\s*|다\s*|바로\s*)?(?:{_DO})?|(?:진짜로\s*|실제로\s*|바로\s*|이제\s*)?(?P<only>적용|반영|확정|채택|진행|저장)\s*(?:해\s?(?:줘요?|주세요|줄래요?)|하자|할게요?|부탁해요?|합시다))\W*$")
_EN = lazy(rf"^\W*(?:(?:ok(?:ay)?|yes|yeah|yep|great|good|sure|perfect|fine|alright|all right|then|so)[\s,.!]+)*(?:please )?(?:let['’]?s )?"
           rf"(?:(?:go (?:ahead )?with|apply|use|take|do|adopt|keep|choose|pick|set|make|save) (?:(?:it|that|this|those|them|these)(?: (?:one|change|value|values|then|so|now|please|happen))*|(?:the )?(?:(?P<en>{'|'.join(inquiry._ORDINAL_EN)})|(?P<enlast>last))(?: (?:one|option|value))?)|make it so|go ahead(?: with (?:it|that))?|lock it in)(?: (?:please|then|now))*\W*$")
_NOT = lazy(r"지 ?마|말고|[?？]|면\b|\b(?:don['’]?t|do not|not|if)\b")


_BARE_EN = lazy(rf"^\W*(?:the )?(?:(?P<en>{'|'.join(inquiry._ORDINAL_EN)})|(?P<enlast>last)) (?:one|option)(?: please)?\W*$")   # "the third one"


class Wish(NamedTuple):
    which: int       # 0: the one there is; -1: the last of several
    points: bool     # it points at something ("그걸로"), rather than only telling to apply


def read(text: str) -> Optional[Wish]:
    """What `text` accepts, or None when it is not made of accepting words alone."""
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or _NOT.search(t):
        return None
    m = _KO.match(t) or _EN.match(t) or _BARE_EN.match(t)
    if not m:
        return None
    g = m.groupdict()
    if g.get("last") or g.get("enlast"):
        return Wish(-1, True)
    return Wish(timeline.ordinal(g.get("o") or g.get("en") or ""), not g.get("only"))


def _offered(a: "Agent") -> Optional[Dict[str, Any]]:
    """The newest offer in the answers: its request, the commit it was worked out on ("at"), and the sets of values."""
    try:
        rows = a.repo.log("answers", n=LOOK_BACK)
    except RuntimeError:
        return None
    for _, body in rows:
        tr = inquiry.trailers(body)
        if tr.get("Offers"):
            try:
                return {"request": tr.get("Request", ""), **json.loads(tr["Offers"])}
            except ValueError:
                _log.warning("the offer of %s could not be read", tr.get("Request"))
                return None
    return None


def take_up(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """The one set of values the last answer offered, put in; None when it offered none, or several."""
    last = notes.last(a)
    got = _offered(a) if last.get("Offers") else None
    return _put(a, text, n, got, got["sets"][0], inquiry._Words(a.lang)) if got is not None and len(got["sets"]) == 1 else None


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """The offer `text` accepts, put in as a correction; a question when it can't be; None for any other message."""
    held = unread.accepted(a, text, n)
    if held is not None:
        return held
    wish = read(text)
    if wish is None:
        return _may(a, text, n)
    last = notes.last(a)
    if any(last.get(k) for k in ("Unclear", "Waits", "Holds", "Clarify")):
        return None   # it answers the question that was just asked
    got, say = _offered(a), inquiry._Words(a.lang)
    tell = lambda ko, en: notes.tell(a, text, n, "which", say(ko, en))  # noqa: E731
    if _BARE_EN.match(text.lower()) and (got is None or len(got["sets"]) < 2):
        return None
    if got is None:
        if not a.offline or not a._jobs():
            return None
        _log.info("req.%d accepts something, but nothing was offered", n)
        return tell("무엇을 반영할지 알 수 없어 바꾸지 않았습니다. 가정해서 계산한 값이 없습니다. ‘수량을 30개로 바꿔줘’처럼 바꿀 값을 알려 주세요.",
                    "I can't tell what to apply, so nothing was changed: nothing was worked out as a what-if. Tell me the value to change, like “change the quantity to 30”.")
    sets = got["sets"]
    if wish.which > len(sets):
        return tell(f"계산해 드린 것은 {len(sets)}가지라 {i18n.ordinal(wish.which, 'ko')} 것이 없습니다. 바꾼 것은 없습니다.", f"I worked out only {len(sets)}, so there is no {i18n.ordinal(wish.which, 'en')} one. Nothing was changed.")
    if wish.which == 0 and len(sets) > 1:
        rows = "; ".join(f"{k}. {_line(a, x, say)}" for k, x in enumerate(sets, 1))
        return tell(f"어느 것으로 할까요? {rows}. ‘첫 번째 걸로 해줘’처럼 답해 주세요. 바꾼 것은 없습니다.", f"Which one? {rows}. Reply like “the first one”. Nothing was changed.")
    return _put(a, text, n, got, sets[wish.which - 1 if wish.which > 0 else -1 if wish.which < 0 else 0], say)


_MAY = lazy(r"^\W*(?:그럼\s*)?(?:그렇게|그걸로|그대로|그러면) ?(?:하면|되면)\s+(?P<what>.{1,30}?)(?:도|은|는|이|가)?\s*(?:돼|되나|될까|가능|할 ?수 ?있|줄 ?수 ?있|받을 ?수 ?있)[가-힣 ]*\W*$|^\W*(?:if so|then|in that case),? can (?:i|you|we) (?:also )?(?:get|give|add|have|change) (?:a |the )?(?P<en>[a-z ]{1,30}?)(?: too| as well)?\W*$")


_IF_SO = lazy(r"^\W*(?:그럼\s*)?(?:그렇게|그걸로|그대로) ?(?:하면|바꾸면)\s+(?P<q>.{2,40})$")
_HOW_MUCH = lazy(r"얼마나|비싸|싸지|싸져|늘어|줄어|총 ?얼마|^얼마")


def _then(a: "Agent", text: str, n: int, row: Dict[str, Any], job: "inquiry.Job", q: str) -> Optional[List["Answer"]]:
    """"그렇게 하면 부가세는 얼마야?": the question asked with the values on offer, which stay an offer."""
    say = inquiry._Words(a.lang)
    given = ", ".join(f"{i18n.josa(job.skill.label(cid), '을/를')} {i18n.josa(say.value(job.skill, cid, v), '으로/로')}" for cid, v in row["values"]) + " 하면 "
    for asked in (q, "합계는 얼마야?" if _HOW_MUCH.search(q) else ""):
        found = inquiry.answer(given + asked, [job], a.skills, a.repo, a.lang) if asked else None
        if found is not None:
            return notes.tell(a, text, n, found.kind, found.text, found.ref)
    return None


def _may(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """"그렇게 하면 할인도 돼?": a question about another condition beside the offer, which accepts nothing."""
    m = _MAY.match(" ".join(text.lower().split())) if a.offline else None
    q = _IF_SO.match(" ".join(text.split())) if a.offline and not m else None
    got = _offered(a) if m or q else None
    job = _job(a, got["sets"][0]) if got else None
    if q and got and job is not None and len(got["sets"]) == 1:
        return _then(a, text, n, got["sets"][0], job, q.group("q"))
    if not m or not got or job is None:
        return None
    ids = timeline.inputs_in(m.group("what") or m.group("en"), job)
    c = job.state.get(ids[0]) if ids else None
    if c is None:
        return None
    say = inquiry._Words(a.lang)
    label, line = c.label or c.id, _line(a, got["sets"][0], say)
    return notes.tell(a, text, n, "what-if", say(f"네, {label}도 함께 정할 수 있습니다. 지금 {i18n.josa(label, '은/는')} {say.value(job.skill, c.id, c.value)}입니다. ‘{line}, {label} 10이면 얼마야?’처럼 물으면 함께 계산합니다. 아직 바꾼 것은 없습니다.",
                                                 f"Yes, the {label} can be set as well. It is {say.value(job.skill, c.id, c.value)} now. Ask with both values to see the result. Nothing was changed yet."), job.ref)


def _job(a: "Agent", row: Dict[str, Any]) -> Optional["inquiry.Job"]:
    """The work an offer was made for, where it is now: an open request may have been merged since."""
    jobs = a._jobs()
    found = [j for j in jobs if j.skill.name == row["skill"]]
    if found:
        return found[0]
    skill = earlier.called(row["skill"], a.skills)
    main = a.repo.read_state("main")
    return inquiry.Job(skill, main, "main") if skill is not None and any(main.get(cid) is not None for cid, _ in row["values"]) else None


def _line(a: "Agent", row: Dict[str, Any], say: Any) -> str:
    job = _job(a, row)
    return ", ".join(f"{job.skill.label(cid)} {say.value(job.skill, cid, v)}" for cid, v in row["values"]) if job is not None else ""


def _put(a: "Agent", text: str, n: int, got: Dict[str, Any], row: Dict[str, Any], say: Any) -> List["Answer"]:
    job = _job(a, row)
    if job is None:
        return notes.tell(a, text, n, "which", say("계산했던 작업이 지금은 없어 반영하지 않았습니다. 바꾼 것은 없습니다.", "The work it was worked out for is gone, so nothing was changed."))
    now, items = job.state, {i["id"]: i for i in getattr(job.skill, "inputs", ())}
    line, ids = _line(a, row, say), [cid for cid, _ in row["values"]]
    then = a.repo.read_state(got["at"])
    held = lambda s: {c.id: c.value for c in s if c.type in (CONSTRAINT, ASSUMPTION) and "#" not in c.id and job.skill.names(c.id)}  # noqa: E731
    was, has = held(then), held(now)
    moved = [cid for cid in {**was, **has} if cid not in was or cid not in has or not same_value(was[cid], has[cid])]
    if moved and not all(cid in has and same_value(has[cid], v) for cid, v in row["values"]):
        names = ", ".join(dict.fromkeys(f"{(now.get(c) or then.get(c)).label or c}" for c in moved[:3]))
        _log.info("req.%d accepts an offer made before %s changed: asked first", n, moved)
        return notes.tell(a, text, n, "which", say(f"계산해 드린 뒤에 {i18n.josa(names, '이/가')} 바뀌었습니다. 지금 조건에 {i18n.josa(line, '을/를')} 그대로 넣을까요? 넣으려면 ‘{_order(job, row, say)}’라고 보내 주세요. 아직 바꾼 것은 없습니다.",
                                                   f"The {names} changed after I worked that out. To put in {line} all the same, say “{_order(job, row, say)}”. Nothing was changed yet."), job.ref)
    claims = []
    for cid, v in row["values"]:
        c = now.get(cid)
        claims.append(Claim(cid, c.type if c is not None else items.get(cid, {}).get("type", ASSUMPTION), v, f"req.{n}", label=(c.label if c is not None else "") or job.skill.label(cid)))
    _log.info("req.%d takes up what %s worked out: %s", n, got["request"], ids)
    a._notices.append(say(f"{say.nth(got['request'])}에서 계산한 값을 반영했습니다.", f"These are the values worked out in {say.nth(got['request'])}."))
    if job.ref == "main":
        return a._correct_main(settled.Reading(job.skill, claims, []), text, n, bool(a.open_tasks()))
    task = next(x for x in a.open_tasks() if x.branch == job.ref)
    return a._correct_open(task, claims, text, n, {})


def _order(job: "inquiry.Job", row: Dict[str, Any], say: Any) -> str:
    """The plain order that sets these values."""
    if say.ko:
        return ", ".join(f"{i18n.josa(job.skill.label(cid), '을/를')} {i18n.josa(say.value(job.skill, cid, v), '으로/로')}" for cid, v in row["values"]) + " 바꿔줘"
    return "change " + " and ".join(f"the {job.skill.label(cid)} to {say.value(job.skill, cid, v)}" for cid, v in row["values"])


__all__ = ["Wish", "answer", "read", "take_up"]
