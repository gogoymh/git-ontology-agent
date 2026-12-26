"""What a message asks of a schedule (see goa.stages), and the changes only a schedule takes.

    2027-01-31까지 끝내려면 개발은 며칠까지 가능해? / 1월 10일엔 뭐 하고 있어? / 전체 며칠 걸려? / 하루에 80만원이면 총 얼마야?
    개발을 이틀 늦춰줘 / 기획하고 개발을 동시에 진행해줘 / 종료일을 2027-02-28로 맞춰줘

A question changes nothing. A change is one correction of the claims that say how a stage leans on the ones before it, so
the stages before it keep their claims as they were, and one undo takes it back."""
from __future__ import annotations

import datetime
import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, lists, log, notes, speech, stages
from .ontology import ASSUMPTION, CONSTRAINT, Claim, State
from .patterns import lazy

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("schedule")
MAX_REST = 120     # days off a schedule can hold

_LATER = lazy(r"늦춰|늦추|미뤄|미루|미룰|늦출|연기|뒤로\s*(?:밀|옮)|\b(?:delay(?:ed)?|postponed?|push(?:ed)?(?: back| out)?|put off|move[sd]? back|slip(?:s|ped)?)\b")
_SOONER = lazy(r"앞당|당겨|당기|땡겨|\b(?:bring forward|pull (?:in|forward|up)|move (?:up|forward)|advance)\b|\bearlier\b")
_SPANS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "이레": 7, "여드레": 8, "아흐레": 9, "열흘": 10, "보름": 15}
_SPAN = lazy(r"(?<![가-힣])(?P<ko>" + "|".join(_SPANS) + r")|(?P<n>\d{1,4})\s?(?P<u>일|주일?|days?\b|weeks?\b)|(?<![가-힣])(?P<w>일|한|두|세)\s?주일?|\b(?P<en>a|an|one|two|three|four|five) (?P<eu>days?|weeks?)\b")
_NUMBER = {"일": 1, "한": 1, "두": 2, "세": 3, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_ALL = lazy(r"일정|전체|전부|모두|모든|시작일?|프로젝트|\b(?:schedule|everything|all|whole|start|project|timeline)\b")
_BESIDE = lazy(r"동시에|병렬|나란히|(?:같이|함께)\s*(?:진행|시작|하|해)|겹쳐|\b(?:in parallel|at the same time|simultaneously|concurrently|alongside|side by side)\b|^\s*(?:please )?(?:do|run|start) .*\btogether\b")
_APART = lazy(r"순차|차례(?:로|대로)|순서대로|따로따로|하나씩|끝난 ?(?:뒤|다음|후)에? ?(?:시작|진행)|\b(?:one after (?:another|the other)|in sequence|sequentially|back to back)\b")
_TO_END = lazy(r"(?:종료일?|마감일?|끝나는 ?날|납기)(?:을|를|은|는)?\s*\S{0,14}?\s*(?:으로|로|에)\s*(?:맞춰|바꿔|변경|옮겨|해|당겨|미뤄|늦춰|잡아)|까지\s*(?:끝나게|끝나도록|끝내게|끝내도록|맞춰)|역산|\b(?:set|move|change|make) (?:the )?(?:end|finish)(?: date)? (?:to|on|be)\b|\b(?:plan|work) backwards?\b|\bso (?:that )?it (?:ends|finishes) (?:on|by)\b")
_TO_START = lazy(r"(?:시작일?|착수일?)(?:을|를|은|는)?\s*\S{0,14}?\s*(?:으로|로|에)|(?:부터|에)\s*시작(?:해|하)|\b(?:set|move|change|make) (?:the )?start(?: date)? (?:to|on|be)\b|\bstart (?:it )?on\b")
_DO = lazy(r"해\s?줘|해 ?주세요|춰|겨|꿔|뤄|해\s*$|하자|\b(?:set|move|change|make|plan|work|start|run|do|have|begin|delay|postpone|push|put|bring|pull)\b")
_REST = lazy(r"공휴일|휴일|휴무|쉬는 ?날|쉰다|쉬(?:어|자|고|기로|어요|ㄴ다|니까)|연휴|\b(?:holidays?|days? off|day-off|closed)\b")
_WORKED = lazy(r"(?:휴일|휴무|쉬는 ?날|공휴일)[이은는을를]?\s*(?:아니|아닌|취소|빼|지워|없)|(?:근무|일)(?:해|하는 ?날|하기로)|\b(?:not (?:a )?(?:holiday|day off)|is a working day|(?:remove|cancel|drop)\b.*\b(?:holiday|day off))\b")
_PAUSE = lazy(r"(?:끝나고|끝낸 ?(?:뒤|다음|후)에?|끝난 ?(?:뒤|다음|후)에?|마치고|다음에?|뒤에|후에)\s*(?:나서\s*)?(?P<span>.{1,12}?)\s*(?:만|은|간|동안|정도)?\s*(?:쉬|쉰|비우|비워|여유|버퍼|공백)|\b(?:rest|break|pause|gap|buffer)\b.*\bafter\b|\bafter\b.*\b(?:rest|break|pause|gap|buffer|off)\b")
_REORDER = lazy(r"순서(?:를|만|도)?\s*(?:서로\s*)?(?:바꿔|바꾸|변경|교체|뒤집)|(?:서로|맞) ?바꿔|\bswap\b|\b(?:switch|change|reverse) (?:the )?order\b")
_AHEAD = lazy(r"보다\s*(?:먼저|앞에|일찍)|\bbefore\b")
_BY_DAY = lazy(r"까지|전에|전까지|안에|맞추|\b(?:by|before|until)\b")
_HOW_LONG = lazy(r"며칠|몇 ?(?:일|주)|얼마(?:나)?|최대|\b(?:how (?:long|many|much)|longest|maximum|most|at most)\b")
_WHEN_START = lazy(r"(?:언제|며칠).{0,8}(?:시작|착수)|(?:시작|착수).{0,12}(?:언제|며칠)|\b(?:when|latest)\b.{0,30}\b(?:start|begin)")
_DOING = lazy(r"뭐|뭘|무엇|무슨|어떤 ?(?:일|단계|작업)|어느 ?(?:단계|작업)|어디까지|\bwhat|\bwhich (?:stage|step|task|part)\b|\bwhere (?:are|will) we\b")
_WHEN = lazy(r"언제|부터|까지|끝|시작|종료|남|\b(?:when|start|starts|begin|end|ends|finish|left|until|by|before)\b")
_WHOLE = lazy(r"전체|총|모두|전부|다 ?(?:해서|합|하면|끝)|일정|프로젝트|\b(?:whole|entire|overall|total|altogether|everything|all|it|schedule|project)\b")
_LASTS = lazy(r"며칠|몇 ?(?:일|주)|얼마나 ?(?:걸|돼|되|길)|기간|\b(?:how long|how many (?:days|weeks)|duration)\b")
_A_DAY = lazy(rf"(?:하루(?:에|당|에는)?|일당(?:이|은)?|1일(?:에|당)?|매일)\s*₩?(?P<ko>{arith.AMOUNT})\s?원?|₩?(?P<en>{arith.AMOUNT})\s?(?:won|krw)?\s?(?:a|per|each|/)\s?day\b|\bdaily (?:rate|cost|fee) (?:is |of |at )?₩?(?P<en2>{arith.AMOUNT})")
_COST = lazy(r"얼마|비용|총액|금액|\b(?:how much|total|cost|come to)\b")


class _Plan(NamedTuple):
    """One question or change about one schedule."""
    a: "Agent"
    t: str
    text: str
    n: int
    job: "inquiry.Job"
    state: State                    # with every result worked out
    named: List[Tuple[int, str]]    # the stages it names, in the order of the schedule
    say: "inquiry._Words"

    @property
    def p(self) -> str:
        return self.job.skill.name + "."

    @property
    def off(self) -> Tuple[str, ...]:
        return stages.holidays(self.value("rest"))

    @property
    def weekdays(self) -> bool:
        return self.value("basis") in stages.WEEKDAYS

    def value(self, cid: str) -> Any:
        c = self.state.get(self.p + cid)
        return c.value if c is not None else None

    def day(self, cid: str) -> datetime.date:
        return datetime.date.fromisoformat(str(self.value(cid)))

    def tell(self, ko: str, en: str) -> List["Answer"]:
        return notes.tell(self.a, self.text, self.n, "schedule", self.say(ko, en), self.job.ref)

    def correct(self, claims: List[Claim]) -> List["Answer"]:
        from . import listask
        _log.info("req.%d changes %s of %s", self.n, [c.id for c in claims], self.job.skill.name)
        return listask._correct(self.a, self.text, self.n, self.job, claims)

    def stage_names(self) -> str:
        return ", ".join(x for _, x in self.job.skill.items)


def _span(t: str, weekdays: bool) -> Optional[int]:
    """The days `t` says, a week as the working days it has."""
    m = _SPAN.search(t)
    if not m:
        return None
    if m.group("ko"):
        return _SPANS[m.group("ko")]
    n = int(m.group("n")) if m.group("n") else _NUMBER[m.group("w") or m.group("en")]
    unit = m.group("u") or m.group("eu") or "주"
    return n * ((5 if weekdays else 7) if unit[0] in "주w" else 1)


def _date_in(plan: _Plan) -> Optional[datetime.date]:
    """The day `t` names; one without a year is in the years of the schedule, when it falls there."""
    said = re.search(r"\d{4}\s?[-./년]", plan.t)
    first, last = plan.day("start"), plan.day("end")
    for today in ([] if said else [first, last.replace(month=1, day=1)]) + [datetime.date.today()]:
        near = re.search(r"오늘|내일|모레|주|달|\b(?:today|tomorrow|week|month|next|this)\b", plan.t)
        m = lists._ISO.search(lists.dates(plan.t, None if near else today))
        if m:
            try:
                day = datetime.date.fromisoformat(m.group())
            except ValueError:
                return None
            if said or near or first <= day <= last or today == datetime.date.today():
                return day
    return None


def answer(a: "Agent", text: str, n: int, jobs: Sequence["inquiry.Job"]) -> Optional[List["Answer"]]:
    t = text.lower()
    if len(t) > 200:
        return None
    for job in jobs:
        if job.skill.kind != lists.PLAN:
            continue
        state = inquiry._finish(job.skill, job.state.copy())
        if state.get(job.skill.name + ".end") is None:
            continue
        named = [(i, x) for i, x in job.skill.items if re.search((r"(?<![a-z])" if x.isascii() else r"(?<![가-힣])") + re.escape(x.lower()), t)]
        plan = _Plan(a, t, text, n, inquiry.Job(job.skill.on(state), job.state, job.ref), state, named, inquiry._Words(a.lang))
        asks = not speech.does(t) and ("?" in t or "？" in t or speech.asks(t) or speech.supposes(t))
        rests = not asks and (_REST.search(t) or _WORKED.search(t))
        for read in (_rest_days, _pause, *_CHANGES) if rests else _ASKED if asks and not speech.ORDER.search(t) else _CHANGES if _DO.search(t) and not asks else _ASKED[3:4]:
            got = read(plan)
            if got is not None:
                return got
    return None


# --- changes --------------------------------------------------------------------------------------------------------------------
def _lag(plan: _Plan, i: int, value: int) -> Claim:
    name = dict(plan.job.skill.items)[i]
    return Claim(f"{plan.p}lag{i}", ASSUMPTION, value, label=plan.say(f"{name} 늦춘 날", f"{name} delay"))


def _beside(plan: _Plan, i: int, name: str) -> Claim:
    return Claim(f"{plan.p}with{i}", CONSTRAINT, name, label=plan.say(f"{dict(plan.job.skill.items)[i]} 함께 시작", f"{dict(plan.job.skill.items)[i]} starts with"))


def _move(plan: _Plan) -> Optional[List["Answer"]]:
    """"개발을 이틀 늦춰줘": days between the stage and what it waits for; the whole schedule moves by its first day."""
    later, sooner = _LATER.search(plan.t), _SOONER.search(plan.t)
    if not (later or sooner) or _date_in(plan) is not None:
        return None
    days = _span(plan.t, plan.weekdays)
    if not plan.named and not _ALL.search(plan.t):
        return plan.tell(f"어느 단계를 옮길까요? 지금 단계는 {plan.stage_names()}입니다. 바꾼 것은 없습니다.", f"Which stage should move? There are {plan.stage_names()}. Nothing was changed.")
    what = plan.named[0][1] if plan.named else plan.say("전체 일정", "the schedule")
    if days is None:
        return plan.tell(f"{i18n.josa(what, '을/를')} 며칠 옮길까요? ‘{what} 이틀 늦춰줘’처럼 알려 주세요.", f"By how many days? Say it like “delay {what} by 2 days”.")
    days = days if later else -days
    if plan.named:
        i = plan.named[0][0]
        return plan.correct([_lag(plan, i, (stages.held(plan.state, f"{plan.p}lag{i}") or 0) + days)])
    cid = "finish" if stages.held(plan.state, plan.p + "finish") else "start"
    old = plan.state.get(plan.p + cid)
    return plan.correct([Claim(old.id, old.type, stages.go_on(plan.day(cid), days, plan.weekdays, plan.off).isoformat(), label=old.label)])


def _together(plan: _Plan) -> Optional[List["Answer"]]:
    """"기획하고 개발을 동시에 진행해줘": the later ones begin with the first one named."""
    beside, apart = _BESIDE.search(plan.t), _APART.search(plan.t)
    if not (beside or apart):
        return None
    p, state = plan.p, plan.state
    if apart and not beside:
        gone = [i for i, _ in plan.named or plan.job.skill.items if stages.held(state, f"{p}with{i}")]
        if not gone:
            return plan.tell("이미 한 단계씩 이어지는 일정입니다. 바꾼 것은 없습니다.", "The stages already follow one another, so nothing was changed.")
        return plan.correct([_beside(plan, i, plan.say(*stages.NONE)) for i in gone])
    stage = plan.named if plan.named else plan.job.skill.items if re.search(r"모두|모든|전부|\ball\b", plan.t) else []
    if len(stage) < 2:
        return plan.tell(f"어느 단계들을 동시에 진행할까요? 지금 단계는 {plan.stage_names()}입니다. ‘A하고 B를 동시에 진행해줘’처럼 두 개를 알려 주세요.",
                         f"Which stages should run together? There are {plan.stage_names()}. Name two of them.")
    first = stage[0][1]
    claims = [_beside(plan, i, first) for i, _ in stage[1:]]
    claims += [_lag(plan, i, 0) for i, _ in stage[1:] if stages.held(state, f"{p}lag{i}")]
    return plan.correct(claims)


def _days_said(plan: _Plan) -> List[str]:
    """Every day the message names, a run of them ("1월 11일부터 13일까지") day by day; without a year, in the years of the plan."""
    t = lists.dates(plan.t, None if re.search(r"\d{4}\s?[-./년]|오늘|내일|모레|이번|다음|\b(?:today|tomorrow|next|this)\b", plan.t) else plan.day("start"))
    out: List[str] = []
    last: Optional[datetime.date] = None
    run = False
    for m in re.finditer(r"(?P<iso>\d{4}-\d{2}-\d{2})|(?<![\d-])(?P<d>\d{1,2})(?=\s?일|\s*(?:,|and\b|are\b|is\b|$))(?!\d)|(?P<run>부터|에서|~|\b(?:to|through|until)\b)", t):
        if m.group("run"):
            run = last is not None
            continue
        try:
            day = datetime.date.fromisoformat(m.group("iso")) if m.group("iso") else last.replace(day=int(m.group("d"))) if last else None
        except ValueError:
            continue
        if day is None:
            continue
        if run and last is not None and 0 < (day - last).days <= MAX_REST:
            out += [(last + datetime.timedelta(k)).isoformat() for k in range(1, (day - last).days)]
        out.append(day.isoformat())
        last, run = day, False
    return sorted(dict.fromkeys(out))


def _rest_days(plan: _Plan) -> Optional[List["Answer"]]:
    """"1월 11일 휴일로 빼줘", "January 11 is a holiday": days no stage is worked on."""
    said = _days_said(plan)
    if not said:
        return None
    gone = bool(_WORKED.search(plan.t))
    now = [x for x in plan.off if x not in said] if gone else sorted({*plan.off, *said})
    if len(now) > MAX_REST:
        return plan.tell(f"쉬는 날은 {MAX_REST}일까지 넣을 수 있어 바꾸지 않았습니다.", f"A schedule takes {MAX_REST} days off at most, so I changed nothing.")
    if tuple(now) == plan.off:
        return plan.tell(f"{', '.join(said)}은 이미 {'일하는 날' if gone else '쉬는 날'}입니다. 바꾼 것은 없습니다.", f"{', '.join(said)}: {'a working day' if gone else 'a day off'} already. Nothing was changed.")
    _log.info("req.%d: days off are now %s", plan.n, now)
    return plan.correct([Claim(plan.p + "rest", CONSTRAINT, ", ".join(now) or plan.say(*stages.NONE), label=plan.say("쉬는 날", "days off"))])


def _pause(plan: _Plan) -> Optional[List["Answer"]]:
    """"개발 끝나고 이틀 쉬자": days between a stage and the one after it."""
    m = _PAUSE.search(plan.t)
    if not m or len(plan.named) != 1 or _days_said(plan):
        return None
    days, items = _span(m.group("span") or plan.t, plan.weekdays), plan.job.skill.items
    if days is None:
        return None
    i, name = plan.named[0]
    at = [k for k, _ in items].index(i)
    if at + 1 == len(items):
        return plan.tell(f"{name} 뒤에는 단계가 없어 바꾸지 않았습니다.", f"No stage comes after {name}, so I changed nothing.")
    after = items[at + 1][0]
    return plan.correct([_lag(plan, after, days)])


def _reorder(plan: _Plan) -> Optional[List["Answer"]]:
    """"개발이랑 테스트 순서 바꿔줘", "테스트를 개발보다 먼저 해줘": the stages keep their days, and only their places change."""
    ahead = _AHEAD.search(plan.t)
    if len(plan.named) != 2 or not (_REORDER.search(plan.t) or ahead and not re.search(r"\d", plan.t)):
        return None
    items = list(plan.job.skill.items)
    x, y = (items.index(k) for k in plan.named)
    if ahead and not _REORDER.search(plan.t):
        spots = {k: plan.t.find(k[1].lower()) for k in plan.named}
        first, other = sorted(plan.named, key=lambda k: spots[k])
        if items.index(first) < items.index(other):
            return plan.tell(f"이미 {i18n.josa(first[1], '이/가')} {other[1]}보다 먼저입니다. 바꾼 것은 없습니다.", f"{first[1]} comes before {other[1]} already. Nothing was changed.")
        items.remove(first)
        items.insert(items.index(other), first)
    else:
        items[x], items[y] = items[y], items[x]
    from . import listing
    return listing._commit(plan.a, plan.text, plan.n, plan.job, items, [])


def _pinned(plan: _Plan) -> Optional[List["Answer"]]:
    """The first or the last day set to a date. A last day moves the first one, back to front."""
    p, state = plan.p, plan.state
    end = _TO_END.search(plan.t)
    if not end and not _TO_START.search(plan.t) or plan.named:
        return None
    day = _date_in(plan)
    if day is None:
        return None
    held = stages.held(state, p + "finish")
    if end:
        if held:
            old = state.get(p + "finish")
            return plan.correct([Claim(old.id, old.type, day.isoformat(), label=old.label)])
        first = stages.first_day(day, stages.rows(state, p, plan.job.skill.items), plan.weekdays, plan.off)
        return plan.correct([Claim(p + "start", ASSUMPTION, first.isoformat(), label=state.get(p + "start").label)])
    if not held:
        return plan.correct([Claim(p + "start", ASSUMPTION, day.isoformat(), label=state.get(p + "start").label)])
    return plan.correct([Claim(p + "finish", CONSTRAINT, plan.say(*stages.NONE), label=state.get(p + "finish").label), Claim(p + "start", ASSUMPTION, day.isoformat(), label=state.get(p + "start").label)])


# --- questions ------------------------------------------------------------------------------------------------------------------
def _room(plan: _Plan) -> Optional[List["Answer"]]:
    """"1월 31일까지 끝내려면 개발은 며칠까지 가능해?", "언제 시작해야 해?"."""
    if not _BY_DAY.search(plan.t):
        return None
    begin = _WHEN_START.search(plan.t)
    if not begin and not (_HOW_LONG.search(plan.t) and plan.named):
        return None
    day = _date_in(plan)
    if day is None:
        return None
    p, items = plan.p, plan.job.skill.items
    rows, start = stages.rows(plan.state, p, items), plan.day("start")
    if begin:
        first = stages.first_day(day, rows, plan.weekdays, plan.off)
        return plan.tell(f"{day}까지 끝내려면 늦어도 {first}에 시작해야 합니다. 지금 시작일은 {start}이고 바꾸지 않았습니다.", f"To finish by {day} it has to start on {first} at the latest. It starts on {start} now, and nothing was changed.")
    i, name = plan.named[0]
    at = [k for k, _ in items].index(i)

    def ends(days: int) -> datetime.date:
        return stages.last_day(start, [[days, *r[1:]] if k == at else r for k, r in enumerate(rows)], plan.weekdays, plan.off)

    now, josa = i18n.number(rows[at][0]), i18n.josa(name, "은/는")
    if ends(1) > day:
        return plan.tell(f"{josa} 하루로 줄여도 {ends(1)}에 끝나 {day}까지 맞출 수 없습니다. 저장된 값은 바꾸지 않았습니다.", f"Even with 1 day of {name} it ends on {ends(1)}, so {day} can't be met. Nothing was changed.")
    good, bad = 1, lists.MAX_DAYS + 1
    while bad - good > 1:
        mid = (good + bad) // 2
        good, bad = (mid, bad) if ends(mid) <= day else (good, mid)
    if good == lists.MAX_DAYS:
        return plan.tell(f"{josa} 전체 종료일을 늦추지 않습니다. 저장된 값은 바꾸지 않았습니다.", f"{name} does not move the end date. Nothing was changed.")
    unit = plan.say("평일 ", "working ") if plan.weekdays else ""
    return plan.tell(f"{josa} {unit}{good}일까지 가능합니다. 그러면 전체가 {ends(good)}에 끝납니다. 지금은 {now}일이고 바꾸지 않았습니다.",
                     f"{name[:1].upper() + name[1:]} can take {good} {unit}days at most; it all ends on {ends(good)} then. It is {now} now, and nothing was changed.")


def _moved(plan: _Plan) -> Optional[List["Answer"]]:
    """"디자인을 이틀 늦추면 언제 끝나?": when it would all end, with nothing changed."""
    later = _LATER.search(plan.t)
    days = _span(plan.t, plan.weekdays) if later or _SOONER.search(plan.t) else None
    if days is None or not (plan.named or _ALL.search(plan.t)) or lists._ISO.search(lists.dates(plan.t)):
        return None
    days = days if later else -days
    items, rows, start = plan.job.skill.items, stages.rows(plan.state, plan.p, plan.job.skill.items), plan.day("start")
    if plan.named:
        rows[[i for i, _ in items].index(plan.named[0][0])][1] += days
    else:
        start = stages.go_on(start, days, plan.weekdays, plan.off)
    what = plan.named[0][1] if plan.named else plan.say("전체 일정", "the schedule")
    return plan.tell(f"{i18n.josa(what, '을/를')} {abs(days)}일 {'늦추면' if later else '앞당기면'} 전체가 {stages.last_day(start, rows, plan.weekdays, plan.off)}에 끝납니다. 지금은 {plan.day('end')}이고 바꾸지 않았습니다.",
                     f"Moving {what} {'back' if later else 'forward'} by {abs(days)} days, it all ends on {stages.last_day(start, rows, plan.weekdays, plan.off)}. It is {plan.day('end')} now, and nothing was changed.")


def _costs(plan: _Plan) -> Optional[List["Answer"]]:
    m = _A_DAY.search(plan.t)
    if not m or not _COST.search(plan.t) or re.search(r"\d", plan.t[:m.start()] + plan.t[m.end():]):
        return None
    rate = arith.amount(m.group("ko") or m.group("en") or m.group("en2"))
    days, what = _length(plan)
    total = i18n.number(arith.tidy(arith.exact(rate) * days))
    return plan.tell(f"{total}원입니다. {i18n.josa(what[0], '이/가')} {days}일이라 하루 {i18n.number(rate)}원을 {days}번 더한 값입니다. 저장된 값은 바꾸지 않았습니다.",
                     f"That is {total} won: {days} days of {what[1]} at {i18n.number(rate)} a day. Nothing stored was changed.")


def _length(plan: _Plan) -> Tuple[int, Tuple[str, str]]:
    """The days worked: of the stages named, else of them all; a day two stages share counts once, a gap not at all."""
    chosen = plan.named or plan.job.skill.items
    spans = sorted((plan.day(f"b{i}"), plan.day(f"e{i}")) for i, _ in chosen)
    total, reached = 0, spans[0][0] - datetime.timedelta(1)
    for b, e in spans:
        b = max(b, reached + datetime.timedelta(1))
        if e >= b:
            total, reached = total + stages.count(b, e, plan.weekdays, plan.off), e
    name = ", ".join(x for _, x in plan.named)
    return total, (name, name) if plan.named else ("전체 일정", "the whole schedule")


def _lasts(plan: _Plan) -> Optional[List["Answer"]]:
    if not _LASTS.search(plan.t) or _WHEN.search(plan.t) or not (plan.named or _WHOLE.search(plan.t) or re.search(r"걸|\btake", plan.t)) or re.search(r"\d", plan.t):
        return None
    days, what = _length(plan)
    unit = plan.say("평일 기준 ", " working") if plan.weekdays else ""
    first, last = (min(plan.day(f"b{i}") for i, _ in plan.named), max(plan.day(f"e{i}") for i, _ in plan.named)) if plan.named else (plan.day("start"), plan.day("end"))
    return plan.tell(f"{i18n.josa(what[0], '은/는')} {unit}{days}일입니다({first}~{last}).", f"{what[1][:1].upper() + what[1][1:]} takes {days}{unit} days ({first} to {last}).")


def _doing(plan: _Plan) -> Optional[List["Answer"]]:
    """"1월 10일엔 뭐 하고 있어?": the stages under way that day."""
    if not _DOING.search(plan.t) or plan.named or re.search(r"바뀌|달라|요일|\bchange", plan.t):
        return None
    day = _date_in(plan)
    if day is None:
        return None
    first, last = plan.day("start"), plan.day("end")
    on = [(x, plan.day(f"b{i}"), plan.day(f"e{i}")) for i, x in plan.job.skill.items if plan.day(f"b{i}") <= day <= plan.day(f"e{i}")]
    if plan.weekdays and day.weekday() > 4:
        return plan.tell(f"{day}은 주말이라 쉬는 날입니다. 평일만 세는 일정입니다.", f"{day} is on a weekend, and the schedule counts weekdays only.")
    if on:
        shown = ", ".join(f"{x}({b}~{e})" for x, b, e in on)
        nth = (day - on[0][1]).days + 1
        more = plan.say(f" {nth}일째입니다.", f" It is day {nth} of it.") if len(on) == 1 and not plan.weekdays else ""
        return plan.tell(f"{day}에는 {i18n.josa(shown, '을/를')} 진행합니다.{more}", f"On {day}: {shown}.{more}")
    if day.isoformat() in plan.off:
        return plan.tell(f"{day}은 쉬는 날로 정하신 날입니다.", f"{day} is a day off in the schedule.")
    if day < first:
        return plan.tell(f"{day}은 시작 전입니다. 일정은 {first}에 시작합니다.", f"Nothing yet on {day}: the schedule starts on {first}.")
    if day > last:
        return plan.tell(f"{day}이면 일정이 모두 끝난 뒤입니다. {last}에 끝납니다.", f"Nothing on {day}: the schedule ends on {last}.")
    return plan.tell(f"{day}은 단계와 단계 사이의 빈 날입니다.", f"No stage is under way on {day}.")


def margin(skill: Any, state: State, finish: str, say: "inquiry._Words") -> str:
    """How a schedule given both its first and its last day meets the last one."""
    p = skill.name + "."
    last = stages.last_day(datetime.date.fromisoformat(state.get(p + "start").value), stages.rows(state, p, skill.items), state.get(p + "basis").value in stages.WEEKDAYS, stages.holidays(stages.held(state, p + "rest")))
    over = (last - datetime.date.fromisoformat(finish)).days
    if over > 0:
        return say(f"그 시작일로는 {last}에 끝나 {finish}보다 {over}일 늦습니다.", f"Starting then, it ends on {last}, {over} days after {finish}.")
    return say(f"{finish}까지 {-over}일 여유가 있습니다.", f"That leaves {-over} days before {finish}.")


_CHANGES = (_reorder, _pause, _together, _pinned, _move)
_ASKED = (_room, _costs, _lasts, _doing, _moved)

__all__ = ["answer", "margin"]
