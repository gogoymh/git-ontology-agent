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
from .llm import LLM
from .ontology import (ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, PROGRESS,
                       TYPES, Claim, State)

_log = log.get("skills")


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

    def __init__(self, lang: str = "en"):
        self.lang = i18n.template_lang(lang)
        # the earlier turns of this conversation before request n, as text: the agent sets it (multi-turn context)
        self.conversation: Callable[[int], str] = lambda n: ""

    def owns(self, text: str) -> bool:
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
_NEG = r"(?:(\S+?)\s*(?:말고|아니라|아니고))|(?:\bnot\s+(\w+))|(?:instead of\s+(\w+))"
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


class TripSkill(Skill):
    name = "trip"
    PIPELINE = produces = ("plan.train", "hotel.candidates", "plan.hotel", "plan.total")

    def owns(self, text):
        t = text.lower()
        if self._city(t) is None and not re.search(_TRIP, t):
            return False
        # a question about anything else ("is the trip refundable?", "how far is Busan from Seoul?"), or a request
        # to be told it ("tell me the weather in Daegu"), is not this skill's work, city or not: planning the
        # trip once more would not answer it
        asks = _asks(t)
        if asks:
            _log.debug("trip: asks for something the plan does not answer, not owned: %s", text)
        return not asks

    def title(self, text):
        city = self._city(text.lower()) or "busan"
        return _t(self.lang, f"{CITIES[city]['en']} trip plan", f"{CITIES[city]['ko']} 출장 일정")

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
        negated = {g.lower() for m in re.finditer(_NEG, t) for g in m.groups() if g}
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

    def label(self, cid: str) -> str:
        en = {"trip.city": "trip city", "constraint.budget": "budget", "plan.train": "KTX",
              "hotel.candidates": "hotel candidates", "plan.hotel": "hotel", "plan.total": "total"}
        ko = {"trip.city": "출장지", "constraint.budget": "예산", "plan.train": "KTX",
              "hotel.candidates": "숙소 후보", "plan.hotel": "숙소", "plan.total": "합계"}
        return (ko if self.lang == "ko" else en).get(cid, cid)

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

    def _hotels(self, state: State):
        city, budget = self._city_of(state), self._budget(state)
        hotels = sorted(city["hotels"], key=lambda h: -h[2])
        if budget:
            room = budget - city["train"] - city["extras"]
            hotels = [h for h in hotels if h[1] <= room]
        return hotels[:3]

    def _hotel_name(self, letter: str) -> str:
        return _t(self.lang, f"Hotel {letter}", f"숙소 {letter}")

    def next_step(self, state, req, at):
        todo = [cid for cid in self.PIPELINE if state.get(cid) is None or state.get(cid).status == INVALID]
        if not todo:
            return None
        cid, city, lang = todo[0], self._city_of(state), self.lang
        mk = lambda typ, value, deps: Claim(cid, typ, value, req, CONFIRMED, deps, self.label(cid), at)  # noqa: E731
        if cid == "plan.train":
            frm, to = _t(lang, "Seoul", "서울"), city["station"][1 if lang == "ko" else 0]
            claim = mk(DECISION, _t(lang, f"Tue {city['depart']} KTX ({frm}→{to})",
                                    f"화 {city['depart']} KTX({frm}→{to})"), ["trip.city"])
        elif cid == "hotel.candidates":
            names = [self._hotel_name(h[0]) for h in self._hotels(state)]
            claim = mk(FINDING, ", ".join(names) or _t(lang, "none within budget", "예산 안 숙소 없음"),
                       ["trip.city", "constraint.*"])
        elif cid == "plan.hotel":
            hotels = self._hotels(state)
            if hotels:
                h = hotels[0]
                v = _t(lang, f"{self._hotel_name(h[0])} (2 nights, {i18n.money(h[1], lang)})",
                       f"{self._hotel_name(h[0])}(2박 {i18n.money(h[1], lang)})")
            else:
                v = _t(lang, "no hotel fits", "맞는 숙소 없음")
            claim = mk(DECISION, v, ["hotel.candidates", "constraint.*"])
        else:
            hotels = self._hotels(state)
            total = city["train"] + city["extras"] + (hotels[0][1] if hotels else 0)
            budget = self._budget(state)
            v = _t(lang, "total ", "합계 ") + i18n.money(total, lang)
            if budget:
                ok = total <= budget
                v += _t(lang, f" ({'within' if ok else 'over'} the {i18n.money(budget, lang)} budget)",
                        f"(예산 {i18n.money(budget, lang)} {'안' if ok else '초과'})")
            claim = mk(DECISION, v, ["plan.train", "plan.hotel", "constraint.*"])
        _log.info("trip step %s -> %s", cid, claim.value)
        return [claim]

    def pending(self, state):
        return [self.label(c) for c in self.PIPELINE
                if state.get(c) is None or state.get(c).status == INVALID]


# --- Calendar (offline demo data) ---------------------------------------------
class CalendarSkill(Skill):
    name = "calendar"
    produces = ("meeting.tomorrow",)

    def owns(self, text):
        return bool(re.search(r"회의|미팅|meeting|calendar|캘린더", text.lower()))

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
                   "check": {"type": "string"},
                   "evidence": {"type": "string", "enum": ["inferred", "observed", "verified", "user"]},
                   "source_ref": {"type": "string"}}}
_CLAIM_SCHEMA_NO_CHECKS = {
    "type": "object", "required": ["id", "type", "value", "label", "depends_on"],
    "properties": {"id": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES[1:])},
                   "value": {"type": "string"}, "label": {"type": "string"},
                   "depends_on": {"type": "array", "items": {"type": "string"}},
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


def _with_context(conversation: str, prompt: str) -> str:
    return _CONTEXT.format(turns=conversation) + prompt if conversation else prompt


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

    def _claims(self, raw, req, at) -> List[Claim]:
        out = []
        for c in raw or []:
            if c.get("type") not in TYPES[1:]:
                continue
            ev = str(c.get("evidence") or "").strip().lower()
            if ev not in ("", "inferred", "observed", "verified", "user"):
                ev = ""
            out.append(Claim(str(c["id"]), c["type"], c.get("value"), req, CONFIRMED,
                             list(c.get("depends_on") or []), c.get("label", ""), at,
                             check=str(c.get("check") or "").strip(),
                             evidence=ev,
                             source_ref=str(c.get("source_ref") or "").strip()))
        return out

    def title(self, text):
        return _clip(text)

    def interpret(self, text, req, state, at):
        prompt = _with_context(self.conversation(_req_n(req)),
                               f"Current claims:\n{state.to_yaml()}\nNew message: {text}\n"
                               "Return only the Constraint or Assumption claims this message states or changes. "
                               "Reuse an existing id when it changes that claim.")
        system = _SYS.format(lang=self.full_lang) + self._agents_instructions()
        claim_schema = _CLAIM_SCHEMA if (oauth.writes() and verify.checks_allowed()) else _CLAIM_SCHEMA_NO_CHECKS
        data = self.llm.json(system, prompt,
                             {"type": "object", "required": ["claims"],
                              "properties": {"claims": {"type": "array", "items": claim_schema}}})
        return [c for c in self._claims(data.get("claims"), req, at) if c.type in (CONSTRAINT, ASSUMPTION)]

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
        inv_note = (f" Invalid claims to recompute first: {', '.join(c.id for c in invalid)}." if invalid else "")
        newest = max(reqs, key=lambda c: (c.at, _req_n(c.id)), default=None)
        yaml_state = state.to_yaml()
        if len(yaml_state) > 6000:
            from .runtime import ContextCurator
            curated = ContextCurator().curate(state, active_ids=[c.id for c in invalid], max_chars=6000)
            yaml_state = curated["state"].to_yaml()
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
        prompt = ("Requests:\n" + "\n".join(f"- {c.id}: {c.value}" for c in reqs) +
                  f"\nCurrent claims:\n{yaml_state}\n" + created_note +
                  "Do the next single unit of work. Recompute claims whose status is invalid first." + inv_note +
                  (f" The latest request is {newest.id}: work on it; earlier requests are context." if newest else "") +
                  " Return 1-3 new or recomputed claims, the labels of what remains, and done=true only "
                  "when nothing is missing or invalid. Mark observed/verified facts with evidence='observed' or "
                  "'verified' and assumptions/deductions with evidence='inferred'. Do not add claims that only "
                  "check or restate others.")
        prompt = _with_context(self.conversation(_req_n(newest.id) if newest else _req_n(req)), prompt)
        system = _SYS.format(lang=self.full_lang)
        work_dir = folder or self.workspace
        instructions = self._agents_instructions(folder or self.project_dir)
        mcp_note = _mcp_instructions()
        guard_note = _guard_instructions()
        tools_csv = ", ".join(oauth.work_tools())
        checks_on = oauth.writes() and verify.checks_allowed()
        step_schema = _STEP_SCHEMA if checks_on else _STEP_SCHEMA_NO_CHECKS
        check_note = _CHECKS if checks_on else ""
        if work_dir:
            rules = (_WRITES.format(folder=work_dir) + check_note) if oauth.writes() else _READS.format(folder=work_dir, tools=tools_csv)
            data = self.llm.work(system + rules + guard_note + mcp_note + instructions,
                                 prompt, step_schema, 1500, work_dir)
        elif getattr(self.llm, "reads", False) and oauth.mcp_servers():
            rules = _NO_WS_TOOLS.format(tools=tools_csv)
            data = self.llm.work(system + rules + guard_note + mcp_note + instructions,
                                 prompt, step_schema, 1500, "")
        else:
            data = self.llm.json(system + instructions, prompt, step_schema, 1500)
        claims = [c for c in self._claims(data.get("claims"), req, at) if _new(c, state.get(c.id))]
        remaining = [str(x) for x in data.get("remaining") or [] if str(x).strip()]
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

    def pending(self, state):
        p = state.get("progress.remaining")
        try:
            left = json.loads(p.value) if p else []
        except ValueError:
            left = []
        # claims invalidated or still in_progress must be finished too, whatever the model said was left
        redo = [c.label or c.id for c in state
                if c.status in (INVALID, IN_PROGRESS) and c.type in (FINDING, DECISION)]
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
        return [TripSkill(lang), CalendarSkill(lang), UnownedSkill(lang)]
    return [LLMSkill(llm, lang, folder)]
