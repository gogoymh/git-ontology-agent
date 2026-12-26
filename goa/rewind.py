"""Back to a point in time, one change taken back and the rest kept, and questions about what was so earlier.

    두 번째 요청 상태로 돌아가줘                 every input of the work as that request left it
    수량 변경은 취소하고 할인만 유지해줘           one change put back, unless something changed it again since
    할인 넣기 전 총액은 얼마였어?                 read from the commit of that point, with its request
    수량을 몇 번 바꿨어? 총액이 어떻게 변해왔어?    the changes one by one
    두 번째 요청이 뭐였지?                       what the user wrote then

What point a sentence means is read in goa.timeline alone. Going back is one new correction, so only what depends on the
inputs it changes is computed again; when no such point is found, the user is asked and nothing is taken back instead."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Sequence, Tuple

from . import earlier, history, i18n, inquiry, log, notes, settled, timeline
from .ontology import Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("rewind")
MAX_CHARS = 160
_BACK = lazy(r"(?:으로|로|때로)\s*(?:다시\s*|좀\s*)?(?:되돌|돌아가|돌려|복구|가자|가 ?줘|바꿔|맞춰|해 ?(?:줘|주세요))|\b(?:go|get|bring|take|put|roll|switch|change|reset|restore|revert|return)\b.{0,30}\b(?:back|to|before|after)\b|\b(?:restore|revert|return)\b")
_AGAIN = lazy(r"(?:걸|것|거|상태|때)(?:으)?로\s*(?:다시\s*)?(?:되돌|돌아가|돌려|복구|해 ?줘|하자|가자)")
_TAKE = r"(?:취소|되돌|원래대로|원위치|물러|물리|없던 ?(?:일|걸)|무르|빼고|빼 ?줘|철회)"
_ONE_NTH = lazy(rf"(?P<o>{'|'.join(inquiry._ORDINAL_KO)}|\d{{1,3}})\s?번째\s*(?:에\s*)?(?:요청|메시지|정정|변경|수정|바꾼 ?(?:거|것)|거|것)(?:만|은|는|을|를)?\s*(?:만\s*)?{_TAKE}"
                rf"|\b(?:undo|cancel|revert|take back|drop)\b (?:only |just )?(?:my |the )?(?P<en>{'|'.join(inquiry._ORDINAL_EN)}) (?:request|change|correction|message)\b")
_ONE_INPUT = lazy(rf"(?P<what>[가-힣A-Za-z][가-힣A-Za-z ]{{0,14}}?)\s*(?P<mark>(?:변경|수정|정정|바꾼 ?(?:거|것)|바꾼|고친 ?(?:거|것)|넣은 ?(?:거|것)|올린 ?(?:거|것)|내린 ?(?:거|것)|적용한 ?(?:거|것)|적용)(?:만|은|는|을|를)?|만)\s*(?:다시\s*)?{_TAKE}"
                  r"|\b(?:undo|cancel|revert|take back|roll back)\b (?:only |just )(?:the )?(?P<en>[a-z][a-z ]{1,20}?)(?: (?:change|update|correction))?(?:\W*$|,| and| but)"
                  r"|\b(?:undo|cancel|revert|take back|roll back)\b (?:the )?(?P<en2>[a-z][a-z ]{1,20}?)(?: (?:change|update|correction))?,? (?:and|but) (?:keep|leave)\b")
_KEEP = lazy(r"(?:나머지|다른 ?(?:거|것|건)|[^\s,]{1,12}(?:만|은|는|도))\s*(?:는|은)?\s*(?:그대로|유지|남겨|냅둬|놔 ?둬|둬)[가-힣 ]*|\b(?:and|but) (?:keep|leave) [a-z ]+")
_NOT = lazy(r"[?？]|되돌리면|취소하면|할 ?수 ?있|지 ?마|\bif\b|\bdon['’]?t\b|\bcan (?:i|you)\b")
_SAID_KO = r"(?:뭐|뭘|무엇|무슨|어떤|어떻게)"
_WHAT_SAID = lazy(rf"(?:(?P<o>{'|'.join(inquiry._ORDINAL_KO)}|\d{{1,3}})\s?번째(?:에|로)?\s*(?P<of>요청|메시지|질문|말|답변?|대답)?(?:이|은|는|으로|에서)?|(?P<first>맨 ?처음|처음|제일 ?먼저)(?:에|으로)?)\s*(?:내가\s*|제가\s*|한\s*)?(?:말\s*|요청\s*|답\s*)?(?:이|은|을)?\s*{_SAID_KO}(?:였|라고|이었|지|야|인|했|요청|물|부탁|말|시켰)"
                  rf"|\bwhat (?:did i (?:ask|say|request|write|tell you)|was my)(?: for)? (?:in )?(?:my )?(?P<en>{'|'.join(inquiry._ORDINAL_EN)})\b")
_WHAT_ANSWERED = lazy(rf"(?:(?P<o>{'|'.join(inquiry._ORDINAL_KO)}|\d{{1,3}})\s?번째|(?P<first>맨 ?처음|처음))\s*(?:에|요청에|질문에|메시지에|말에)?\s*(?:뭐라고|어떻게|뭐로)\s*(?:답|대답)|\bwhat did you (?:answer|say|reply)(?: to| in)? (?:my |the )?(?P<en>{'|'.join(inquiry._ORDINAL_EN)})\b")
_ALL_ASKED = lazy(r"(?:지금까지|여태|이제까지|그동안|오늘)\s*(?:내가\s*|제가\s*)?(?:뭘|무엇을|뭐|무슨|어떤)\s*(?:걸|것을|일을|거를)?\s*(?:부탁|요청|시켰|시킨|말했|물어|했)|내가\s*(?:지금까지|여태|그동안)\s*(?:뭘|무엇을|뭐|부탁|요청)|\bwhat (?:have i|did i) (?:asked?|requested?|tell|told|say|said)(?: you)?(?: for| to do)?(?: so far| until now| up to now)\b|\blist (?:all )?my requests\b")
_TIMES = lazy(r"몇\s?(?:번|차례|회)(?:이나|을)?\s*(?:바꿨|바뀌|바꾼|고쳤|고친|수정|변경|정정)|\bhow many times (?:did|have|has|was)\b.*\bchang")
_COURSE = lazy(r"어떻게\s*(?:(?:변해|바뀌어|달라져|바꿔)\s*(?:왔|온)|변했|바뀌었|달라졌|변화했)|(?:변화|변경|바뀐)\s*(?:과정|추이|순서|흐름|이력)|\bhow (?:did|has|have) (?:the )?[a-z ]{1,24}? (?:change[ds]?|evolved?|go|moved?)\b|\bhistory of (?:the )?[a-z ]+")
_WHEN = lazy(r"언제\s*(?P<a>[^?？]{1,20}?)\s*(?:넣|바꿨|바꾼|고쳤|적용|변경|올렸|내렸|수정|추가)|(?P<b>[가-힣 ]{1,14}?)(?:을|를|은|는|이|가)?\s*언제\s*(?:넣|바꿨|바꾼|고쳤|적용|변경|올렸|내렸|수정|추가|바뀌)|\bwhen did (?:i|we|you) (?:add|apply|change|set|put in|raise|lower) (?:the |a )?(?P<en>[a-z ]{1,24})")
_WITHOUT = lazy(r"(?P<what>[가-힣 ]{1,14}?)(?:을|를|은|는)?\s*(?:안|못)\s*(?:넣|바꿨|바꾸|했|하|올렸|내렸|적용|고쳤|줄였|늘렸)[가-힣]*(?:으면|면|다면)|(?P<w3>[가-힣 ]{1,14}?)(?:을|를|은|는)?\s*(?:넣|바꾸|하|올리|내리|적용하|고치|줄이|늘리)지 ?(?:않|안)았(?:으면|다면)|(?P<w2>[가-힣 ]{1,14}?)(?:이|가)?\s*(?:없었으면|없었다면|아니었으면)|\bwithout the (?P<en>[a-z ]{1,20}?)(?: change)?(?=\W*$|,| what| how)|\bif i (?:hadn['’]?t|had not) (?:added|applied|changed|set|raised|lowered) (?:the )?(?P<en2>[a-z ]{1,20}?)(?=\W*$|,)")
_ALL_CHANGES = lazy(r"(?:바뀐|바꾼|변경된|변경한|고친|수정한|달라진)\s*(?:거|것|건|내용|점|값|부분|내역|데)(?:들)?(?:을|를|만|이|은)?\s*(?:다\s*|전부\s*|모두\s*|좀\s*)*(?:정리|알려|보여|뭐|무엇|있|요약|나열)|(?:변경|수정|정정)\s*(?:내역|이력|사항|기록)|\b(?:list|show|what are|sum up|summari[sz]e)\b.{0,20}\bchanges\b|\bwhat (?:has |have |did i )?changed?(?: so far)?\W*$")
_ORIGIN = lazy(r"^\W*(?:그럼\s*|근데\s*)?(?:원래|처음에?|맨 ?처음에?|바꾸기 ?전에?)(?:는|은|엔)?\s*(?:어디|뭐|무엇|몇|언제|얼마)[가-힣 ]*\W*$|^\W*(?:where|what) was it (?:originally|at first|before)\W*$")
_BARE_WHY = lazy(r"^\W*(?:근데\s*|그런데\s*)?(?:이거|이게|이건|그거|그게|저게|결과가|이 ?(?:값|금액|결과|숫자)(?:은|는|이|가)?)?\s*(?:왜|어떻게(?!\s*(?:돼|되(?!었|게)|진행|하|해|지내|가))|어째서|무슨 ?근거로|뭘 ?근거로|근거가 ?뭐|어디서)\s*(?:(?:이렇게|그렇게|이런 ?값이|이 ?값이|[₩$]?\d[\d,.]*\s?(?:만|억)?\s?(?:원|개|일|%)?(?:이|가)?)\s*)?(?:나왔|나온|된|계산|이야|야|인|이지|이에요|예요)?[가-힣 ]*\W*$|^\W*(?:why|how) (?:is|did|does) (?:it|this|that) (?:come out|turn out|like|end up)[a-z ]*\W*$")


def keeps_whole(text: str) -> bool:
    """Whether `text` is one wish though it has two clauses: what to take back, and what to leave."""
    t = text.lower()
    return len(t) <= MAX_CHARS and bool(_KEEP.search(t)) and bool(re.search(_TAKE, t) or re.search(r"\b(?:undo|cancel|revert|take back|roll back)\b", t))


def _jobs(a: "Agent", text: str) -> List["inquiry.Job"]:
    """The work `text` can be about: what it names, else all of it, the newest first."""
    jobs = [j for j in a._jobs() if j.skill.settled]
    own = {s.name for s in settled.owners(a.skills, text)}
    return [j for j in jobs if j.skill.name in own] or jobs


def _numbered(a: "Agent", n: int) -> str:
    return inquiry._Words(a.lang).nth(f"req.{n}")


def _show(job: "inquiry.Job", cid: str, v: Any, say: Any) -> str:
    return say("없음", "none") if v is None else say.value(job.skill, cid, v)


# --- changes ---------------------------------------------------------------------------------------------------------------
def change(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """Going back to a point, or taking back one change; None for anything else."""
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or _NOT.search(t) or not a._jobs():
        return None
    return _one_back(a, t, text, n) or _to_point(a, t, text, n)


def _put(a: "Agent", text: str, n: int, back: "inquiry.Correction") -> List["Answer"]:
    claims = [c.clone() for _, c in back.before if c is not None and c.value is not None]
    if back.branch == "main":
        return a._correct_main(settled.Reading(back.skill, claims, []), text, n, bool(a.open_tasks()), back)
    task = next(x for x in a.open_tasks() if x.branch == back.branch)
    return a._correct_open(task, claims, text, n, {"Undoes": back.request} if back.request else {}, back)


def _to_point(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    if not (_BACK.search(t) or _AGAIN.search(t)) or not timeline.speaks(t):
        return None
    say = inquiry._Words(a.lang)
    found, lost = [], ""
    for job in _jobs(a, text):
        ms = timeline.moments(a, job)
        p = timeline.read(t, job, ms)
        if p is None:
            continue
        if p.at < 0:
            lost = lost or p.said
            continue
        found.append((job, ms, p))
    if not found:
        if not lost:
            return None
        _log.info("req.%d: no such point (%s), nothing taken back", n, lost)
        return notes.tell(a, text, n, "which", say(f"‘{lost}’에 맞는 때를 찾지 못해 아무것도 바꾸지 않았습니다. ‘두 번째 요청 상태로 되돌려줘’처럼 몇 번째 요청인지 알려 주세요.",
                                                   f"I found no such point (“{lost}”), so nothing was changed. Tell me which request, like “go back to my second request”."))
    moved = [(job, ms, p, back) for job, ms, p in found for back in [history.first_values(a.repo, job.skill, a.repo.read_state(job.ref), ms[p.at].state, job.ref)] if back is not None]
    if not moved:
        return notes.tell(a, text, n, "undo", say("그때의 값이 지금과 같습니다. 바꾼 것은 없습니다.", "The values were the same then, so nothing was changed."))
    if len(moved) > 1:
        titles = [job.skill.title_on("", job.state) for job, *_ in moved]
        return notes.tell(a, text, n, "which", say(f"그 뒤에 바뀐 작업이 여럿입니다: {', '.join(titles)}. 어느 작업을 되돌릴지 이름을 함께 말씀해 주세요. 바꾼 것은 없습니다.",
                                                   f"Several pieces of work changed since: {i18n.join(titles, 'en')}. Name the one to take back. Nothing was changed."))
    job, ms, p, back = moved[0]
    a._notices.append(say(f"{_numbered(a, ms[p.at].n)}을 마쳤을 때의 값으로 되돌립니다.", f"This goes back to how {_numbered(a, ms[p.at].n)} left it."))
    _log.info("req.%d goes back to req.%d of %s", n, ms[p.at].n, job.skill.name)
    return _put(a, text, n, back)


def _one_back(a: "Agent", t: str, text: str, n: int) -> Optional[List["Answer"]]:
    say = inquiry._Words(a.lang)
    m = _ONE_NTH.search(t)
    if m:
        k = timeline.ordinal(m.group("o") or m.group("en"))
        for job in _jobs(a, text):
            ms = timeline.moments(a, job)
            i = next((i for i, x in enumerate(ms) if x.n == k), -1)
            if i == 0:
                return notes.tell(a, text, n, "which", say(f"{_numbered(a, k)}은 {i18n.josa(job.skill.title_on('', job.state), '을/를')} 시작한 요청이라 그것만 되돌릴 수 없습니다. 작업을 지우려면 ‘{job.skill.title_on('', job.state)} 지워줘’라고 보내 주세요.",
                                                           f"{_numbered(a, k)[:1].upper() + _numbered(a, k)[1:]} began this work ({job.skill.title_on('', job.state)}), so it can't be taken back alone. Nothing was changed."))
            if i > 0:
                return _restore(a, text, n, job, ms, i, [c.cid for c in ms[i].changes])
        if k > n - 1:
            return notes.tell(a, text, n, "which", say(f"{_numbered(a, k)}은 아직 없습니다. 바꾼 것은 없습니다.", f"There is no {_numbered(a, k)[5:]} yet, so nothing was changed."))
        return notes.tell(a, text, n, "which", say(f"{_numbered(a, k)}에서 바뀐 값이 없어 되돌릴 것이 없습니다.", f"Nothing was changed in {_numbered(a, k)}, so there is nothing to take back.")) if a._jobs() else None
    rest = _KEEP.sub(" ", t)
    m = _ONE_INPUT.search(rest) or (_ONE_INPUT.search(t) if t.isascii() else None)
    if not m:
        return None
    what = m.group("what") or m.group("en") or m.group("en2") or ""
    if m.group("mark") == "만" and rest == t and re.search(r"빼", m.group()):
        return None   # "책상만 빼줘": an item goes, no change of it
    for job in _jobs(a, text):
        ms = timeline.moments(a, job)
        ids = timeline.inputs_in(what, job)
        i = timeline._last(ms, ids) if ms and ids else -1
        if i > 0:
            return _restore(a, text, n, job, ms, i, [c.cid for c in ms[i].changes if c.cid in ids])
    return None


def _restore(a: "Agent", text: str, n: int, job: "inquiry.Job", ms: Sequence["timeline.Moment"], i: int, ids: Sequence[str]) -> List["Answer"]:
    """Put back what `ids` held before the moment `i`; a value something has changed again since is left alone."""
    say, now = inquiry._Words(a.lang), a.repo.read_state(job.ref)
    req = f"req.{ms[i].n}"
    again = [(c.cid, m.n) for m in ms[i + 1:] for c in m.changes if c.cid in ids]
    label = lambda cid: (now.get(cid) or ms[i].state.get(cid)).label or cid  # noqa: E731
    if again:
        cid, k = again[-1]
        held = now.get(cid)
        _log.info("req.%d: %s of %s was changed again by req.%d, left alone", n, cid, req, k)
        return notes.tell(a, text, n, "undo", say(f"{i18n.josa(label(cid), '은/는')} {_numbered(a, k)}에서 다시 바뀌어 {_show(job, cid, held.value if held else None, say)}입니다. 되돌리면 그 변경까지 사라지므로 바꾸지 않았습니다. 원하는 값을 직접 알려 주세요.",
                                                  f"The {label(cid)} was changed again in {_numbered(a, k)} and is {_show(job, cid, held.value if held else None, say)} now. Taking this back would lose that too, so nothing was changed. Tell me the value you want."), job.ref)
    before = {c.cid: c.old for c in ms[i].changes}
    past = ms[i - 1].state
    rows: List[Tuple[str, Optional[Claim]]] = []
    for cid in ids:
        was = past.get(cid)
        if was is None and before.get(cid) is not None:
            was = now.get(f"{cid}#{ms[i - 1].n}")
        rows.append((cid, was.clone() if was is not None and before.get(cid) is not None else None))
    kept = [c for c in now if "#" not in c.id and job.skill.names(c.id) and c.id not in job.skill.produces and c.id not in ids and c.source_ref != "default"]
    if len(ms) > 2 and kept:
        a._notices.append(say(f"{_numbered(a, ms[i].n)}에서 바꾼 것만 되돌리고 나머지는 그대로 둡니다.", f"Only what {_numbered(a, ms[i].n)} changed goes back; the rest stays."))
    _log.info("req.%d takes back %s of %s only", n, list(ids), req)
    return _put(a, text, n, inquiry.Correction(req, job.ref, job.skill, rows, [c.id for c in past if "#" in c.id]))


# --- questions ---------------------------------------------------------------------------------------------------------------
def ask(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """An answer read from the history, or None. Nothing is changed."""
    t = " ".join(text.lower().split())
    if len(t) > MAX_CHARS or not a.repo.rev("answers"):
        return None
    say = inquiry._Words(a.lang)
    said = _talked(a, t, n, say)
    if said:
        return notes.tell(a, text, n, "history", said)
    jobs = _jobs(a, text)
    if not jobs:
        return None
    if _BARE_WHY.match(t):
        got = inquiry.answer("왜 이렇게 나왔어?" if say.ko else "why?", jobs[:1], a.skills, a.repo, a.lang)
        if got is not None:
            return notes.tell(a, text, n, "why", got.text + _given(jobs[0], got.text, say), got.ref)
    if not (any(x.search(t) for x in (_TIMES, _COURSE, _WHEN, _WITHOUT, _ALL_CHANGES, _ORIGIN)) or timeline.speaks(t) and (inquiry._asks(t) or re.search(r"얼마|몇|[?？]", t))):
        return None
    for job in jobs:
        ms: List[timeline.Moment] = timeline.moments(a, job)
        for read in (_course, _times, _when, _without, _changes, _origin, _value_then) if ms else ():
            got_ = read(a, t, job, ms, say)
            if got_:
                _log.info("req.%d asks %s of %s", n, read.__name__.strip("_"), job.skill.name)
                return notes.tell(a, text, n, "history", got_, job.ref)
    return None


def _given(job: "inquiry.Job", said: str, say: Any) -> str:
    """Every condition the result stands on, the defaults named as such."""
    state = inquiry.done(job)
    rows = [(i["id"], state.get(i["id"])) for i in getattr(job.skill, "inputs", ())]
    line = ", ".join(say.named(job.skill, state, cid, c.value) + (say("(기본값)", " (default)") if c.source_ref == "default" else "") for cid, c in rows if c is not None and c.value is not None)
    return say(f" 쓴 조건: {line}.", f" The conditions: {line}.") if line else ""


def _talked(a: "Agent", t: str, n: int, say: Any) -> str:
    """What was asked or answered in the conversation itself."""
    m, answered = _WHAT_ANSWERED.search(t), True
    if not m:
        m, answered = _WHAT_SAID.search(t), False
        if m and (m.groupdict().get("of") or "").startswith(("답", "대답")):
            answered = True
    if not m and not _ALL_ASKED.search(t):
        return ""
    items = a.history(limit=400)
    asked: Dict[int, str] = {x["n"]: x["text"] for x in items if x["type"] == "user" and x["n"] < n}
    if not asked:
        return ""
    if not m:
        rows = "\n".join(f"{k}. {_line(v)}" for k, v in sorted(asked.items())[-20:])
        return say(f"지금까지 보내신 요청은 {len(asked)}개입니다.\n{rows}", f"You have sent {len(asked)} messages so far.\n{rows}")
    g = m.groupdict()
    k = 1 if g.get("first") else timeline.ordinal(g.get("o") or g.get("en") or "")
    if k not in asked:
        return say(f"{_numbered(a, k)}은 없습니다. 지금까지 보내신 요청은 {len(asked)}개입니다.", f"There is no {_numbered(a, k)[5:]}: you have sent {len(asked)} so far.")
    if not answered:
        return say(f"{_numbered(a, k)}은 ‘{_line(asked[k], 400)}’였습니다.", f"{_numbered(a, k)[:1].upper() + _numbered(a, k)[1:]} was “{_line(asked[k], 400)}”.")
    said = [x["text"] for x in items if x["type"] == "answer" and f"req.{k}" in [r.strip() for r in x["request"].split(",")]]
    return say(f"{_numbered(a, k)}에는 이렇게 답했습니다: {said[-1]}", f"To {_numbered(a, k)} I answered: {said[-1]}") if said else ""


def _line(text: str, most: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most - 1] + "…"


def _named(t: str, job: "inquiry.Job", state: State) -> str:
    """The value a question names, else what the work ends in."""
    said = [s.cid for s in inquiry._spoken(t, job.skill, state)] or [s.cid for s in inquiry._by_keyword(t, job.skill, state)]
    return said[0] if said else earlier._asked(t, job.skill, state)


def _course(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    m = _COURSE.search(t)
    if not m:
        return ""
    cid = _named(t, job, ms[-1].state)
    rows: List[Tuple[int, Any]] = []
    for x in ms:
        c = x.state.get(cid) if cid else None
        if c is not None and c.value is not None and (not rows or rows[-1][1] != c.value):
            rows.append((x.n, c.value))
    if not rows:
        return ""
    label = ms[-1].state.get(cid).label or cid
    if len(rows) == 1:
        return say(f"{i18n.josa(label, '은/는')} 바뀐 적이 없습니다. 처음부터 {_show(job, cid, rows[0][1], say)}입니다.", f"The {label} has not changed: it has been {_show(job, cid, rows[0][1], say)} from the start.")
    line = " → ".join(f"{_show(job, cid, v, say)}({_numbered(a, k)})" if say.ko else f"{_show(job, cid, v, say)} ({_numbered(a, k)})" for k, v in rows)
    return say(f"{i18n.josa(label, '은/는')} {line}으로 바뀌었습니다.", f"The {label} went {line}.")


def _times(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    m = _TIMES.search(t)
    if not m:
        return ""
    ids = timeline.inputs_in(t[:m.start()] if say.ko and m.start() else t, job)
    if not ids:
        ids = [c.cid for x in ms for c in x.changes]
        label = say("값", "values")
    else:
        label = job.state.get(ids[0]).label if job.state.get(ids[0]) is not None else ids[0]
    rows = [(x.n, c) for x in ms[1:] for c in x.changes if c.cid in ids]
    times = len({k for k, _ in rows})
    if not rows:
        return say(f"{i18n.josa(label, '은/는')} 바꾸신 적이 없습니다.", f"The {label} was never changed.")
    line = ", ".join(f"{_show(job, c.cid, c.old, say)} → {_show(job, c.cid, c.new, say)}({_numbered(a, k)})" if say.ko else f"{_show(job, c.cid, c.old, say)} → {_show(job, c.cid, c.new, say)} ({_numbered(a, k)})" for k, c in rows)
    return say(f"{i18n.josa(label, '은/는')} {times}번 바꾸셨습니다: {line}.", f"You changed the {label} {'once' if times == 1 else f'{times} times'}: {line}.")


def _when(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    m = _WHEN.search(t)
    if not m:
        return ""
    ids = timeline.inputs_in(m.group("a") or m.group("b") or m.group("en") or "", job)
    rows = [(x.n, c) for x in ms for c in x.changes if c.cid in ids and not (x is ms[0] and len(ms) > 1 and any(d.cid in ids for y in ms[1:] for d in y.changes))]
    if not rows:
        return ""
    cid = rows[0][1].cid
    label = (job.state.get(cid) or ms[-1].state.get(cid)).label or cid
    line = ", ".join(f"{_numbered(a, k)}({_show(job, c.cid, c.old, say)} → {_show(job, c.cid, c.new, say)})" for k, c in rows)
    return say(f"{i18n.josa(label, '은/는')} {line}에서 바꾸셨습니다.", f"The {label} was set in {line}.")


def _without(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    m = _WITHOUT.search(t)
    if not m:
        return ""
    ids = timeline.inputs_in(m.group("what") or m.group("w2") or m.group("w3") or m.group("en") or m.group("en2") or "", job)
    k = timeline._last(ms, ids) if ids else -1
    rows = [c for c in ms[k].changes if c.cid in ids and c.old is not None] if k > 0 else []
    if not rows:
        return ""
    base = inquiry._finish(job.skill, job.state.copy())
    trial = inquiry._suppose(job.skill, base, [Claim.from_dict({**base.get(c.cid).to_dict(), "value": c.old}) for c in rows if base.get(c.cid) is not None])
    left = t[m.end():]
    cid = _named(left, job, trial)
    c = trial.get(cid) if cid else None
    if c is None:
        return ""
    was = ", ".join(f"{base.get(x.cid).label} {_show(job, x.cid, x.old, say)}" for x in rows)
    return say(f"{i18n.josa(was, '이라/라')}면 {i18n.josa(c.label or cid, '은/는')} {_show(job, cid, c.value, say)}입니다. 지금은 {_show(job, cid, base.get(cid).value, say)}입니다. 저장된 값은 그대로입니다.",
               f"With {was}, the {c.label or cid} would be {_show(job, cid, c.value, say)}. It is {_show(job, cid, base.get(cid).value, say)} now, and nothing was changed.")


def _changes(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    if not _ALL_CHANGES.search(t):
        return ""
    if len(ms) < 2:
        return say("처음 말씀하신 뒤로 바뀐 값이 없습니다.", "Nothing has changed since you began it.")
    label = lambda x, c: (x.state.get(c.cid) or job.state.get(c.cid) or ms[0].state.get(c.cid) or Claim(c.cid, "Finding", "", label=c.cid)).label or c.cid  # noqa: E731
    rows = "\n".join(f"- {_numbered(a, x.n)[:1].upper() + _numbered(a, x.n)[1:]}: " + ", ".join(f"{label(x, c)} {_show(job, c.cid, c.old, say)} → {_show(job, c.cid, c.new, say)}" for c in x.changes) for x in ms[1:])
    cid = earlier._asked("", job.skill, ms[-1].state)
    end = ""
    if cid and ms[0].state.get(cid) is not None:
        end = say(f"\n{ms[-1].state.get(cid).label}: {_show(job, cid, ms[0].state.get(cid).value, say)} → {_show(job, cid, ms[-1].state.get(cid).value, say)}", f"\nThe {ms[-1].state.get(cid).label}: {_show(job, cid, ms[0].state.get(cid).value, say)} → {_show(job, cid, ms[-1].state.get(cid).value, say)}")
    title = job.skill.title_on("", job.state)
    return say(f"{title}에서 바뀐 값입니다.\n{rows}{end}", f"What changed in {title}:\n{rows}{end}")


def _origin(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    """"원래 어디였지?": what the last changed input was at first."""
    if not _ORIGIN.search(t) or len(ms) < 2:
        return ""
    c = ms[-1].changes[0]
    first = next((d for x in ms for d in x.changes if d.cid == c.cid), c)
    k = next(x.n for x in ms if any(d.cid == c.cid for d in x.changes))
    label = (job.state.get(c.cid) or ms[-1].state.get(c.cid)).label or c.cid
    v = first.old if first.old is not None and k == ms[-1].n else first.new
    return say(f"{i18n.josa(label, '은/는')} 처음에 {i18n.josa(_show(job, c.cid, v, say), '이었습니다/였습니다')}. {_numbered(a, ms[-1].n)}에서 {i18n.josa(_show(job, c.cid, c.new, say), '으로/로')} 바꾸셨습니다.",
               f"The {label} was {_show(job, c.cid, v, say)} at first. It became {_show(job, c.cid, c.new, say)} in {_numbered(a, ms[-1].n)}.")


def _value_then(a: "Agent", t: str, job: "inquiry.Job", ms: Sequence["timeline.Moment"], say: Any) -> str:
    if settled.CHANGE.search(re.sub(r"(?:바꾸|바꾼|올리|올린|내리|내린|늘리|줄이|수정|변경|고치)[가-힣]*\s*(?:전|뒤|후|때)|\b(?:chang|add|rais|lower|apply)\w*", " ", t)):
        return ""
    p = timeline.read(t, job, ms)
    if p is None:
        return ""
    if p.at < 0:
        return say(f"‘{p.said}’에 맞는 때를 찾지 못했습니다. 몇 번째 요청인지 알려 주시면 그때의 값을 말씀드리겠습니다.", f"I found no such point (“{p.said}”). Tell me which request you mean.")
    x = ms[p.at]
    cid = _named(p.left, job, x.state)
    c = x.state.get(cid) if cid else None
    if c is None or c.value is None:
        return ""
    now = ms[-1].state.get(cid)
    more = say(f" 지금은 {_show(job, cid, now.value, say)}입니다.", f" It is {_show(job, cid, now.value, say)} now.") if now is not None and now.value != c.value else ""
    return say(f"{i18n.josa(c.label or cid, '은/는')} {i18n.josa(_show(job, cid, c.value, say), '이었습니다/였습니다')}({_numbered(a, x.n)}까지 반영한 값).{more}",
               f"The {c.label or cid} was {_show(job, cid, c.value, say)}, as {_numbered(a, x.n)} left it.{more}")


__all__ = ["ask", "change", "keeps_whole"]
