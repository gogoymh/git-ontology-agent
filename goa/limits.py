"""Limits a value must keep: "합계는 40만원을 넘으면 안 돼", "Keep the total under 400000".

A limit is one Constraint claim (`limit.<n>`) on main whose value is the claim it holds for, the direction and the bound
("invoice.total <= 400000"), with the request that said it. Before a correction is committed, `guard` computes in memory
what it would lead to; when that breaks a limit nothing is committed, and the answer says the limit, the value it would
become, and how far the input can go. The correction held back is a trailer of that answer (`Holds`), so "그래도 바꿔줘"
applies it, and only it, after a restart too."""
from __future__ import annotations

import datetime
import json
import re
from typing import TYPE_CHECKING, Any, List, NamedTuple, Optional, Sequence, Tuple

from . import i18n, inquiry, lists, log, notes, seek, settled, speech
from .patterns import lazy
from .intake import Message, whole
from .ontology import CONFIRMED, CONSTRAINT, DECISION, FINDING, Claim, State
from .specskill import SpecSkill, _tokens

if TYPE_CHECKING:
    from .agent import Agent, Answer

_log = log.get("limits")

PREFIX = "limit."
WATCH = "watch."     # a bound the user wants to hear about; it holds no change back
OPS = {"<=": ("이하", "at most"), "<": ("미만", "less than"), ">=": ("이상", "at least"), ">": ("초과", "more than")}
_NO = r"(?:으면|면|어서는|서는|어선|선|게 ?하면|지)?\s*(?:절대\s*)?(?:안 ?(?:돼|되|된|됩)|않(?:게|도록|아야)|마(?![가-힣])|말|못|곤란)"
_KO = (("<=", lazy(rf"(?:을|를|은|는|이|가)?\s*(?:넘|초과하|넘기|넘어가|넘어서){_NO}|이상(?:으로|은|이|을|는)?\s*(?:올라가|늘어나|커지)?{_NO}")),
       (">=", lazy(rf"(?:보다|밑으로|아래로|미만으로|이하로)?\s*(?:내려가|떨어지|적으|작으|낮으|줄어들|밑돌|모자라){_NO}|미만이{_NO}")),
       ("<=", lazy(r"(?:이하|아래|밑)(?:여야|이어야|로(?:만)?\s*(?:유지|지켜|맞춰|제한|묶|해야|하자|\W*$)|만 ?(?:돼|가능))|(?:까지만|이내여야|이내로 ?(?:유지|지켜|해야)|(?:을|를)? ?(?:한도|상한)(?:로|으로))")),
       ("<", lazy(r"미만(?:이어야|으로(?:만)?\s*(?:유지|지켜|맞춰|제한|해야))")),
       (">=", lazy(r"이상(?:이어야|은 ?(?:돼야|되어야|나와야|있어야)|으로(?:만)?\s*(?:유지|지켜|맞춰|해야)|(?:을|를)? ?(?:지켜|유지))|(?:은|는) ?(?:돼야|되어야|나와야|남아야)|(?:을|를)? ?하한(?:으로)")),
       (">", lazy(r"초과(?:여야|해야)|보다 ?(?:커야|많아야|높아야)")))
_EN_LEAD = r"\b(?:keep|must|should|shall|has to|have to|needs? to|can(?:no|')?t|cannot|never|limit|cap|don['’]?t let|do not let|make sure|hold|ensure)\b"
_EN = (("<=", lazy(r"\b(?:not|never|cannot|can['’]?t|mustn['’]?t|shouldn['’]?t|don['’]?t let\b.*|do not let\b.*) (?:to )?(?:exceed|go (?:over|above|beyond|past)|be (?:over|above|more than|higher than|greater than)|get (?:over|above)|pass)\b")),
       (">=", lazy(r"\b(?:not|never|cannot|can['’]?t|mustn['’]?t|shouldn['’]?t|don['’]?t let\b.*|do not let\b.*) (?:to )?(?:(?:go|fall|drop|get|be) (?:under|below|less than|lower than))\b")),
       ("<=", lazy(r"\b(?:at most|no more than|up to|within|under|below|or less|or under)\b|^\W*(?:please |i want to |let['’]s )*(?:limit|cap)\b.*\b(?:to|at)\b")),
       ("<", lazy(r"\b(?:less than|lower than|strictly (?:under|below))\b")),
       (">=", lazy(r"\b(?:at least|no less than|or more|above|over)\b")), (">", lazy(r"\b(?:more than|greater than|higher than)\b")))
# "할인은 최대 10%까지만", "최소 주문 수량은 50개야", "the discount can be at most 10%": the most or the least a value may be
_N = r"[₩$]?[\d][\d,.]*\s?(?:천만|백만|십만|만|천|억)?\s?(?:%|퍼센트|프로|원|개|명|일|시간|권|장|대|병|박스|건)?"
_SOFT = r"(?:이에요|예요|이야|야|입니다|임|이다|다|로 ?(?:제한|한정)\S*|만 ?(?:가능|돼|됩니다)\S*)?"
_CAPS = (("<=", lazy(rf"(?:최대(?:한|로)?|많아야|커야|기껏해야|아무리 ?많아도)\s*{_N}\s*(?:까지(?:만|야|이야|예요|입니다|가능|는)?|{_SOFT})(?:\s*(?:가능|돼|됩니다|허용|할인|줄 ?수 ?있)\S*)?[\s.!]*$|{_N}\s*까지(?:는|만|밖에|만은)?\s*(?:(?:해|깎아|빼|할인해|낮춰|내려)?\s?(?:줄|드릴|할|해줄|받을|쓸|낼|살|팔) ?수 ?(?:있|없)|(?:해|깎아|할인해)?\s?(?:줄게|드릴게|주자|줘도 ?돼|안 ?돼|못 ?(?:해|줘)))\S*[\s.!]*$|(?:상한|최대치|최대값|최댓값|최대 ?[가-힣]{{1,8}})(?:은|는|이|가)?\s*{_N}\s*{_SOFT}[\s.!]*$|{_N}\s*(?:까지만|을? ?넘기지 ?말)[\s.!]*$")),
         (">=", lazy(rf"(?:최소(?:한|로)?|적어도)\s*{_N}\s*(?:은|는)?\s*(?:{_SOFT}|부터\S*|(?:해야|돼야|되어야|사야|주문해야|있어야|필요)\S*(?: ?(?:해|돼|한다|합니다|돼요|해요))?)[\s.!]*$|(?:하한|최소치|최소값|최솟값|최소 ?[가-힣]{{1,6}}(?: ?[가-힣]{{1,6}})?)(?:은|는|이|가)?\s*{_N}\s*(?:{_SOFT}|부터\S*)[\s.!]*$")),
         ("<=", lazy(r"\b(?:at most|no more than|a maximum of|max(?:imum)? of|capped at|(?:up to|as much as) [\d,.]+ ?%? (?:only|at most|max))\b|\b(?:the )?(?:max(?:imum)?|highest|largest|biggest)(?: allowed| possible)? [a-z ]{2,30}? is\b|\bcan(?:not|['’]?t) (?:go|be) (?:over|above|more than|higher than)\b")),
         (">=", lazy(r"\b(?:at least|no less than|no fewer than|a minimum of|min(?:imum)? of)\b|\b(?:the )?(?:min(?:imum)?|lowest|smallest)(?: allowed| possible)? [a-z ]{2,30}? is\b|\bcan(?:not|['’]?t) (?:go|be) (?:under|below|less than|lower than|fewer than)\b")))


def caps(text: str) -> str:
    """The direction of a limit told as the most or the least a value may be; "" for an order or a question."""
    t = text.lower()
    if len(t) > 120 or len(re.findall(r"\d[\d,.]*", t)) != 1 or re.search(r"[?？]|얼마|몇 ", t) or speech.ORDER.search(re.sub(r"줄 ?수 ?(?:있|없)", " ", t)):
        return ""
    return next((op for op, pat in _CAPS if pat.search(t)), "")


_NAMED = lazy(r"^\W*(?P<name>.{1,40}?)(?:의)?\s*(?P<side>한도|상한선?|하한선?|최대치|최소치)(?:은|는|을|를)?\s*(?=[\d₩])|^\W*(?:set )?(?:a |the )?(?P<en>upper|lower|maximum|max|minimum|min)?\s?limit (?:of|on|for) (?:the )?(?P<of>[a-z ]{1,40}?) (?:is|to|at|of) ")
_LIST = lazy(r"(?:지켜야|지킬|정해 ?둔|걸어 ?둔|정한|설정한|걸린|지금|현재|무슨|어떤)\s*[가-힣 ]{0,8}(?:조건|한도|제한|상한|하한)[가-힣 ]*(?:뭐|무엇|있|알려|보여|목록|정리|어떻게)|^\W*(?:조건|한도|제한)(?: ?목록)?(?:은|는|이|가|을|를)?\s*(?:뭐|무엇|있|알려|보여|다 ?보여)[가-힣 ]*\W*$"
                   r"|\b(?:what|which|list|show)\b.*\b(?:limits?|constraints?|conditions)\b(?!.*\d)")
_LIFT = lazy(r"(?:한도|제한|상한|하한|조건)(?:선)?(?:은|는|을|를|도|만)?\s*(?:이제\s*|모두\s*|전부\s*|다\s*)*(?:없애|풀어|해제|지워|삭제|취소|빼|철회|제거|필요 ?없)|(?:넘어도|넘겨도|초과해도|내려가도) ?(?:돼|되|괜찮)"
                   r"|\b(?:remove|lift|drop|delete|clear|cancel|forget)\b.*\b(?:limits?|cap|constraints?)\b|\bno (?:more )?limit\b")
_ANYWAY = lazy(r"^\W*(?:네|응|아니|괜찮아|상관 ?없어|알아|ok|okay|yes|no)?[\s,]*(?:그래도|그냥|무시하고|어쨌든|상관 ?없이|한도(?:를)? ?(?:넘어도|무시하고)(?: ?(?:돼|되니까|괜찮으니))?)[\s,]*(?:그냥 )?(?:바꿔|변경해|수정해|적용해|진행해|해|되돌려|돌아가|저장해)\s?(?:줘|주세요|라|요|버려)?\W*$"
                     r"|^\W*(?:yes|ok|okay|no)?[\s,]*(?:please )?(?:change|do|apply|make|go ahead)(?: (?:it|that|the change|ahead|so))*\s*(?:anyway|regardless|nevertheless|still)?\W*$")


_DATE = lazy(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_BY = lazy(r"까지(?:는|만)?\s*(?:꼭|반드시|무조건)?\s*(?:끝나|끝내|마쳐|마치|완료|마무리|종료)\S*\s*(?:해|돼|된|합|되)|까지(?:는)?\s*(?:꼭|반드시|무조건)\s*(?:끝|마|완료)|보다\s*늦(?:으면|어지면|어서는)\s*안|\b(?:must|has to|have to|needs? to|should) (?:be (?:done|finished|over)|finish|end) (?:by|before|no later than)\b|\bno later than\b")


def amount_in(value: Any) -> Any:
    """The one amount of a value: a number, or the number a model wrote as text ("₩440,000"). None: there is none, or more."""
    if inquiry._number(value):
        return value
    found = [x.value for x in _tokens(value.lower()) if x.value is not None] if isinstance(value, str) and len(value) <= 80 else []
    return found[0] if len(found) == 1 else None


class Limit(NamedTuple):
    target: str
    op: str
    bound: Any

    def holds(self, value: Any) -> bool:
        value = amount_in(value) if not isinstance(self.bound, str) else value if isinstance(value, str) and _DATE.fullmatch(value) else None
        if value is None:
            return True
        return {"<=": value <= self.bound, "<": value < self.bound, ">=": value >= self.bound, ">": value > self.bound}[self.op]

    def off(self, value: Any) -> float:
        """How far `value` is past the bound."""
        if self.holds(value):
            return 0
        if isinstance(self.bound, str):
            return abs((datetime.date.fromisoformat(value) - datetime.date.fromisoformat(self.bound)).days) + (self.op in "<>")
        return abs(amount_in(value) - self.bound)

    @property
    def upper(self) -> bool:
        return self.op in ("<=", "<")


def of(c: Claim) -> Optional[Limit]:
    m = re.fullmatch(r"(\S+) (<=|<|>=|>) (-?[\d.e+]+|\d{4}-\d{2}-\d{2})", str(c.value or ""))
    if not m:
        return None
    if _DATE.fullmatch(m.group(3)):
        return Limit(m.group(1), m.group(2), m.group(3))
    x = float(m.group(3))
    return Limit(m.group(1), m.group(2), int(x) if x.is_integer() else x)


def kept(state: State) -> List[Tuple[Claim, Limit]]:
    return [(c, x) for c in notes.kept(state, PREFIX) for x in [of(c)] if x is not None]


_TELL_ME = lazy(r"(?P<below>이하|미만|밑으로|아래로)?(?P<above>이상|초과|넘)?(?:가|이|으)?\s*(?:되|돼|떨어지|내려가|줄어들|올라가|늘어나|남)?(?:으)?(?:면|거든)\s*(?:꼭 |바로 |나한테 |저한테 )*(?:알려|말해|얘기해|경고해|알림)|\b(?:tell|warn|alert|notify|let) me (?:know )?(?:when|if|once)\b")
_BELOW_EN = lazy(r"\b(?:below|under|less than|fewer than|at most|or (?:less|fewer|below)|down to|drops? to|falls? to)\b")


def _watch(a: "Agent", text: str, n: int, main: State, say: "inquiry._Words") -> Optional[List["Answer"]]:
    """"볼펜 30개 이하면 알려줘": kept, and said in the answer to the change that gets there."""
    t = text.lower()
    m = _TELL_ME.search(t)
    if not m or re.search(r"[?？]|얼마|몇 ", t):
        return None
    numbers = [x for x in _tokens(t) if x.value is not None]
    down = m.group("below") or re.search(r"이하|미만|밑으로|아래로|떨어지|내려가|줄어들|남으면", t) or _BELOW_EN.search(t)
    up = m.group("above") or re.search(r"이상|초과|넘|올라가|늘어나", t) or re.search(r"\b(?:over|above|more than|at least|or more|exceeds?|reach(?:es)?)\b", t)
    hit = _target(a, t, numbers[0].start) if len(numbers) == 1 and (down or up) else None
    if hit is None:
        return None
    job, cid = hit
    strict = re.search(r"미만|below|under|less than|fewer than(?!.*or)", t) if down else re.search(r"초과|넘|over|above|more than|exceed", t)
    x = Limit(cid, ("<" if strict else "<=") if down else (">" if strict else ">="), numbers[0].value)
    claim = Claim(f"{WATCH}{n}", CONSTRAINT, f"{x.target} {x.op} {x.bound}", label=say("알림 기준", "tell me when"))
    now = job.state.get(cid).value
    shown = _show(a, job.state, x, say)
    said = say(f"{i18n.josa(shown, '이/가')} 되면 바로 말씀드리겠습니다. 지금은 {say.exact(job.skill, cid, now)}입니다.", f"I'll tell you when it is so: {shown}. It is {say.exact(job.skill, cid, now)} now.")
    if inquiry._number(now) and x.holds(now):
        said = say(f"지금 값이 {i18n.josa(say.exact(job.skill, cid, now), '이라/라')} 이미 {shown}입니다. 다음에 바뀔 때도 말씀드리겠습니다.", f"It is {say.exact(job.skill, cid, now)} now, so it is so already: {shown}. I'll say it again after the next change.")
    _log.info("req.%d watches %s", n, claim.value)
    return notes.keep(a, text, n, "limits", said, [claim])


def reached(a: "Agent", state: State, requests: Sequence[str]) -> List[str]:
    """What the user wanted to hear about and `requests` brought about."""
    say = inquiry._Words(a.lang)
    out = []
    for c in notes.kept(state, WATCH):
        x, now = of(c), state.get((of(c) or Limit("", "", 0)).target)
        if x is not None and now is not None and now.from_ in requests and inquiry._number(now.value) and x.holds(now.value):
            out.append(say(f"{i18n.josa(now.label or x.target, '이/가')} {_plain(now.value)}입니다. {say.nth(c.from_)}에서 {_show(a, state, x, say)}이면 알려 달라고 하셨습니다.",
                           f"The {now.label or x.target} is {_plain(now.value)}. In {say.nth(c.from_)} you asked to hear when it is so: {_show(a, state, x, say)}."))
    return out


def _plain(value: Any) -> str:
    return i18n.number(value) if inquiry._number(value) else str(value)


def _op(t: str) -> str:
    """The direction a sentence sets a limit in; "" when it sets none."""
    for op, pat in _KO:
        if pat.search(t):
            return op
    if caps(t):
        return caps(t)
    m = _NAMED.search(t)
    if m:
        side = m.group("side") or m.group("en") or "max"
        return ">=" if side.startswith(("하한", "최소", "low", "min")) else "<="
    if re.search(_EN_LEAD, t):
        return next((op for op, pat in _EN if pat.search(t)), "")
    return ""


def states(text: str) -> bool:
    """Whether `text` sets a limit: nothing about what must not change is read from it then."""
    t = text.lower()
    return len(t) < 200 and bool(re.search(r"\d", t)) and not re.search(r"[?？]|얼마|몇 ", t) and bool(_op(t))


def _show(a: "Agent", state: State, x: Limit, say: "inquiry._Words") -> str:
    """"합계 금액 400,000 이하"."""
    skill = next((s for s in a.skills if isinstance(s, SpecSkill) and s.names(x.target)), None)
    c = state.get(x.target)
    label = c.label if c is not None and c.label else skill.label(x.target) if skill else x.target
    if isinstance(x.bound, str):
        ko, en = {"<=": ("까지", "by"), "<": (" 전", "before"), ">=": ("부터", "from"), ">": (" 뒤", "after")}[x.op]
        return say(f"{label} {x.bound}{ko}", f"{label} {en} {x.bound}")
    bound = say.exact(skill, x.target, x.bound) if skill else i18n.number(x.bound)
    return say(f"{label} {bound} {OPS[x.op][0]}", f"{label} {OPS[x.op][1]} {bound}")


def _target(a: "Agent", t: str, at: int) -> Optional[Tuple["inquiry.Job", str]]:
    """The number of the work there is that `t` sets a limit for: the one named last before the bound at `at`."""
    hits: List[Tuple[int, "inquiry.Job", str]] = []
    for job in a._jobs():
        if not isinstance(job.skill, SpecSkill):
            continue
        state = inquiry._finish(job.skill, job.state.copy())
        for s in inquiry._spoken(t, job.skill, state):
            if inquiry._number(state.get(s.cid).value) or state.get(s.cid).value is None:
                hits.append((s.start, inquiry.Job(job.skill, state, job.ref), s.cid))
    if not hits and caps(t):   # "할인은 최대 10%까지만": an input called by a word of its own
        hits = [(s.start, job, s.cid) for job in a._jobs() for s in inquiry._by_keyword(t, job.skill, job.state)][:1]
    ids = [h for h in hits if h[0] < at] or hits
    if not ids:
        return None
    best = max(ids, key=lambda h: h[0])
    same = [h for h in ids if h[0] == best[0]]
    called = settled.named(t, [h[1].skill for h in same], same[0][1].state) if len(same) > 1 else []
    best = next((h for h in same if h[1].skill in called), best)
    return best[1], best[2]


def answer(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    t = text.lower()
    if len(t) > 200:
        return None
    say = inquiry._Words(a.lang)
    if _ANYWAY.match(t):
        got = _anyway(a, text, n)
        if got is not None:
            return got
    main = a.repo.read_state("main")
    held = kept(main)
    watched = notes.kept(main, WATCH)
    if watched and re.search(r"알림|알려|\balerts?\b", t) and re.search(r"필요 ?없|취소|꺼|그만|안 ?(?:해|알려)|\b(?:stop|cancel|remove|no)\b", t):
        return notes.keep(a, text, n, "limits", say("알림 기준을 없앴습니다.", "I'll no longer tell you."), drop=[c.id for c in watched])
    if _LIFT.search(t) and not re.search(r"[?？]", t):
        return _lift(a, text, n, main, held, say) if held or re.search(r"한도|limit", t) else None
    got = _set_day(a, text, n, main, held, say)
    if got is not None:
        return got
    got = _watch(a, text, n, main, say)
    if got is not None:
        return got
    if states(text):
        return _set(a, text, n, main, held, say)
    if _LIST.search(t):
        if not held:
            return notes.tell(a, text, n, "limits", say("정해 둔 한도가 없습니다. ‘합계는 40만원을 넘으면 안 돼’처럼 정할 수 있습니다.", "There are no limits yet. Set one like “keep the total under 400000”."))
        return notes.tell(a, text, n, "limits", say("지켜야 할 조건입니다.", "Limits to keep:") + "\n" + "\n".join(rows(a, main, say)))
    return None


def rows(a: "Agent", main: State, say: "inquiry._Words") -> List[str]:
    """One line for each limit, with the value there is."""
    out = []
    for c, x in kept(main):
        now = main.get(x.target)
        over = now is not None and not x.holds(now.value)
        out.append(f"- {_show(a, main, x, say)}({say.nth(c.from_)})" + (say(f", 지금 {_plain(now.value)}", f", now {_plain(now.value)}") if now is not None and (inquiry._number(now.value) or isinstance(x.bound, str)) else "")
                   + (say(" 한도를 어긴 상태입니다", " which breaks it") if over else ""))
    return out


def _lift(a: "Agent", text: str, n: int, main: State, held: Sequence[Tuple[Claim, Limit]], say: "inquiry._Words") -> List["Answer"]:
    t = text.lower()
    if not held:
        return notes.tell(a, text, n, "limits", say("정해 둔 한도가 없습니다. 바꾼 것은 없습니다.", "There are no limits, so nothing was changed."))
    hit = _target(a, t, len(t))
    gone = [(c, x) for c, x in held if hit is not None and x.target == hit[1]]
    if not gone and (len(held) == 1 and hit is None or re.search(r"모두|모든|전부|다 |\b(?:all|every)\b", t)):
        gone = list(held)
    if not gone:
        rows = ", ".join(_show(a, main, x, say) for _, x in held)
        return notes.tell(a, text, n, "limits", say(f"어느 한도를 없앨까요? 지금 한도는 {rows}입니다.", f"Which limit? There is {rows}."))
    return notes.keep(a, text, n, "limits", say(f"{', '.join(_show(a, main, x, say) for _, x in gone)} 한도를 없앴습니다.", f"I removed the limit: {', '.join(_show(a, main, x, say) for _, x in gone)}."), drop=[c.id for c, _ in gone])


def _set(a: "Agent", text: str, n: int, main: State, held: Sequence[Tuple[Claim, Limit]], say: "inquiry._Words") -> Optional[List["Answer"]]:
    t = text.lower()
    numbers = [x for x in _tokens(t) if x.value is not None]
    if not numbers:
        return None
    first = _target(a, t, len(t))
    if first is None:
        return _set_on_words(a, text, n, main, held, numbers, say)
    named = inquiry._spoken(t, first[0].skill, first[0].state)
    numbers = [x for x in numbers if not any(s.start <= x.start < s.end for s in named)]
    if len(numbers) != 1:
        return None
    job, cid = _target(a, t, numbers[0].start) or first
    cid = _of_item(job, t, cid)
    if settled.another(text, job.skill) or any(s.name != job.skill.name and not any(j.skill.name == s.name for j in a._jobs()) for s in settled.owners(a.skills, text)):
        return None  # a condition of work that is only being asked for
    if cid in job.skill._items and re.search(r"예산|budget|한도|limit", job.skill.label(cid).lower()):
        return None  # a budget is a condition of the work itself: its new value is a correction
    x = Limit(cid, _op(t), numbers[0].value)
    old = next((c for c, y in held if y.target == cid and y.upper == x.upper), None)
    claim = Claim(old.id if old is not None else f"{PREFIX}{n}", CONSTRAINT, f"{x.target} {x.op} {x.bound}", label=say("한도", "limit"))
    main.put(claim)
    shown, now = _show(a, job.state, x, say), job.state.get(cid).value
    other = next((y for _, y in held if y.target == cid and y.upper != x.upper and not x.holds(y.bound)), None)
    said = say(f"{shown} 조건을 지키겠습니다.", f"I'll keep the {shown}.")
    if inquiry._number(now):
        said += say(f" 지금은 {say.exact(job.skill, cid, now)}입니다.", f" It is {say.exact(job.skill, cid, now)} now.")
        if not x.holds(now):
            said = say(f"{shown} 조건을 기억했습니다. 지금 값이 {i18n.josa(say.exact(job.skill, cid, now), '이라/라')} 이미 이 한도를 어긴 상태입니다. 값은 바꾸지 않았습니다.",
                       f"I noted the limit: {shown}. It is {say.exact(job.skill, cid, now)} now, which breaks the limit already. No value was changed.")
    if other is not None:
        said += say(f" 앞서 정한 {_show(a, job.state, other, say)} 조건과 함께 지킬 수는 없습니다.", f" It cannot hold together with the earlier limit: {_show(a, job.state, other, say)}.")
    return notes.keep(a, text, n, "limits", said, [claim])


def _of_item(job: "inquiry.Job", t: str, cid: str) -> str:
    """"의자는 최대 40개까지만" limits how many chairs there are, not what they come to: the unit says which value is meant."""
    if getattr(job.skill, "kind", "") != lists.QUOTE:
        return cid
    names = [i for i, x in job.skill.items if x.lower() in t]
    if len(names) != 1 or re.search(r"금액|합계|소계|총|단가|가격|수량|할인|\b(?:total|subtotal|amount|price|quantity|discount)\b", t):
        return cid
    count = re.search(r"\d[\d,.]*\s?(?:개|명|권|장|대|병|박스|건|units?|pieces?|pcs)", t) or not re.search(r"원|만|%|won|\$", t)
    return f"{job.skill.name}.q{names[0]}" if count and job.state.get(f"{job.skill.name}.q{names[0]}") is not None else cid


def _set_day(a: "Agent", text: str, n: int, main: State, held: Sequence[Tuple[Claim, Limit]], say: "inquiry._Words") -> Optional[List["Answer"]]:
    """A limit on a day of a schedule: "종료일은 2027-01-25를 넘으면 안 돼", "2월 3일까지는 끝나야 해"."""
    t = text.lower()
    if inquiry._asks(t):
        return None
    jobs = [j for j in a._jobs() if getattr(j.skill, "kind", "") == lists.PLAN]
    day = _DATE.search(lists.dates(t)) if jobs else None
    op = _op(t) or ("<=" if _BY.search(t) else "") if day else ""
    if not day or not op:
        return None
    job = next((j for j in jobs if any(x.lower() in t for _, x in j.skill.items)), jobs[-1])
    skill, state = job.skill, inquiry._finish(job.skill, job.state.copy())
    stage = next((i for i, x in skill.items if x.lower() in t), None)
    begin = re.search(r"시작|착수|\b(?:start|begin)", t)
    cid = f"{skill.name}." + (f"{'b' if begin else 'e'}{stage}" if stage else "start" if begin else "end")
    if state.get(cid) is None:
        return None
    x = Limit(cid, op, day.group())
    old = next((c for c, y in held if y.target == cid and y.upper == x.upper), None)
    claim = Claim(old.id if old is not None else f"{PREFIX}{n}", CONSTRAINT, f"{x.target} {x.op} {x.bound}", label=say("한도", "limit"))
    main.put(claim)
    shown, now = _show(a, state, x, say), state.get(cid).value
    said = say(f"{shown} 조건을 지키겠습니다. 지금은 {now}입니다.", f"I'll keep the {shown}. It is {now} now.") if x.holds(now) else \
        say(f"{shown} 조건을 기억했습니다. 지금 값이 {i18n.josa(now, '이라/라')} 이미 이 한도를 어긴 상태입니다. 값은 바꾸지 않았습니다.",
            f"I noted the limit: {shown}. It is {now} now, which breaks the limit already. No value was changed.")
    return notes.keep(a, text, n, "limits", said, [claim])


def _set_on_words(a: "Agent", text: str, n: int, main: State, held: Sequence[Tuple[Claim, Limit]], numbers: Sequence[Any], say: "inquiry._Words") -> Optional[List["Answer"]]:
    """With a model connected: a limit on a finished value it wrote, called by its label. The model reads the limit with the
    rest of the state, and a result that breaks it says so (see `broken`)."""
    t = text.lower()
    if a.llm.offline or a.open_tasks() or len(numbers) != 1:
        return None
    hits = [c for c in main if c.type in (FINDING, DECISION) and c.status == CONFIRMED and "#" not in c.id and " " not in c.id
            and amount_in(c.value) is not None and settled._at((c.label or c.id).lower(), t)]
    if len(hits) != 1:
        return None
    x = Limit(hits[0].id, _op(t), numbers[0].value)
    old = next((c for c, y in held if y.target == x.target and y.upper == x.upper), None)
    claim = Claim(old.id if old is not None else f"{PREFIX}{n}", CONSTRAINT, f"{x.target} {x.op} {x.bound}", label=say("한도", "limit"))
    shown = _show(a, main, x, say)
    said = say(f"{shown} 조건을 지키겠습니다. 지금은 {hits[0].value}입니다.", f"I'll keep the {shown}. It is {hits[0].value} now.") if x.holds(hits[0].value) else \
        say(f"{shown} 조건을 기억했습니다. 지금 값 {i18n.josa(str(hits[0].value), '은/는')} 이미 이 한도를 어긴 상태입니다. 값은 바꾸지 않았습니다.",
            f"I noted the limit: {shown}. It is {hits[0].value} now, which breaks the limit already. No value was changed.")
    return notes.keep(a, text, n, "limits", said, [claim])


# --- before a correction is committed ------------------------------------------------------------------------------------------
def guard(a: "Agent", skill: Any, state: State, claims: Sequence[Claim], text: str, n: int, ref: str,
          undo: Optional["inquiry.Correction"] = None) -> Optional[List["Answer"]]:
    """The answer that holds a correction back when it would break a limit; None when it may go on. `state` is what the
    correction goes on; it is not changed."""
    held = kept(a.repo.read_state("main"))
    if not held or not isinstance(skill, SpecSkill):
        return None
    base = inquiry._finish(skill, state.copy())
    trial = _trial(skill, state, claims, undo)
    broken = [(c, x) for c, x in held if trial.get(x.target) is not None and trial.get(x.target).status == CONFIRMED
              and (any(k.id == x.target for k in claims) and not x.holds(trial.get(x.target).value)   # a value said outright keeps the limit, however far off it was
                   or x.off(trial.get(x.target).value) > (x.off(base.get(x.target).value) if base.get(x.target) is not None else 0))]
    if not broken:
        return None
    say = inquiry._Words(a.lang)
    if a.over_limit:
        _log.info("req.%d breaks %s on request", n, [f"{x.target} {x.op} {x.bound}" for _, x in broken])
        return None
    out = []
    for c, x in broken[:3]:
        label, value = trial.get(x.target).label or x.target, say.exact(skill, x.target, trial.get(x.target).value)
        nth = say.nth(c.from_)
        out.append(say(f"그렇게 바꾸면 {i18n.josa(label, '이/가')} {i18n.josa(value, '이/가')} 되어 {nth}에서 정한 한도({_show(a, trial, x, say)})를 어깁니다.",
                       f"That would make the {label} {value}, which breaks the limit from {nth} ({_show(a, trial, x, say)})."))
    out.append(say("그래서 바꾸지 않았습니다.", "So I changed nothing."))
    moved = [c for c in claims if c.id in skill._items and inquiry._number(c.value)]
    if len(claims) == 1 and moved:
        far = _far(skill, state, base, claims[0], [x for _, x in broken], undo)
        if far is not None:
            shown = say.value(skill, claims[0].id, far[0])
            result = ", ".join(f"{trial.get(x.target).label or x.target} {say.exact(skill, x.target, v)}" for (_, x), v in zip(broken, far[1]))
            up = claims[0].value > far[0]
            out.append(say(f"한도를 지키는 {skill.label(claims[0].id)}의 {'최댓값' if up else '최솟값'}은 {shown}입니다({result}).",
                           f"The {'highest' if up else 'lowest'} {skill.label(claims[0].id)} that keeps it is {shown} ({result})."))
    out.append(say("그래도 바꾸려면 ‘그래도 바꿔줘’라고 보내 주세요.", "To change it all the same, say “change it anyway”."))
    _log.info("req.%d is held back: %s", n, [f"{x.target} {x.op} {x.bound}" for _, x in broken])
    return notes.tell(a, text, n, "held", " ".join(out), ref, Holds=json.dumps(str(text)))


def _trial(skill: SpecSkill, state: State, claims: Sequence[Claim], undo: Optional["inquiry.Correction"]) -> State:
    trial = state.copy()
    trial.correct_all([c.clone() for c in claims])
    gone = [cid for cid, c in undo.before if c is None or c.value is None] if undo else []
    for cid in gone:
        trial.claims.pop(cid, None)
    if gone:
        trial.invalidate(gone)
    skill = skill.on(trial)
    return inquiry._finish(skill, trial)


def _far(skill: SpecSkill, state: State, base: State, claim: Claim, broken: Sequence[Limit], undo: Any) -> Optional[Tuple[Any, List[Any]]]:
    """(the value of the input nearest to the one asked for that keeps every limit, the values limited then)."""
    curves = [seek.Curve(skill, base, claim.id, x.target) for x in broken]
    scale = max([c.scale for c in curves] + [100 if isinstance(claim.value, float) else 1])
    for c in curves:
        c.scale = scale
    now = base.get(claim.id).value if base.get(claim.id) is not None else None
    if not inquiry._number(now):
        return None

    def ok(k: int) -> bool:
        return all(c.result(k) is not None and x.holds(c.result(k)) for c, x in zip(curves, broken))

    good, bad = int(round(now * scale)), int(round(claim.value * scale))
    try:
        if not ok(good) or ok(bad):
            return None
        while abs(good - bad) > 1:
            mid = (good + bad) // 2
            good, bad = (mid, bad) if ok(mid) else (good, mid)
        return curves[0].at(good), [c.result(good) for c in curves]
    except seek.TooMany:
        return None


def _anyway(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """Apply the correction the last answer held back, and that one only."""
    said = notes.last(a).get("Holds", "")
    if not said:
        return None
    try:
        asked = str(json.loads(said))
    except ValueError:
        return None
    _log.info("req.%d applies what was held back: %s", n, asked[:80])
    a.over_limit = True
    try:
        return a._submit_one(Message(asked, f"{whole(text)} ({asked})", getattr(text, "redacted", False)), n)
    finally:
        a.over_limit = False


def broken(a: "Agent", state: State, skill: Any, requests: Sequence[str]) -> List[str]:
    """What finished work of `skill` breaks, for the final answer to `requests`."""
    say = inquiry._Words(a.lang)
    return [say(f"{_show(a, state, x, say)} 한도를 어긴 상태입니다.", f"This breaks the limit: {_show(a, state, x, say)}.")
            for _, x in kept(state) if state.get(x.target) is not None and not x.holds(state.get(x.target).value) and (skill.names(x.target) or not a.llm.offline and state.get(x.target).from_ in requests)]
