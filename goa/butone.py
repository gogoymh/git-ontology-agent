"""All but one, or only one: "책상 빼고 다 지워줘", "의자만 남기고 나머지는 빼줘", "10% off everything but the desks".

The words beside the name turn the target round, so they are read first, here and nowhere else, for a list, the to-dos and
several works alike: `read` tells which names are spared and what happens to all the rest, `answer` does it to the rest. What
stayed is said in the answer. "의자 빼줘", with no "다" and nothing after it, takes the chair out as before."""
from __future__ import annotations

import re
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Callable, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, listask, listing, lists, log, moves, notes, numerals, removal, terms, todo, unread
from .intake import Message, whole
from .ontology import ASSUMPTION, FINDING, Claim
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("butone")
MAX_CHARS = 200

_REST = r"(?:(?:나머지|다른 ?(?:거|것|건|항목|일|품목)(?:들)?|남은 ?(?:거|것|건)|그 ?외|기타)(?:은|는|를|을|에|만|도)?\s*(?:전부|모두|다|싹|모조리|몽땅|전체|각각)?|(?:전부|모두|다|싹 ?다|싹|모조리|몽땅|전체|전 ?품목|모든 ?(?:거|것|건|항목|품목|일))(?:를|을|에|는|은)?)"
_SPARE = rf"(?:만\s*)?(?:을|를|은|는)?\s*(?:빼고|말고|제외하고|제외한|제외|빼놓고|냅두고|놔두고|남겨 ?두고|남기고|뺀)(?:는|선)?|(?:을|를|은|는)?\s*(?:이?외에(?:는|도)?|말고는|빼고는)|만\s*(?:놔두고|남기고|남겨 ?두고|두고|빼고)"
_KO = lazy(rf"^\W*(?:(?:그럼|이제|그냥|아니|목록에서|할 ?일(?: ?중)?에서|여기서)\s+)*(?P<who>[^,.;\n]{{1,60}}?)(?P<spare>{_SPARE})\s*(?P<rest>{_REST})\s*(?P<do>[^\n]*)$")
_KO_ONLY = lazy(r"^\W*(?:(?:그럼|이제|그냥|아니|목록에(?:서|는))\s+)*(?P<who>[^,.;\n]{1,60}?)만\s*(?:(?:남기고|남겨 ?두고|놔두고|두고)\s*(?P<do>[^\n]*)|(?:남겨|남기자|남게|두자|놔둬|놔두자|있으면 ?돼|남아 ?있게)[^\n]{0,12})$")
_KO_ALL = lazy(rf"^\W*(?:이제\s*)?(?:할 ?일(?:은|을)?\s*)?(?:전부|모두|다|둘 ?다|셋 ?다|싹 ?다)\s*(?P<do>[가-힣 ]{{1,16}})\W*$")
_EN_SPARE = r"(?:except(?: for)?|but(?: not)?|other than|besides|apart from|aside from|excluding|save(?: for)?)"
_EN = lazy(rf"^\W*(?:(?:please|ok(?:ay)?|now|then|and)[\s,]+)*(?P<a>[^.;\n]{{0,60}}?)\b(?:everything|all|every (?:item|task|one)|the rest|everyone)(?: else)?(?: of (?:it|them))?\s+{_EN_SPARE}\s+(?P<who>[^.;,\n]{{1,60}}?)(?P<b>(?:\s+(?:is|are|by|to|off|up|down|gets?)\b[^.;\n]{{0,40}})?)\W*$"
          rf"|^\W*{_EN_SPARE}\s+(?P<who2>[^.;,\n]{{1,60}}?),\s*(?P<do2>[^\n]{{3,60}}?)\W*$|^\W*(?:please )?(?P<a3>[^.;\n]{{3,50}}?) (?:to |on |from )?(?:all|every) (?:the )?(?:other|remaining) (?:items?|ones?|tasks?) (?:but|except) (?P<who3>[^.;,\n]{{1,40}}?)\W*$", re.IGNORECASE)
_EN_ONLY = lazy(r"^\W*(?:please )?(?:(?:only )?(?:keep|leave)(?: only| just| nothing but)|only (?:keep|leave)|(?:keep|leave) (?:just|only|nothing but))\s+(?P<who>[^.;,\n]{1,60}?)(?:(?:,| and)\s+(?P<do>(?:remove|delete|drop|get rid of|clear)[^.;\n]{0,30}))?\W*$", re.IGNORECASE)
_ONE_GOES = lazy(r"^\W*(?P<gone>[^,.;\d]{1,20}?)(?:은|는|을|를)?\s*(?:지우|삭제하|없애|빼)고\s*(?P<kept>[^,.;\d]{1,20}?)(?:은|는|만|을|를)?\s*(?:놔 ?둬|놔두|그대로|남겨|남기|두|유지|살려)[가-힣 ]{0,8}\W*$|^\W*(?:delete|remove) (?:the )?(?P<gone_en>[a-z ]{2,20}?)(?:,| and| but) (?:keep|leave) (?:the )?(?P<kept_en>[a-z ]{2,20}?)\W*$", re.IGNORECASE)
_JOIN = lazy(r"\s*(?:,|/|·|이랑|랑|하고|과|와|및|그리고|\band\b|&|\bthe\b|\bfor\b|\bmy\b)\s*")
_OUT = lazy(r"지워|지우|삭제|빼|없애|제거|날려|정리|버려|비워|취소|\b(?:remove|delete|drop|clear|erase|get rid of|take off|cross off)\b")
_FINISHED = lazy(r"끝|했|완료|마쳤|처리|\b(?:did|done|finished|completed?|finish)\b")
_CUT = lazy(r"할인|세일|깎|\b(?:off|discount)\b")
_ASKING = lazy(r"[?？]|얼마|몇|합계(?:는|가)|알려|보여|계산해|\b(?:how|what|show|tell|sum|total)\b")
_FORBIDS = lazy(r"지 ?마|지 ?말|\b(?:don['’]?t|do not|never)\b")


class Read(NamedTuple):
    who: str      # the names spared, as said
    do: str       # what happens to the rest


def read(text: str) -> Optional[Read]:
    """Who is spared and what is done to all the others; None when the message spares nobody."""
    t = " ".join(text.split())
    if len(t) > MAX_CHARS or _ASKING.search(t.lower()) or _FORBIDS.search(t.lower()):
        return None
    m = _KO.match(t)
    if m:
        return Read(m.group("who"), m.group("do").strip() or "")
    m = _KO_ONLY.match(t) or _EN_ONLY.match(t)
    if m:
        do = re.sub(rf"^{_REST}\s*", "", (m.group("do") or "").strip())
        return Read(m.group("who"), do or ("지워줘" if re.search(r"[가-힣]", t) else "remove"))
    m = _EN.match(t)
    if m:
        g = m.groupdict()
        who = g["who"] or g["who2"] or g["who3"] or ""
        return Read(who, " ".join(filter(None, [g["a"] or g["do2"] or g["a3"], g["b"]])).strip())
    return None


def _named(who: str, names: Sequence[str]) -> Optional[List[int]]:
    """Which of `names` the words of `who` are; None when something else is said there."""
    left, out = f" {who.lower()} ", []
    for i in sorted(range(len(names)), key=lambda i: -len(names[i])):
        x = names[i].lower()
        for form in dict.fromkeys((x, x[:-1] if x.isascii() and x.endswith("s") else x, x + "s" if x.isascii() else x)):
            hit = re.search(rf"(?<![a-z가-힣]){re.escape(form)}(?![a-z])" if form.isascii() else re.escape(form), left)
            if hit:
                left = left[:hit.start()] + " " + left[hit.end():]
                out.append(i)
                break
    rest = re.sub(r"(?:^|\s)(?:만|은|는|을|를|이|가|것|거|건|단계|항목|일)(?=\s|$)", " ", _JOIN.sub(" ", left)).strip(" .")
    return sorted(out) if out and not rest else None


def _to_do(names: Sequence[str], who: str) -> Optional[List[int]]:
    """The to-do a word stands for: "the mail" is "send the mail"."""
    got = _named(who, names)
    if got is not None:
        return got
    words = [w for w in re.findall(r"[^\W_]+", who.lower()) if w not in ("the", "and", "my", "for")]
    hits = [i for i, x in enumerate(names) if words and all(w in x.lower() for w in words)]
    return hits if len(hits) == 1 else None


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    if not a.n or len(text) > 400 or getattr(a._now, "spares", False):
        return None
    parts = [x for x in re.split(r"(?<=[.!。])\s+|;\s*|\n+", text) if x.strip()]
    if len(parts) > 1 and any(read(x) is not None for x in parts):   # one sentence at a time, in the order said
        out: List["Answer"] = []
        for x in parts:
            out += a._read(Message(x, whole(text), getattr(text, "redacted", False)))
            if a.pending:
                break
        return out
    got, state = read(text), a.repo.read_state("main")
    items = todo._items(state)
    pieces = removal._pieces(a, state)
    if got is None:
        return _of_all(a, text, items, pieces, state) or _one_goes(a, text, pieces, state)
    for job in a._jobs():
        if not isinstance(job.skill, lists.ListSkill):
            continue
        kept = _named(got.who, [x for _, x in job.skill.items])
        if kept is not None and len(kept) < len(job.skill.items):
            done = _on_list(a, text, got.do, job, kept)
            if done is not None:
                return done
    waiting = [c for c in items if todo._done(state, c) is None]
    kept = _to_do([str(c.value) for c in waiting], got.who) if waiting else None
    if kept is not None and (_OUT.search(got.do.lower()) or _FINISHED.search(got.do.lower())):
        return _on_to_dos(a, text, got.do, state, waiting, kept)
    if len(pieces) > 1 and _OUT.search(got.do.lower()):
        spared = [i for i, p in enumerate(pieces) if _called(p, got.who)]
        if spared and len(spared) < len(pieces):
            return _works_go(a, text, state, [p for i, p in enumerate(pieces) if i not in spared])
    if a._jobs() and _known(a, got.who):
        return None   # it spares a value of the work ("단가 빼고 다 ..."), which other readers know
    return _nobody(a, text, got) if a._jobs() and (_OUT.search(got.do.lower()) or re.search(r"\d", got.do)) else None


def reads(a: "Agent", text: str) -> bool:
    """Whether the message is about to-dos this conversation keeps, which no model has seen."""
    state = a.repo.read_state("main")
    waiting = [c for c in todo._items(state) if todo._done(state, c) is None] if len(text) <= MAX_CHARS else []
    got = read(text) if waiting else None
    return bool(waiting) and (_all_done(text) or got is not None and _to_do([str(c.value) for c in waiting], got.who) is not None)


def _known(a: "Agent", who: str) -> bool:
    return any(x and x.lower() in who.lower() for j in a._jobs() for c in j.state for x in [c.label] if x)


def _nobody(a: "Agent", text: str, got: Read) -> List["Answer"]:
    say = inquiry._Words(a.lang)
    a.n += 1
    names = [x for j in a._jobs() if isinstance(j.skill, lists.ListSkill) for _, x in j.skill.items] or [p.title for p in removal._pieces(a, a.repo.read_state("main"))]
    return notes.tell(a, text, a.n, "list", say(f"‘{got.who.strip()}’에 맞는 항목을 찾지 못해 아무것도 바꾸지 않았습니다.", f"I found no “{got.who.strip()}”, so I changed nothing.")
                      + (say(f" 지금 있는 것은 {', '.join(names[:8])}입니다.", f" There is {i18n.join(names[:8], 'en')}.") if names else ""))


def _begin(a: "Agent", text: str) -> int:
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    return a.n


# --- a list ---------------------------------------------------------------------------------------------------------------------
_FIELD_SAID = lazy(r"단가|가격|금액|원|만|\bprices?\b|\bwon\b")
_COUNT_SAID = lazy(r"수량|개수|개(?!당)|명|권|장|\b(?:quantit(?:y|ies)|units?|pieces?)\b")


def _on_list(a: "Agent", text: str, do: str, job: "inquiry.Job", kept: List[int]) -> Optional[List["Answer"]]:
    """`do` for every item of the list but those at `kept`."""
    say, skill = inquiry._Words(a.lang), job.skill
    others = [i for i in range(len(skill.items)) if i not in kept]
    stays = ", ".join(skill.items[i][1] for i in kept)
    t = numerals.plain(" ".join(do.lower().split()))
    strange = [] if getattr(a._now, "all_read", False) else unread.left(t, unread._names(skill, job.state))
    pct = re.search(r"(\d+(?:\.\d+)?)\s?(?:%|퍼센트|프로|percent)", t)
    if strange:
        n = _begin(a, text)
        return unread.hold(a, text, n, strange, say("그 말 없이 하려면", "To do it without that,"), str(text))
    if not re.search(r"\d", t) and _OUT.search(t):
        a._notices.append(say(f"{i18n.josa(stays, '은/는')} 남겼습니다.", f"The {stays} stayed."))
        return _as_read(a, lambda: listing._take_out(a, text, _begin(a, text), job, [skill.items[i][0] for i in others]))
    claims: List[Claim] = []
    if pct and skill.kind == lists.QUOTE and _CUT.search(t):
        claims = [terms._claim(a, job, "cut", i, _number(pct.group(1))) for i in others]
    else:
        claims = _amounts(a, t, job, others, pct)
    if not claims:
        return None
    n = _begin(a, text)
    refused = [skill._why(c.id, i18n.number(c.value), *why) for c in claims if c.id in skill._items for why in [skill._outside(c.id, c.value)] if why]
    if refused or pct and _CUT.search(t) and float(pct.group(1)) > 100:
        return notes.tell(a, text, n, "list", " ".join([*refused[:2], say("그래서 아무것도 바꾸지 않았습니다.", "So I changed nothing.")]), job.ref)
    a._notices.append(say(f"{i18n.josa(stays, '은/는')} 그대로 두었습니다.", f"The {stays} stayed as it was."))
    _log.info("req.%d changes all of %s but %s: %s", n, skill.name, stays, [(c.id, c.value) for c in claims])
    return _as_read(a, lambda: listask._correct(a, text, n, job, claims))


def _as_read(a: "Agent", do: Callable[[], List["Answer"]]) -> List["Answer"]:
    """`do`, the words of the message having been checked here: "everything except" is no word of a change by itself."""
    was, a._now.all_read = getattr(a._now, "all_read", False), True
    try:
        return do()
    finally:
        a._now.all_read = was


def _number(said: str) -> Any:
    x = float(said.replace(",", ""))
    return int(x) if x.is_integer() else x


def _amounts(a: "Agent", t: str, job: "inquiry.Job", others: Sequence[int], pct: Any) -> List[Claim]:
    """The amounts of the others raised, lowered or set by the one number `t` says."""
    skill = job.skill
    numbers = re.findall(rf"[₩$]?({arith.AMOUNT})", t, re.IGNORECASE)
    m = re.search(rf"[₩$]?(?P<n>{arith.AMOUNT})", t, re.IGNORECASE)
    by_ = float(arith.amount(m.group("n"))) if m and len(numbers) >= 1 else None
    twice = 2.0 if re.search(r"두 ?배|\bdouble\b", t) else 0.5 if re.search(r"절반|반으로|\bhalve\b|\bhalf\b", t) else None
    if by_ is None and twice is None:
        return []
    way = moves._way(t, skill.kind == lists.SPENT)
    set_ = re.search(r"(?:으로|로|씩으로)\s*(?:바꿔|변경|해|맞춰|통일|수정|하자)|\b(?:to|at)\s+[₩$]?\d", t) is not None
    if way is None and not set_ and twice is None:
        way = moves.UP if re.search(r"추가|더|올려|인상|늘려|\b(?:add|more|raise|increase)\b", t) else None
        if way is None:
            return []
    fields = {lists.QUOTE: "u" if (_FIELD_SAID.search(t) or pct) and not _COUNT_SAID.search(t) else "q", lists.PLAN: "d"}.get(skill.kind, "aqdgu")
    out = []
    for i in others:
        num, name = skill.items[i]
        c = next((x for f in fields for x in [job.state.get(f"{skill.name}.{f}{num}")] if x is not None and type(x.value) in (int, float)), None)
        if c is None:
            return []
        old = Decimal(repr(float(c.value)))
        if twice is not None:
            new = old * Decimal(repr(twice))
        elif pct:
            new = old * (1 + (way or 1) * Decimal(pct.group(1)) / 100)
        else:
            new = Decimal(repr(by_)) if set_ else old + (way or 1) * Decimal(repr(by_))
        if new < 0:
            return []
        out.append(Claim(c.id, ASSUMPTION, listask._rounded(new, c.value), label=c.label))
    return out


# --- to-dos ---------------------------------------------------------------------------------------------------------------------
def _on_to_dos(a: "Agent", text: str, do: str, state: Any, items: Sequence[Claim], kept: Sequence[int]) -> List["Answer"]:
    say, n = inquiry._Words(a.lang), _begin(a, text)
    others = [c for i, c in enumerate(items) if i not in kept]
    names = ", ".join(str(c.value) for c in others)
    if not others:
        return notes.tell(a, text, n, "todo", todo._listed(state, say))
    if _OUT.search(do.lower()) and not _FINISHED.search(do.lower()):
        drop = [x for c in others for x in (c.id, c.id + ".due") if state.get(x) is not None]
        notes.put(state, (), drop)
        return notes.keep(a, text, n, "to-dos", say(f"‘{names}’ 항목을 뺐습니다. ", f"Took “{names}” off the list. ") + todo._listed(state, say), drop=drop, snap=True)
    made = [Claim(c.id + ".done", FINDING, True, depends_on=[c.id], label=say("완료", "done")) for c in others]
    for c in made:
        state.put(c)
    return notes.keep(a, text, n, "to-dos", say(f"‘{names}’ 일을 끝낸 것으로 표시했습니다. ", f"Marked “{names}” as done. ") + todo._listed(state, say), made)


def _all_done(text: str) -> bool:
    t = " ".join(text.lower().split())
    return bool(re.fullmatch(r"\W*(?:(?:이제|드디어|오늘)\s*)?(?:할 ?일(?:은|을)?\s*)?(?:전부|모두|다|싹 ?다)\s*(?:다\s*)?(?:끝냈|끝났|했|완료했|마쳤|처리했)(?:어|다|어요|습니다|음)?\W*", t)
                or re.fullmatch(r"\W*(?:i (?:have )?)?(?:did|finished|completed|done with) (?:everything|all of (?:it|them)|them all)\W*|\W*(?:everything|all)(?: of it)? is done\W*|\W*all done\W*", t))


def _of_all(a: "Agent", text: str, items: Sequence[Claim], pieces: Sequence["removal.Target"], state: Any) -> Optional[List["Answer"]]:
    """"전부 끝냈어" of the to-dos, "둘 다 지워줘" of two works."""
    t = " ".join(text.lower().split())
    waiting = [c for c in items if todo._done(state, c) is None]
    if waiting and _all_done(text):
        return _on_to_dos(a, text, "끝냈어", state, waiting, ())
    both = re.fullmatch(r"\W*(?P<k>둘|셋|두 ?개|세 ?개) ?(?:다|모두)\s*(?:지워|삭제해|없애|빼)\s?(?:줘|주세요|버려)?\W*|\W*(?:delete|remove) both(?: of them)?\W*", t)
    if both and len(pieces) == (3 if (both.group("k") or "").startswith(("셋", "세")) else 2):
        return _works_go(a, text, state, list(pieces))
    return None


# --- several works --------------------------------------------------------------------------------------------------------------
def _called(p: "removal.Target", who: str) -> bool:
    words = {*getattr(p.base, "triggers", ()), *str(getattr(p.base, "kind_title", "")).lower().split(), p.title.lower()} | ({"출장", "여행", "trip"} if p.base.name == "trip" else set())
    return any(len(w) > 1 and w.lower() in who.lower() for w in words if w not in ("계산", "계획", "and", "및"))


def _one_goes(a: "Agent", text: str, pieces: Sequence["removal.Target"], state: Any) -> Optional[List["Answer"]]:
    """"견적은 지우고 급여는 놔둬": the one named to stay is no order of its own."""
    m = _ONE_GOES.match(" ".join(text.split())) if len(pieces) > 1 and len(text) < 80 else None
    if not m:
        return None
    gone, kept = m.group("gone") or m.group("gone_en"), m.group("kept") or m.group("kept_en")
    go = [p for p in pieces if _called(p, gone)]
    return _works_go(a, text, state, go) if go and any(_called(p, kept) for p in pieces if p not in go) else None


def _works_go(a: "Agent", text: str, state: Any, gone: List["removal.Target"]) -> List["Answer"]:
    say, n = inquiry._Words(a.lang), _begin(a, text)
    stays = [p.title for p in removal._pieces(a, state) if p not in gone and p.title not in [x.title for x in gone]]
    if stays:
        a._notices.append(say(f"{i18n.josa(', '.join(stays), '은/는')} 그대로 있습니다.", f"The {i18n.join(stays, 'en')} stayed."))
    return removal._delete(a, text, n, state, gone, say)


__all__ = ["Read", "answer", "read", "reads"]
