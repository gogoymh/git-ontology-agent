"""Decision models: typed answers (choice / noul) with calibrated confidence.

Canonical question format is the Jev shape:
    {"relation": {"type": "choice", "instructions": "...", "criteria": {"k1": "...", ...}},
     "intent":   {"type": "noul",   "instructions": "..."}}
Canonical answers:
    {"relation": {"type": "choice", "choice": "k1", "confidence": 0.94, "probabilities": {...}},
     "intent":   {"type": "noul", "noul": 0.81}}

Backends: Typesafe Jev, OpenAI Decisions, Gemini (structured output), Cloudflare Workers AI,
any OpenRouter chat model (strict JSON schema), any Decisions gateway (OpenRouter / AIML API: Jev,
cloudflare/clef, ...),
any LLM from goa.llm, and an offline heuristic.
"""
from __future__ import annotations

import json
import math
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import http, log
from .llm import LLM, _is_local_url, gemini_schema, make_llm, parse_json
from .skills import _QUESTION, _TELL

_log = log.get("decision")

Questions = Dict[str, Dict[str, Any]]
Answers = Dict[str, Dict[str, Any]]


class DecisionModel:
    name = "local/heuristic"

    def decide(self, state: Any, questions: Questions) -> Answers:
        answers = self._decide(state, questions)
        for q, spec in questions.items():
            answers[q] = _normalize(spec, answers.get(q, {}))
        _log.info("%s decided %s", self.name,
                  {q: a.get("choice", a.get("noul")) for q, a in answers.items()})
        return answers

    def _decide(self, state: Any, questions: Questions) -> Answers:
        raise NotImplementedError


def _prob(v: Any) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(f):
        return 0.0
    return max(0.0, min(1.0, f))


def _normalize(spec: Dict[str, Any], ans: Any) -> Dict[str, Any]:
    ans = ans if isinstance(ans, dict) else {}
    if spec["type"] == "choice":
        keys = list(spec["criteria"])
        raw_probs = ans.get("probabilities")
        probs = {k: _prob(v) for k, v in (raw_probs.items() if isinstance(raw_probs, dict) else ()) if k in keys}
        choice = ans.get("choice")
        if choice not in keys:
            choice = max(probs, key=probs.get) if probs else keys[0]
        conf = ans.get("confidence")
        conf = _prob(conf) if conf is not None else probs.get(choice, 0.0)
        return {"type": "choice", "choice": choice, "confidence": conf,
                "probabilities": probs or {choice: conf}}
    p = ans.get("noul", ans.get("probability", 0.0))
    return {"type": "noul", "noul": _prob(p)}


# --- Jev shape over HTTP ---------------------------------------------------------
class JevAPI(DecisionModel):
    """Typesafe's own endpoint, or any gateway that speaks the Jev shape."""

    def __init__(self, name: str, url: str, key_env: str, model: str):
        self.name, self.url, self.key_env, self.model = name, url, key_env, model

    def request(self, state: Any, questions: Questions):
        key = os.environ.get(self.key_env, "")
        if not key:
            if _is_local_url(self.url):
                _log.info("keyless loopback request to %s (%s)", self.url, self.name)
            else:
                raise RuntimeError(f"set {self.key_env} to use {self.name}")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.url, headers, {"model": self.model, "state": state,
                                    "questions": questions}

    def _decide(self, state, questions):
        url, headers, body = self.request(state, questions)
        out = http.post_json(url, headers, body)
        return {q: a for q, a in (out.get("answers") or {}).items() if a.get("type") != "refusal"}


# --- OpenAI Decisions shape ------------------------------------------------------
class OpenAIDecisions(DecisionModel):
    """OpenAI Decisions API: `input` text, a `questions` array, predicate/choice types."""

    def __init__(self, model: str, url: str):
        self.model, self.url = model, url
        self.name = f"openai/{model}"

    def request(self, state, questions):
        qs = []
        ordered = ([("relation", questions["relation"])]
                   + [(k, v) for k, v in questions.items() if k != "relation"]) if "relation" in questions else list(questions.items())
        for name, q in ordered:
            if q["type"] == "choice":
                qs.append({"name": name, "type": "choice", "instructions": q["instructions"],
                           "choices": [{"value": k, "description": d} for k, d in q["criteria"].items()]})
            else:
                qs.append({"name": name, "type": "predicate", "instructions": q["instructions"]})
        key = os.environ.get("OPENAI_API_KEY", "")
        if not key:
            if _is_local_url(self.url):
                _log.info("keyless loopback request to %s (%s)", self.url, self.name)
            else:
                raise RuntimeError("set OPENAI_API_KEY to use openai decisions")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        body = {"model": self.model, "input": state if isinstance(state, str) else json.dumps(state, ensure_ascii=False),
                "questions": qs}
        return self.url, headers, body

    def _decide(self, state, questions):
        url, headers, body = self.request(state, questions)
        out = http.post_json(url, headers, body)
        answers: Answers = {}
        for a in out.get("answers") or []:
            name = a.get("name")
            if a.get("type") == "predicate":
                answers[name] = {"noul": a.get("probability", 0.0)}
            elif a.get("type") == "choice":
                probs = {p["value"]: p["probability"] for p in a.get("probabilities") or []}
                answers[name] = {"choice": a.get("value") or (max(probs, key=probs.get) if probs else None),
                                 "probabilities": probs}
        return answers


# --- LLM-backed structured decisions (Gemini, Cloudflare, any LLM) ---------------
SYSTEM = ("You are a decision model. Read the state and answer every question. For a choice, pick "
          "exactly one key from its criteria, judging by the descriptions, not the key names, and give "
          "your confidence in [0,1]. For a noul (yes/no), give the probability of yes in [0,1].")


def _schema(questions: Questions) -> Dict[str, Any]:
    props: Dict[str, Any] = {}
    for name, q in questions.items():
        if q["type"] == "choice":
            props[name] = {"type": "object", "required": ["choice", "confidence"], "properties": {
                "choice": {"type": "string", "enum": list(q["criteria"])},
                "confidence": {"type": "number"}}}
        else:
            props[name] = {"type": "object", "required": ["noul"], "properties": {"noul": {"type": "number"}}}
    return {"type": "object", "required": list(questions), "properties": props}


def _prompt(state, questions) -> str:
    return json.dumps({"state": state, "questions": questions}, ensure_ascii=False, indent=1)


class GeminiDecision(DecisionModel):
    def __init__(self, model: str):
        self.model = model
        self.name = f"gemini/{model}"

    def request(self, state, questions):
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise RuntimeError("set GEMINI_API_KEY to use gemini decisions")
        body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": _prompt(state, questions)}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                     "responseSchema": gemini_schema(_schema(questions))}}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        return url, {"x-goog-api-key": key}, body

    def _decide(self, state, questions):
        url, headers, body = self.request(state, questions)
        out = http.post_json(url, headers, body)
        cands = out.get("candidates") or []
        parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        return parse_json(text) if text.strip() else {}


class CloudflareDecision(DecisionModel):
    """Cloudflare Workers AI with JSON-schema mode."""

    def __init__(self, model: str):
        self.model = model
        self.name = f"cloudflare/{model}"

    def request(self, state, questions):
        acct, token = os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""), os.environ.get("CLOUDFLARE_API_TOKEN", "")
        if not (acct and token):
            raise RuntimeError("set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN to use cloudflare decisions")
        body = {"messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": _prompt(state, questions)}],
                "temperature": 0,
                "response_format": {"type": "json_schema", "json_schema": _schema(questions)}}
        url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{self.model}"
        return url, {"Authorization": f"Bearer {token}"}, body

    def _decide(self, state, questions):
        url, headers, body = self.request(state, questions)
        out = http.post_json(url, headers, body)
        res = out.get("result", {}).get("response")
        return res if isinstance(res, dict) else parse_json(res or "{}")


class OpenRouterDecision(DecisionModel):
    """Any OpenRouter chat model as a judge: strict JSON-schema output, temperature 0.
    `require_parameters` keeps OpenRouter from routing to a provider that ignores the schema."""

    URL = "https://openrouter.ai/api/v1/chat/completions"

    def __init__(self, model: str):
        self.model = model
        self.name = f"openrouter/{model}"

    def request(self, state, questions):
        key = os.environ.get("OPENROUTER_API_KEY", "")
        if not key:
            raise RuntimeError("set OPENROUTER_API_KEY to use openrouter decisions")
        body = {"model": self.model, "temperature": 0, "max_tokens": 400,
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": _prompt(state, questions)}],
                "response_format": {"type": "json_schema", "json_schema": {
                    "name": "decision", "strict": True, "schema": _strict(_schema(questions))}},
                "provider": {"require_parameters": True}}
        headers = {"Authorization": f"Bearer {key}", "X-Title": "Git Ontology Agent"}
        return os.environ.get("OPENROUTER_CHAT_URL") or self.URL, headers, body

    def _decide(self, state, questions):
        url, headers, body = self.request(state, questions)
        out = http.post_json(url, headers, body)
        if "error" in out and not out.get("choices"):
            err = out["error"]
            raise RuntimeError(f"{self.name}: {err.get('message', err) if isinstance(err, dict) else err}")
        choices = out.get("choices") or []
        content = (choices[0].get("message") or {}).get("content") if choices else ""
        return parse_json(content or "{}")


def _strict(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Strict mode needs additionalProperties false on every object."""
    if schema.get("type") == "object":
        schema = {**schema, "additionalProperties": False,
                  "properties": {k: _strict(v) for k, v in schema.get("properties", {}).items()}}
    return schema


# Decision-native models OpenRouter serves through its Jev-shape Decisions gateway.
JEV_NATIVE = ("typesafe/", "cloudflare/clef")


class LLMDecision(DecisionModel):
    def __init__(self, llm: LLM):
        self.llm = llm
        self.name = f"llm/{llm.name}"

    def _decide(self, state, questions):
        return self.llm.json(SYSTEM, _prompt(state, questions), _schema(questions), 400)


# --- Offline heuristic -------------------------------------------------------
_STOP_WORD = r"그만|취소|멈춰|멈추|중단|\bstop|\bcancel|\babort|never ?mind|\bforget\b|\bdrop\b"
_IT = r"(?:it|that|this|everything|all(?: of (?:it|that))?|(?:the|that|this|my) (?:request|task|work|job))"
_KO_ASK = r"(?: ?(?:줘|줘요|주세요|줄래|줄래요|돼|돼요|됩니다))?"
# A stop is the last clause of a message and names nothing but the work ("it", "the request", "하던 거").
# "cancel my hotel booking" and "how do I stop a nosebleed?" name something else or ask about it: they are
# requests of their own, whether or not something is in progress.
# Every alternative of a repeated group starts differently and the lead-in words are counted, so a long
# message is still read in one pass.
_STOP_CLAUSE = (
    r"(?:^|[,.!?;] ?)(?:(?:oh|ok|okay|well|actually|sorry|please|just|no|nah|so|and|then|let['’]?s"
    r"|(?:you|we) (?:can|may|should)|(?:can|could|would) you|i (?:want|need|['’]?d like|would like) to"
    r"|아니야?|아냐|됐어요?|음|아|그럼|그러면)[, ]+){0,8}"
    rf"(?:never ?mind(?: {_IT})?|forget (?:about )?{_IT}|drop {_IT}"
    rf"|(?:stop|cancel|abort)(?: (?:{_IT}|(?:working|planning|looking|searching|checking)(?: (?:on |for |into )?{_IT})?))?"
    # "짜는 거 그만해": the work may be called by what is being done to it
    r"|(?:(?:그거|그건|이거|이건|그냥|이제|전부|모두|다|방금|지금|아까|거|것|건|걸|일|작업|요청"
    r"|(?<![가-힣])[가-힣]{1,5}(?:는|던)(?= ?(?:거|것|건|걸|일|작업|요청))) ?)*"
    r"(?:(?:그만|취소|중단|멈춰|멈추)(?:(?:해|하|할|합|둬|두|둘|줘|주|줄|세|도|라|자|요)[가-힣]{0,4})?" + _KO_ASK +
    r"|그만 (?:좀 )?[가-힣]{1,5}" + _KO_ASK + "))"
    r"(?:,? (?:please|now|for now|thanks|thank you))*"
    r"(?:[,.!;]? (?:it['’]?s off|i changed my mind|i (?:don['’]?t|no longer) need (?:it|that)(?: any ?more)?"
    r"|필요 ?없어요?|이제 됐어요?))?[.!?~ ]*$")
# What an English stop verb takes as its object, up to the next punctuation mark.
_STOP_OBJECT = (r"\b((?:stop|cancel|abort|drop|forget(?: about)?|never ?mind)"
                r"(?: (?:working on|planning|looking for|searching for|checking))?)((?: [^\s,.!?;~]+)+)")
_JOINS = frozenset("the a an my our your that this to in for of on".split())
# Bilingual domain aliases expanded only from words that actually appear in an open request.
_BILINGUAL_ALIASES: Tuple[frozenset, ...] = (
    frozenset(("부산", "busan")),
    frozenset(("대구", "daegu")),
    frozenset(("출장", "여행", "trip", "travel", "business")),
    frozenset(("일정", "계획", "plan", "itinerary", "schedule")),
    frozenset(("회의", "미팅", "meeting")),
    frozenset(("내일", "tomorrow")),
    frozenset(("keep", "유지", "보존", "그대로")),
    frozenset(("current", "현재", "기존")),
    frozenset(("workspace", "워크스페이스", "작업폴더", "폴더")),
    frozenset(("apply", "적용", "반영")),
    frozenset(("branch", "브랜치")),
)


_KO_PARTICLE = re.compile(r"(?:은|는|이|가|을|를|도|의)$")


def _ko_stem(word: str) -> str:
    """Strip a trailing Korean particle only when at least two characters remain."""
    return _KO_PARTICLE.sub("", word) if len(word) >= 3 else word


def _expand_aliases(own: Set[str]) -> Set[str]:
    """Expand an open request's words with matching bilingual domain aliases."""
    expanded = set(own)
    stems = own | {_ko_stem(w) for w in own}
    for group in _BILINGUAL_ALIASES:
        if stems & group:
            expanded.update(group)
    return expanded


def _as_it(text: str, own: Set[str]) -> str:
    """`text` with the words of an open request said as "it" where a stop would name them: after an
    English stop verb ("cancel the busan trip" -> "cancel it"), and around a Korean one ("부산 출장 취소해줘")."""
    known_words = _expand_aliases(own)

    def known(word: str) -> bool:
        word = re.sub(r"['’]s$", "", word)
        return word in known_words or _ko_stem(word) in known_words

    def obj(m) -> str:
        words, n = m.group(2).split(), 0
        for i, w in enumerate(words):  # the leading words that name the request, with the small words joining them
            if known(w):
                n = i + 1
            elif w not in _JOINS:
                break
        return " ".join([m.group(1), "it", *words[n:]]) if n else m.group()

    text = re.sub(_STOP_OBJECT, obj, text)
    if re.search(r"그만|취소|중단|멈춰|멈추", text):
        text = re.sub(r"[^\W_]+(?:['’]s)?", lambda m: "그거" if known(m.group()) else m.group(), text)
    return text


def _stopped(text: str, names: Iterable[str] = ()) -> Optional[int]:
    """What a message stops: -1 for the work in general ("stop it"), the index of the open request it names
    ("cancel the Busan trip"), or None when it is no stop at all.

    `names` are the open requests in their own words. One that is itself about stopping something
    ("cancel my hotel booking") is not named by saying those words again."""
    text = re.sub(r"(?<![\w/])req[./](?=[0-9])", "r", text.lower())  # "req/1" and "R1" are one name
    if re.search(_STOP_CLAUSE, text):
        return -1
    for i, name in enumerate(names):
        name = str(name).lower()
        own = set() if re.search(_STOP_WORD, name) else set(re.findall(r"[^\W_]{2,}", name))
        if own and re.search(_STOP_CLAUSE, _as_it(text, own)):
            return i
    return None


# Only wordings that ask about the work itself: "how is it going to rain?" and "how long is the flight?" stay requests.
_ASKS = (r"어디까지|어떻게 (?:돼|되어|되) ?가|어떻게 되고 ?있|잘 ?(?:돼|되어|되) ?가|잘 되고 ?있"
         r"|다 (?:됐|했)(?:어|나|니|습니까)|아직 멀었"
         r"|how(?:['’]?s| is| are) (?:it|that|this|things|everything)(?: all)? (?:going|coming along|looking)\b(?! to\b)"
         r"|다 ?(?:돼|되어) ?가|\bwhere (?:it|that|this|things|everything|we|you) (?:stands?|(?:is|are) at)\b"
         r"|\bwhere (?:do|does) (?:it|that|this|things|everything|we) stand\b"
         r"|\bany updates?\b|\b(?:done|finished|ready) yet\b|\b(?:are you|is it) (?:almost |nearly )?(?:done|finished)\b")
# "how far is Busan from Seoul?" measures something else: only "how far is it/are you ..." is about the work.
_PROGRESS = _ASKS + (r"|진행 ?상황|진척|어디쯤|얼마나 됐|how far(?! (?:is|are|was|were) (?!(?:it|you|we|this|that|things|everything)\b))"
                     r"|progress|status|where are (?:you|we)\b|how much longer")
# A question with such a loose word, or a request to be told something, is about the work only when it says nothing
# but these and the open requests' own words: "what's the status of the trip?" and "check the status" are, "what is
# the flight status to Busan?" and "check the flight status to Busan" ask about something else.
_ABOUT_WORK = frozenset(
    "a an the any your our my of on with for to and so then now just please ok okay hey can could will would"
    " tell me give check show let know what s whats how hows is are was where much longer far along have has you we"
    " it this that"
    " take been got going progress status update updates current currently request task work job plan trip report"
    " stands stand at things everything far along there"
    " hotel hotels ktx total".split())
# A polite or indirect ask wraps the same words ("혹시 진행 상황 알려줄 수 있어?", "진척 좀 알려주실 수 있을까요?").
_ABOUT_WORK_KO = (r"(?:(?:진행|상황|진척|얼마나|지금|현재|요청|작업|일|일정|계획|출장|숙소|합계|좀|어디쯤|지금까지)"
                  r"(?:은|는|이|가|을|를|도|의)?"
                  r"|됐\w*|어때요?|어떤가요?|어떻게|돼|(?:알려|말해|보여|확인해) ?(?:줘|주|줄)[가-힣]*|줘요?|줄래요?|주세요"
                  r"|혹시|저기|수|있[가-힣]*|궁금[가-힣]*|부탁[가-힣]*)")


def _about_work(text: str, names: Iterable[str]) -> bool:
    """Whether a question or a request to be told something, one that uses a progress word, is about how the work
    itself is doing."""
    if re.search(_ASKS, text):
        return True
    own = _expand_aliases(set(re.findall(r"[^\W_]+", " ".join(names).lower())))
    return all(w in _ABOUT_WORK or w in own or _ko_stem(w) in own
               or re.fullmatch(_ABOUT_WORK_KO, w) for w in re.findall(r"[^\W_]+", text))


def _content_tokens(text: str) -> Set[str]:
    """Normalized content tokens for matching a message against open request names."""
    words: Set[str] = set()
    for raw in re.findall(r"[^\W_]+", text.lower()):
        w = _ko_stem(raw)
        if (len(w) < 2 or w in _ABOUT_WORK or w in _JOINS
                or re.fullmatch(_ABOUT_WORK_KO, raw) or re.fullmatch(_ABOUT_WORK_KO, w)):
            continue
        words.add(w)
    return _expand_aliases(words)


def _fresh_task(text: str, st: Dict[str, Any]) -> bool:
    """Whether a message asks for a piece of work of its own that shares nothing with the open requests: none of their
    words or claims, nothing their skill works on, and no word pointing back at them."""
    if st.get("near") or not re.search(_MAKE, text) or re.search(_BACK, text):
        return False
    # the verb asking for the work ("짜줘") is said of any request: only what the work is about can be shared
    msg = _content_tokens(re.sub(_MAKE_KO, " ", text))
    if not msg:
        return False
    # what the open requests are called and what their claims hold ("trip.city=부산 [confirmed]")
    held = _content_tokens(re.sub(_MAKE_KO, " ", " ".join(map(str, st.get("names") or ()))
                                  + " " + str(st.get("in_progress") or "").lower()))
    shared = msg & held
    _log.debug("fresh task check: words=%s shared=%s", sorted(msg), sorted(shared))
    return not shared


def _named_target(text: str, names: Iterable[str]) -> Optional[int]:
    """Index of the single open request uniquely best matched by `text`, or None."""
    msg = _content_tokens(text)
    if not msg:
        return None
    best_score, best_idx, tied = 0, None, False
    for i, name in enumerate(names):
        score = len(msg & _content_tokens(str(name)))
        if score > best_score:
            best_score, best_idx, tied = score, i, False
        elif score > 0 and score == best_score:
            tied = True
    return None if tied or best_score == 0 else best_idx
# With nothing in progress a loose word ("write a status report") is a new request: it must be the whole question.
_IDLE_PROGRESS = _ASKS + (
    r"|진행 ?상황(?:은|이)?(?: 좀)?(?: ?(?:어때|어떤가요|알려 ?(?:줘|주세요)))?[?.! ]*$|^얼마나 됐"
    r"|(?:^|\b(?:the|your|any|what['’]?s) )(?:progress|status)(?: (?:update|so far|now))?[?.! ]*$"
    r"|\bhow far along\b|^(?:how far (?:are you|have you got)|where are you(?: (?:at|now))?|how much longer)[?.! ]*$")
# A request for a piece of work of its own: something to make, write, solve or explain ("파이썬으로 피보나치 함수 짜줘",
# "write a python function for fibonacci"). With no claim read, no word shared with the open requests and nothing that
# points back at them ("it", "also", "그거", "추가로"), it is a new request, not a guess between keeping and splitting.
_MAKE_KO = (r"(?:짜|만들어|작성해|구현해|코딩해|개발해|번역해|요약해|계산해|풀어|설명해|그려|써|고쳐|변환해|정렬해) ?"
            r"(?:줘요?|주세요|줄래요?|줄 ?수|봐|주실)")
_MAKE = (r"^\W*(?:(?:please|hey|ok|okay|now|so|then|just|(?:can|could|would|will) you|i (?:want|need|['’]?d like) you to)"
         r"[, ]+)*(?:write|code|build|create|make|implement|generate|draft|compose|translate|summari[sz]e|calculate"
         r"|compute|solve|explain|debug|refactor|draw|design|sort|convert)\b"
         r"|" + _MAKE_KO)
_BACK = (r"\b(?:it|its|that|this|them|those|these|also|too|and|plus|more|another|include|add|same|instead|again)\b"
         r"|그거|그것|이거|이것|거기|여기|그리고|또|추가|포함|같이|함께|그대로|방금|아까|위에|대신|다시|(?<=[가-힣])도(?![가-힣])")
_CORRECT = r"말고|아니라|아니고|바꿔|정정|\binstead\b|\bnot\b.*\bbut\b|\bactually\b|change .* to"
_SEPARATE = (r"별도|따로|새로|다른|아니|말고|안 ?해|하지 ?마|\bseparate(?:ly)?\b|\bnew (?:task|request)\b|\bdifferent\b"
             r"|\b(?:no|nope|nah|don['’]?t|do not|not(?! sure\b))\b")
_YES = (r"반영|응|네|예|맞아|그래|여기|같이|합쳐|포함|진행 중"
        r"|\b(?:yes|yeah|yep|(?<!not )sure|ok|okay|apply|same|this one|current|merge|include|add it)\b")

# Which of two values a reply picks: by naming one, by turning the other down, or by its place in the question.
# "The ... one" in Korean with what it takes ("쪽이요", "걸로", "거는"), not the start of a longer word ("거리").
_ONE = r" ?(?:쪽|걸|것|거)(?:으로|로)?(?:이?요|이에요|예요|입니다|[이가은는을를도])?(?![가-힣])"
_NOT_BEFORE = r"(?:\bnot|\binstead of|\bthan|\bover|\bno)\s+(?:the\s+)?$"
_NOT_AFTER = (r"(?: ?(?:번|안))?(?: ?(?:쪽|걸|것|거))?\s*(?:은|는|이|가|을|를|도)?"
              r"\s*(?:말고|아니고|아니라|빼고|대신|보다)")
# A mark is one letter or digit of a value ("Hotel B", "숙소 2"). On its own it is also an article or a count
# ("book a room", "2박", "2번 출구"), so it names the value only where the reply chooses with it: before a word
# of choosing ("B로", "B 쪽이요", "2번 걸로", "B please") or closing the sentence ("go with B").
_MARK = r"(?<![a-z0-9])[a-z0-9](?![a-z0-9])"
_CHOSEN = (rf"(?: ?(?:번|안))?(?:{_ONE}|(?:으로|로|이?요|이에요|예요|입니다|이|(?<![번안\d])가)+(?![가-힣])"
           r"|,? (?:please|thanks|works|sounds|looks|is(?! not\b)|it is|for me)\b|\s*(?:[.!~](?!\w)|$))")
_POINTED = rf"(?={_CHOSEN}|{_NOT_AFTER})"
_FIRST = (r"\b(?:the )?(?:first|former|1st)(?: one| option| value)?\b|\bthe earlier one\b"
          r"|\b(?:option|choice) ?1\b|#1\b|^\W*1\W*$"
          rf"|첫 ?번째|첫째|전자|앞(?:(?:의|에)?{_ONE}|의|에)|(?:먼저|처음)(?:에)?(?: 말한| 나온)?{_ONE}"
          rf"|(?<![a-z0-9])1 ?번(?:째|{_POINTED})")
_SECOND = (r"\b(?:the )?(?:second|latter|2nd)(?: one| option| value)?\b|\bthe (?:later|last) one\b"
           r"|\b(?:option|choice) ?2\b|#2\b|^\W*2\W*$"
           rf"|두 ?번째|둘째|후자|뒤(?:(?:의|에)?{_ONE}|의|에)|(?:나중|마지막)(?:에)?(?: 말한| 나온)?{_ONE}"
           rf"|(?<![a-z0-9])2 ?번(?:째|{_POINTED})")


def _names(value: Any, other: Any) -> List[str]:
    """Patterns for how a reply may name `value`: its head (before a parenthesis), its words the other value
    lacks, its bilingual aliases when `other` does not share that group, and its marks the other value lacks
    where the reply chooses with them."""
    v, o = str(value).lower(), str(other).lower()
    ours_words = re.findall(r"[^\W_]+", v)
    theirs_words = set(re.findall(r"[^\W_]+", o))
    theirs = theirs_words | set(re.findall(_MARK, o))
    ours_stems = set(ours_words) | {_ko_stem(w) for w in ours_words}
    theirs_stems = theirs_words | {_ko_stem(w) for w in theirs_words}
    aliases: List[str] = []
    for group in _BILINGUAL_ALIASES:
        if (ours_stems & group) and not (theirs_stems & group):
            aliases.extend(sorted(group))
    words = [v.split("(")[0].strip()] + [w for w in ours_words if w not in theirs and len(w) >= 2] + aliases
    return _uniq_list(
        [rf"(?<![^\W_]){re.escape(w)}(?![a-z0-9])" for w in words if w and not re.fullmatch(_MARK, w)]
        + [rf"(?<![a-z0-9]){m}(?![a-z0-9]){_POINTED}" for m in re.findall(_MARK, v) if m not in theirs])


def _uniq_list(items: Iterable[str]) -> List[str]:
    out: List[str] = []
    for i in items:
        if i and i not in out:
            out.append(i)
    return out


def _said(text: str, patterns: Iterable[str]) -> Tuple[bool, bool]:
    """(said as wanted, said as turned down) for what any of `patterns` finds in a reply."""
    yes = no = False
    for p in patterns:
        for m in re.finditer(p, text):
            if re.search(_NOT_BEFORE, text[:m.start()]) or re.match(_NOT_AFTER, text[m.end():]):
                no = True
            else:
                yes = True
    return yes, no


def picked(text: str, first: Any, second: Any) -> int:
    """0 when a reply picks neither of two values (or both), 1 for the first, 2 for the second."""
    t = text.lower()
    # what a value is called comes before its place in the question: with "숙소 2" and "숙소 3", "2번" is 숙소 2
    for one, two in ((_names(first, second), _names(second, first)), ([_FIRST], [_SECOND])):
        a_yes, a_no = _said(t, one)
        b_yes, b_no = _said(t, two)
        a, b = a_yes or b_no, b_yes or a_no
        if a or b:
            return 0 if a and b else 1 if a else 2
    return 0


def is_reply_word(text: str) -> bool:
    """Whether a message says yes, or asks for it to be kept apart, the way a reply to a question does."""
    return bool(re.search(_SEPARATE, text.lower()) or re.search(_YES, text.lower()))


class LocalDecision(DecisionModel):
    """Keyword + ontology-hint heuristic. Deterministic, offline, and good enough for demos/tests."""
    name = "local/heuristic"

    def _decide(self, state, questions):
        st = state if isinstance(state, dict) else {"new": str(state)}
        text = str(st.get("new", "")).lower()
        touches = st.get("touches", [])
        names = st.get("names") or ()
        stopped = _stopped(text, names)
        # a question, or a request to be told something ("tell me the weather in Daegu", "대구 날씨 알려줘")
        asks = "?" in text or bool(re.search(_QUESTION, text) or re.search(_TELL, text))
        out: Answers = {}
        ordered = ([("relation", questions["relation"])]
                   + [(k, v) for k, v in questions.items() if k != "relation"]) if "relation" in questions else list(questions.items())
        for name, q in ordered:
            keys = list(q.get("criteria", {}))
            if name == "relation":
                idle = st.get("in_progress") == ""
                if stopped is not None:
                    k, c = "k4", 0.95
                elif re.search(_IDLE_PROGRESS if idle else _PROGRESS, text) and (
                        idle or not asks or _about_work(text, names)):
                    k, c = "k5", 0.96
                elif st.get("other_work") == "new":
                    k, c = "k3", 0.95  # another skill's work, or another piece of the same: never a change to this one
                elif st.get("other_work") == "unsure":
                    k, c = ("k2" if "Assumption" in touches else "k1") if touches else "k3", 0.5
                elif asks and not touches:
                    k, c = "k3", 0.9  # it changes nothing the open request holds: answered on its own
                elif re.search(_CORRECT, text) or "Assumption" in touches:
                    k, c = "k2", 0.91
                elif "Constraint" in touches:
                    k, c = "k1", 0.94
                elif touches:
                    k, c = "k1", 0.82
                elif _fresh_task(text, st):
                    k, c = "k3", 0.88  # a piece of work of its own, on nothing the open requests hold
                else:
                    k, c = "k3", 0.6
                _log.debug("local relation %s: stop=%s asks=%s touches=%s", k, stopped, asks, touches)
                out[name] = {"choice": k, "confidence": c}
            elif name.startswith("pick") and name in (st.get("values") or {}):
                # a question asks for something new; only a reply naming one value settles the conflict
                first, second = st["values"][name]
                n = 0 if asks else picked(text, first, second)
                _log.debug("local %s %d of (%s | %s): asks=%s", name, n, first, second, asks)
                out[name] = {"choice": keys[n] if n < len(keys) else keys[0], "confidence": 0.9}
            elif name == "clarify":
                if re.search(_SEPARATE, text):
                    out[name] = {"choice": keys[-1], "confidence": 0.9}
                elif re.search(_YES, text):
                    out[name] = {"choice": keys[0], "confidence": 0.9}
                else:
                    out[name] = {"choice": keys[-1], "confidence": 0.5}
            elif q["type"] == "choice":
                # a stop (k4) that names one of the open requests is about that one;
                # a progress check (k5) that uniquely names an open request targets that one too;
                # k1/k2 fall back to _named_target when target_hint is empty.
                rel = (out.get("relation") or {}).get("choice")
                if rel in ("k1", "k2") and "correction_target" in st:
                    key = st["correction_target"]
                    out[name] = {"choice": key or keys[0], "confidence": 1.0 if key else 0.0}
                    continue
                hint = st.get("target_hint") or ""
                idx: Optional[int] = stopped if stopped is not None and 0 <= stopped < len(keys) else None
                if idx is None and (rel == "k5" or (rel in ("k1", "k2") and not hint)):
                    nt = _named_target(text, names)
                    if nt is not None and 0 <= nt < len(keys):
                        idx = nt
                named = keys[idx] if idx is not None else ""
                choice_key = named or hint or keys[0]
                _log.debug("local %s %s: stopped=%s named=%s hint=%s",
                           name, choice_key, stopped, named or None, hint or None)
                out[name] = {"choice": choice_key, "confidence": 0.85}
            else:
                out[name] = {"noul": 0.5}
        return out


def decide(model: DecisionModel, state: Any, questions: Questions, hints: Optional[Dict[str, Any]] = None) -> Tuple[Answers, str]:
    """(answers, the name of the model that gave them). A model that stays down is replaced by the offline reader, which also
    gets `hints`, what the ontology knows of the message: what it is not sure of is asked back, so no message is lost."""
    from .execution import run_with_recovery
    from .oauth import Cancelled

    local = LocalDecision()
    if isinstance(model, LocalDecision):
        return model.decide({**state, **hints} if hints else state, questions), model.name
    try:
        return run_with_recovery(lambda: model.decide(state, questions), max_retries=2, base_delay=0.1), model.name
    except Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - whatever is wrong with it, the message is judged
        _log.warning("%s failed (%s); judged offline instead", model.name, http.masked(str(e))[:200])
    return local.decide({**state, **hints} if hints else state, questions), local.name


# --- factory -----------------------------------------------------------------
PROVIDERS = ("local", "typesafe", "openai", "gemini", "cloudflare", "openrouter", "aimlapi", "opengateway", "llm")


def make_decision(spec: str = "local") -> DecisionModel:
    """`typesafe`, `typesafe:typesafe/jev-1.13`, `openrouter` (Jev 1.14), `openrouter:cloudflare/clef`,
    `llm:anthropic`, ..."""
    provider, _, model = (spec or "local").partition(":")
    provider = provider.lower()
    env = lambda k, d: os.environ.get(k) or d  # noqa: E731
    if provider == "local":
        return LocalDecision()
    if provider == "typesafe":
        m = model or env("GOA_TYPESAFE_MODEL", "typesafe/jev-1.14")
        return JevAPI(m, env("TYPESAFE_URL", "https://api.typesafe.ai/v1/systemone"), "TYPESAFE_API_KEY", m)
    if provider == "openrouter":
        m = model or env("GOA_OPENROUTER_DECISION_MODEL", "typesafe/jev-1.14")
        if m.startswith(JEV_NATIVE):
            return JevAPI(f"openrouter/{m}", env("OPENROUTER_DECISIONS_URL", "https://openrouter.ai/api/alpha/decisions"),
                          "OPENROUTER_API_KEY", m)
        return OpenRouterDecision(m)
    if provider == "opengateway":
        m = model or env("GOA_OPENGATEWAY_DECISION_MODEL", "sionic-ai/decider-4b")
        return JevAPI(f"opengateway/{m}", "https://apis.opengateway.ai/v1/decisions", "OPENGATEWAY_API_KEY", m)
    if provider == "aimlapi":
        m = model or "typesafe/jev-1.14"
        return JevAPI(f"aimlapi/{m}", "https://api.aimlapi.com/v1/decisions", "AIMLAPI_API_KEY", m)
    if provider == "openai":
        return OpenAIDecisions(model or env("GOA_OPENAI_DECISION_MODEL", "gpt-6-luna"),
                               env("OPENAI_DECISIONS_URL", "https://api.openai.com/v1/decisions"))
    if provider == "gemini":
        return GeminiDecision(model or env("GOA_GEMINI_DECISION_MODEL", "gemini-2.5-flash"))
    if provider == "cloudflare":
        return CloudflareDecision(model or env("GOA_CLOUDFLARE_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"))
    if provider == "llm":
        return LLMDecision(make_llm(model or "openai"))
    raise ValueError(f"unknown decision provider {provider!r}; pick one of {', '.join(PROVIDERS)}")


def noul(model: DecisionModel, state: Any, instructions: str) -> float:
    return decide(model, state, {"q": {"type": "noul", "instructions": instructions}})[0]["q"]["noul"]


def choice(model: DecisionModel, state: Any, instructions: str, criteria: Dict[str, str],
           name: str = "q") -> Optional[Dict[str, Any]]:
    return model.decide(state, {name: {"type": "choice", "instructions": instructions, "criteria": criteria}})[name]
