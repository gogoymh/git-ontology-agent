"""What the newer kinds of list are asked and told (see goa.listkinds): the money left of a budget, the end of a meeting,
who is on duty, how much of a goal is missing, a price from a cost, what to sell for a weight.

Questions only write an answer. A budget and a person on a roster are claims of the list, corrected like its values."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, List, Optional, Sequence

from . import arith, i18n, inquiry, listask, listkinds, lists, log, notes, settled
from .ontology import ASSUMPTION, CONSTRAINT, Claim
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("listmore")

_SPENDS = (lists.SPENT, listkinds.SUBS)
_BUDGET = lazy(rf"^\W*(?:이번 ?(?:달|주) |총 |전체 |지출 |한 ?달 )?예산(?:은|을|이)?\s*(?P<n>{arith.AMOUNT})\s?원?\s*(?:이야|야|입니다|이에요|예요|(?:으로|로)\s*(?:잡아|정해|해|할게|바꿔|변경해|고쳐)\s?(?:줘|주세요)?)?\W*$"
               rf"|^\W*(?:(?:the|my|our) )?budget (?:is|=|:)? ?[₩$]?(?P<en>{arith.AMOUNT})(?: won)?\W*$|^\W*(?:set|change|make) (?:the |my )?budget (?:to |at )?[₩$]?(?P<en2>{arith.AMOUNT})(?: won)?\W*$", re.IGNORECASE)
_REMAINS = lazy(r"^\W*(?:이제\s*|그럼\s*|지금\s*)?(?:예산(?:은|이|에서)?\s*)?(?:이제\s*)?(?:얼마(?:나)?\s*(?:남|더 ?(?:쓸|써))|남은 ?(?:예산|돈|금액))[가-힣 ]*\W*$|^\W*how much (?:(?:of the |money |budget )*(?:is |do i have )?(?:left|remains?)|(?:more )?can i (?:still )?spend)\b[a-z ]*\W*$")
_SPENT_NOW = lazy(r"(?:썼|샀|결제했|지출했|냈|나갔|들었|탔|먹었|마셨)(?:어|다|음|습니다|어요)?(?:\s+[₩$]?\d[\d,.]*\s?[천만]?\s?원?)?\W*$|환불[^?]*받|환급|캐시백|\b(?:i )?(?:spent|paid|bought|got a refund)\b")
_DAY = lazy(r"(?:(\d{4})\s?[-/.년]\s?)?(?<!\d)(\d{1,2})\s?[/월]\s?(\d{1,2})(?!\d)(?:\s?일)?")
_BY_DAY = lazy(r"(?:날짜|일자|날|요일|하루) ?별|\b(?:by|per|each) (?:day|date)\b")
_CLOCK = lazy(r"(?P<half>오전|오후|저녁|아침|밤|낮)?\s*(?<!\d)(?P<h>\d{1,2})\s?(?:시(?!간)(?:\s?(?P<m>\d{1,2})\s?분|\s?(?P<han>반))?|:(?P<m2>\d{2}))(?:\s?(?P<ap>am|pm))?|(?<!\d)(?P<h2>\d{1,2})\s?(?P<ap2>am|pm|a\.m\.|p\.m\.)")
_ENDS = lazy(r"끝|종료|마치|몇 ?시|\b(?:end|finish|over|done)\b")
_WEEK = "월화수목금토일"
_WEEK_EN = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WHO = lazy(r"누구|누가|담당|\bwho\b")
_WHEN = lazy(r"언제|무슨 ?요일|며칠|어느 ?(?:요일|날)|몇 ?(?:번|일)|\b(?:when|what days?|which days?)\b")
_SWAP = lazy(r"(?:서로\s*)?(?:바꿔|교대|맞바꿔|교환)|\bswap\b")
_SHORT = lazy(r"얼마(?:나|를|만큼)?\s*(?:더|남|부족|모자)|몇\s?\S{0,3}\s*(?:더|남|부족|모자)|(?:남은|부족한|모자란)\s*(?:목표|금액|수|양|건|인원)|\bhow (?:much|many|far)\b.*\b(?:more|left|to go|needed?|short|missing)\b")
_MARGIN = lazy(r"(?:마진율?|이익률|이윤율?)[^\d]{0,8}(?P<n>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로)|(?<!\d)(?P<n2>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|percent) (?:profit )?margin\b|\bmargin of (?P<n3>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|percent)")
_PRICE = lazy(r"판매가|팔아야|팔면|정가|가격|얼마에|\bprice\b|\bsell\b|\bcharge\b")
_TO_SHARE = lazy(r"(?<!\d)(?P<n>\d{1,2}(?:\.\d{1,2})?)\s?(?:%|퍼센트|프로|percent)")
_SELLS = lazy(r"팔|매도|사야|매수|맞추|줄이|늘리|옮|\b(?:sell|buy|rebalance|reach|get)\b")


def answer(a: "Agent", t: str, text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    """What `t` asks or tells of the newest list it can mean, or None."""
    if len(t) > 200 or inquiry._WHY.search(t):
        return None
    for job in jobs:
        reads = {lists.SPENT: (_budget, _left, _spent, _on_day), listkinds.SUBS: (_budget, _left, _spent), listkinds.AGENDA: (_ends,), listkinds.ROSTER: (_on_duty,),
                 listkinds.GOAL: (_missing, _reached), listkinds.RECIPE: (_serves, _needed), listkinds.COST: (_priced,), listkinds.PORTFOLIO: (_rebalance,), listkinds.RISK: (_top_by,), listkinds.SIZES: (_top_by,)}.get(job.skill.kind, ())
        for read in reads:
            got = read(a, t, text, n, job, inquiry._Words(a.lang))
            if got is not None:
                _log.info("req.%d: %s of %s", n, read.__name__.strip("_"), job.skill.name)
                return got
    return None


def _state(job: "inquiry.Job") -> Any:
    return inquiry.done(job)


def _budget(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    m = _BUDGET.match(t) if "?" not in t else None
    if not m:
        return None
    try:
        x = arith.amount(m.group("n") or m.group("en") or m.group("en2"))
    except arith.ParseError:
        return None
    return listask._correct(a, text, n, job, [Claim(job.skill.name + ".budget", CONSTRAINT, int(x) if float(x).is_integer() else x, label=say("예산", "budget"))])


def _left(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if not _REMAINS.match(t):
        return None
    state, p = _state(job), job.skill.name
    total, budget, left = (state.get(f"{p}.{x}") for x in ("total", "budget", "left"))
    if total is None:
        return None
    if budget is None or left is None:
        return notes.tell(a, text, n, "list", say(f"예산을 아직 말씀하지 않아 남은 돈을 셀 수 없습니다. 지금까지 쓴 돈은 {i18n.number(total.value)}입니다. ‘예산은 30만원이야’처럼 알려 주세요.",
                                                  f"I don't know the budget yet. You have spent {i18n.number(total.value)} so far. Say “the budget is 300000”."), job.ref)
    said = say(f"{i18n.number(left.value)} 남았습니다", f"{i18n.number(left.value)} is left") if left.value >= 0 else say(f"예산을 {i18n.number(-left.value)} 넘었습니다", f"You are {i18n.number(-left.value)} over the budget")
    return notes.tell(a, text, n, "list", say(f"{said}(예산 {i18n.number(budget.value)}, 쓴 돈 {i18n.number(total.value)}).", f"{said} (budget {i18n.number(budget.value)}, spent {i18n.number(total.value)})."), job.ref)


def _dated(said: str) -> str:
    """"어제 택시" as the day it was."""
    for word, back in (("그저께", 2), ("그제", 2), ("어제", 1), ("yesterday", 1)):
        m = re.match(rf"\W*{word}(?:에)?\s+(?=\S)", said, re.IGNORECASE)
        if m:
            return (datetime.date.today() - datetime.timedelta(back)).strftime("%m/%d ") + said[m.end():]
    return said


def _spent(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"커피 4500원 썼어", "환불 3000원 받았어": one more item."""
    from . import listing
    if not _SPENT_NOW.search(t) or re.search(r"[?？]|얼마|몇", t) or not re.search(r"\d", t) or settled.CHANGE.search(t):
        return None
    said = re.sub(r"\s*(?:을|를)?\s*(?:받았|환급받았|썼|샀|결제했|지출했|냈|나갔|들었|탔|먹었|마셨)(?:어요?|다|음|습니다)?\W*$", "", re.sub(r"(?<=\s)(?:하나 |한 ?번 |한 ?잔 )?(?:더|또)\s+(?:탔|먹었|마셨|샀|썼|결제했|냈|나갔|들었)(?:어요?|다|음|습니다)?(?=\s+[₩$]?\d)", "", _dated(text.strip())))
    said = re.sub(r"^\W*(?:오늘|방금|아까|그리고|또|i)\s+|\s+(?:또|더|추가로)(?=\s|$)", "", said, flags=re.IGNORECASE)
    m = re.match(r"^(?:spent|paid) (?P<n>[₩$]?\d[\d,.]*)(?: won)? (?:on|for) (?:the |a )?(?P<name>.+?)\W*$", said, re.IGNORECASE) or re.match(r"^(?P<name>.+?) (?:에|에서) (?P<n>\d.*)$", said)
    x = lists.item(f"{m.group('name')} {m.group('n')}" if m else said, lists.SPENT)
    if x is None or x.a is None:
        return None
    names, k, name = {y.lower() for _, y in job.skill.items}, 2, x.name
    while name.lower() in names:  # the second coffee is an item of its own
        name, k = f"{x.name} {k}", k + 1
    x = x._replace(name=name, a=-abs(x.a) if lists.refund(name) else x.a)
    i = listing.next_item(job)
    return listing._commit(a, text, n, job, [*job.skill.items, (i, x.name)], lists.item_claims(x, job.skill.name, i, f"req.{n}", a.lang, job.skill.kind))


def _on_day(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    state, days = _state(job), {}  # type: Any, Any
    for (i, name), (_, _, v) in zip(job.skill.items, job.skill.amounts(state)):
        c = state.get(f"{job.skill.name}.o{i}")
        if c is not None:
            days.setdefault(str(c.value), []).append((name, v))
    if not days or settled.CHANGE.search(t):
        return None
    if _BY_DAY.search(t):
        rows = "\n".join(f"- {d}: {i18n.number(sum(v for _, v in days[d]))} ({', '.join(x for x, _ in days[d])})" for d in sorted(days))
        rest = len(job.skill.items) - sum(map(len, days.values()))
        return notes.tell(a, text, n, "list", say("날짜별 합계입니다.\n", "The totals by day:\n") + rows + (say(f"\n날짜가 없는 항목 {rest}개는 뺐습니다.", f"\n{rest} without a date are left out.") if rest else ""), job.ref)
    m = _DAY.search(t)
    word = next((k for w, k in (("그저께", 2), ("어제", 1), ("오늘", 0), ("yesterday", 1), ("today", 0)) if w in t), None)
    day = lists.past_day(*m.groups()) if m else datetime.date.today() - datetime.timedelta(word) if word is not None else None
    if day is None or not (inquiry._asks(t) or re.search(r"얼마|합계|뭐", t)):
        return None
    got = days.get(day.isoformat())
    if not got:
        return notes.tell(a, text, n, "list", say(f"{day}에 쓴 항목이 없습니다. 기록이 있는 날은 {', '.join(sorted(days))}입니다.", f"Nothing was spent on {day}. There are items on {', '.join(sorted(days))}."), job.ref)
    rows = ", ".join(f"{x} {i18n.number(v)}" for x, v in got)
    return notes.tell(a, text, n, "list", say(f"{day}에는 {i18n.number(sum(v for _, v in got))} 썼습니다({rows}).", f"{i18n.number(sum(v for _, v in got))} on {day} ({rows})."), job.ref)


def _ends(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    m = _CLOCK.search(t)
    if not m or not _ENDS.search(t) or not re.search(r"시작|부터|\b(?:start|begin|from|at)", t):
        return None
    g = m.groupdict()
    h, minute = int(g["h"] or g["h2"]), int(g["m"] or g["m2"] or (30 if g["han"] else 0))
    half = (g["ap"] or g["ap2"] or "").replace(".", "")
    if h > 24 or minute > 59:
        return None
    if (g["half"] in ("오후", "저녁", "밤", "낮") or half == "pm") and h < 12:
        h += 12
    elif (g["half"] == "오전" or half == "am") and h == 12:
        h = 0
    at, rows = h * 60 + minute, []
    clock = lambda x: f"{int(x) // 60 % 24:02d}:{int(x) % 60:02d}"  # noqa: E731
    for _, name, v in job.skill.amounts(_state(job)):
        rows.append(f"{clock(at)} {name}")
        at += v
    late = say(" (다음 날)", " (the next day)") if at >= 1440 else ""
    return notes.tell(a, text, n, "list", say(f"{clock(at)}{late}에 끝납니다. 순서는 {', '.join(rows)}입니다.", f"It ends at {clock(at)}{late}: {', '.join(rows)}."), job.ref)


def _slots(t: str, job: "inquiry.Job") -> List[Any]:
    """(place, item number, name) of the days or shifts `t` names, in the order said."""
    today = datetime.date.today().weekday()
    for w, k in (("오늘", 0), ("내일", 1), ("모레", 2), ("tomorrow", 1), ("today", 0)):
        t = t.replace(w, (_WEEK_EN if w.isascii() else [x + "요일" for x in _WEEK])[(today + k) % 7])
    out = []
    for i, name in job.skill.items:
        low = name.lower()
        if low in _WEEK:
            pat = rf"(?<![가-힣]){low}(?:요일)?(?=[은는이가을를에도과와의]|이랑|랑|하고|\s|\W|$)"
        elif low[:3] in _WEEK_EN:
            pat = rf"\b{low[:3]}[a-z]*\b"
        else:
            pat = (r"(?<![a-z\d])" if low[0].isascii() else "(?<![가-힣])") + re.escape(low)
        m = re.search(pat, t)
        if m:
            out.append((m.start(), i, name))
    return sorted(out)


def _on_duty(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    skill, state, slots = job.skill, job.state, _slots(t, job)
    who = {i: str(state.get(f"{skill.name}.p{i}").value) for i, _ in skill.items}
    said = [x for x in dict.fromkeys(who.values()) if x.lower() in t]
    day = lambda x: x + "요일" if x in _WEEK else x  # noqa: E731
    word = say("담당", "person")
    if "?" not in t and len(slots) == 2 and _SWAP.search(t) and not said:
        (_, i, x), (_, j, y) = slots
        return listask._correct(a, text, n, job, [Claim(f"{skill.name}.p{i}", ASSUMPTION, who[j], label=f"{x} {word}"), Claim(f"{skill.name}.p{j}", ASSUMPTION, who[i], label=f"{y} {word}")])
    if len(slots) == 1 and "?" not in t:
        m = re.search(r"(?:요일)?(?:은|는|을|를|에는|에)?\s*(?:담당(?:자)?(?:를|을)?\s*)?(?P<p>[^\d?]{1,40}?)(?:으로|로)\s*(?:바꿔|변경|교체|고쳐|해|정해)[가-힣 ]*\W*$", text[slots[0][0]:].lstrip("월화수목금토일")) if not t.isascii() else \
            re.search(r"\b(?:to|with|for) (?P<p>[A-Za-z][A-Za-z .'-]{0,38}?)\W*$", text)
        if m and settled.CHANGE.search(t):
            _, i, x = slots[0]
            return listask._correct(a, text, n, job, [Claim(f"{skill.name}.p{i}", ASSUMPTION, m.group("p").strip(), label=f"{x} {word}")])
    if settled.CHANGE.search(t):
        return None
    if slots and (_WHO.search(t) or not said and re.search(r"[?？]\s*$", t)):
        rows = ", ".join(f"{day(x)} {who[i]}" for _, i, x in slots)
        return notes.tell(a, text, n, "list", say(f"{rows}입니다." if len(slots) > 1 else f"{i18n.josa(day(slots[0][2]), '은/는')} {who[slots[0][1]]}입니다.", f"{rows}."), job.ref)
    if said and (_WHEN.search(t) or re.search(r"[?？]\s*$", t)):
        rows = [(p, [day(x) for i, x in skill.items if who[i] == p]) for p in said]
        return notes.tell(a, text, n, "list", " ".join(say(f"{i18n.josa(p, '은/는')} {', '.join(x)}입니다.", f"{p}: {', '.join(x)}.") for p, x in rows), job.ref)
    if _WHO.search(t) and re.search(r"요일|\bon (?:mon|tue|wed|thu|fri|sat|sun)", t):
        return notes.tell(a, text, n, "list", say(f"그날은 근무표에 없습니다. 있는 날은 {', '.join(day(x) for _, x in skill.items)}입니다.", f"That day is not on the roster. It has {', '.join(x for _, x in skill.items)}."), job.ref)
    return None


def _missing(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if not _SHORT.search(t) or settled.CHANGE.search(t):
        return None
    state = _state(job)
    said, _ = listask._named(t, [listask.Row(str(i), x, 0) for i, x in job.skill.items])
    rows = []
    for r in said or [listask.Row(str(i), x, 0) for i, x in job.skill.items]:
        goal, now = (state.get(f"{job.skill.name}.{f}{r.cid}").value for f in "ga")
        gap = goal - now
        rows.append(say(f"{i18n.josa(r.name, '은/는')} {i18n.number(gap)} 더 필요합니다(목표 {i18n.number(goal)}, 현재 {i18n.number(now)}).", f"{r.name}: {i18n.number(gap)} to go (target {i18n.number(goal)}, now {i18n.number(now)}).") if gap > 0 else
                    say(f"{i18n.josa(r.name, '은/는')} 목표 {i18n.josa(i18n.number(goal), '을/를')} 이미 채웠습니다.", f"{r.name} has reached its target of {i18n.number(goal)}."))
    return notes.tell(a, text, n, "list", " ".join(rows), job.ref)


def _reached(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if listask._BIGGEST.search(t) or listask._SMALLEST.search(t):
        return None
    if not re.search(r"달성률|달성 ?현황|몇 ?(?:%|퍼센트|프로)|얼마나 ?(?:왔|달성|채웠)|\b(?:progress|achieved|percent|how far)\b", t) or settled.CHANGE.search(t) or inquiry.supposes(t):
        return None
    state, every = _state(job), [listask.Row(str(i), x, 0) for i, x in job.skill.items]
    said, _ = listask._named(t, every)
    rows = [(r.name, *(state.get(f"{job.skill.name}.{f}{r.cid}").value for f in "sag")) for r in said or every]
    return notes.tell(a, text, n, "list", ", ".join(say(f"{x} {i18n.number(s)}%(현재 {i18n.number(now)}, 목표 {i18n.number(goal)})", f"{x} {i18n.number(s)}% (now {i18n.number(now)}, target {i18n.number(goal)})") for x, s, now, goal in rows) + say("입니다.", "."), job.ref)


def _top_by(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"확률이 제일 높은 건?": the most or least of one value the items have, not of their result."""
    small, big = listask._SMALLEST.search(t), listask._BIGGEST.search(t)
    words = listkinds.KINDS[job.skill.kind].words
    f = next((f for f in "gw" if any(w in t for w in words[f].values())), "")
    if not (small or big) or not f or settled.CHANGE.search(t):
        return None
    state = _state(job)
    rows = [(x, state.get(f"{job.skill.name}.{f}{i}").value) for i, x in job.skill.items]
    v = (min if small else max)(v for _, v in rows)
    names, word = ", ".join(x for x, y in rows if y == v), words[f]["ko" if say.ko else "en"]
    unit = "%" if job.skill.kind == listkinds.RISK and f == "w" else ""
    return notes.tell(a, text, n, "list", say(f"{i18n.josa(word, '이/가')} 가장 {'낮은' if small else '높은'} 항목은 {names}이고 {i18n.number(v)}{unit}입니다.", f"The {'lowest' if small else 'highest'} {word} is {names}: {i18n.number(v)}{unit}."), job.ref)


def _serves(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    """"Make it for 6", "6명이 먹을 거야": the servings, said without the word."""
    m = re.match(r"^\W*(?:(?:please )?(?:make|scale|change|do) (?:it|this|the recipe|them) (?:up |down )?(?:for|to|to serve) (?P<en>\d{1,4})(?: people| persons| servings)?|(?:이제\s*|그럼\s*)?(?P<ko>\d{1,4})\s?(?:명|사람)(?:이|분)?(?:\s*먹을 ?(?:거|것|양))?(?:으로|로)?\s*(?:이?야|이에요|예요|바꿔 ?(?:줘|주세요)|해 ?(?:줘|주세요)|만들어 ?(?:줘|주세요)))\W*$", t)
    x = int(m.group("en") or m.group("ko")) if m else 0
    return listask._correct(a, text, n, job, [Claim(job.skill.name + ".serves", ASSUMPTION, x, label=say("인분", "servings"))]) if x else None


def _needed(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    if not re.search(r"얼마|몇|필요|\bhow (?:much|many)\b", t) or re.search(r"\d", t) or settled.CHANGE.search(t) or inquiry.supposes(t):
        return None
    state = _state(job)
    said, left = listask._named(t, [listask.Row(str(i), x, 0) for i, x in job.skill.items])
    if not said:
        return None
    part = lambda f, i: state.get(f"{job.skill.name}.{f}{i}")  # noqa: E731
    rows = ", ".join(f"{r.name} {i18n.number(part('s', r.cid).value)}{part('y', r.cid).value if part('y', r.cid) else ''}" for r in said)
    serves = i18n.number(part("serves", "").value)
    return notes.tell(a, text, n, "list", say(f"{serves}인분에 {rows}입니다.", f"{rows} for {serves}."), job.ref)


def _priced(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    m = _MARGIN.search(t)
    if not m or not _PRICE.search(t) or settled.CHANGE.search(t):
        return None
    rate, cost = float(m.group("n") or m.group("n2") or m.group("n3")), _state(job).get(job.skill.name + ".total").value
    price = cost / (1 - rate / 100)
    return notes.tell(a, text, n, "list", say(f"마진율 {i18n.number(rate)}%면 판매가는 {i18n.number(round(price))}입니다(원가 {i18n.number(cost)}, 개당 이익 {i18n.number(round(price - cost))}). 마진율은 판매가에서 이익이 차지하는 비율로 계산했습니다.",
                                              f"At a {i18n.number(rate)}% margin the price is {i18n.number(round(price))} (cost {i18n.number(cost)}, profit {i18n.number(round(price - cost))}). The margin is the part of the price that is profit."), job.ref)


def _rebalance(a: "Agent", t: str, text: str, n: int, job: "inquiry.Job", say: Any) -> Optional[List["Answer"]]:
    m = _TO_SHARE.search(t)
    if not m or not _SELLS.search(t) or not (inquiry._asks(t) or re.search("얼마", t)):
        return None
    rows = [listask.Row(*r) for r in job.skill.amounts(_state(job))]
    said, _ = listask._named(t, rows)
    whole, share = sum(r.value for r in rows), float(m.group("n")) / 100
    if len(said) != 1 or whole <= 0:
        return None
    r, goal = said[0], whole * share
    by = round(r.value - goal)
    now = i18n.number(round(r.value / whole * 100, 1))
    pct = i18n.number(float(m.group("n")))
    if not by:
        return notes.tell(a, text, n, "list", say(f"{r.name} 비중은 이미 {pct}%입니다.", f"{r.name} is at {pct}% already."), job.ref)
    alone = round(abs(r.value - share * whole) / (1 - share)) if share < 1 else 0
    more = say(f" {'판 돈을 빼 가면' if by > 0 else '새 돈으로 사면'} {i18n.number(alone)}입니다.", f" If the money {'leaves' if by > 0 else 'is new to'} the portfolio, it is {i18n.number(alone)}.") if alone else ""
    return notes.tell(a, text, n, "list", say(f"{i18n.josa(r.name, '을/를')} {i18n.number(abs(by))}만큼 {'팔아' if by > 0 else '사'} 다른 자산과 바꾸면 {now}%에서 {pct}%가 됩니다.{more} 목록은 그대로입니다.".replace("만큼 사 ", "만큼 사서 "),
                                              f"{'Sell' if by > 0 else 'Buy'} {i18n.number(abs(by))} of {r.name}, moving it {'to' if by > 0 else 'from'} the others, to go from {now}% to {pct}%.{more} The list is unchanged."), job.ref)


__all__ = ["answer"]
