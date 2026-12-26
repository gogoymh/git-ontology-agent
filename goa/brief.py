"""Short sayings about the work there is, which name what they mean and leave the rest to be understood.

`full` writes one out as the sentence the other readers know: "기간 20년으로", "근속 3년 6개월로", "아니다 다시 넣어줘", "커피 4500원 두 잔",
"디자인 5일을 기획 다음에 넣어줘". `answer` works out a question that needs a small sum of its own and stores nothing: "1월 18일까지 끝내려면
며칠 줄여야 해?", "1억 모으려면 몇 년 걸려?", "작년 단가 12000원이었는데 얼마나 올랐어?", "넷이서 나누면?"."""
from __future__ import annotations

import datetime
import re
from fractions import Fraction
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from . import arith, i18n, inquiry, limits, lists, log, notes, seek, speech, timeline
from .intake import Message, whole
from .ontology import Claim
from .patterns import lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("brief")
MAX_CHARS = 80
_N = rf"(?:{arith.AMOUNT})"
_ONE = r"(?:하나|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|\d{1,3})"
_LEAD = r"^\W*(?:(?:아니다|아니야|아니|아냐|그럼|그러면|근데|음+|no|wait|actually|oh|sorry|then|ok)[\s,.!]+)*"

_TO = lazy(rf"{_LEAD}(?P<name>[가-힣][가-힣 ]{{0,11}}?)(?P<josa>을|를|은|는)?\s*(?P<v>\d[\d.,]*\s?(?:년|개월|달|시간|%|명|개|일|주)(?:\s?\d{{1,2}}\s?(?:개월|달))?)(?:으로|로)\s*(?P<do>(?:바꿔|변경해|해|수정해|고쳐)\s?(?:줘|주세요))?\W*$")
_SPAN = lazy(r"(?P<y>\d{1,3})\s?년\s?(?P<m>\d{1,2})\s?(?:개월|달)")
_BACK = lazy(r"^\W*(?:(?:아니다|아니야|아니|아냐|아 ?맞다|생각해 ?보니|그냥)[\s,.!]+)*(?:다시|도로|원래대로)\s*(?:넣어|포함해|추가해|붙여|되돌려|돌려 ?놔?|해)\s?(?:줘|주세요|놔|놓아 ?줘)?\W*$"
             r"|^\W*(?:(?:no|wait|actually|oh|sorry|hmm)[\s,.!]+)*(?:put|add|bring) (?:it|that|them) back(?: in)?(?: please)?\W*$")
_COUNTED = lazy(rf"^\W*(?P<name>[가-힣][가-힣 ]{{0,11}}?)\s+(?P<p>{_N})\s?원(?:짜리)?\s*(?P<k>{_ONE})\s?(?:잔|개|번|장|병|권|대|명|판|그릇|봉지|박스|줄|켤레|벌|통|회)\W*$")
_PLACE = lazy(r"^\W*(?P<what>[가-힣][^,?]{0,18}?\s*\d{1,3}\s?일)(?:을|를|은|는|도)?\s+(?P<where>[^,?]{1,20}?)\s*(?P<at>다음|뒤|앞|전)에\s*(?:넣어|추가해|끼워)\s?(?:줘|주세요)\W*$")
_NET = lazy(r"세금(?:을|은|도|만)?\s*(?:떼|빼|제하|내고|공제하)[가-힣]*\s*(?:나면\s*|주면\s*)?(?:얼마|손에|실제로|받|남)|\bafter tax(?:es)?\b.{0,30}\?")
_MOST = lazy(rf"^\W*(?P<what>[가-힣 ]{{1,12}}?)(?:이|가|은|는|을|를)?\s?(?P<v>{_N})\s?원?(?:을|를|은)?\s?(?:안 ?넘(?:는|게|도록)|넘지 ?않(?:는|게|도록)|이하(?:로|인|가 되는)?|이내(?:로|인)?|까지)\s?(?:선에서|한에서|한도에서|범위에서|에서|되는 ?한|되게)?\s?(?P<n>[가-힣 ]{{1,10}}?)(?:을|를|은|는)?\s?(?:최대(?:한|로)?|가장 ?많이|최대한 ?많이|꽉)\s?(?:맞춰|채워|늘려|올려|해|잡아)?\s?(?:줘|주세요)\W*$")

_BY = lazy(r"(?P<day>\d{4}-\d{2}-\d{2})(?:까지|에)?\s*(?:끝내|끝나|마치|마감하|완료하|맞추)[가-힣]*려면|\b(?:finish|done|end|complete)\b.{0,20}\bby (?P<en>\d{4}-\d{2}-\d{2})", re.IGNORECASE)
_HOW = lazy(r"(?:며칠|얼마나|몇 ?일)[^?]{0,12}(?:줄|당기|당겨|빼)|어떻게|뭘|무엇|\bhow (?:many days|much)\b.{0,20}\b(?:cut|shorten)|\bwhat (?:do i|should i|has to|must)\b")
_SAVE = lazy(rf"^\W*(?P<v>{_N})\s?원?(?:을|를)?\s*(?:모으|만들|채우|되|저축하|받으)[가-힣]{{0,3}}려면\s*(?:얼마나|몇 ?(?:년|개월|달)|언제까지)[가-힣 ]*\W*$|\bhow (?:long|many (?:years|months)) (?:to|until i|will it take to|does it take to) (?:save|reach|have|get to) [₩$]?(?P<en>{_N})", re.IGNORECASE)
_WAS = lazy(rf"^\W{{0,6}}(?:작년|재작년|지난 ?(?:해|달|주|번)|예전|전|처음|원래)?(?:에는|에|엔|의)?\s?(?P<name>[가-힣][가-힣 ]{{0,11}}?)\s?(?P<v>{_N})\s?(?:원|개|%|명)?\s*(?:이었|였|이던|던|하던)[가-힣]{{0,3}}\s*(?:지금은\s*|이제\s*)?(?:얼마나|몇 ?(?:%|퍼센트|프로))\s*(?:올랐|오른|늘었|늘어난|비싸|내렸|내린|줄었|싸|차이|변했|바뀌었)[가-힣 ]*\W*$"
            rf"|^\W*(?:the )?(?P<en>[a-z ]{{2,20}}?) was (?P<ven>{_N})(?: won)? (?:last year|last month|before|then),? how much (?:has it|did it|is it) (?:gone|go|risen|rise|up|down|changed?)", re.IGNORECASE)
_PER = lazy(rf"^\W*(?P<what>[가-힣]{{1,8}}?)(?:이|가|은|는)?\s*(?:개당|하나에|하나당|한 ?개에)\s*(?P<v>\d[\d.,]*)\s?(?P<u>kg|g|t|톤|그램|킬로|킬로그램|cm|m|l|리터|ml)(?:이)?(?:면|인데|라면)\s*(?:총|전부|모두|다 ?합쳐서?)?\s*(?:무게[가-힣]*\s*|몇\s?)[^\d]*$"
            r"|\bif each (?:one |unit |piece )?(?:weighs|is) (?P<ven>\d[\d.,]*) ?(?P<uen>kg|g|t|cm|m|l|ml)\b.{0,20}\b(?:how|what)\b", re.IGNORECASE)
_LATE = lazy(rf"^\W*(?P<what>[가-힣]{{2,8}}?)(?:이|가|를|을)?\s*(?P<v>\d[\d.,]*)\s?(?:%|퍼센트|프로)(?:가|이|를|을)?\s*(?:더\s*)?(?:붙으|붙이|가산되|가산하|얹으|더해지|추가되)면(?:\s*(?:총|합계|모두)?\s*얼마[가-힣]*)?\W*$")
_SPLIT = lazy(r"^\W*(?:그럼\s*)?(?:(?P<k>둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)(?:이서|이|으로|명이서)?|(?P<d>\d{1,2})\s?(?:명|사람)(?:이서|이|으로|에서)?)\s*(?:나누|나눠 ?내|내|쪼개|정산하)면(?:\s*(?:1인당\s*|인당\s*|한 ?명당\s*)?얼마[가-힣]*)?\W*$"
              r"|^\W*(?:what if|if) (?:we )?split (?:it )?(?:between|among|by|into|with) (?P<en>\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)(?: people| ways)?\W*$")
_PEOPLE = {"둘": 2, "셋": 3, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _specs(a: "Agent") -> List["inquiry.Job"]:
    return [j for j in a._jobs() if isinstance(j.skill, SpecSkill)]


def _list(a: "Agent", *kinds: str) -> Optional["inquiry.Job"]:
    jobs = [j for j in a._jobs() if isinstance(j.skill, lists.ListSkill)]
    return jobs[-1] if jobs and jobs[-1].skill.kind in kinds else None


# --- written out ----------------------------------------------------------------------------------------------------------------------
def full(a: "Agent", text: str) -> str:
    """`text` as the full sentence it stands for, or as it is."""
    t = " ".join(str(text).split())
    if len(t) > MAX_CHARS or "\n" in str(text).strip() or not a.n or not a._jobs() or notes.last(a).get("Unclear"):
        return text
    got = _back(a, t) or _to(a, t) or _counted(a, t) or _place(a, t) or _net(a, t) or _most(a, t)
    if not got:
        return text
    _log.info("%r is read as %r", t, got)
    return Message(got, whole(text), getattr(text, "redacted", False))


def _back(a: "Agent", t: str) -> str:
    """"아니다 다시 넣어줘" right after a change takes that change back; after anything else it names nothing."""
    if not _BACK.match(t.lower()) or notes.last(a).get("Offers"):
        return ""
    top = a.repo.log("main", n=1)
    if not top or inquiry.trailers(top[0][1]).get("Request", "") != f"req/{a.n}" and f"req.{a.n}" not in top[0][1] and f"req/{a.n}" not in top[0][1]:
        return ""
    return "undo that" if t.isascii() else "방금 바꾼 거 취소해줘"


def _to(a: "Agent", t: str) -> str:
    """"근속 3년 6개월로": the input it names and its new value, in the unit the input counts in."""
    m = _TO.match(t)
    if not m:
        return ""
    name = m.group("name").strip()
    hits = [(j, cid) for j in _specs(a) for cid in timeline.inputs_in(name, j)]
    if not hits:   # "기간" of "상환 기간"
        hits = [(j, i["id"]) for j in _specs(a) for i in j.skill.inputs if re.sub(r"\(.*\)$", "", j.skill.label(i["id"])).split()[-1:] == [name]]
    if len(hits) != 1:
        return ""
    job, cid = hits[0]
    item = next((i for i in job.skill.inputs if i["id"] == cid), None)
    span = _SPAN.search(m.group("v"))
    if item is None or not span and m.group("do"):
        return ""
    value = m.group("v")
    if span:
        months, convert = int(span.group("y")) * 12 + int(span.group("m")), item.get("convert") or {}
        if "년" in convert:
            value = f"{months}개월"
        elif "개월" in convert or "년" in str(item.get("keywords")):
            years = Fraction(months, 12)
            value = f"{float(years):.4f}".rstrip("0").rstrip(".") + "년"
        else:
            return ""
    return f"{i18n.josa(name, '을/를')} {i18n.josa(value, '으로/로')} 바꿔줘"


def _counted(a: "Agent", t: str) -> str:
    """"커피 4500원 두 잔" beside a list of what was spent: one more thing on it, for all of them."""
    m = _COUNTED.match(t)
    job = _list(a, lists.SPENT) if m else None
    if not m or job is None or any(x == m.group("name").strip() for _, x in job.skill.items):
        return ""
    each, k = arith.amount(m.group("p")), _count(m.group("k"))
    a._notices.append(f"{m.group('name').strip()} {i18n.number(each)}원씩 {k}개를 {i18n.number(each * k)}원으로 계산했습니다.")
    return f"{m.group('name').strip()} {each * k}원 추가해줘"


def _count(word: str) -> int:
    return int(word) if word.isdigit() else {"하나": 1, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}[word]


def _place(a: "Agent", t: str) -> str:
    m = _PLACE.match(t)
    job = _list(a, lists.PLAN) if m else None
    if not m or job is None or m.group("where").strip().lower() not in [x.lower() for _, x in job.skill.items]:
        return ""
    return f"{m.group('where').strip()} {m.group('at')}에 {m.group('what')} 추가해줘"


def _net(a: "Agent", t: str) -> str:
    """"이자 세금 떼면 얼마 받아?": the work has that amount already, under its name."""
    if not _NET.search(t.lower()) or re.search(r"\d", t):
        return ""
    for job in _specs(a):
        for cid in job.skill.produces:
            label = job.skill.label(cid)
            if re.match(r"세후|실수령", label) or label.endswith("after tax"):
                return f"{i18n.josa(label, '은/는')} 얼마야?" if re.search("[가-힣]", t) else f"what is the {label}?"
    return ""


def _most(a: "Agent", t: str) -> str:
    """"총액 50만원 안 넘는 선에서 수량 최대로 해줘": the largest value that keeps it, put in as an order of its own."""
    m = _MOST.match(t)
    jobs = _specs(a) if m else []
    if not m or len(jobs) != 1:
        return ""
    job, goal = jobs[0], arith.amount(m.group("v"))
    ids, out = timeline.inputs_in(m.group("n"), job), _result(job, m.group("what"))
    if len(ids) != 1 or not out:
        return ""
    now = job.state.get(ids[0])
    if now is None or not inquiry._number(now.value):
        return ""
    curve = seek.Curve(job.skill, inquiry.done(job), ids[0], out)

    def fits(x: Optional[float]) -> bool:
        return x is not None and x <= goal
    points = curve.points()
    good, bad = [k for k in points if fits(curve.result(k))], [k for k in points if not fits(curve.result(k))]
    if not good or not bad or max(good) > min(k for k in bad if k > min(good)):
        return ""
    k, _ = curve.edge(max(good), min(x for x in bad if x > max(good)), fits)
    shown = inquiry._Words(a.lang).value(job.skill, ids[0], curve.at(k))
    a._notices.append(f"{i18n.josa(job.skill.label(out), '이/가')} {i18n.number(goal)}을 넘지 않는 가장 큰 값은 {shown}입니다.")
    return f"{i18n.josa(job.skill.label(ids[0]), '을/를')} {i18n.josa(shown, '으로/로')} 바꿔줘"


def _result(job: "inquiry.Job", said: str) -> str:
    """The result `said` names ("총액" is the total of the work)."""
    hits = [s.cid for s in inquiry._spoken(said, job.skill, inquiry.done(job)) if s.cid in job.skill.produces]
    if len(set(hits)) == 1:
        return hits[0]
    return next((c for c in job.skill.produces if c.endswith(".total")), "") if re.fullmatch(r"\s*(?:총액|합계|총 ?금액|전체 ?금액|총합)\s*", said) else ""


# --- worked out ------------------------------------------------------------------------------------------------------------------------
def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """The answer to one of the questions above; None for any other message. Nothing is stored and nothing is offered."""
    t = " ".join(str(text).lower().split())
    if len(t) > MAX_CHARS or not a.n or not a._jobs() or speech.ORDER.search(t):
        return None
    say = inquiry._Words(a.lang)
    got = _deadline(a, t, say) or _save(a, t, say) or _was(a, t, say) or _per(a, t, say) or _late(a, t, say) or _split(a, t, say)
    if got is None:
        return None
    said, ref = got
    a.n += 1
    return notes.tell(a, text, a.n, "figure", said, ref)


Said = Optional[Tuple[str, str]]


def _deadline(a: "Agent", t: str, say: Any) -> Said:
    job = _list(a, lists.PLAN) if re.search(r"려면|\bby\b", t) else None
    m = _BY.search(lists.dates(t)) if job is not None and _HOW.search(t) else None
    if not m or job is None:
        return None
    skill, state = job.skill, inquiry.done(job)
    end, start = state.get(skill.name + ".end"), state.get(skill.name + ".start")
    try:
        goal, now = datetime.date.fromisoformat(m.group("day") or m.group("en")), datetime.date.fromisoformat(str(end.value))   # type: ignore[union-attr]
    except (ValueError, AttributeError):
        return None
    late = (now - goal).days
    if late <= 0:
        return say(f"지금 일정은 {now}에 끝나서 {goal}까지 맞습니다. 줄이지 않아도 됩니다.", f"The schedule ends on {now} already, in time for {goal}: nothing has to be cut."), job.ref
    stages = sorted(((c.value, i, x) for i, x in skill.items for c in [state.get(f"{skill.name}.d{i}")] if c is not None and inquiry._number(c.value)), reverse=True)
    ways, cut = [], late
    for days, i, name in stages[:1]:
        for k in range(1, int(days)):
            c = state.get(f"{skill.name}.d{i}").clone()
            c.value = int(days) - k
            left = limits._trial(skill, state, [c], None).get(skill.name + ".end")
            if left is not None and str(left.value) <= goal.isoformat():
                cut = k
                ways.append(say(f"{name} 기간을 {int(days)}일에서 {int(days) - k}일로 줄이기", f"cut {name} from {int(days)} to {int(days) - k} days"))
                break
    if start is not None and str(start.value)[:4].isdigit():
        for k in range(1, late + 8):
            c = start.clone()
            c.value = (datetime.date.fromisoformat(str(start.value)) - datetime.timedelta(k)).isoformat()
            left = limits._trial(skill, state, [c], None).get(skill.name + ".end")
            if left is not None and str(left.value) <= goal.isoformat():
                ways.append(say(f"시작일을 {c.value}로 당기기", f"start on {c.value}"))
                break
    how = say(" 방법은 " + ", 또는 ".join(ways) + "입니다.", " You could " + ", or ".join(ways) + ".") if ways else ""
    return say(f"지금 일정은 {now}에 끝나서 {goal}까지 끝내려면 {cut}일을 줄여야 합니다.{how} 저장된 값은 그대로입니다.",
               f"The schedule ends on {now}, so {cut} day{'s' if cut > 1 else ''} must go to end by {goal}.{how} Nothing was changed."), job.ref


def _save(a: "Agent", t: str, say: Any) -> Said:
    """How long the savings there are take to reach an amount."""
    m = _SAVE.search(t)
    job = next((j for j in _specs(a) if j.skill.name == "deposits"), None) if m else None
    if not m or job is None:
        return None
    goal, held = arith.amount(m.group("v") or m.group("en")), job.state.get("deposits.months")
    monthly = job.state.get("deposits.monthly")
    if held is None or monthly is None or not monthly.value:
        return None

    def net(k: int) -> Any:
        return limits._trial(job.skill, inquiry.done(job), [Claim(held.id, held.type, k, label=held.label)], None).get("deposits.net").value  # type: ignore[union-attr]
    low, high = 0, int(goal / monthly.value) + 1
    top = next((i.get("max") for i in job.skill.inputs if i["id"] == held.id), None)
    if top is not None and high > top:
        return None
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if net(mid) >= goal else (mid, high)
    span = f"{high // 12}년" + (f" {high % 12}개월" if high % 12 else "") if high >= 12 else f"{high}개월"
    return say(f"매달 {i18n.number(monthly.value)}씩 넣으면 {high}개월({span})째에 세후 {i18n.josa(i18n.number(net(high)), '이/가')} 되어 {i18n.josa(i18n.number(goal), '을/를')} 넘습니다. 저장된 값은 그대로입니다.",
               f"At {i18n.number(monthly.value)} a month it takes {high} months ({high // 12} years and {high % 12} months): {i18n.number(net(high))} after tax. Nothing was changed."), job.ref


def _was(a: "Agent", t: str, say: Any) -> Said:
    """"작년 단가 12000원이었는데 얼마나 올랐어?": that against what is stored; the old number goes nowhere."""
    m = _WAS.match(t)
    if not m:
        return None
    before = arith.amount(m.group("v") or m.group("ven"))
    for job in _specs(a):
        state, said = inquiry.done(job), m.group("name") or m.group("en")
        named = [said, re.sub(r"(?:은|는|이|가)$", "", said)]   # "단가" ends like a name with a particle
        ids = next((got for x in named for got in [timeline.inputs_in(x, job) or [y for y in [_result(job, x)] if y]] if got), [])
        c = state.get(ids[0]) if len(ids) == 1 else None
        if c is None or not inquiry._number(c.value) or not before:
            continue
        gap = c.value - before
        part = i18n.number(round(float(abs(gap)) / float(before) * 100, 1))
        label = job.skill.label(c.id)
        if not gap:
            return say(f"{i18n.josa(label, '은/는')} {i18n.number(c.value)}으로 그때와 같습니다.", f"The {label} is {i18n.number(c.value)}, the same as then."), job.ref
        return say(f"{i18n.josa(label, '은/는')} {i18n.number(before)}에서 {i18n.josa(i18n.number(c.value), '으로/로')} {i18n.number(abs(gap))}({part}%) {'올랐습니다' if gap > 0 else '내렸습니다'}. 저장된 값은 그대로입니다.",
                   f"The {label} went {'up' if gap > 0 else 'down'} by {i18n.number(abs(gap))} ({part}%), from {i18n.number(before)} to {i18n.number(c.value)}. Nothing was changed."), job.ref
    return None


def _per(a: "Agent", t: str, say: Any) -> Said:
    """"무게가 개당 3kg이면 총 몇 kg이야?": as many as the work counts, times that."""
    m = _PER.search(t)
    jobs = [j for j in _specs(a) if j.state.get(j.skill.name + ".qty") is not None] if m else []
    if not m or len(jobs) != 1:
        return None
    job, unit = jobs[0], m.group("u") or m.group("uen")
    each, count = Fraction(m.group("v") or m.group("ven")), job.state.get(jobs[0].skill.name + ".qty").value   # type: ignore[union-attr]
    total = Fraction(str(count)) * each
    shown = i18n.number(int(total) if total.denominator == 1 else float(total))
    return say(f"{i18n.number(count)}개에 하나당 {m.group('v')}{unit}이면 모두 {shown}{unit}입니다. 이 값은 견적에 넣지 않았습니다.", f"{i18n.number(count)} at {m.group('ven')} {unit} each come to {shown} {unit}. It is not part of the work."), job.ref


def _late(a: "Agent", t: str, say: Any) -> Said:
    """"연체이자 5% 붙으면?": a charge the work has no input for, on top of its total."""
    m = _LATE.match(t)
    jobs = [(j, next((c for c in j.skill.produces if c.endswith(".total")), "")) for j in _specs(a)] if m else []
    jobs = [(j, c) for j, c in jobs if c]
    if not m or len(jobs) != 1 or timeline.inputs_in(m.group("what"), jobs[0][0]) or not re.search(r"이자|료|비|금|세|수수료", m.group("what")):
        return None
    job, cid = jobs[0]
    c = inquiry.done(job).get(cid)
    if c is None or not inquiry._number(c.value):
        return None
    more = Fraction(str(c.value)) * Fraction(m.group("v")) / 100
    what, label = m.group("what"), job.skill.label(cid)
    return say(f"{label} {i18n.number(c.value)}에 {what} {m.group('v')}%({i18n.number(round(more))})가 붙으면 {i18n.number(round(Fraction(str(c.value)) + more))}입니다. {i18n.josa(what, '은/는')} 이 작업의 항목이 아니라 저장하지 않습니다.", ""), job.ref


def _split(a: "Agent", t: str, say: Any) -> Said:
    m = _SPLIT.match(t)
    job = _list(a, lists.SPLIT) if m else None
    if not m or job is None:
        return None
    said = m.group("k") or m.group("d") or m.group("en")
    k = int(said) if said.isdigit() else _PEOPLE[said]
    c = inquiry.done(job).get(job.skill.name + ".sum") or inquiry.done(job).get(job.skill.name + ".total")
    if not k or c is None or not inquiry._number(c.value):
        return None
    each = Fraction(str(c.value)) / k
    shown = i18n.number(int(each) if each.denominator == 1 else round(float(each)))
    return say(f"합계 {i18n.josa(i18n.number(c.value), '을/를')} {k}명이 나누면 1인당 {'' if each.denominator == 1 else '약 '}{shown}입니다. 저장된 {len(job.skill.items)}명 정산은 그대로입니다.",
               f"{i18n.number(c.value)} split {k} ways is {'' if each.denominator == 1 else 'about '}{shown} each. The split of {len(job.skill.items)} stays as it is."), job.ref


__all__ = ["answer", "full"]
