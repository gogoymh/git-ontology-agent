"""Skills turn a request into claims, one step at a time.

A skill never re-runs work blindly: `next_step` recomputes the first claim of
its pipeline that is missing or invalid, so the dependency graph decides what
gets redone. Built-in offline skills drive the demo; `LLMSkill` handles any
request with a real model.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import connect, i18n, log, oauth, verify
from .execution import run_with_recovery
from .llm import LLM
from .ontology import (ASSUMPTION, BEARS_ON, CONFIRMED, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, PROGRESS,
                       TYPES, Claim, State, same_value)
from .patterns import later, lazy

_log = log.get("skills")
admit, replies, window, worked = map(later, ("admit", "replies", "window", "worked"))   # only the model's work needs these


_BACKTICK_RE = re.compile(r"`([^`\n]{1,80})`")
_PATH_RE = re.compile(r"(?<![A-Za-z0-9_/-])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+(?::\d+)?(?![A-Za-z0-9_/-])")
_FILE_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[A-Za-z0-9_-]+\.(?:py|rs|ts|tsx|js|jsx|json|yaml|yml|toml|md|sh|html|css|sql|go|rb|java|c|cpp|h)\b"
)
_TICKET_RE = re.compile(r"\b[A-Z]{2,8}-\d+\b")

_INTENT_RULES = (
    ("fix", re.compile(
        r"버그|오류|에러|실패|고쳐|고치|수정|안\s*돼|안\s*됨|깨짐|원인"
        r"|\b(?:fix|debug|bug|error|fail(?:s|ed|ing)?|broken|crash|issue|root\s+cause)\b",
        re.IGNORECASE,
    )),
    ("test", re.compile(
        r"테스트|검증|벤치마크|돌려|실행"
        r"|\b(?:test|tests|pytest|unittest|verify|benchmark|run)\b",
        re.IGNORECASE,
    )),
    ("write", re.compile(
        r"작성|만들어|구현|추가|초안|써\s*줘|써줘|생성"
        r"|\b(?:write|create|build|implement|add|draft|generate)\b",
        re.IGNORECASE,
    )),
    ("update", re.compile(
        r"바꿔|변경|리팩터|정리|개선|업데이트|줄여|늘려|옮겨"
        r"|\b(?:update|change|refactor|clean|improve|rename|move|replace|edit)\b",
        re.IGNORECASE,
    )),
    ("explain", re.compile(
        r"설명|요약|구조|흐름|차이|비교|어떻게|왜|무엇|알려|확인|찾아|조회|읽고|읽어"
        r"|\b(?:explain|summarize|summary|how|why|what|compare|describe|read|check|find|inspect|list|show)\b"
        r"|[?？]\s*$",
        re.IGNORECASE,
    )),
)


def _extract_targets(text: str) -> List[str]:
    """Extract up to two concrete targets (backticked tokens, file paths, filenames, ticket IDs) from `text`."""
    found: List[str] = []
    for pattern in (_BACKTICK_RE, _PATH_RE, _FILE_RE, _TICKET_RE):
        for m in pattern.finditer(text):
            val = (m.group(1) if pattern is _BACKTICK_RE else m.group(0)).strip()
            if not val or val in found:
                continue
            if any(val in existing and val != existing for existing in found):
                continue
            found.append(val)
            if len(found) >= 2:
                return found
    return found


def _classify_intent(text: str) -> str:
    for name, pat in _INTENT_RULES:
        if pat.search(text):
            return name
    return ""


class Skill:
    name = "skill"
    # ids of the claims its work ends in. A new request does that work itself: what an earlier request
    # left under these ids is marked invalid when the request opens, never passed off as its answer.
    produces: Tuple[str, ...] = ()
    uses_workspace: bool = False
    # takes any request: owning one says nothing about whose work it is
    fallback: bool = False
    # its merged result stands until someone corrects it: main answers questions about it, and one input is corrected
    # on main without redoing the rest (not a lookup like the calendar, which is read again each time)
    settled: bool = False

    def __init__(self, lang: str = "en"):
        self.lang = i18n.template_lang(lang)
        # the earlier turns of this conversation before request n, as text: the agent sets it (multi-turn context)
        self.conversation: Callable[[int], str] = lambda n: ""

    def owns(self, text: str) -> bool:
        return False

    def mentions(self, text: str) -> bool:
        """Whether `text` names anything this skill works on, even when it puts no claim on it ("make the hotel
        cheaper"): a follow-up that does is never taken for unrelated work."""
        return False

    def title(self, text: str) -> str:
        return text[:40]

    def start_facts(self, text: str) -> Dict[str, Any]:
        """Facts already known at request start (no LLM call): first step, targets, constraints, intent."""
        out: Dict[str, Any] = {}
        targets = _extract_targets(text)
        if targets:
            out["targets"] = targets
        intent = _classify_intent(text)
        if intent:
            out["intent"] = intent
        return out

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        """Claims a new or follow-up request introduces (constraints, assumptions)."""
        return []

    def next_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        """Claims produced by the next unit of work, or None when the request is done."""
        return None

    def run_step(self, state: State, req: str, at: int, folder: str = "") -> Optional[List[Claim]]:
        """Run one unit of work, optionally inside an isolated request worktree `folder`."""
        return self.next_step(state, req, at)

    def pending(self, state: State) -> List[str]:
        """Labels of the work still to do."""
        return []

    def names(self, cid: str) -> List[str]:
        """What this skill calls the claim `cid`, in every language it speaks; [] when the claim is not its own."""
        return []

    def called(self, cid: str) -> List[str]:
        """More words that can only mean the input `cid`, besides its names ("할인" for "할인율"); no unit is one."""
        return []

    def on(self, state: State) -> "Skill":
        """This skill as `state` needs it: work made of items (see goa.lists) has the items of that state."""
        return self

    def title_on(self, text: str, state: State) -> str:
        """The title of work already on `state` that `text` follows up on."""
        return self.title(text)

    def refused(self, text: str, state: Optional[State] = None) -> List[str]:
        """A sentence for each value `text` gives that this skill cannot take ("-5 units"), or, with the `state` it
        changes, that "ten fewer" would come to."""
        return []

    def waiting(self, state: State) -> List[str]:
        """Why the work cannot go on until the user says more; [] while it can."""
        return []


def _t(lang: str, en: str, ko: str) -> str:
    return ko if lang == "ko" else en


# --- Trip planner (offline demo data) ------------------------------------------
CITIES = {
    "busan": {"names": ("busan", "부산"), "en": "Busan", "ko": "부산", "station": ("Busan", "부산"),
              "depart": "08:00", "train": 120000, "extras": 160000,
              "hotels": [("C", 420000, 4.8), ("B", 260000, 4.6), ("A", 180000, 4.5)]},
    "daegu": {"names": ("daegu", "대구"), "en": "Daegu", "ko": "대구", "station": ("Dongdaegu", "동대구"),
              "depart": "08:30", "train": 90000, "extras": 140000,
              "hotels": [("B", 160000, 4.7), ("F", 210000, 4.5), ("G", 140000, 4.1)]},
}
_TRIP = r"출장|여행|trip|travel|itinerary"
# A question, and the words that make it one about the plan itself ("can you plan my trip?", "출장 일정 짜줄래?").
_QUESTION = (r"[?？]\s*$|^\W*(?:is|are|was|were|do(?!n['’]t)|does|did|should|how|what|when|where|why|who|which)\b"
             r"|어떻게|얼마|언제|어디|왜|뭐|무엇|무슨|누가|몇")
# A request to be told or shown something, or to have it checked ("tell me the weather in Daegu", "대구 날씨
# 알려줘"). In English it opens the message: "change it to Daegu and let me know" asks for the change. To be told
# when the work is done ("tell me when you're done", "끝나면 알려줘") asks for nothing new.
_TELL = (r"^\W*(?:(?:please|hey|ok|okay|oh|so|and|also|then|now|just|actually|(?:can|could|would|will) you)[, ]+)*"
         r"(?:tell me|let me know|show me|check(?![- ]?(?:in|out)\b)|look up|find out"
         r"|i(?: want| need|['’]?d like| would like) to know)\b"
         r"(?! (?:when|once|as soon as) (?:you|it|that|this|everything)\b)"
         r"|(?<!면 )(?:알려|말해|보여|확인해) ?[줘주줄달봐]|알아봐")
_PLANS = r"\bplan(?:s|ned|ning)?\b|itinerar|schedul|일정|계획|(?<![가-힣])짜"   # not "plane", not "진짜"
# What a message can set on the plan: a city, or an amount of money.
_K_NUM = r"\d[\d,.]*k(?![a-z])"
_NON_BUDGET_K = (
    r"(?!\s*(?:resolution|display|monitor|screen|tv|video|image|photo|pixels?|run|race|marathon|walk"
    r"|hz|rpm|bytes?|followers|users|views|lines|tokens|해상도|모니터|화면|영상|마라톤)\b)"
)
_BUDGET_CUE = (
    r"예산|비용|경비|금액|한도|총액|합계"
    r"|\b(?:budget|cost|spend(?:ing)?|cap|limit|price|expense|total)\b"
)
_MONEY_EXPLICIT = (
    rf"(?:₩|krw\s*)\d[\d,.]*(?:k(?![a-z]))?(?:\s*(?:won|krw|원))?"
    rf"|{_K_NUM}\s*(?:won|krw|원)"
    r"|\d[\d,.]*\s*(?:만\s*원?|won|krw|원)"
)
_MONEY_K_CTX = (
    rf"{_K_NUM}{_NON_BUDGET_K}(?=\s*(?:예산|이하|이내|정도|안|짜리|에서|으로|로|까지|말고|아니라|아니고))"
    rf"|(?:\b(?:budget|cap|limit|under|below|within|up to|at most)\s+(?:(?:is|of|at)\s+)?){_K_NUM}{_NON_BUDGET_K}"
)
_MONEY = rf"{_MONEY_EXPLICIT}|{_MONEY_K_CTX}"
_VALUE = "|".join(n for c in CITIES.values() for n in c["names"]) + "|" + _MONEY
# Words that may stand between "not", "from" or "to" and the amount they lead to ("from a budget of 500,000 won").
_LEAD = r"(?:(?:a|an|the|my|our|just|budget|of|under|below|within|around|about)\s+)*"
# An amount the message moves the budget away from, with the word that says so, when the amount it moves to comes
# after and is marked as that ("50만원에서 60만원으로", "from 500,000 won to 600,000 won"). With no such amount
# after it the first one stands: "50만원 안에서 잡아줘" caps the budget, and "50만원에서 10만원 더" names a
# difference, not a new budget.
_MOVED_AMT = rf"{_MONEY}|{_K_NUM}{_NON_BUDGET_K}"
_MOVED = (rf"(?:{_MOVED_AMT})(?:\s*(?:원|예산|이하|이내|정도|안|짜리))*\s*에서"
          rf"(?=.*?(?:{_MOVED_AMT})(?:\s*(?:원|이하|이내|정도|안|사이))*\s*(?:으로|로|까지))"
          rf"|\bfrom\s+{_LEAD}(?:{_MOVED_AMT})(?:\s*(?:won|krw|원))?(?=.*?\bto\s+{_LEAD}(?:{_MOVED_AMT}))")
# A city the message moves the trip away from, with the word that says so: one another city takes the place of
# ("change Busan to Daegu", "replace Busan with Daegu"), one "대신" sets aside ("부산 대신", not the 대신동 in
# Busan), or one left when another city comes after and is marked as where it moves to ("부산에서 대구로",
# "from Busan to Daegu"). The same goes for one changed into the city right after it ("부산을 대구로") or turned
# down for it, a noun in between or not ("부산 출장 말고 대구", "not the Busan trip, the Daegu trip"), or made into it
# ("change the Busan trip into a Daegu trip", "make the Busan trip a Daegu one"). And so does one after "instead
# of" or "rather than" when another city follows it ("rather than Busan, Daegu"), or one the next city is put
# "instead" of ("make the Busan trip Daegu instead"). One that is left out or called off ("부산 빼고 대구", "부산
# 취소하고 대구", "drop Busan for Daegu", "cancel the Busan trip and plan a Daegu one") goes too when another city
# follows, unless the message says not to ("don't skip Busan"). So does one a request ends on ("부산 빼줘, 대구로",
# "부산은 취소해줘. 대구로 잡아줘") when another city follows marked as where the trip goes ("으로/로"). With no such word the first one stands: "부산에서
# 하는 출장" is a trip in Busan, and so is "부산 여행 말고 출장".
_CITY_NOUNS = r"(?:(?:business|trip|travel|city|destination|itinerary)\b\s*)*"
_OF_CITY = r"(?:\s*(?:출장지?|여행지?|일정|역))*\s*"
_DET = r"(?:(?:a|an|the|my|our)\s+)*"
# What may stand between "instead of" or "rather than" and the city it turns down ("instead of going to Busan").
_GOING = r"(?:(?:going|travell?ing|heading|planning|visiting|doing|taking|booking|to)\s+)*"
# A verb that leaves a city out or calls it off, unless negated, and what may stand between it and the city.
_DROP_CITY = (r"(?<!n't )(?<!n’t )(?<!not )(?<!never )\b(?:skip|skipping|drop|dropping|forget|forgetting|cancel"
              r"|cancell?ing)\s+(?:(?:about|going|travell?ing|heading|visiting|doing|to|a|an|the|my|our|business|trip"
              r"|travel)\s+)*")
# What may stand between a city turned down after "not" and the one meant instead.
_BUT = r"[\s,;:.—–-]*(?:(?:but|rather|it['’]?s)\b[\s,]*)*"


def _negated(t: str) -> List[str]:
    """The words a message turns down: "부산 말고", "not Busan", "instead of Busan". Each Korean mark is found first and
    the word before it read after, so a message is read once however long it is."""
    out, last = [g for m in re.finditer(r"\bnot\s+(\w+)|instead of\s+(\w+)", t) for g in m.groups() if g], 0
    for m in re.finditer(r"말고|아니라|아니고", t):
        before = t[last:m.start()].split()
        out += before[-1:]
        last = m.end()
    return out


def _left_for(key: str) -> str:
    """A pattern for the city `key` where the message leaves it for another one."""
    here = "|".join(CITIES[key]["names"])
    there = "|".join(n for k, c in CITIES.items() if k != key for n in c["names"])
    # what follows the city left behind in English, up to the one that takes its place
    then = rf"\b(?=\s*{_CITY_NOUNS}"
    new_city = rf"\s+{_DET}(?:{there}))"
    return (rf"(?:{here}){_OF_CITY}에서(?=.*?(?:{there}){_OF_CITY}(?:으로|로|까지))"
            rf"|(?:{here}){_OF_CITY}(?:[은는을를도]\s*)?(?:빼고|취소하고)(?=.*?(?:{there}))"
            rf"|(?:{here}){_OF_CITY}(?:[은는을를도]\s*)?(?:빼|취소해)\s*(?:줘요?|주세요|줄래요?)"
            rf"(?=.*?(?:{there}){_OF_CITY}(?:으로|로)(?![가-힣]))"
            rf"|{_DROP_CITY}(?:{here}){then}.*?(?:{there}))"
            rf"|(?:{here}){_OF_CITY}대신(?:에|으로)?(?![가-힣])"
            rf"|(?:{here}){_OF_CITY}[을를](?![가-힣])(?=\s*(?:{there}){_OF_CITY}(?:으로|로))"
            rf"|(?:{here}){_OF_CITY}(?:[은는이가도]\s*)?(?:말고|아니라|아니고)(?=\W*(?:{there}))"
            rf"|\bfrom\s+{_DET}(?:{here})\b(?=.*?\bto\s+{_DET}(?:{there}))"
            rf"|\b(?:change|changing|switch|switching)\s+{_DET}{_CITY_NOUNS}(?:{here}){then}to{new_city}"
            rf"|\b(?:replace|replacing|swap|swapping)\s+{_DET}{_CITY_NOUNS}(?:{here}){then}(?:with|for){new_city}"
            rf"|\bnot\s+{_DET}{_CITY_NOUNS}(?:{here}){then}{_BUT}{_DET}(?:{there}))"
            rf"|(?:{here}){then}into{new_city}"
            rf"|\b(?:instead of|rather than)\s+{_GOING}{_DET}{_CITY_NOUNS}(?:{here}){then}.*?(?:{there}))"
            rf"|(?:{here}){then}{_BUT}{_DET}(?:{there})\b\s*{_CITY_NOUNS}instead\b)"
            rf"|\b(?:make|making)\s+{_DET}{_CITY_NOUNS}(?:{here}){then}(?:a|an|the)\s+(?:{there}))")


_LEFT = "|".join(_left_for(key) for key in CITIES)
# A question proposes such a value when, the value aside, it is made of these words only ("how about Daegu?",
# "can we keep it under 500,000 won?", "부산 말고 대구는 어때?", "예산은 50만원으로 할까?"). Each one is a whole
# word: "도로" is not "도" and "로", and no bare "how" or "is" is here, so "how far is Busan?" proposes nothing.
# No bare "알려줘" either: only after a verb that changes the value ("대구로 바꿔서 알려줘") is it part of a change.
_WORDS = (
    r"(?:how|what) about|what if|instead of|rather than|next week|this time|up to|at most"
    r"|let['’]?s|can|could|shall|should|would|may|we|you|i|it|us|or|and|but|not|no|maybe|perhaps|please|just"
    r"|then|too|instead|rather|actually|ok|okay|so|well|go|going|switch|switching|change|changing|move|moving"
    r"|make|making|turn|turning|into|one|try|trying|travel|set|keep|cap|limit|spend|pick|choose|to|in|the|a|an"
    r"|for|with|under|below"
    r"|within|around|about|at|of|my|our|this|that|budget|business|trip|city|destination"
    r"|(?:출장지?|여행지?|예산|도시)(?:은|는|이|가|을|를|도|로|으로)?|(?:은|는|이|가|을|를|도|로|으로|이?면|이?라면)요?"
    r"|말고|아니라|아니고|대신|차라리|그럼|그러면|혹시|그냥|좀|이번엔?|다음 ?주에?|(?:이하|이내|정도|안)(?:로|으로)?"
    r"|어때요?|어떨까요?|어떤가요?|어떠세요|(?:하|가|바꾸|정하|잡으|맞추|줄이|늘리)면"
    r"|(?:할|갈|바꿀|정할|잡을|맞출|줄일|늘릴)까요?|(?:하|가|바꾸|정하)(?:자|죠)"
    r"|(?:해|가|바꿔|정해|잡아|맞춰|줄여|늘려)"
    r"(?:도|서(?: (?:다시 )?(?:알려|말해|보여) ?(?:줘요?|줄래요?|주세요))?|줘요?|줄래요?|주세요)?"
    r"|줘요?|줄래요?|주세요|돼요?|될까요?|되나요?")


def _only(words: str) -> str:
    """A pattern for text made of `words` and nothing else, each a whole word."""
    return rf"(?:\W*(?:{words})\b)*\W*"


_PROPOSAL = _only(_WORDS)
# A request to be told something sets the value too when it marks it as the one to use instead ("show me Daegu
# instead", "대구로 알려줘", "부산 말고 대구 알려줘") and says nothing else. "Tell me about Daegu" asks about it.
_TOLD = _only(_WORDS + r"|tell me|show me|let me know|check|look up|find out"
              r"|i(?: want| need|['’]?d like| would like) to know"
              r"|(?:다시 )?(?:알려|말해|보여|확인해|알아봐) ?(?:줘요?|줄래요?|주세요)")
_SWAP = (r"\b(?:instead|rather|not)\b|말고|아니라|아니고|대신|차라리"
         rf"|(?:{_VALUE}|출장지?|여행지?|예산|도시|이하|이내|정도|안) ?(?:으로|로)(?![가-힣])")
_ABOUT = r"(?:tell me|show me|let me know|check|look up|find out|to know) about\b"


def _asks(t: str) -> bool:
    """A question, or a request to be told something, that the plan does not answer ("is the trip refundable?",
    "how far is Busan from Seoul?", "tell me the weather in Daegu", "대구 날씨 알려줘").

    Planning is all the trip skill does, so the only ones that are its work ask for the plan ("can you plan my
    Busan trip?", "부산 출장 일정 알려줘") or set a value on it and say nothing else ("how about Daegu?",
    "대구로 알려줘")."""
    if not (re.search(_QUESTION, t) or re.search(_TELL, t)) or re.search(_PLANS, t):
        return False
    # a city or an amount the message moves away from is no part of what it sets ("50만원에서 60만원으로 바꿔줄래?")
    cleaned, moved = re.subn(_MOVED, " ", re.sub(_LEFT, " ", t))
    value_pat = rf"{_VALUE}|{_K_NUM}{_NON_BUDGET_K}" if (moved or re.search(_BUDGET_CUE, cleaned)) else _VALUE
    rest, named = re.subn(value_pat, " ", cleaned)
    if not named:
        return True
    if re.fullmatch(_PROPOSAL, rest):
        return False
    return not (re.search(_SWAP, t) and not re.search(_ABOUT, t) and re.fullmatch(_TOLD, rest))


# An amount the message turns down, by what follows it ("50만원 말고", "50만원이 아니라") or what leads to it ("not
# 500,000 won", "instead of 500,000 won"). "Not more than 500,000 won" caps the budget and "why not" proposes one.
_DROPPED_AFTER = r"(?:\s*(?:원|예산|이하|이내|정도|안|짜리|으로|로|은|는|이|가|을|를))*\s*(?:말고|아니라|아니고)"
_DROPPED_BEFORE = r"(?:(?<!why )\bnot|\binstead of)\s+" + _LEAD + "$"


def parse_money(text: str) -> Optional[int]:
    """The first amount of money the text names and neither turns down nor moves away from."""
    t, moved = re.subn(_MOVED, " ", text.lower().replace(",", ""))
    if moved:
        _log.debug("money: moved away from, not read: %s", text)
    has_budget_ctx = bool(moved or re.search(_BUDGET_CUE, t))
    candidates: List[Tuple[int, int, int, str]] = []  # (start, -end, value, raw)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*만\s*원?", t):
        candidates.append((m.start(), -m.end(), int(float(m.group(1)) * 10000), m.group(0)))
    for m in re.finditer(
        r"(?:₩|krw\s*)(\d+(?:\.\d+)?)k(?![a-z])(?:\s*(?:won|krw|원))?|(\d+(?:\.\d+)?)k(?![a-z])\s*(?:won|krw|원)",
        t,
    ):
        num = next(g for g in m.groups() if g)
        candidates.append((m.start(), -m.end(), int(float(num) * 1000), m.group(0)))
    for m in re.finditer(
        r"(?:₩|krw\s*)(\d+)(?!\.?\d|k(?![a-z]))(?:\s*(?:won|krw|원))?|(\d+)\s*(?:won|krw|원)",
        t,
    ):
        num = next(g for g in m.groups() if g)
        candidates.append((m.start(), -m.end(), int(float(num)), m.group(0)))
    for m in re.finditer(rf"(?<![a-z0-9.])(\d+(?:\.\d+)?)k(?![a-z]){_NON_BUDGET_K}", t):
        if any(s <= m.start() and m.end() <= -e for s, e, _, _ in candidates):
            continue
        local_ctx = (
            has_budget_ctx
            or bool(re.match(r"\s*(?:예산|이하|이내|정도|안|짜리|에서|으로|로|까지)", t[m.end():]))
            or bool(re.search(r"\b(?:under|below|within|up to|at most)\s+" + _LEAD + "$", t[:m.start()]))
        )
        if local_ctx:
            candidates.append((m.start(), -m.end(), int(float(m.group(1)) * 1000), m.group(0)))

    for start, neg_end, value, raw in sorted(candidates):
        end = -neg_end
        if re.match(_DROPPED_AFTER, t[end:]) or re.search(_DROPPED_BEFORE, t[:start]):
            _log.debug("money: turned down, not read: %s", raw)
            continue
        return value
    return None


# --- Preferences a follow-up attaches to the open trip -------------------------------------------------------------
# A preference is read as a Constraint when a clause names one part of the trip (how to get there, where to stay,
# what to eat, when to leave or come back, how long) and says it the way a wish or a condition is said: a preference
# verb ("prefer", "I'd like", "keep", "가고 싶어", "였으면"), a directional particle ending the clause ("역 근처로",
# "KTX로"), a request ("please", "부탁해"), a statement of the plan ("we leave", "출발이야"), or a supplement word
# opening the message ("also", "and", "그리고"). A question, or a clause about something outside the trip ("내일 회의",
# "tomorrow's meeting"), reads nothing: with nothing read the decision model still asks.
_EN = r"(?<![a-z0-9])"   # an English word boundary that also holds next to Hangul ("ktx로")
_EN_END = r"(?![a-z0-9])"
_WEEKDAYS = (("monday", "월요일"), ("tuesday", "화요일"), ("wednesday", "수요일"), ("thursday", "목요일"),
             ("friday", "금요일"), ("saturday", "토요일"), ("sunday", "일요일"))
_WEEKDAY = "|".join(rf"{_EN}{en}{_EN_END}|{ko}" for en, ko in _WEEKDAYS)
_DATE = r"\d{1,2}\s*월\s*\d{1,2}\s*일|\d{1,2}/\d{1,2}" + "".join(
    rf"|{_EN}{m}[a-z]*\.?\s+\d{{1,2}}(?:st|nd|rd|th)?{_EN_END}" for m in
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))
# Who goes on the trip: how many people, or who goes along ("동료 2명이랑", "3명이서", "동행", "with two colleagues",
# "going with my team", "alone"). Saying it is enough of a cue: nobody states the travel party without meaning it.
_COMPANION_KO = (r"(?:동료|팀원|팀장|부장|과장|차장|대리|상사|사장|대표|직원|가족|친구|아내|남편|와이프|동기|선배|후배"
                 r"|고객|일행)(?:들)?(?:님)?")
_COUNT_KO = r"(?:\d+|두|세|네|다섯|여섯) ?명"
_COMPANION_EN = (r"(?:colleagues?|co-?workers?|team(?:mates?)?|boss|manager|family|wife|husband|partner|kids?|children"
                 r"|friends?|clients?|staff|others)")
_NUM_EN = r"(?:\d+|two|three|four|five|six|seven|eight|a few|a couple of|some|several)"
_PARTY_SPECIFIC = (
    rf"{_COMPANION_KO}(?: ?{_COUNT_KO})?(?:이?랑|하고|와|과|이서)(?![가-힣])"
    rf"|(?<![\d가-힣]){_COUNT_KO}(?:이서|이랑|하고|과|이야|이에요|이요|입니다|이)?(?![가-힣])"
    r"|(?:둘|셋|넷|다섯)이서"
    rf"|{_EN}(?:with|and|bringing|taking|plus) (?:(?:my|our|the|a|{_NUM_EN}|other) )*{_COMPANION_EN}{_EN_END}"
    rf"|{_EN}{_NUM_EN} (?:of us|people|persons|travell?ers|guests|{_COMPANION_EN}){_EN_END}"
    rf"|{_EN}party of \d+{_EN_END}")
_PARTY = _PARTY_SPECIFIC + rf"|(?:같이|함께) ?(?:가|갈|출장)|동행|혼자|{_EN}(?:alone|solo|by myself|on my own){_EN_END}"


def _party(clause: str) -> str:
    """Who goes, as the clause last says it: a count or the people named come before "같이 가" or "동행", and what a
    correction turns down ("혼자 가는 거 아니고 3명이야") is not it."""
    tail = re.split(r"아니고|아니라|말고|\bnot\b[^,.;!?]*?\bbut\b|\binstead of\b", clause, flags=re.IGNORECASE)[-1]
    hits = [m.group() for m in re.finditer(_PARTY_SPECIFIC, tail, re.IGNORECASE)]
    if not hits:
        hits = [m.group() for m in re.finditer(_PARTY, tail, re.IGNORECASE)]
    if not hits:
        return ""
    value = re.sub(r"^(?:with|and|bringing|taking|plus)\s+", "", hits[-1].strip(), flags=re.IGNORECASE)
    return re.sub(r"(?:이?랑|하고|와|과|이서|이야|이에요|이요|입니다|이)$", "", value).strip()


# The parts of a trip a preference can be about, each by the words that name it.
_ASPECTS = (
    ("transport", rf"{_EN}(?:ktx|srt|trains?|bus|buses|coach|flights?|plane|fly|flying|car|rental car|drive|driving"
                  rf"|taxi){_EN_END}|기차|열차|고속버스|버스|비행기|항공편?|자차|렌터카|렌트카|택시"),
    ("lodging", rf"{_EN}(?:hotels?|accommodations?|lodging|stay|staying|motel|hostel|resort|airbnb|guesthouse|inn)"
                rf"{_EN_END}|숙소|호텔|숙박|모텔|게스트 ?하우스|리조트|에어비앤비|펜션|머물|묵"),
    ("meal", rf"{_EN}(?:restaurants?|food|meals?|dinners?|lunch(?:es)?|breakfasts?|vegetarian|vegan|halal|gluten"
             rf"|seafood|cuisine|eat|eating){_EN_END}|식당|음식|식사|맛집|채식|비건|할랄|해산물|먹"),
    ("when", _WEEKDAY + "|" + _DATE),
    ("duration", rf"{_EN}\d+\s*(?:days?|nights?){_EN_END}|\d+\s*박(?:\s*\d+\s*일)?|\d+\s*일\s*(?:간|짜리|동안)"),
    ("party", _PARTY),
)
# How a wish or a condition is said, in either language.
_PREFER = (rf"{_EN}(?:prefer(?:s|red|ably)?|(?:i|we)(?:['’]d| would)? (?:like|love|want|need)|wanna|rather|keep"
           rf"|make (?:it|sure)|let['’]?s|go (?:with|by)|only|please|ideally|if possible|via|take|taking|ride"
           rf"|book|leave|leaving|depart(?:ing|ure)?|head(?:ing)? out|set(?:ting)? off|return(?:ing)?|come back"
           rf"|coming back|stay(?:ing)?|instead){_EN_END}"
           r"|(?:으로|로)(?![가-힣])|위주|중심|였으면|이었으면|했으면|으?면 좋겠|싶어|싶다|싶은데|원해|선호|부탁"
           r"|해 ?줘|해 ?주세요|잡아|출발|도착|떠나|돌아|복귀|머물|묵|(?:이|여)?야(?![가-힣])|예요|이에요|입니다"
           r"|할게|하자")
_SENT = r"배송|납품|배달|발송|택배|보내|\b(?:ship|deliver|delivery|shipping|send)\b"
# A supplement word opening the message: it adds to what is being planned.
_SUPPLEMENT = r"^\W*(?:(?:oh|ah|ok|okay|아|참|그럼)\W+)*(?:also|and|plus|too|그리고|또|아울러|추가로)(?![a-z0-9가-힣])"
# What a clause about something outside the trip names: another engagement, or another day than the trip's.
_OFF_TRIP = (rf"{_EN}(?:meetings?|appointments?|calls?|calendar|emails?|mails?|reports?|tomorrow|today|tonight)"
             rf"{_EN_END}|회의|미팅|약속|캘린더|메일|보고서|내일|오늘")
# What a clause says when it calls something off rather than putting a condition on it ("호텔 예약 취소해줘",
# "cancel my hotel booking", "stop looking for hotels"): whose that is stays for the user to say.
_CALL_OFF = (rf"{_EN}(?:cancel\w*|stop\w*|forget|never ?mind|drop|skip|remove|delete){_EN_END}"
             r"|취소|그만|중단|멈추|멈춰|빼|제외|없애|지워")
_CLAUSE = r"[,;.!\n]+|\s+(?:and|also|plus|then)\s+|\s*그리고\s*"
# Where a stay or a meal should be: the place with the word that places it ("near the station", "역 근처", "해운대 쪽").
_PLACE = (rf"{_EN}(?:near|close to|next to|around|in|at|by|walking distance (?:to|from)|within walking distance of)"
          rf"\s+(?:(?:the|a|an)\s+)?[^\s,.;!?]+(?:\s+(?!please|only|if|and|also|too|hotel|hotels|restaurants?)"
          rf"[^\s,.;!?]+)?"
          r"|[^\s,.;!?]+\s*(?:근처|쪽|주변|인근|앞|가까이)")
_LEAD_WORDS = (r"^(?:(?:oh|ah|ok|okay|so|then|also|and|plus|please|ideally|i|we|you|would|could|['’]d|like|love|want"
               r"|need|to|prefer|preferably|keep|make|sure|it|that|let['’]?s|go|with|the|a|an|아|참|그럼|그리고|또"
               r"|추가로|아울러)\b\W*)+")
_TAIL_WORDS = (r"(?:\W*\b(?:please|if possible|ideally|too|as well|thanks?|thank you)\b)+\W*$"
               r"|\s*(?:으로|로)?\s*(?:부탁(?:해|해요|드려요|합니다)|해 ?줘요?|해 ?주세요|가고 싶어요?|하고 싶어요?"
               r"|했으면 좋겠어요?|였으면 좋겠어요?|이었으면 좋겠어요?|좋겠어요?|원해요?|싶어요?)\W*$"
               r"|(?<=[가-힣])(?:으로|로)\W*$")
_NEGATED_AFTER = r"\s*(?:은|는|이|가|을|를)?\s*(?:말고|아니라|아니고)"
_NEGATED_BEFORE = rf"{_EN}(?:not|instead of|rather than|no)\s+(?:(?:by|the|a|an|to)\s+)*$"


def _bare(clause: str) -> str:
    """The condition a clause states, without the words that only say it is wished for."""
    t = clause.strip(" \t,.;!")
    for _ in range(3):
        t = re.sub(_LEAD_WORDS, "", t, flags=re.IGNORECASE).strip()
        t = re.sub(_TAIL_WORDS, "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"^(?:[^\s]+?(?:은|는))\s+(?=\S)", lambda m: "" if re.search(
        r"숙소|호텔|식사|식당|교통|출발|일정", m.group()) else m.group(), t)
    return t.strip(" \t,.;!")


def _first(pattern: str, clause: str) -> Optional["re.Match[str]"]:
    """The first match of `pattern` in `clause` that the clause does not turn down ("not by bus", "버스 말고")."""
    for m in re.finditer(pattern, clause, re.IGNORECASE):
        if re.match(_NEGATED_AFTER, clause[m.end():]) or re.search(_NEGATED_BEFORE, clause[:m.start()]):
            continue
        return m
    return None


def preferences(text: str) -> List[Tuple[str, str]]:
    """The (aspect, value) preferences a follow-up states about the trip being planned, in the order said.

    Each one is a part of the trip (transport, lodging, meal, depart or return, duration) with the condition the
    user put on it, in the user's own words: ("transport", "KTX"), ("lodging", "near the station"), ("meal", "채식
    식당 위주"), ("depart", "Monday"), ("duration", "3 days")."""
    t = text.strip()
    low = t.lower()
    if not t or re.search(_QUESTION, low) or re.search(_TELL, low):
        return []
    opened = bool(re.search(_SUPPLEMENT, low))
    out: List[Tuple[str, str]] = []
    for clause in (c for c in re.split(_CLAUSE, t, flags=re.IGNORECASE) if c.strip()):
        lc = clause.lower()
        if re.search(_OFF_TRIP, lc) or re.search(_CALL_OFF, lc):
            _log.debug("preference: clause is about something outside the trip or calls it off, not read: %s", clause)
            continue
        cue = opened or bool(re.search(_PREFER, lc))
        found = {name: _first(pat, lc) for name, pat in _ASPECTS}
        found = {k: m for k, m in found.items() if m}
        if not found or not (cue or "duration" in found or "party" in found):
            continue
        # a stay and a meal in one clause ("hotel with breakfast", "dinner near the hotel"): the first one named
        if "lodging" in found and "meal" in found:
            found.pop("meal" if found["lodging"].start() < found["meal"].start() else "lodging")
        for name, m in sorted(found.items(), key=lambda kv: kv[1].start()):
            if name == "transport":
                word = clause[m.start():m.end()]
                value = word.upper() if word.lower() in ("ktx", "srt") else word
            elif name == "when":
                name = "return" if re.search(rf"{_EN}(?:return(?:ing)?|come back|coming back|back){_EN_END}"
                                             r"|돌아|복귀|귀가", lc) else "depart"
                value = clause[m.start():m.end()]
            elif name == "duration":
                value = clause[m.start():m.end()]
            elif name == "party":
                value = _party(clause)
            else:
                place = _first(_PLACE, lc)
                value = clause[place.start():place.end()].strip() if place else _bare(clause)
            if value and (name, value) not in out:
                out.append((name, value))
    if out:
        _log.debug("preference: read %s from %r", out, text)
    return out


def _nights(value: str) -> Optional[int]:
    """The nights a trip length means ("3 days" is two nights, "2박 3일" two)."""
    m = re.search(r"(\d+)\s*(?:nights?|박)", value.lower())
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*(?:days?|일)", value.lower())
    return int(m.group(1)) - 1 if m else None


def _weekday(value: str) -> Optional[int]:
    low = value.lower()
    for i, (en, ko) in enumerate(_WEEKDAYS):
        if en in low or ko in value:
            return i
    return None


def _values(claim: Optional[Claim]) -> List[str]:
    """A claim's values: a Constraint two requests set differently keeps both after a merge."""
    if claim is None or claim.status != CONFIRMED:
        return []
    return [str(v) for v in (claim.value if isinstance(claim.value, list) else [claim.value])]


# "숙소 B로 바꿔줘", "switch to hotel B": the hotel the user picks. In English the letter is a capital or ends what is said.
_PICK = lazy(r"(?:숙소|호텔|숙박)(?:은|는|을|를|도)?\s?([a-zA-Z])(?![a-zA-Z])(?!\s?(?:말고|빼고|아니|제외))|\b[Hh]otel (?:([B-Zb-z])\b|(A)\b|(a)(?=\W*$|\W+(?:please|instead)\b))")
_NOT_PICKED = lazy(r"\b(?:not|instead of|rather than|except)\s+(?:the\s+)?$", re.IGNORECASE)
_CHEAPEST = lazy(r"(?:제일|가장|젤)\s?(?:싼|저렴한|값싼)\s?(?:숙소|호텔|숙박|방|곳|데|걸|거)|(?:숙소|호텔)(?:은|는|를|을)?\s?(?:제일|가장|젤)\s?(?:싼|저렴한)|\bcheapest (?:hotel|one|place|option|stay)\b", re.IGNORECASE)
# "하루 더 묵을래", "stay one more night": nights beside the ones there are. "이틀" is two of them.
_NIGHT_WORDS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "한": 1, "두": 2, "세": 3, "네": 4, "one": 1, "two": 2, "three": 3, "a": 1, "an": 1, "another": 1}
_MORE_NIGHTS = lazy(r"(?:(?P<day>하루|이틀|사흘|나흘)|(?P<n>\d{1,2}|한|두|세|네)\s?(?:박|밤))(?:만|을|를)?\s?(?P<how>더|덜|늘|줄|추가|빼)|\b(?:(?P<en>\d{1,2}|one|two|three|a|an) (?P<how_en>more|extra|additional|fewer|less) nights?|(?P<another>another) night)\b", re.IGNORECASE)
_NIGHTS_SAID = lazy(r"(?<![\d가-힣])(?P<n>한|두|세|네|다섯)\s?(?:밤|박)|\b(?P<en>one|two|three|four|five) nights?\b", re.IGNORECASE)
_WITHOUT_FARE = lazy(r"ktx|기차|열차|trains?", re.IGNORECASE)     # what the fare in CITIES is for; any other ride has none here


BEARS_ON.update({"constraint.nightly": ("hotel.candidates",), "constraint.rating": ("hotel.candidates",), "constraint.party": ("plan.total",), "trip.extra": ("plan.total",)})
_NO_HOTEL = ("없음", "당일", "day trip", "none")
EXTRAS = range(1, 7)   # costs the user adds to a trip by name: "선물비 5만원"


class TripSkill(Skill):
    name = "trip"
    settled = True
    PIPELINE = produces = ("plan.train", "hotel.candidates", "plan.hotel", "plan.total")
    COST = "trip.cost"       # the total as a number, on main only while other work leans on it (goa.trips)
    work: Dict[str, Any] = {"trip.cost": {}}
    of = 0                   # the request that began it, for a trip kept beside another one (see `numbered`)

    def peers(self) -> Sequence[Any]:
        return ()

    def numbered(self, n: int) -> "TripSkill":
        """This skill for the trip request `n` began beside another one: its claims are `trip.city@n`, `plan.total@n`."""
        return _TripBeside(self, n)

    def owns(self, text):
        t = re.sub(r"\btravel times?\b", " ", text.lower())
        if not re.search(_TRIP, t) and (self._city(t) is None or re.search(_SENT, t)):
            return False   # "부산으로 보내줘" sends goods there
        # a question about anything else ("is the trip refundable?", "how far is Busan from Seoul?"), or a request
        # to be told it ("tell me the weather in Daegu"), is not this skill's work, city or not: planning the
        # trip once more would not answer it
        asks = _asks(t)
        if asks:
            _log.debug("trip: asks for something the plan does not answer, not owned: %s", text)
        return not asks

    def mentions(self, text):
        t = text.lower()
        return bool(self._city(t) or re.search(_TRIP + r"|budget|예산|hotel|숙소|호텔|ktx", t) or parse_money(t)
                    or any(re.search(pat, t) for _, pat in _ASPECTS))

    def title(self, text):
        city = self._city(text.lower()) or "busan"
        return _t(self.lang, f"{CITIES[city]['en']} trip plan", f"{CITIES[city]['ko']} 출장 일정")

    def title_on(self, text, state):
        if self._city(text.lower()) or state.get("trip.city") is None:
            return self.title(text)
        city = self._city_of(state)
        return _t(self.lang, f"{city['en']} trip plan", f"{city['ko']} 출장 일정")

    def start_facts(self, text):
        t = text.lower()
        out: Dict[str, Any] = {
            "first_step": _t(self.lang, "KTX timetable", "KTX 시간표"),
            "intent": "plan",
        }
        budget = parse_money(t)
        if budget:
            out["constraints"] = [(self.label("constraint.budget"), i18n.money(budget, self.lang))]
        return out

    def _city(self, t: str) -> Optional[str]:
        negated = _negated(t)
        t, left = re.subn(_LEFT, " ", t)
        if left:
            _log.debug("trip: city moved away from, not read: %s", t)
        hits = []
        for key, c in CITIES.items():
            for n in c["names"]:
                i = t.find(n)
                if i >= 0 and not any(n in neg for neg in negated):
                    hits.append((i, key))
        return min(hits)[1] if hits else None

    _LABELS = {
        "en": {"trip.city": "trip city", "constraint.budget": "budget", "plan.train": "KTX",
               "hotel.candidates": "hotel candidates", "plan.hotel": "hotel", "plan.total": "total",
               "constraint.transport": "transport", "constraint.lodging": "hotel area", "constraint.meal": "meals",
               "constraint.depart": "departure", "constraint.return": "return",
               "constraint.duration": "trip length", "constraint.party": "travel party",
               "constraint.hotel": "chosen hotel", "trip.cost": "trip total", "constraint.nightly": "price of a night", "constraint.rating": "hotel rating",
               **{f"trip.extra{i}": "extra cost" for i in EXTRAS}},
        "ko": {"trip.city": "출장지", "constraint.budget": "예산", "plan.train": "KTX",
               "hotel.candidates": "숙소 후보", "plan.hotel": "숙소", "plan.total": "합계",
               "constraint.transport": "교통편", "constraint.lodging": "숙소 위치", "constraint.meal": "식사",
               "constraint.depart": "출발일", "constraint.return": "복귀일", "constraint.duration": "일정 기간",
               "constraint.party": "동행", "constraint.hotel": "고른 숙소", "trip.cost": "출장 합계", "constraint.nightly": "1박 요금", "constraint.rating": "숙소 평점",
               **{f"trip.extra{i}": "추가 비용" for i in EXTRAS}}}

    def label(self, cid: str) -> str:
        return self._LABELS["ko" if self.lang == "ko" else "en"].get(cid, cid)

    def names(self, cid):
        return [labels[cid] for labels in self._LABELS.values() if cid in labels]

    def interpret(self, text, req, state, at):
        t, out = text.lower(), []
        if _asks(t):
            # the city or amount such a message names is what it asks about, not a change to the plan
            _log.debug("trip: asks for something the plan does not answer, nothing read from it: %s", text)
            return out
        city = self._city(t)
        if city:
            out.append(Claim("trip.city", ASSUMPTION, CITIES[city][self.lang], req,
                             label=self.label("trip.city"), at=at))
        budget = parse_money(t)
        if budget:
            out.append(Claim("constraint.budget", CONSTRAINT, i18n.money(budget, self.lang), req,
                             label=self.label("constraint.budget"), at=at))
        out += self._stay(text, req, state, at, city or "")
        held = {c.id for c in out}
        for c in self._preferences(text, req, at):
            if c.id not in held and not ("constraint.hotel" in held and c.id == "constraint.lodging" and not re.search(_PLACE, str(c.value).lower())):
                out.append(c)
        return out

    def _stay(self, text: str, req: str, state: State, at: int, city: str) -> List[Claim]:
        """The hotel a request picks by its letter or as the cheapest one, and the nights it counts from the ones there are."""
        out: List[Claim] = []
        state = State() if state is None else state   # a first message is read before there is any
        hotels = CITIES[city]["hotels"] if city else self._city_of(state)["hotels"]
        m = _PICK.search(text)
        letter = next((g for g in m.groups() if g), "").upper() if m and not _NOT_PICKED.search(text[:m.start()]) else ""
        if not letter and _CHEAPEST.search(text):
            letter = min(hotels, key=lambda h: h[1])[0]
        if letter in {h[0] for h in hotels}:
            out.append(Claim("constraint.hotel", CONSTRAINT, self._hotel_name(letter), req, CONFIRMED, [], self.label("constraint.hotel"), at))
        nights, m = 0, _MORE_NIGHTS.search(text)
        if m:
            g = m.groupdict()
            word = (g["day"] or g["n"] or g["en"] or g["another"]).lower()
            k = int(word) if word.isdigit() else _NIGHT_WORDS[word]
            less = (g["how"] or "") in ("덜", "줄", "빼") or (g["how_en"] or "").lower() in ("fewer", "less")
            nights = max(1, self._nights(state) + (-k if less else k))
        elif _NIGHTS_SAID.search(text):
            m = _NIGHTS_SAID.search(text)
            nights = {**_NIGHT_WORDS, "다섯": 5, "four": 4, "five": 5}[(m.group("n") or m.group("en")).lower()]   # type: ignore[union-attr]
        if nights:
            out.append(Claim("constraint.duration", CONSTRAINT, _t(self.lang, f"{nights} night{'s' if nights > 1 else ''}", f"{nights}박"), req, CONFIRMED, [], self.label("constraint.duration"), at))
        return out

    def _preferences(self, text: str, req: str, at: int) -> List[Claim]:
        """The conditions a request puts on the trip (transport, hotel area, meals, dates, length) as Constraints.

        Each one comes from `req` and is built on nothing the plan decides (no `depends_on`): it is the user's own
        word, so only the user changes it. What the plan decides depends on it instead (see `next_step`)."""
        out: List[Claim] = []
        for aspect, value in preferences(text):
            cid = f"constraint.{aspect}"
            if any(c.id == cid for c in out):
                continue  # one condition per part of the trip in one request: the first one said
            label = self.label(cid)
            if aspect == "lodging" and not re.search(_PLACE, value.lower()):
                label = _t(self.lang, "hotel type", "숙소 종류")
            out.append(Claim(cid, CONSTRAINT, value, req, CONFIRMED, [], label, at))
        if out:
            _log.info("trip: %s read %s", req, [(c.id, c.value) for c in out])
        return out

    # helpers on current state
    def _city_of(self, state: State) -> dict:
        c = state.get("trip.city")
        for data in CITIES.values():
            if c and c.value in (data["en"], data["ko"]):
                return data
        return CITIES["busan"]

    def _budget(self, state: State) -> Optional[int]:
        c = state.get("constraint.budget")
        vals = c.value if c and isinstance(c.value, list) else [c.value] if c else []
        nums = [parse_money(str(v)) for v in vals]
        nums = [n for n in nums if n]
        return min(nums) if nums else None

    def _nights(self, state: State) -> int:
        """Nights at the hotel: two unless the trip length says otherwise."""
        nights = [n for n in (_nights(v) for v in _values(state.get("constraint.duration"))) if n]
        return max(1, min(nights)) if nights else 2

    def bed(self, state: State) -> bool:
        """Whether the trip takes a hotel at all: not one there and back in a day, nor one with a place to stay."""
        return not any(v in _NO_HOTEL for v in (*_values(state.get("constraint.hotel")), *_values(state.get("constraint.duration"))))

    def people(self, state: State) -> int:
        said = [re.fullmatch(r"(\d{1,2})(?:명| people)", v) for v in _values(state.get("constraint.party"))]
        return next((int(m.group(1)) for m in said if m), 1)

    def added(self, state: State) -> List[Tuple[str, int]]:
        """The costs the user added by name, each with what it comes to over the days there are."""
        out = []
        for i in EXTRAS:
            c = state.get(f"trip.extra{i}")
            each = parse_money(str(c.value)) if c is not None and c.status != INVALID else None
            if each:
                daily = str(c.value).startswith(("하루", "a day"))   # type: ignore[union-attr]
                out.append((c.label or "", each * ((self._nights(state) + 1 if self.bed(state) or not any(v in _NO_HOTEL[1:3] for v in _values(state.get("constraint.duration"))) else 1) if daily else 1)))   # type: ignore[union-attr]
        return out

    def _all_hotels(self, state: State) -> List[Tuple[str, int, float]]:
        """Every hotel of the city with its price for the nights there are, the best rated first."""
        nights = self._nights(state)
        # the demo prices are for two nights
        return sorted(((h[0], h[1] * nights // 2, h[2]) for h in self._city_of(state)["hotels"]), key=lambda h: -h[2])

    def _hotels(self, state: State):
        """The hotels the plan may use: the one the user picked, whatever it costs, else the ones the budget leaves room for."""
        city, budget, hotels = self._city_of(state), self._budget(state), self._all_hotels(state)
        if not self.bed(state):
            return []
        nightly, rating = ([float(m.group()) if m else 0 for v in _values(state.get(cid)) for m in [re.search(r"\d+(?:\.\d+)?", v.replace(",", ""))]] for cid in ("constraint.nightly", "constraint.rating"))
        caps = [parse_money(v) or 0 for v in _values(state.get("constraint.nightly"))] if nightly else []
        hotels = [h for h in hotels if all(h[1] <= x * self._nights(state) for x in caps) and all(h[2] >= x for x in rating)]
        picked = [h for h in hotels if self._hotel_name(h[0]) in _values(state.get("constraint.hotel"))]
        if picked:
            return picked[:1]
        if budget:
            room = budget - (city["train"] * self.people(state) if self.fare(state) else 0) - city["extras"] - sum(v for _, v in self.added(state))
            hotels = [h for h in hotels if h[1] <= room]
        return hotels[:3]

    def fare(self, state: State) -> bool:
        """Whether there is a fare for the ride asked for: the demo data knows what the KTX costs and nothing else."""
        modes = _values(state.get("constraint.transport"))
        return not modes or bool(_WITHOUT_FARE.fullmatch(modes[0].strip()))

    def costs(self, state: State) -> Dict[str, Any]:
        """What the plan costs, by part: `train` is None without a fare, `hotel` None while none fits."""
        city, hotels = self._city_of(state), self._hotels(state)
        train = city["train"] * self.people(state) if self.fare(state) else None
        extras, bed = city["extras"] + sum(v for _, v in self.added(state)), self.bed(state)
        cheapest = min(self._all_hotels(state), key=lambda h: h[1])
        return {"train": train, "extras": extras, "bed": bed, "hotel": hotels[0] if hotels else None, "nights": self._nights(state), "budget": self._budget(state),
                "total": (train + extras + (hotels[0][1] if hotels else 0)) if (hotels or not bed) and train is not None else None,
                "cheapest": (cheapest[0], (train or 0) + extras + cheapest[1])}

    def _hotel_name(self, letter: str) -> str:
        return _t(self.lang, f"Hotel {letter}", f"숙소 {letter}")

    def _train(self, state: State, city: dict) -> Tuple[str, str]:
        """The label and value of the ride there: the day the departure names (Tuesday unless said) and the
        transport asked for (KTX unless said)."""
        lang = self.lang
        days = [d for d in (_weekday(v) for v in _values(state.get("constraint.depart"))) if d is not None]
        day = (("Mon", "월"), ("Tue", "화"), ("Wed", "수"), ("Thu", "목"), ("Fri", "금"), ("Sat", "토"),
               ("Sun", "일"))[days[0] if days else 1][1 if lang == "ko" else 0]
        modes = _values(state.get("constraint.transport"))
        mode = modes[0] if modes else "KTX"
        label = self.label("plan.train") if mode == "KTX" else self.label("constraint.transport")
        frm, to = _t(lang, "Seoul", "서울"), city["station"][1 if lang == "ko" else 0]
        return label, _t(lang, f"{day} {city['depart']} {mode} ({frm}→{to})", f"{day} {city['depart']} {mode}({frm}→{to})")

    def next_step(self, state, req, at):
        from . import links
        return self._step(state, req, at) or (links.follow(self, state, req, at) if links.live(state) else None)

    def _step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        """The next claim of this trip itself, without the work that leans on it."""
        todo = [cid for cid in self.PIPELINE if state.get(cid) is None or state.get(cid).status == INVALID]
        if not todo:
            return self._cost(state, req, at)
        cid, city, lang = todo[0], self._city_of(state), self.lang
        mk = lambda typ, value, deps: Claim(cid, typ, value, req, CONFIRMED, deps, self.label(cid), at)  # noqa: E731
        # what each step is built on: the ride on the city, the day and the transport; the hotel on the city, the
        # budget, the hotel area and the trip length. Meals constrain no step: they are kept and reported.
        stay = ["constraint.budget", "constraint.lodging", "constraint.duration"]
        rooms = [c for c in ("constraint.nightly", "constraint.rating") if state.get(c) is not None]
        more = [c for c in ("constraint.party", *(f"trip.extra{i}" for i in EXTRAS)) if state.get(c) is not None]
        if cid == "plan.train":
            label, value = self._train(state, city)
            claim = mk(DECISION, value, ["trip.city", "constraint.depart", "constraint.transport"])
            claim.label = label
        elif cid == "hotel.candidates":
            names = [self._hotel_name(h[0]) for h in self._hotels(state)] or ([] if self.bed(state) else [_t(lang, "not needed", "필요 없음")])
            claim = mk(FINDING, ", ".join(names) or _t(lang, "none within budget", "조건에 맞는 숙소 없음" if state.get("constraint.nightly") or state.get("constraint.rating") else "예산 안 숙소 없음"),
                       ["trip.city"] + stay + rooms)
        elif cid == "plan.hotel":
            hotels, nights = self._hotels(state), self._nights(state)
            if hotels:
                h = hotels[0]
                v = _t(lang, f"{self._hotel_name(h[0])} ({nights} night{'s' if nights > 1 else ''}, "
                             f"{i18n.money(h[1], lang)})",
                       f"{self._hotel_name(h[0])}({nights}박 {i18n.money(h[1], lang)})")
            else:
                v = _t(lang, "no hotel fits", "맞는 숙소 없음") if self.bed(state) else _t(lang, "no hotel", "숙소 없음")
            claim = mk(DECISION, v, ["hotel.candidates", "constraint.hotel"] + stay + rooms)
        elif self.costs(state)["total"] is None:   # a part of it is not known: what the rest comes to is no total
            claim = mk(DECISION, self._no_total(state), ["plan.train", "plan.hotel", "constraint.budget"] + more)
        else:
            total, budget = self.costs(state)["total"], self._budget(state)
            v = _t(lang, "total ", "합계 ") + i18n.money(total, lang)
            if budget:
                ok = total <= budget
                v += _t(lang, f" ({'within' if ok else 'over'} the {i18n.money(budget, lang)} budget)",
                        f"(예산 {i18n.money(budget, lang)} {'안' if ok else '초과'})")
            claim = mk(DECISION, v, ["plan.train", "plan.hotel", "constraint.budget"] + more)
        _log.info("trip step %s -> %s", cid, claim.value)
        return [claim]

    def _no_total(self, state: State) -> str:
        x, money = self.costs(state), lambda v: i18n.money(v, self.lang)
        if x["train"] is not None and x["hotel"] is None and (state.get("constraint.nightly") or state.get("constraint.rating")) is not None:
            return _t(self.lang, "no total (no hotel meets the conditions)", "합계 미정(조건에 맞는 숙소 없음)")
        name, least = x["cheapest"]
        if x["train"] is None:
            ride = _values(state.get("constraint.transport"))[0]
            rest = x["extras"] + x["hotel"][1] if x["hotel"] else least
            return _t(self.lang, f"no total (no fare data for {ride}; {money(rest)} without it)", f"합계 미정({ride} 요금 자료 없음, 교통비를 빼면 {money(rest)})")
        return _t(self.lang, f"no total (over the {money(x['budget'])} budget; the cheapest, with {self._hotel_name(name)}, is {money(least)})",
                  f"합계 미정(예산 {money(x['budget'])} 초과, 가장 싼 {self._hotel_name(name)} 구성이 {money(least)})")

    def _cost(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        """The total as a number again, for the work that leans on it."""
        c, total = state.get(self.COST), self.costs(state)["total"]
        if c is None or c.status != INVALID or total is None:
            return None
        return [Claim(self.COST, FINDING, total, req, CONFIRMED, ["plan.total"], self.label(self.COST), at)]

    def pending(self, state):
        return [self.label(c) for c in self.PIPELINE
                if state.get(c) is None or state.get(c).status == INVALID]


class _TripBeside(TripSkill):
    """A trip planned beside another one. It keeps its claims under ids that name the request that began it, so no value
    of one trip can meet one of the other, on an open branch or in a merge."""

    def __init__(self, base: TripSkill, n: int) -> None:
        super().__init__(base.lang)
        self.of, self.name, self.conversation, self.peers = n, f"trip@{n}", base.conversation, base.peers   # type: ignore[method-assign]
        self.produces = tuple(f"{cid}@{n}" for cid in TripSkill.produces)
        self.work = {f"{TripSkill.COST}@{n}": {}}

    def _in(self, state: State) -> State:
        """`state` as the trip skill reads it: this trip's claims under their plain ids, and no other trip's."""
        out, mark = State(), f"@{self.of}"
        for c in state:
            head, at, tail = c.id.partition("#")
            if head.endswith(mark):
                c = c.clone()
                c.id, c.depends_on = head[:-len(mark)] + at + tail, [d[:-len(mark)] if d.endswith(mark) else d for d in c.depends_on]
            elif TripSkill.names(self, head.partition("@")[0]):
                continue
            out.put(c)
        return out

    def taken(self, state: State) -> State:
        """`state` of a branch that holds this trip alone under the plain ids, with the ids of this one."""
        out, mark = State(), f"@{self.of}"
        plain = lambda cid: TripSkill.names(self, cid.partition("#")[0])  # noqa: E731
        for c in state:
            c = c.clone()
            if plain(c.id):
                head, at, tail = c.id.partition("#")
                c.id = head + mark + at + tail
            c.depends_on = [d + mark if plain(d) else d for d in c.depends_on]
            out.put(c)
        return out

    def _out(self, claims: Optional[List[Claim]]) -> Optional[List[Claim]]:
        for c in claims or ():
            if TripSkill.names(self, c.id):
                c.id = f"{c.id}@{self.of}"
            c.depends_on = [f"{d}@{self.of}" if TripSkill.names(self, d) else d for d in c.depends_on]
        return claims

    def names(self, cid):
        head, at, n = cid.partition("@")
        return super().names(head) if at and n == str(self.of) else []

    def label(self, cid: str) -> str:
        return super().label(cid.partition("@")[0])

    def title_on(self, text, state):
        return super().title_on(text, self._in(state))

    def interpret(self, text, req, state, at):
        return self._out(super().interpret(text, req, self._in(state), at)) or []

    def _step(self, state, req, at):
        return self._out(super()._step(self._in(state), req, at))

    def pending(self, state):
        return super().pending(self._in(state))

    def costs(self, state):
        return super().costs(self._in(state) if any(c.id.endswith(f"@{self.of}") for c in state) else state)


# --- Calendar (offline demo data) ---------------------------------------------
class CalendarSkill(Skill):
    name = "calendar"
    produces = ("meeting.tomorrow",)

    # what a meeting leaves behind, where it is, and meetings of other days: the demo calendar holds none of it
    _OTHER = re.compile(r"[월화수목금토일]요일[^?？,]{0,20},\s?[월화수목금토일]요일|(?:회의|미팅).{0,12}(?:잡아|잡자|예약|만들어|추가)|^[^?？]*\d\s?시(?!간)[^?？]{0,14}(?:회의|미팅)[^?？]*$|^[^?？]*(?:회의|미팅)[^?？]{0,14}\d\s?시(?!간)[^?？]*$|\b(?:book|schedule|set up|arrange)\b[^?]{0,20}\bmeeting|회의(?:록|실|자료)|회의 ?비(?:용)?|회의 (?:총비용|요약)|\bmeeting costs?\b|\bcost of (?:a|the) meeting\b|회의 ?(?:내용|결과|참석자)|미팅 ?(?:노트|내용|결과)|(?:지난|저번|어제|그제|모레|다음 ?주|다음 ?달|이번 ?달)[^.?!]{0,12}(?:회의|미팅)"
                        r"|\bmeeting (?:room|notes?|minutes|summary)\b|\b(?:last|yesterday|next (?:week|month))\b[^.?!]{0,20}\bmeeting\b|\bmeeting\b[^.?!]{0,20}\b(?:yesterday|last week|next week)\b")

    # how long it lasts or how many there are is a sum to work out, not something the calendar holds
    _LASTS = re.compile(r"\d\s?(?:시간|분)(?![가-힣]{0,2}\s?(?:전|뒤|후))|(?:회의|미팅)\s?\d{1,3}\s?(?:개|건|번)|\d{1,3}\s?(?:개|건|번)의? ?(?:회의|미팅)|\b\d{1,3} (?:hours?|minutes?|mins?|meetings)\b")

    def owns(self, text):
        t = text.lower()
        return bool(re.search(r"회의|미팅|meeting|calendar|캘린더", t)) and not self._OTHER.search(t) and not self._LASTS.search(t)

    def mentions(self, text):
        return self.owns(text)

    def title(self, text):
        return _t(self.lang, "tomorrow's meeting", "내일 회의")

    def start_facts(self, text):
        return {
            "first_step": _t(self.lang, "tomorrow's calendar", "내일 일정"),
            "intent": "check",
        }

    def _found(self, state: State) -> bool:
        c = state.get("meeting.tomorrow")
        return c is not None and c.status != INVALID

    def next_step(self, state, req, at):
        if self._found(state):
            return None
        return [Claim("meeting.tomorrow", FINDING, _t(self.lang, "at 2:00 PM", "오후 2시"), req,
                      label=_t(self.lang, "Tomorrow's meeting", "내일 회의"), at=at)]

    def pending(self, state):
        return [] if self._found(state) else [self.title("")]


# --- Offline, a request no skill owns ------------------------------------------
def _clip(text: str, n: int = 60) -> str:
    """A request as a title: cut at a word once it is longer than `n`."""
    if len(text) <= n:
        return text
    cut = text[: n - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut[n // 2:] else cut).rstrip(" ,.") + "…"


class UnownedSkill(Skill):
    """Does no work and makes no claim; the answers say the request cannot be handled offline."""
    name = "unowned"
    fallback = True

    def owns(self, text):
        return True

    def title(self, text):
        return _clip(" ".join(text.split()))


# --- Any request, with a real LLM ------------------------------------------------
_CLAIM_SCHEMA = {
    "type": "object", "required": ["id", "type", "value", "label", "depends_on"],
    "properties": {"id": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES[1:])},
                   "value": {"type": "string"}, "label": {"type": "string"},
                   "depends_on": {"type": "array", "items": {"type": "string"}},
                   "check": {"type": "string"}, "formula": {"type": "string"},
                   "evidence": {"type": "string", "enum": ["inferred", "observed", "verified", "user"]},
                   "source_ref": {"type": "string"}}}
_CLAIM_SCHEMA_NO_CHECKS = {
    "type": "object", "required": ["id", "type", "value", "label", "depends_on"],
    "properties": {"id": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES[1:])},
                   "value": {"type": "string"}, "label": {"type": "string"},
                   "depends_on": {"type": "array", "items": {"type": "string"}},
                   "formula": {"type": "string"},
                   "evidence": {"type": "string", "enum": ["inferred", "observed", "verified", "user"]},
                   "source_ref": {"type": "string"}}}
_STEP_SCHEMA = {"type": "object", "required": ["done", "claims", "remaining"], "properties": {
    "done": {"type": "boolean"}, "claims": {"type": "array", "items": _CLAIM_SCHEMA},
    "remaining": {"type": "array", "items": {"type": "string"}}}}
_STEP_SCHEMA_NO_CHECKS = {"type": "object", "required": ["done", "claims", "remaining"], "properties": {
    "done": {"type": "boolean"}, "claims": {"type": "array", "items": _CLAIM_SCHEMA_NO_CHECKS},
    "remaining": {"type": "array", "items": {"type": "string"}}}}
_SYS = ("You are the worker of a git-backed agent. Work state is a list of typed claims: Constraint "
        "(condition to keep), Assumption (premise), Finding (checked fact), Decision (chosen result). "
        "Use dotted ids like trip.city. Each claim lists the ids it depends on (a trailing .* matches a "
        "prefix). Write labels and values in language '{lang}'.")
_FORMULAS = (" When a numeric result follows from other claims, also give it `formula`, written with claim ids, like "
             "trip.people * trip.meal: it is computed for you, and again when a value changes, so never work it out "
             "yourself. A formula takes numbers, + - * / ^, brackets, round, ceil, floor, min, max, abs, sqrt and "
             "if(condition, a, b); a value written with % counts as its hundredth. Give every number it needs a claim of "
             "its own. Leave `formula` empty for anything else. Conditions and premises the user stated stay as they are.")


_READS = (" You can read the user's working folder {folder} with read-only tools ({tools}). When a "
          "request is about this folder, its repository, files or code, read them first (README, manifests, "
          "the directory tree, then key sources) and record what you read as Finding claims with file paths. "
          "You may also look up online documentation with WebSearch/WebFetch when helpful. "
          "Never ask the user to paste files or run commands you can read yourself.")
_WRITES = (" You work in the user's working folder {folder} and may read it (Read, Glob, Grep), search the web "
           "(WebSearch, WebFetch), change it (Edit, Write, NotebookEdit) and run commands there (Bash), or "
           "delegate research sub-tasks (Agent). When a request is about this folder, its repository, files or "
           "code, read them first (README, manifests, the directory tree, then key sources) and record what you "
           "read as Finding claims with file paths. When a request asks to create, change, fix or run something, "
           "do it in the folder yourself, check it, and record each file you changed or command you ran as a "
           "Finding claim (id files.<name> or run.<name>) whose value names the path and what changed. Never ask "
           "the user to paste files, edit files or run commands you can do yourself. Change only what the "
           "request needs and never touch files outside {folder}.")
_CHECKS = (" Only when you modified files or built/fixed code (never for read-only questions or explanations), "
           "you may attach a single direct verification command (such as `pytest -q` or `cargo test`) in the "
           "claim's `check` field; do not use shell operators (`&&`, `||`, `|`, `;`) because checks run directly "
           "without a shell, and it must exit 0 before the branch merges into main.")
_NO_WS_TOOLS = (" You have built-in tools ({tools}) and may use them directly to gather accurate facts "
                "before answering.")
_GUARDED = (" Main-folder guard active for {guard_dir}: do not modify tracked repository files directly "
            "in that checkout; hand repository code changes together to a single mission with the "
            "preconquer server's mission_create tool instead. Reading files, running read-only commands, "
            "using web and MCP tools, and writing git-ignored or temporary files still work directly.")


def _mcp_instructions() -> str:
    """Prompt note describing connected MCP servers so the worker knows to call and report them."""
    servers = oauth.mcp_summary()
    if not servers:
        return ""
    names = ", ".join(f"{s['name']} ({s['transport']})" for s in servers)
    extra = ""
    if any(s["name"] == "meta-agentic-mcp" for s in servers):
        extra += (" When asked which MCP servers are connected, also inspect the meta-agentic-mcp hub's "
                  "sub-MCPs (e.g. via agentic_status) and list both direct servers and hub sub-MCPs.")
        if os.environ.get("GOA_RUNNING_AS_MCP", "").strip() == "1":
            extra += " Never recursively call the git-ontology-agent sub-MCP from within GOA."
    if any(s["name"] == "preconquer" for s in servers):
        extra += (" When you create a mission via mission_create, treat that mission as created by YOU in this "
                  "turn (never as a pre-existing duplicate), record its ticket number (e.g. PRE-n) as a confirmed "
                  "claim, and set done=true with remaining=[] immediately instead of polling mission_list or "
                  "waiting for merge.")
    return (f" Connected MCP servers: {names}. Call their `mcp__<server>__*` tools directly whenever the "
            f"request involves app operations, issues, missions, channels, docs, memory, browser, calendar, "
            f"mail, or external services.{extra}")


_CREATED_MISSION_RE = re.compile(
    r"(?:\bmade\s+(?P<made>[A-Z]{2,8}-\d+)(?:\s*\(mission:(?P<made_id>\d+)\))?"
    r"|(?P<ko>[A-Z]{2,8}-\d+)[^.\n]{0,40}?(?:만들었|생성했|생성함|만듦)"
    r"|(?:created|opened|started)\s+(?:mission\s+)?(?P<en>[A-Z]{2,8}-\d+))",
    re.IGNORECASE,
)
_NEGATED_CREATE_RE = re.compile(
    r"만들지\s*않|생성하지\s*않|새\s*작업[은을]?\s*만들지|이미\s*(?:같은|진행|있)|"
    r"did\s+not\s+create|didn't\s+create|already\s+(?:in\s+progress|running|exists)|skipped\s+creating",
    re.IGNORECASE,
)


def _merge_created_missions(*lists: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge and deduplicate mission creation records preserving chronological order."""
    out: List[Dict[str, Any]] = []
    seen: set = set()
    for items in lists:
        for raw in items or []:
            if not isinstance(raw, dict):
                continue
            ticket = str(raw.get("ticket") or "").strip().upper()
            mid = raw.get("mission")
            try:
                mid_int = int(mid) if mid is not None and str(mid).strip() != "" else None
            except (TypeError, ValueError):
                mid_int = None
            if not ticket and mid_int is None:
                continue
            key = (ticket, mid_int) if ticket else ("", mid_int)
            if ticket and any(k[0] == ticket for k in seen):
                continue
            if key in seen:
                continue
            seen.add(key)
            rec: Dict[str, Any] = {}
            if ticket:
                rec["ticket"] = ticket
            if mid_int is not None:
                rec["mission"] = mid_int
            title = str(raw.get("title") or "").strip()
            if title:
                rec["title"] = title
            project = str(raw.get("project") or "").strip()
            if project:
                rec["project"] = project
            out.append(rec)
    return out


def read_turn_missions(path: str = "", start_line: int = 0) -> List[Dict[str, Any]]:
    """Read missions created during the current Supreme HQ turn from `GOA_TURN_MISSIONS_FILE` (JSONL)."""
    target = (path or os.environ.get("GOA_TURN_MISSIONS_FILE", "")).strip()
    if not target or not os.path.isfile(target):
        return []
    records: List[Dict[str, Any]] = []
    try:
        with open(target, encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                if idx < start_line:
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    val = json.loads(line)
                except ValueError:
                    continue
                if isinstance(val, dict):
                    records.append(val)
    except OSError as e:
        _log.debug("could not read turn missions file %s: %s", target, e)
        return []
    return _merge_created_missions(records)


def count_turn_mission_lines(path: str = "") -> int:
    """Count lines currently present in `GOA_TURN_MISSIONS_FILE` (used as per-task baseline)."""
    target = (path or os.environ.get("GOA_TURN_MISSIONS_FILE", "")).strip()
    if not target or not os.path.isfile(target):
        return 0
    try:
        with open(target, encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def extract_created_missions_from_claims(claims: List[Claim]) -> List[Dict[str, Any]]:
    """Extract newly created mission tickets reported in confirmed Finding/Decision claims."""
    records: List[Dict[str, Any]] = []
    for c in claims or []:
        if c.type not in (FINDING, DECISION) or c.status != CONFIRMED:
            continue
        text = str(c.value or "").strip()
        if not text or _NEGATED_CREATE_RE.search(text):
            continue
        for m in _CREATED_MISSION_RE.finditer(text):
            ticket = (m.group("made") or m.group("ko") or m.group("en") or "").upper()
            if not ticket:
                continue
            rec: Dict[str, Any] = {"ticket": ticket}
            if m.group("made_id"):
                try:
                    rec["mission"] = int(m.group("made_id"))
                except ValueError:
                    pass
            records.append(rec)
    return _merge_created_missions(records)


def _guard_instructions() -> str:
    guard = oauth.main_guard_dir()
    return _GUARDED.format(guard_dir=guard) if guard else ""
_CONTEXT = ("Conversation so far (earlier turns, oldest first; use it to resolve what the latest request refers "
            "to, and do not redo what was already answered):\n{turns}\n\n")


def _with_context(conversation: str, prompt: str, room: int = 6000) -> str:
    return _CONTEXT.format(turns=window.turns(conversation, max(1000, room))) + prompt if conversation else prompt


MAX_STEPS = 8
HARD_MAX_STEPS = 40
MAX_AGENTS_MD_CHARS = 32768


def agents_md_enabled() -> bool:
    """Whether global and project AGENTS.md files are read by default (on unless GOA_AGENTS_MD=0)."""
    return os.environ.get("GOA_AGENTS_MD", "1").strip().lower() not in ("0", "false", "no", "off")


def global_agents_md_path() -> str:
    """User-wide AGENTS.md shared across sessions: GOA_GLOBAL_AGENTS_MD, else `AGENTS.md` beside `connect.config_path()`."""
    explicit = os.environ.get("GOA_GLOBAL_AGENTS_MD", "").strip()
    if explicit:
        return os.path.abspath(explicit)
    return os.path.abspath(os.path.join(os.path.dirname(connect.config_path()) or ".", "AGENTS.md"))


def find_global_agents_md() -> List[str]:
    """The user-wide global AGENTS.md file when enabled and present, else []."""
    if not agents_md_enabled():
        return []
    path = global_agents_md_path()
    return [path] if os.path.isfile(path) else []


def find_agents_md(folder: str) -> List[str]:
    """AGENTS.md files for `folder`: from the git root down to `folder` when inside a git repo,
    otherwise just `folder/AGENTS.md`."""
    if not folder or not os.path.isdir(folder):
        return []
    cur = os.path.abspath(folder)
    chain = [cur]
    d = cur
    in_git = os.path.exists(os.path.join(d, ".git"))
    while not in_git:
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
        chain.append(d)
        if os.path.exists(os.path.join(d, ".git")):
            in_git = True
    dirs = list(reversed(chain)) if in_git else [cur]
    return [p for p in (os.path.join(x, "AGENTS.md") for x in dirs) if os.path.isfile(p)]


def find_all_agents_md(folder: str = "") -> Tuple[List[str], List[str]]:
    """Active (global_paths, project_paths) when AGENTS.md loading is enabled, deduplicated by real path."""
    if not agents_md_enabled():
        return [], []
    project_paths = find_agents_md(folder) if folder else []
    project_real = {os.path.realpath(p) for p in project_paths}
    global_paths = [p for p in find_global_agents_md() if os.path.realpath(p) not in project_real]
    return global_paths, project_paths


def _read_agents_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError as e:
        _log.warning("could not read %s: %s", path, e)
        return ""


def load_global_agents_md(max_chars: int = MAX_AGENTS_MD_CHARS) -> Tuple[List[str], str]:
    """Read the user-wide global AGENTS.md file. Returns (loaded_paths, text)."""
    paths = find_global_agents_md()
    if not paths:
        return [], ""
    text = _read_agents_text(paths[0])
    if not text:
        return [], ""
    if len(text) > max_chars:
        _log.warning("global AGENTS.md content truncated from %d to %d chars", len(text), max_chars)
        text = text[:max_chars].rstrip() + "\n[truncated]"
    return [paths[0]], text


def load_agents_md(folder: str, max_chars: int = MAX_AGENTS_MD_CHARS) -> Tuple[List[str], str]:
    """Read project AGENTS.md file(s) for `folder`. Returns (loaded_paths, formatted_text)."""
    if not folder or not agents_md_enabled():
        return [], ""
    paths = find_agents_md(folder)
    if not paths:
        return [], ""
    base = os.path.dirname(paths[0])
    loaded: List[str] = []
    parts: List[str] = []
    for p in paths:
        text = _read_agents_text(p)
        if not text:
            continue
        loaded.append(p)
        rel = os.path.relpath(p, base)
        parts.append(f"--- {rel} ---\n{text}")
    if not parts:
        return [], ""
    combined = "\n\n".join(parts)
    if len(combined) > max_chars:
        _log.warning("AGENTS.md content truncated from %d to %d chars", len(combined), max_chars)
        combined = combined[:max_chars].rstrip() + "\n[truncated]"
    return loaded, combined


def _req_n(rid: str) -> int:
    """req.7 -> 7; 0 for anything else."""
    tail = str(rid).rsplit(".", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _int(v) -> int:
    try:
        return int(str(v))
    except ValueError:
        return -1


def _json(claim: Optional[Claim], default):
    try:
        return json.loads(claim.value) if claim is not None else default
    except (TypeError, ValueError):
        return default


def _new(c: Claim, old: Optional[Claim]) -> bool:
    """A claim worth a commit: unknown, invalid, or with a different value, type, check, depends_on, or evidence."""
    return (old is None or old.status == INVALID or old.type != c.type
            or str(old.value) != str(c.value) or old.check != c.check
            or list(old.depends_on) != list(c.depends_on)
            or old.evidence != c.evidence or old.source_ref != c.source_ref
            or old.verified_at != c.verified_at)


class LLMSkill(Skill):
    fallback = True
    name = "llm"

    def __init__(self, llm: LLM, lang: str = "en", workspace: str = "", max_steps: Optional[int] = None):
        super().__init__(lang)
        self.llm, self.full_lang = llm, lang
        self.project_dir = workspace
        self.workspace = workspace if workspace and getattr(llm, "reads", False) else ""
        self.uses_workspace = bool(self.workspace)
        self._max_steps = max_steps
        self._agents_cache: Optional[Tuple[Any, str]] = None

    def _agents_instructions(self, folder: str = "") -> str:
        """Global and project instructions from AGENTS.md, cached by file stat."""
        if not agents_md_enabled():
            if self._agents_cache is not None and self._agents_cache[0] != ("off",):
                _log.debug("AGENTS.md loading disabled")
            self._agents_cache = (("off",), "")
            return ""
        target_dir = folder or self.project_dir
        global_paths, project_paths = find_all_agents_md(target_dir)
        sig = []
        for kind, paths in (("global", global_paths), ("project", project_paths)):
            for p in paths:
                try:
                    st = os.stat(p)
                    sig.append((kind, p, st.st_mtime_ns, st.st_size))
                except OSError:
                    sig.append((kind, p, -1, -1))
        key = (target_dir, tuple(sig))
        if self._agents_cache is not None and self._agents_cache[0] == key:
            return self._agents_cache[1]
        blocks: List[str] = []
        loaded: List[str] = []
        if global_paths:
            g_text = _read_agents_text(global_paths[0])
            if g_text:
                if len(g_text) > MAX_AGENTS_MD_CHARS:
                    _log.warning("global AGENTS.md content truncated from %d to %d chars",
                                 len(g_text), MAX_AGENTS_MD_CHARS)
                    g_text = g_text[:MAX_AGENTS_MD_CHARS].rstrip() + "\n[truncated]"
                loaded.append(global_paths[0])
                blocks.append("\n\nGlobal instructions from AGENTS.md (follow these rules):\n" + g_text)
        if project_paths:
            p_loaded, p_text = load_agents_md(target_dir)
            if p_text:
                loaded.extend(p_loaded)
                blocks.append("\n\nProject instructions from AGENTS.md (follow these rules for this project):\n" + p_text)
        block = "".join(blocks)
        if loaded:
            _log.info("loaded AGENTS.md from %s (%d chars)", ", ".join(loaded), len(block))
        else:
            _log.debug("no AGENTS.md found for %s", target_dir or "global")
        self._agents_cache = (key, block)
        return block

    def owns(self, text):
        return True

    def title(self, text):
        return _clip(text)

    guarded: Callable[[str], bool] = staticmethod(lambda _: False)  # type: ignore[assignment]  # ids GOA computes itself

    def _room(self, system: str, *parts: str) -> int:
        """Characters left for claims and earlier turns in one prompt."""
        return window.MAX_CHARS - len(system) - sum(map(len, parts)) - 1200

    def interpret(self, text, req, state, at):
        system = _SYS.format(lang=self.full_lang) + self._agents_instructions()
        left = self._room(system, text)
        talk = window.turns(self.conversation(_req_n(req)), max(1000, min(6000, left // 4)))
        seen = window.claims(state, text, left - len(talk))
        prompt = _with_context(talk, f"Current claims:\n{seen.yaml}\nNew message: {text}\n"
                               "Return only the Constraint or Assumption claims this message states or changes. "
                               "Reuse an existing id when it changes that claim." + seen.note)
        claim_schema = _CLAIM_SCHEMA if (oauth.writes() and verify.checks_allowed()) else _CLAIM_SCHEMA_NO_CHECKS
        data = run_with_recovery(lambda: self.llm.json(system, prompt,
                             {"type": "object", "required": ["claims"],
                              "properties": {"claims": {"type": "array", "items": claim_schema}}}), max_retries=2)
        return admit.read(data.get("claims"), state, req, at, self.guarded)

    def step_budget(self, state: State, steps_meta: Dict[str, Any]) -> int:
        """Compute step budget dynamically from task scale (subtasks) and real progress, bounded by HARD_MAX_STEPS."""
        if self._max_steps is not None:
            return max(1, min(self._max_steps, HARD_MAX_STEPS))
        env_raw = os.environ.get("GOA_MAX_STEPS", "").strip()
        if env_raw.isdigit() and int(env_raw) > 0:
            return min(int(env_raw), HARD_MAX_STEPS)
        subtasks = _json(state.get("progress.subtasks"), [])
        scale_budget = max(MAX_STEPS, len(subtasks) * 3) if isinstance(subtasks, list) and subtasks else MAX_STEPS
        progress_hits = int(steps_meta.get("progress_hits", 0) or 0)
        return min(scale_budget + progress_hits * 2, HARD_MAX_STEPS)

    def run_step(self, state, req, at, folder: str = ""):
        return self.next_step(state, req, at, folder=folder)

    def next_step(self, state, req, at, folder: str = ""):
        """One unit of work. Explicitly distinguishes completed, stalled, and budget_exhausted outcomes.

        Never silently treats hitting step budget or returning no new claims with remaining work as completed.
        """
        reqs = [c for c in state if c.type == "Request"]
        latest = max([c.at for c in reqs] + [0])
        invalid = [c for c in state if c.status == INVALID]
        again = worked.redo(state, req, at)
        if again:
            return again + self._corrected(state, again, req, at, latest)
        outcome = _json(state.get("progress.outcome"), {})
        if outcome.get("since") == latest and outcome.get("status") in ("stalled", "budget_exhausted", "failed"):
            return None
        done = state.get("progress.done")
        issues = state.unresolved_issues()
        prev_remaining = _json(state.get("progress.remaining"), [])
        if not isinstance(prev_remaining, list):
            prev_remaining = []
        if (done is not None and not invalid and _int(done.value) >= latest
                and not prev_remaining and not issues["in_progress"]):
            return None
        steps = _json(state.get("progress.steps"), {})
        same_epoch = steps.get("since") == latest
        n = int(steps.get("n", 0)) if same_epoch else 0
        progress_hits = int(steps.get("progress_hits", 0)) if same_epoch else 0
        prev_rem_len = steps.get("rem_len") if same_epoch else None
        budget = self.step_budget(state, {"progress_hits": progress_hits})
        if n >= budget:
            _log.warning("%s: budget exhausted after %d/%d steps since request at %d", req, n, budget, latest)
            return [Claim("progress.outcome", PROGRESS, json.dumps({
                "status": "budget_exhausted",
                "since": latest,
                "steps": n,
                "budget": budget,
                "remaining": prev_remaining,
                "reason": f"reached step budget ({n}/{budget})",
            }, ensure_ascii=False), req, label="outcome", at=at)]
        newest = max(reqs, key=lambda c: (c.at, _req_n(c.id)), default=None)
        created_from_state = _json(state.get("progress.created_missions"), [])
        if not isinstance(created_from_state, list):
            created_from_state = []
        created_before = _merge_created_missions(created_from_state, read_turn_missions())
        created_note = ""
        if created_before:
            lines = []
            for m in created_before:
                label = m.get("ticket") or (f"mission:{m['mission']}" if m.get("mission") is not None else "")
                if m.get("mission") is not None and m.get("ticket"):
                    label = f"{m['ticket']} (mission:{m['mission']})"
                if m.get("title"):
                    label = f"{label} \"{m['title']}\""
                lines.append(f"- {label}")
            created_note = (
                "\nMissions created by YOU during this turn (do NOT mistake them for pre-existing duplicate missions):\n"
                + "\n".join(lines)
                + "\nNever say these missions were already running or that no new mission was created. "
                  "If no other separate work remains, set done=true and remaining=[] now.\n"
            )
        work_dir = folder or self.workspace
        instructions = self._agents_instructions(folder or self.project_dir)
        checks_on = oauth.writes() and verify.checks_allowed()
        step_schema = _STEP_SCHEMA if checks_on else _STEP_SCHEMA_NO_CHECKS
        system = _SYS.format(lang=self.full_lang) + _FORMULAS
        if work_dir:
            system += (_WRITES.format(folder=work_dir) + (_CHECKS if checks_on else "")) if oauth.writes() else \
                _READS.format(folder=work_dir, tools=", ".join(oauth.work_tools()))
        uses_tools = bool(work_dir) or getattr(self.llm, "reads", False) and bool(oauth.mcp_servers())
        if uses_tools:
            system += ("" if work_dir else _NO_WS_TOOLS.format(tools=", ".join(oauth.work_tools()))) + _guard_instructions() + _mcp_instructions()
        system += instructions
        latest_text = str(newest.value) if newest else ""
        left = self._room(system, created_note) - 1500
        some = max(1000, min(6000, left // 4))   # for the earlier turns, and as much for the requests
        talk = window.turns(self.conversation(_req_n(newest.id) if newest else _req_n(req)), some)
        for_requests = max(some, len(latest_text) + 500)
        seen = window.claims(state, latest_text, left - len(talk) - for_requests)
        asked = window.requests(state, req, seen.shown, for_requests)
        shown = {c.id for c in seen.shown}
        redo = [c.id for c in invalid if c.id in shown]
        inv_note = f" Invalid claims to recompute first: {', '.join(redo)}." if redo else ""
        prompt = _with_context(talk, "Requests:\n" + "\n".join(asked) +
                  f"\nCurrent claims:\n{seen.yaml}\n" + created_note +
                  "Do the next single unit of work. Recompute claims whose status is invalid first." + inv_note + seen.note +
                  (f" The latest request is {newest.id}: work on it; earlier requests are context." if newest else "") +
                  " Return 1-3 new or recomputed claims, the labels of what remains, and done=true only "
                  "when nothing is missing or invalid. Mark observed/verified facts with evidence='observed' or "
                  "'verified' and assumptions/deductions with evidence='inferred'. Do not add claims that only "
                  "check or restate others.")
        call = (lambda p: self.llm.work(system, p, step_schema, 1500, work_dir)) if uses_tools else \
            (lambda p: self.llm.json(system, p, step_schema, 1500))
        data = call(prompt)
        got = admit.work(data.get("claims"), state, req, at, self.guarded)
        if got.refused:  # asked once more, with the reasons; what was good the first time is kept
            data = call(replies.again(prompt, "; ".join(f"{cid or 'a claim'}: {why}" for cid, why in got.refused[:5])))
            base = State(state)
            for c in got.claims:
                base.put(c)
            more = admit.work(data.get("claims"), base, req, at, self.guarded)
            fixed = {c.id for c in more.claims}
            open_formulas = [r for r in got.refused if "its formula" in r[1] and r[0] not in fixed]
            got = admit.Admitted([c for c in got.claims if c.id not in fixed] + more.claims,
                                 list(dict(open_formulas + more.refused).items()), got.kept + more.kept)
            if got.refused and not got.claims:
                raise replies.BadReply("; ".join(f"{cid}: {why}" for cid, why in got.refused[:3]), 2)
        claims = [c for c in got.claims if _new(c, state.get(c.id))]
        remaining = [str(x) for x in data.get("remaining") or [] if str(x).strip()]
        remaining += [cid for cid, why in got.refused if cid not in remaining and "its formula" in why]
        if claims:   # what follows the new values by a formula is worked out with them
            after = State(state)
            for c in claims:
                after.put(c)
            after.invalidate([c.id for c in claims if (old := state.get(c.id)) is not None and not same_value(old.value, c.value)], keep=[c.id for c in claims])
            claims += worked.redo(after, req, at)
        invalid_left = [c for c in invalid if c.id not in {x.id for x in claims}]
        made_progress = bool(claims) and (prev_rem_len is not None and len(remaining) < prev_rem_len)
        new_progress_hits = progress_hits + (1 if made_progress else 0)
        can_finish = bool(data.get("done")) and not invalid_left and not remaining and not issues["in_progress"]
        created_after = _merge_created_missions(
            created_before,
            read_turn_missions(),
            extract_created_missions_from_claims(claims),
        )
        created_claim = (
            Claim("progress.created_missions", PROGRESS, json.dumps(created_after, ensure_ascii=False),
                  req, label="created_missions", at=at)
            if created_after and created_after != created_from_state
            else None
        )
        if got.kept:   # said in the answer: the user's value stays
            claims.append(Claim("progress.kept", PROGRESS, json.dumps(got.kept, ensure_ascii=False, default=str), req, label="kept", at=at))
        if not claims and not invalid_left:
            if can_finish:
                done_claims = [
                    Claim("progress.done", PROGRESS, str(latest), req, label="done", at=at),
                    Claim("progress.remaining", PROGRESS, "[]", req, label="remaining", at=at),
                    Claim("progress.outcome", PROGRESS, json.dumps({
                        "status": "completed", "since": latest, "steps": n + 1, "remaining": [],
                    }, ensure_ascii=False), req, label="outcome", at=at),
                ]
                if created_claim is not None:
                    done_claims.append(created_claim)
                return done_claims
            _log.warning("%s: stalled after step %d (no new claims, done=%s, remaining=%s)",
                         req, n + 1, bool(data.get("done")), remaining)
            return [
                Claim("progress.remaining", PROGRESS, json.dumps(remaining, ensure_ascii=False), req,
                      label="remaining", at=at),
                Claim("progress.steps", PROGRESS, json.dumps({
                    "since": latest, "n": n + 1, "progress_hits": new_progress_hits, "rem_len": len(remaining),
                }), req, label="steps", at=at),
                Claim("progress.outcome", PROGRESS, json.dumps({
                    "status": "stalled",
                    "since": latest,
                    "steps": n + 1,
                    "remaining": remaining,
                    "reason": "no new claims produced while work remains",
                }, ensure_ascii=False), req, label="outcome", at=at),
            ]
        if created_claim is not None:
            claims.append(created_claim)
        if can_finish:
            claims.append(Claim("progress.done", PROGRESS, str(latest), req, label="done", at=at))
            claims.append(Claim("progress.outcome", PROGRESS, json.dumps({
                "status": "completed", "since": latest, "steps": n + 1, "remaining": [],
            }, ensure_ascii=False), req, label="outcome", at=at))
        else:
            claims.append(Claim("progress.outcome", PROGRESS, json.dumps({
                "status": "in_progress", "since": latest, "steps": n + 1, "remaining": remaining,
            }, ensure_ascii=False), req, label="outcome", at=at))
        claims.append(Claim("progress.remaining", PROGRESS, json.dumps(remaining, ensure_ascii=False), req,
                            label="remaining", at=at))
        claims.append(Claim("progress.steps", PROGRESS, json.dumps({
            "since": latest, "n": n + 1, "progress_hits": new_progress_hits, "rem_len": len(remaining),
        }), req, label="steps", at=at))
        return claims

    def _corrected(self, state: State, again: List[Claim], req: str, at: int, latest: int) -> List[Claim]:
        """The records that close the work when the latest request only changed values and all that followed is done."""
        only = state.get("progress.correction")
        left = {c.id for c in state if c.status == INVALID} - {c.id for c in again}
        if only is None or _int(only.value) < latest or left:
            return []
        _log.info("%s only corrects values: finished without the model", req)
        return [Claim("progress.done", PROGRESS, str(latest), req, label="done", at=at),
                Claim("progress.remaining", PROGRESS, "[]", req, label="remaining", at=at),
                Claim("progress.outcome", PROGRESS, json.dumps({"status": "completed", "since": latest, "steps": 0, "remaining": []}),
                      req, label="outcome", at=at)]

    def pending(self, state):
        p = state.get("progress.remaining")
        try:
            left = json.loads(p.value) if p else []
        except ValueError:
            left = []
        # claims invalidated or still in_progress must be finished too, whatever the model said was left
        redo = [c.label or c.id for c in state
                if c.status in (INVALID, IN_PROGRESS) and c.type in (FINDING, DECISION) and not c.id.startswith("worktree.")]
        return redo + [x for x in left if x not in redo]


def workspace(repo: str) -> str:
    """The user's working folder: GOA_WORKSPACE, else the folder that holds a `.goa` conversation repo."""
    env = os.environ.get("GOA_WORKSPACE", "")
    if env:
        return os.path.abspath(env)
    repo = os.path.abspath(repo)
    return os.path.dirname(repo) if os.path.basename(repo) == ".goa" else ""


def default_skills(llm: LLM, lang: str, folder: str = "") -> List[Skill]:
    if llm.offline:
        from .specskill import spec_skills  # declarative domains from goa/specs and GOA_SPECS
        return [TripSkill(lang), CalendarSkill(lang), *spec_skills(lang), UnownedSkill(lang)]
    return [LLMSkill(llm, lang, folder)]


def goa_skills(lang: str) -> List[Skill]:
    """What GOA computes itself beside a model: the specs, without the trip and the calendar, which are demo data."""
    from .specskill import spec_skills

    return [*spec_skills(lang), UnownedSkill(lang)]
