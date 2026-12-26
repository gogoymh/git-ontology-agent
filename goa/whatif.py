"""What-ifs about the work there is: whose number it is, how far it moves a value, and what it stands on.

    월급이 20만원 오르면? / 불량이 3개면?          a change to the value there is, never the new value
    거기에 할인 10%까지 하면? / 40개는?            on top of the what-if before it, or the same input once more
    택시 안 탔으면? / 커피 4500원 추가하면?         a list with one item less or more
    월세 60만원 내면?                            money that leaves the result, and no input of the payslip

`answer` reads what no other reader does, with the words and directions a correction is read with (goa.moves, goa.relative).
`refused` is the one gate behind every what-if, whoever computed it: a word nobody knows ("경쟁사가 5개 가져가면?") means the number
may belong to something else, so nothing is computed and nothing is offered. `weighed` turns what a question would have
stored into a what-if: a question never changes a value."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from . import arith, i18n, inquiry, limits, listkinds, lists, log, moves, notes, offers, relative, settled, speech, unread
from .ontology import ASSUMPTION, CONSTRAINT, Claim
from .patterns import later, lazy
from .specskill import SpecSkill

if TYPE_CHECKING:
    from .agent import Agent, Answer
    from .ontology import State

_log = log.get("whatif")
listing, onward, together = map(later, ("listing", "onward", "together"))

MAX_CHARS = 160
CLOSED = "Closed"      # the trailer of an answer that worked nothing out: no offer before it is taken up after it


# --- a question changes nothing -----------------------------------------------------------------------------------------------------
_REQUEST = lazy(r"(?:줄|주실|주시겠|줄수|해도|드릴)\s?(?:래|수|어|될까|까)|(?:해|바꿔|올려|내려|늘려|줄여|빼|넣어|추가해|고쳐|맞춰|낮춰|높여|적용해|반영해)\s?(?:줘|주(?!면|시면|신다면)|줄|달|둬|놔)|부탁|\b(?:can|could|would|will) you\b|\bplease\b")
_IF_END = lazy(r"(?:[가-힣%\d]면(?:은|요)?|을까요?|ㄹ까요?|[살할놀뺄넣줄올릴를까]까요?)\s*(?:$|[?？.,!]|\s*(?:얼마|몇|총|어떻게|언제|뭐|누가|모자라|부족|남|돼|되|괜찮))")


def asked(text: str) -> bool:
    """Whether `text` only asks, whatever values it says: it ends as a question or a what-if and requests nothing."""
    t = " ".join(str(text).lower().split())
    if len(t) > 400 or _REQUEST.search(t) or speech.ORDER.search(t):
        return False
    if re.search(r"[?？]\s*$", t):
        return speech.supposes(t) or bool(_IF_END.search(t) or re.match(r"^\W*(?:and |so |then |but )*(?:how (?:much|many|about)|what (?:about|if|is|would))\b", t))
    return speech.supposes(t) and bool(re.search(r"(?:면|얼마[가-힣]{0,4}|몇 ?[가-힣]{1,5})\s*[.!]*$", t) or re.match(r"^\W*what (?:if|would)\b", t))


def weighed(a: "Agent", skill: Any, state: "State", claims: Sequence[Claim], text: str, n: int, ref: str) -> Optional[List["Answer"]]:
    """What a question would have stored, worked out instead; None for a message that is no question."""
    if not isinstance(skill, SpecSkill) or not claims or getattr(a._now, "all_read", False) or not asked(text):
        return None
    say = inquiry._Words(a.lang)
    said = inquiry.suppose(str(text).lower(), inquiry.Job(skill, state, ref), list(claims), [], say)
    _log.info("req.%d only asks: %s worked out, not stored", n, [c.id for c in claims])
    return notes.tell(a, text, n, "what-if", said or say("물어보신 말이라 아무것도 바꾸지 않았습니다.", "You only asked, so nothing was changed."), ref)


# --- the gate -------------------------------------------------------------------------------------------------------------------------
_MORE_WORDS = lazy(r"거기(?:에다가?|에다|에|서|다)|게다가|그\s?상태(?:에서|로)|그러고|원래대로")


def supposed(text: str) -> str:
    """The part of a what-if that is supposed; what is asked of it ("감당 돼?", "이자 얼마나 줄어?") puts no number anywhere."""
    ends = [m for m in re.finditer(r"면(?:은|요)?(?=[\s,?？.!]|$)", text) if not re.search(r"려$", text[:m.start()])]
    return text[:ends[-1].end()] if ends else text


def strange(a: "Agent", text: str, more: Sequence[str] = ()) -> List[str]:
    """The words of a what-if that belong to no work there is, as they were said."""
    text = supposed(str(text))
    jobs = a._jobs()
    key = [(j.skill.name, id(j.state)) for j in jobs]
    kept = getattr(a._now, "names", None)   # one message asks for them twice: who takes it, and the gate before its answer
    if kept is None or kept[0] != key:
        kept = a._now.names = (key, [w for j in jobs for w in unread._names(j.skill, j.state)], jobs)   # `jobs` keeps the ids true
    names = kept[1] + list(more)
    return unread.strangers(_MORE_WORDS.sub(lambda m: " " * len(m.group()), str(text)), names)


def _amount_said(text: str) -> str:
    m = re.search(rf"[₩$]?(?:{arith.AMOUNT})\s?(?:원|%|개월|시간|명|개|년|일|주|건|대|장|권|won\b|units?\b)?", text, re.IGNORECASE)
    return m.group().strip() if m else ""


_OF = lazy(r"(?:은|는|이|가|을|를)$")


def _shown(word: str) -> str:
    """"월세가" as "월세": a particle that fits the syllable before it is no part of the name."""
    m = _OF.search(word)
    if m is None or len(word) < 3 or not "가" <= word[-2] <= "힣":
        return word
    closed = (ord(word[-2]) - 0xAC00) % 28 > 0
    return word[:-1] if (m.group() in "은이을") == closed else word


_THING = lazy(r"\s+(?:fees?|costs?|prices?|rates?|charges?|payments?|bills?)\b", re.IGNORECASE)


def _whole(text: str, word: str) -> str:
    """"closing" of "closing costs" as both words."""
    m = _THING.match(text, text.find(word) + len(word)) if word.isascii() and word in text else None
    return word + m.group() if m else word


def _refusal(a: "Agent", text: str, words: Sequence[str]) -> str:
    say, job = inquiry._Words(a.lang), a._jobs()[0]
    words = [_whole(str(text), x) for x in words]
    title = job.skill.kind_title if isinstance(job.skill, SpecSkill) else job.skill.title_on("", job.state)
    word, number = _shown(words[0]), _amount_said(str(text))
    named = word != words[0] or re.match(rf"\s*[₩$]?\d", str(text)[str(text).find(words[0]) + len(words[0]):]) is not None
    also = "".join(f", ‘{_shown(w)}’" if say.ko else f", “{w}”" for w in words[1:3])
    if named and number:
        return say(f"‘{word}’{also}{i18n.josa(_shown(words[min(len(words), 3) - 1]), '은/는')[-1]} {title}에 없는 말이라 {i18n.josa(number, '을/를')} 넣어 계산하지 않았습니다. 저장된 값은 그대로입니다.",
                   f"“{word}”{also} is nothing the {title} has, so I did not work {number} into it. Nothing stored was changed.")
    return say(f"‘{word}’{also}{i18n.josa(_shown(words[min(len(words), 3) - 1]), '을/를')[-1]} 읽지 못해 계산하지 않았습니다. 저장된 값은 그대로입니다. 바꿔 볼 값을 ‘수량 30개면?’처럼 물어봐 주세요.",
               f"I could not read “{word}”{also}, so I worked nothing out. Nothing stored was changed. Ask with the value to try, like “what if the quantity were 30?”.")


_GOAL = lazy(r"려면(?=[\s,?？]|$)|\b(?:do i need|to (?:reach|get|hit))\b")    # "50만원이 되려면" supposes no value


def refused(a: "Agent", text: str) -> str:
    """The answer to a what-if with a word nobody knows, "" when every word is known. With a model connected the model takes it."""
    t = " ".join(str(text).lower().split())
    if len(t) > MAX_CHARS or not any(isinstance(j.skill, SpecSkill) for j in a._jobs()) or not (speech.supposes(t) or _on_top(a, t)) or _GOAL.search(t) or speech._PASSED_ON.search(t):
        return ""
    words = strange(a, text)
    if not words:
        return ""
    from . import taking
    taking.leave(a, words)
    _log.info("a what-if says %s, which no work here knows: nothing worked out", words)
    return _refusal(a, text, words)


def unowned(a: "Agent", text: str, n: int) -> Optional[List["Answer"]]:
    """A what-if about the work there is that nobody could read is no work of its own: it is told which word is in the way."""
    if not a._jobs() or not re.search(r"\d", str(text)) or not speech.supposes(str(text).lower()):
        return None
    said = refused(a, text)
    return closed(a, text, n, said) if said else None


def closed(a: "Agent", text: str, n: int, said: str) -> List["Answer"]:
    offers.clear()
    return notes.tell(a, text, n, "what-if", said, **{CLOSED: "yes"})


# --- what it stands on --------------------------------------------------------------------------------------------------------------
_TOP = lazy(r"거기(?:에다가?|에다|에|서|다)|게다가|그\s?상태(?:에서|로)|[가-힣\d%]도\s.*(?:면|[?？])|까지\s?(?:하|되|해|넣|주)|\bon top\b|\bas well\b|\btoo\b|\balso\b|^\W*and\b|\bplus\b")
_BARE = lazy(rf"^\W*(?:(?:그럼|그러면|그렇다면|then|and|so|ok|what|how|about|with|if|it['’]?s|at|for)[\s,]+)*(?P<n>[₩$]?(?:{arith.AMOUNT})\s?(?:원|won|%|퍼센트|프로|percent|개월|{moves._COUNTS[3:-1]}|년|일|주|시간|units?|pcs|years?|months?|days?|people)?)(?:은|는|이면|면|으로 ?하면|로 ?하면|이라면|라면)?(?:요)?\s*(?:얼마[가-힣]{{0,4}}|어때요?)?[\s?？.!]*$", re.IGNORECASE)
_STORED = lazy(r"^\W*(?:그럼\s*|아니\s*)?(?:원래|처음|저장된|지금)\s?(?:대로|값(?:으로|대로)?|조건(?:으로|대로)?)(?:면|이면|하면|는|은|라면)?\s*(?:얼마[가-힣]{0,5}|몇[가-힣 ]{0,6})?[\s?？.]*$"
               r"|^\W*(?:and )?(?:what|how much) (?:is|was) it (?:originally|as stored|before that|without (?:that|those))[\s?.]*$")


def _last_offer(a: "Agent") -> Optional[Dict[str, Any]]:
    """The one set of values the last answer worked out with."""
    said = notes.last(a).get("Offers", "") if a.n else ""
    try:
        sets = json.loads(said)["sets"] if said else []
    except (ValueError, KeyError, TypeError):
        return None
    return sets[0] if len(sets) == 1 else None


def _on_top(a: "Agent", t: str) -> bool:
    """Whether `t` asks for more on top of the last what-if, or for the same one with another number."""
    return len(t) <= MAX_CHARS and (bool(_TOP.search(t)) and bool(re.search(r"[?？]\s*$|면\W*$", t)) or bool(_BARE.match(t))) and _last_offer(a) is not None


def follows(a: "Agent", text: str) -> bool:
    """Whether `text` goes on from the last what-if (see goa.taking)."""
    t = " ".join(str(text).lower().split())
    return len(t) <= MAX_CHARS and not speech.ORDER.search(t) and (_on_top(a, t) or bool(_STORED.match(t)) and bool(a._jobs()))


# --- reading ------------------------------------------------------------------------------------------------------------------------
class Number(NamedTuple):
    value: Any
    unit: str
    start: int
    end: int

    @property
    def money(self) -> bool:
        return self.unit in ("원", "won") or not self.unit and self.value >= 1000

    @property
    def percent(self) -> bool:
        return self.unit in ("%", "퍼센트", "프로", "percent")


class Got(NamedTuple):
    job: Any
    claims: List[Claim]
    used: Sequence[str] = ()      # words this reading gave a meaning to
    chosen: bool = True           # something the user can decide on, so "그걸로 해줘" may take it up
    beside: str = ""


_NUMBER = lazy(rf"[₩$]?(?P<n>{arith.AMOUNT})\s?(?P<u>원|won\b|%|퍼센트|프로|percent|개월|{moves._COUNTS[3:-1]}|시간|년|일|주|units?\b|pcs\b|people\b|guests?\b|years?\b|months?\b|days?\b|weeks?\b)?", re.IGNORECASE)
_DAYS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "일주일": 7, "열흘": 10, "보름": 15}
_DAY = lazy(rf"(?<![가-힣])({'|'.join(_DAYS)})")
_ONE = lazy(r"(?<![가-힣])(?:한|두|세|네) ?(?=(?:사람|명))")
_SET = lazy(r"^\s?(?:으로|로|만(?!\s?(?:더|덜|빼|줄|늘))|까지)(?![가-힣])")
_TO = lazy(r"\b(?:to|at|is|are|were|was|be)\s*[₩$]?$")


class If:
    """One what-if: its premise, the numbers in it, the works it can be about and what it stands on."""

    def __init__(self, a: "Agent", text: str) -> None:
        self.a, self.text, self.say = a, " ".join(str(text).split()), inquiry._Words(a.lang)
        t = _DAY.sub(lambda m: f"{_DAYS[m.group(1)]}일", self.text.lower())
        t = moves._digits(_ONE.sub(lambda m: str(moves._WORDS[m.group().strip()]) + " ", t).replace("사람", "명"))
        self.t = re.sub(r"(?<=\d) (?=(?:명|개|일)(?![가-힣]))", "", t)
        self.over: List[Tuple[Any, List[Claim]]] = []
        self.p = _MORE_WORDS.sub(" ", self.premise(self.t)).strip()
        self.numbers = [Number(arith.amount(m.group("n")), (m.group("u") or "").lower(), m.start(), m.end()) for m in _NUMBER.finditer(self.p) if re.search(r"\d", m.group())]
        self.jobs = [j for j in a._jobs() if isinstance(j.skill, SpecSkill)]

    @staticmethod
    def premise(t: str) -> str:
        """The part that is supposed, with the verb it is told with."""
        ends = list(re.finditer(r"면(?:은|요)?(?=[\s,?？.!]|$)", t))
        if ends and re.search("[가-힣]", t):
            return re.sub(r"^\W*(?:만약에?|만일|혹시|그럼|그러면)\s", " ", t[:ends[-1].start()]).strip()
        if re.search("[가-힣]", t):
            return re.sub(r"[?？.!\s]+$", "", t)
        return re.sub(r"^\W*(?:and |so |then |but |ok,? )*(?:what|how much|how many)?\s*(?:would it be |is it )?(?:if|about|with)?\s*", "", re.split(r"\?|, (?=what|how)", t)[0]).strip()

    @property
    def ends(self) -> str:
        """What is asked after the premise."""
        return self.t[self.t.rfind("면") + 1:] if "면" in self.t else self.t

    def way(self, n: Number) -> Optional[int]:
        """Which way the number moves a value: moves.UP or moves.DOWN; moves.SET names the new one, None says none."""
        after, before = self.p[n.end:], self.p[:n.start]
        if _SET.search(after) or self.p.isascii() and _TO.search(before) and not re.match(r"\s*(?:more|less|fewer|off)\b", after):
            return moves.SET
        around = f"{before} # {after}"
        if moves.LOST.search(around):
            return moves.DOWN
        # "한 명 더 오면", "덜 넣으면": the word right before the verb says it, whatever the verb is
        more = re.search(r"(?<![가-힣])(더|덜)(?![가-힣])|# (?:\w+ )?(more|less|fewer|extra|off)\b|\b(extra|another) #", around)
        if more:
            return moves.UP if next(g for g in more.groups() if g) in ("더", "more", "extra", "another") else moves.DOWN
        verb = re.sub(r"^.*#", "", around) if not self.p.isascii() else around
        if re.search(relative._KO_DOWN + "|깎이", verb + "면") or re.search(rf"\b(?:{relative._EN_DOWN})", verb) and re.search(r"\bby\b", verb):
            return moves.DOWN
        if re.search(relative._KO_UP, verb + "면") or re.search(rf"\b(?:{relative._EN_UP})", verb) and re.search(r"\bby\b", verb):
            return moves.UP
        return None

    def item(self, skill: Any) -> Optional[Tuple[int, str]]:
        """The one item of a list the premise names."""
        hits = [(i, x) for i, x in getattr(skill, "items", ()) if any(re.search(rf"(?<![가-힣a-z]){re.escape(w)}(?![a-z])", self.p) for w in {x.lower(), lists._singular(x.lower())})]
        longest = [h for h in hits if not any(h is not o and h[1].lower() in o[1].lower() for o in hits)]
        return longest[0] if len(longest) == 1 else None

    def state(self, job: Any) -> Any:
        """The state of `job` with what the premise stands on put in."""
        base = [c for j, cs in self.over if j.skill.name == job.skill.name for c in cs]
        return limits._trial(job.skill, job.state, base, None) if base else inquiry.done(job)

    def number(self, i: int = 0) -> Optional[Number]:
        return self.numbers[i] if len(self.numbers) == 1 else None


def _claim(job: Any, state: Any, cid: str, value: Any) -> Claim:
    old = state.get(cid)
    value = round(value, 6) if isinstance(value, float) else value
    value = int(value) if isinstance(value, float) and value.is_integer() else value
    item = getattr(job.skill, "_items", {}).get(cid, {})
    return Claim(cid, old.type if old is not None else item.get("type", ASSUMPTION), value, label=old.label if old is not None and old.label else job.skill.label(cid))


def _input(w: If, job: Any, n: Number) -> str:
    """The input of a work a number that moves something is about: the one it names, else the only one counted that way."""
    skill = job.skill
    rows = [i for i in skill.inputs if i.get("parse") == "number"]
    if not isinstance(skill, lists.ListSkill):
        said = {s.cid for s in inquiry._spoken(w.p, skill, w.state(job)) if s.cid in skill._items}
        said |= {i["id"] for i in rows for k in i.get("keywords", ()) if len(k) > 1 and not k.isascii() and k in w.p}
        fits = [i["id"] for i in rows if i["id"] in said and (i.get("unit") == "%") == n.percent and not (n.money and set(i.get("units", ())) & {"명", "대"})]
        if len(fits) == 1:
            return fits[0]
        if fits or n.percent:
            return ""
    if n.money:
        verb = {"loan": moves.BORROWS, "invoice": None}.get(skill.name.partition("@")[0])
        return next((i["id"] for i in rows if i["id"].endswith(".amount")), "") if verb is not None and verb.search(w.p) else ""
    unit = {"unit": "개", "units": "개", "pcs": "개", "people": "명", "guest": "명", "guests": "명", "": "개" if w.p.isascii() else ""}.get(n.unit, n.unit)
    counted = [i["id"] for i in rows if unit and unit in [*i.get("units", ()), *i.get("keywords", ())] and i.get("default") is not None]
    if not counted and w.p.isascii() and not n.unit:
        counted = [i["id"] for i in rows if {"명", "people"} & set(i.get("keywords", ()))]
    if isinstance(skill, lists.ListSkill) and unit in ("개", "대", "장", "권", "병"):
        qty = [f"{skill.name}.q{i}" for i, _ in skill.items if job.state.get(f"{skill.name}.q{i}") is not None]
        return qty[0] if len(qty) == 1 else ""
    return counted[0] if len(counted) == 1 else ""


# --- one reader for each kind -------------------------------------------------------------------------------------------------------
def _moved(w: If) -> Optional[Got]:
    """"월급이 20만원 오르면", "불량이 3개면", "책상 한 개 줄이면", "2억만 빌리면"."""
    n = w.number()
    said = w.way(n) if n is not None else None
    said = moves.SET if said is None and moves.BORROWS.search(w.p) else said
    if n is None or n.percent or re.search(r"며칠|언제|버티|버텨|\bhow long\b", w.ends):   # "매일 4개씩 나가면 며칠 버텨?" is a rate
        return None
    for job in w.jobs:
        skill, state, at, way = job.skill, w.state(job), None, said
        if way is None and getattr(skill, "kind", "") == listkinds.STOCK:   # what goes out and comes in, as a correction reads it
            way = moves._way(w.p + "고", False) or (moves.UP if re.search(r"주문하|시키", w.p) else None)
        if way is None:
            continue
        if isinstance(skill, lists.ListSkill):
            at = w.item(skill)
            if at is not None and skill.kind == lists.PLAN:
                cid = f"{skill.name}.d{at[0]}" if n.unit in ("일", "주", "day", "days", "week", "weeks") else ""
                n = n._replace(value=n.value * 7) if n.unit in ("주", "week", "weeks") else n
            elif at is not None:
                c = moves._value(job._replace(state=state), at[0], n.money)
                cid = c.id if c is not None else ""
            else:
                cid = _input(w, job, n)
        else:
            cid = _input(w, job, n)
        old = state.get(cid) if cid else None
        if old is None or type(old.value) not in (int, float):
            continue
        if way == moves.SET and not moves.BORROWS.search(w.p):
            return None   # "30개로 늘리면" names the new value: read as every other what-if
        value = n.value if way == moves.SET else relative.resolve(relative.Change(cid, relative.UP if way == moves.UP else relative.DOWN, n.value, 0, 0, ""), old.value)
        if value < 0:
            return Got(job, [], beside=w.say(f"{old.label or cid}은 지금 {i18n.number(old.value)}이라 {i18n.number(n.value)}을 뺄 수 없습니다. 저장된 값은 그대로입니다.",
                                             f"The {old.label or cid} is {i18n.number(old.value)} now, so {i18n.number(n.value)} can't come off. Nothing stored was changed."))
        lost = moves.LOST.search(w.p)
        return Got(job, [_claim(job, state, cid, value)], [lost.group()] if lost else [], chosen=lost is None or moves.CHOICE.search(lost.group()) is not None)
    return None


_LEAVES = lazy(r"안\s?(?:타|탔|사|샀|가|갔|하|했|먹|쓰|썼|넣|오|왔)[가-힣]{0,3}$|(?:빼|빠지|없으|제외하|없애|지우|끝내|취소하)[가-힣]{0,2}$|\b(?:skip|drop|remove|take out|cancel|cut out|without)\b|\bdo(?:n['’]?t| not) (?:take|buy|need)\b")
_JOINS = lazy(r"(?:추가하|추가되|넣으|더하|끼|합류하|들어오|오|포함하|더 쓰|더 사)$|^(?:we |i |you )?(?:add|include|put in|buy)\b")


def _head(job: Any, items: Sequence[Tuple[int, str]]) -> Claim:
    old = job.state.get(job.skill.name + ".items")
    return Claim(old.id, CONSTRAINT, ", ".join(x for _, x in items), label=old.label, source_ref=f"{job.skill.kind}:{' '.join(str(i) for i, _ in items)}")


def _listed(w: If) -> Optional[Got]:
    """A list with an item less, or one more: "택시 안 탔으면", "커피 4500원 추가하면", "한 명 더 오면"."""
    for job in w.jobs:
        skill = job.skill
        if not isinstance(skill, lists.ListSkill) or w.over:
            continue
        items, at = list(skill.items), w.item(skill)
        leaves = _LEAVES.search(w.p)
        if at is not None and leaves and not w.numbers and len(items) > 1:
            return Got(job, [_head(job, [x for x in items if x != at])], [leaves.group()], chosen=False)
        if skill.kind == lists.SPLIT and at is None and len(w.numbers) == 1 and w.numbers[0].unit == "명" and w.way(w.numbers[0]) == moves.UP and w.numbers[0].value <= 20:
            first, more = listing.next_item(job), int(w.numbers[0].value)
            added = [(first + k, w.say(f"새 사람 {k + 1}" if more > 1 else "새 사람", f"newcomer {k + 1}" if more > 1 else "newcomer")) for k in range(more)]
            claims = [c for i, x in added for c in lists.item_claims(lists.Item(x, a=0), skill.name, i, "probe", w.a.lang, skill.kind)]
            return Got(job, [_head(job, [*items, *added]), *claims], chosen=False)
        joins = _JOINS.search(w.p)
        if joins and at is None and len(items) < lists.MAX_ITEMS and (w.numbers or skill.kind == lists.SPLIT):
            said = w.p[:joins.start()] if not w.p.isascii() else w.p[joins.end():]
            said = re.sub(r"\s(?:더|추가로|새로)?\s*$", "", said.strip())
            said = re.sub(r"(?<=\d[원개])(?:을|를|에|도|이)$|(?<=[가-힣])(?:도|를|을)$", "", re.sub(r"\bfor\b", "", said)).strip()
            x = listing.item_in(re.sub(r"\s+", " ", said), skill)
            if x is not None and not x.unclear and not any(x.name.lower() == y.lower() for _, y in items):
                i = listing.next_item(job)
                return Got(job, [_head(job, [*items, (i, x.name)]), *lists.item_claims(x, skill.name, i, "probe", w.a.lang, skill.kind)], [x.name], chosen=False)
    return None


_OUTLAY = lazy(r"(?:내|나가|빠져나가|공제하|공제되|빼)$")


def _paid_out(w: If) -> Optional[str]:
    """"월세 60만원 내면": what is left of the pay once that money is gone. It is no input of the payslip."""
    n, out = w.number(), _OUTLAY.search(w.p)
    job = next((j for j in w.jobs if j.skill.name.partition("@")[0] == "payroll"), None)
    if n is None or not n.money or out is None or job is None or w.over:
        return None
    what = re.sub(r"(?:으로|로|은|는|이|가|을|를)$", "", w.p[:n.start].strip())
    if len(what) > 12 or re.search(r"\d", what) or any(s.cid in job.skill._items for s in inquiry._spoken(what, job.skill, job.state)) or w.p[n.end:out.start()].strip(" 을를정도"):
        return None
    c = w.state(job).get(job.skill.name.replace("payroll", "payroll.net", 1))
    if c is None or type(c.value) not in (int, float):
        return None
    label, left, a_, b_ = c.label or c.id, c.value - n.value, i18n.number(c.value), i18n.number(n.value)
    said = f"{what} {b_}" if what else b_
    return w.say(f"{label} {a_}에서 {i18n.josa(said, '을/를')} 내면 {i18n.josa(i18n.number(left), '이/가')} 남습니다. 급여 조건에는 넣지 않았고 저장된 값은 그대로입니다." if left >= 0 else f"{label} {a_}보다 {i18n.number(-left)} 많아 모자랍니다. 저장된 값은 그대로입니다.",
                 f"With {said} paid out of the {label} {a_}, {i18n.number(left)} is left. It is no value of the payslip, and nothing stored was changed.")


def _counted(w: If) -> Optional[str]:
    """Arithmetic on the quantity there is: "7개는 이미 보냈으면 몇 개 남았어?", "한 박스에 6개 들어가면 몇 박스야?"."""
    job = next((j for j in w.jobs if j.skill.name.partition("@")[0] == "invoice"), None)
    qty = w.state(job).get(job.skill.name.replace("invoice", "invoice.qty", 1)) if job is not None else None
    counts = [n for n in w.numbers if n.unit in ("개", "unit", "units", "대", "장", "권", "병")]
    if qty is None or not counts or type(qty.value) not in (int, float) or strange(w.a, re.sub(r"박스|상자|묶음|팩|들어가|이미|벌써|보냈으|보내|팔았으|납품했으", " ", w.p)):
        return None
    k, now = counts[-1].value, qty.value
    asks = re.search(r"몇\s?(박스|상자|묶음|팩|세트)", w.ends)
    if asks and k > 0 and len(w.numbers) <= 2:
        boxes, left = -(-now // k), now % k
        return w.say(f"{i18n.number(boxes)}{asks.group(1)}입니다. {i18n.number(now)}개를 {i18n.number(k)}개씩 담습니다" + (f"(마지막에는 {i18n.number(left)}개)." if left else "."), f"{i18n.number(boxes)} boxes for {i18n.number(now)} at {i18n.number(k)} each.")
    if len(w.numbers) == 1 and re.search(r"몇\s?개\s?(?:남|더 ?보내|더 ?내)", w.ends) and k <= now:
        return w.say(f"{i18n.number(now - k)}개 남습니다. {i18n.number(now)}개에서 {i18n.number(k)}개를 뺐고, 저장된 수량은 그대로입니다.", f"{i18n.number(now - k)} are left of {i18n.number(now)}. The stored quantity is the same.")
    return None


def _sold(w: If) -> Optional[str]:
    """"300명만 구독하면 얼마 손해야?": what is earned at that many, minus the fixed costs."""
    n, job = w.number(), next((j for j in w.jobs if j.skill.name == "breakeven"), None)
    if n is None or job is None or n.unit not in ("명", "개", "people", "units") or not re.search(r"손해|이익|남|벌|얼마|\b(?:profit|loss|lose|make)\b", w.ends):
        return None
    if strange(w.a, re.sub(r"구독자|구독|가입|손해|이익|결제|\bsubscribe[rs]?\b|\bprofit\b|\bloss\b", " ", w.text)):
        return None
    price, cost, fixed = (w.state(job).get(f"breakeven.{x}") for x in ("price", "cost", "fixed"))
    if any(c is None or type(c.value) not in (int, float) for c in (price, cost, fixed)):
        return None
    gain = (price.value - cost.value) * n.value - fixed.value   # type: ignore[union-attr]
    size, each = i18n.number(abs(gain)), i18n.number(price.value - cost.value)   # type: ignore[union-attr]
    return w.say(f"{i18n.number(n.value)}명이면 {size} {'이익' if gain >= 0 else '손해'}입니다. 한 명에 {each}씩 남고 고정비 {i18n.number(fixed.value)}을 뺐습니다. 저장된 값은 그대로입니다.",   # type: ignore[union-attr]
                 f"With {i18n.number(n.value)} it is a {'profit' if gain >= 0 else 'loss'} of {size}: {each} from each, minus fixed costs of {i18n.number(fixed.value)}. Nothing stored was changed.")   # type: ignore[union-attr]


_FREE = lazy(r"^(?:수수료(?:가|는)?\s*)?(?:무이자(?:로 ?하)?|이자(?:가)? 없으|이자 없이 하)$|^(?:it (?:is|were|was) )?interest[- ]free$")


def _named_change(w: If) -> Optional[Got]:
    """A change with a name of its own: a down payment, no interest, a sum off the total."""
    n = w.number()
    for job in w.jobs:
        name, state = job.skill.name.partition("@")[0], w.state(job)
        at = job.skill.name[len(name):]
        if name == "installment" and _FREE.search(w.p):
            return Got(job, [_claim(job, state, f"installment.fee_rate{at}", 0)], ["무이자"])
        if name == "installment" and n is not None and n.money and re.search(r"선납|선금|계약금|먼저|\bdown ?payment\b|\bup ?front\b", w.p):
            price = state.get(f"installment.price{at}")
            if price is not None and price.value > n.value:
                return Got(job, [_claim(job, state, price.id, price.value - n.value)], ["선납", "선금", "계약금", "down", "payment", "upfront", "front"])
        if name == "invoice" and n is not None and n.money and re.search(r"(?:총액|합계|총\s?금액)에서", w.p) and re.search(r"깎|빼|할인|에누리", w.p):
            return Got(job, [_claim(job, state, f"invoice.cut_total{at}", n.value)])
        if name == "loan" and n is not None and n.money and re.search(r"갚|상환|\bpay (?:off|back|down)\b|\brepay\b|\bprepay\b", w.p) and not re.search(r"매달|매월|한 ?달|씩|a month|monthly|려$", w.p):
            owed = state.get(f"loan.amount{at}")
            if owed is not None and owed.value > n.value:   # "보너스로 갚으면": where the money comes from changes nothing
                source = re.findall(r"([가-힣]{2,6})(?:으로|로)\s", w.p[:n.start])
                return Got(job, [_claim(job, state, owed.id, owed.value - n.value)], ["중도에", "중도상환", "중도", "미리", "조기", "조기상환", "상환", *source],
                           beside=w.say(f"갚은 {i18n.number(n.value)}만큼 원금이 줄고 기간은 그대로인 계산입니다. 중도상환 수수료는 넣지 않았습니다.", f"The principal is {i18n.number(n.value)} less over the same years; no prepayment fee is counted."))
    return None


def _plain(w: If) -> Optional[Got]:
    """The values a what-if on top of another gives, read as any other what-if is."""
    for job in w.jobs:
        if w.over and all(j.skill.name != job.skill.name for j, _ in w.over):
            continue
        state = w.state(job)
        claims = [c for c in job.skill.interpret(re.sub(r"까지(?=\s?(?:하|되|해|넣|주|$))|(?<=[원개명%년월일])도(?=\s|$)|\b(?:on top|as well|too|also)\b", "", w.p), "probe", state, 0) if state.get(c.id) is not None or c.id in job.skill._items]
        if claims:
            return Got(job, claims)
    return None


def _again(w: If, last: Dict[str, Any]) -> Optional[Got]:
    """"40개는?" after a what-if: the same input with the new number."""
    m, job = _BARE.match(w.t), next((j for j in w.jobs if j.skill.name == last["skill"]), None)
    n = w.number()
    if not m or job is None or n is None:
        return None
    fits = [cid for cid, v in last["values"] if type(v) in (int, float) and _takes(job.skill, cid, n)]
    if not fits:
        return None
    state = inquiry.done(job)
    return Got(job, [_claim(job, state, cid, n.value if cid == fits[-1] else v) for cid, v in last["values"]])


def _takes(skill: Any, cid: str, n: Number) -> bool:
    item = getattr(skill, "_items", {}).get(cid, {})
    if n.percent or item.get("unit") == "%":
        return n.percent and item.get("unit") == "%" or not n.unit and item.get("unit") == "%"
    words = [str(x) for x in [*item.get("units", ()), *item.get("keywords", ()), *item.get("convert", {})]]
    if n.unit in ("원", "won"):
        return bool(item.get("currency")) or "원" in words or "won" in words
    return not n.unit or n.unit in words or isinstance(skill, lists.ListSkill) and re.search(r"\.[qa]\d+$", cid) is not None and not n.money


# --- the answer ---------------------------------------------------------------------------------------------------------------------
_COMPUTES = (_paid_out, _counted, _sold)
_READS = (_named_change, _moved, _listed)


def _stored(a: "Agent", w: If) -> Optional[str]:
    found = onward._end([j for j in w.jobs])
    if found is None:
        return None
    job, state, c = found
    amount = next((state.get(x) for x in reversed(job.skill.produces) if state.get(x) is not None and type(state.get(x).value) in (int, float) and state.get(x).type == "Decision"), None) or c
    total = state.get(job.skill.name + ".total")
    amount = total if total is not None and type(total.value) in (int, float) else amount
    return w.say(f"저장된 값으로는 {amount.label} {i18n.number(amount.value)}입니다. 가정한 값은 저장하지 않았습니다.", f"With the stored values the {amount.label} is {i18n.number(amount.value)}. Nothing that was supposed is stored.")


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """The answer to a what-if this module reads; None leaves the message to the readers after it."""
    t = " ".join(str(text).lower().split())
    if not a.n or getattr(a._now, "waits", False) or len(t) > MAX_CHARS or not t or not a._jobs() or _REQUEST.search(t) or speech.ORDER.search(t) or _GOAL.search(t):
        return None
    last = _last_offer(a) if _on_top(a, t) else None
    plain = _STORED.match(t)
    if last is None and not plain and not (asked(t) or speech.supposes(t)) or len(re.findall(r"면(?=[\s,?？]|$)", t)) > 1:
        return None
    w = If(a, text)
    if plain:
        said = _stored(a, w)
        return _tell(a, text, said) if said else None
    got: Optional[Got] = None
    if last is not None:
        got = _again(w, last)
        if got is None:
            job = next((j for j in w.jobs if j.skill.name == last["skill"]), None)
            if job is not None and _TOP.search(t):
                w.over = [(job, [_claim(job, job.state, cid, v) for cid, v in last["values"]])]
    if got is None:
        for compute in _COMPUTES:
            said = compute(w)
            if said:
                return _tell(a, text, said, shut=True)
        for read in (*_READS, *((_plain,) if w.over else ())):
            got = read(w)
            if got is not None:
                break
    if got is None:
        return None
    if not got.claims:
        return _tell(a, text, got.beside, shut=True)
    if strange(a, text, got.used):
        return None   # the gate behind every what-if answers it (see `refused`)
    names = {c.id for c in got.claims}
    claims = [c for j, cs in w.over if j.skill.name == got.job.skill.name for c in cs if c.id not in names] + got.claims
    offers.clear()
    said = inquiry.suppose(t, got.job, claims, [], w.say)
    if not said:
        return None
    _log.info("a what-if moves %s%s", [(c.id, c.value) for c in got.claims], " on top of the last one" if w.over else "")
    return _tell(a, text, " ".join(filter(None, [said, got.beside])), got.job.ref, shut=not got.chosen)


def _tell(a: "Agent", text: str, said: str, ref: str = "main", shut: bool = False) -> List["Answer"]:
    a.n += 1
    if shut:
        offers.clear()
    a._now.weighed = True
    try:
        return notes.tell(a, text, a.n, "what-if", said, ref, **({CLOSED: "yes"} if shut else {}))
    finally:
        a._now.weighed = False


def reads(a: "Agent", text: str) -> bool:
    """Whether every word of a what-if about the work there is is known, or it goes on from the last one (see goa.taking)."""
    return follows(a, text) and not strange(a, text)


__all__ = ["CLOSED", "answer", "asked", "closed", "follows", "reads", "refused", "strange", "unowned", "weighed"]
