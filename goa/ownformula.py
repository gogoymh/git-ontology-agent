"""Calculations a conversation defines itself: "이익 = 매출 - 원가, 매출 900, 원가 400".

Each formula is one Constraint claim of that conversation (`own.f<n>_<i>`), its values are Assumption claims
(`own.i<n>_<i>`, `own.p<n>_<i>` for a percentage) and its result one Decision claim (`own.r<n>_<i>`) that depends on all
of them, so correcting, what-if, why, undo and merging are the ones every spec has. `skills_with` reads the formulas back
from the state, which is how they come back after a restart and never reach another conversation. A formula may name a
value of other work ("이익 = 합계 - 200000"): the skill of that work then computes it again whenever that value changes.

Formulas are read by `arith.parse`; nothing is run as code."""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import arith, i18n, lists, log
from .patterns import lazy
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, IN_PROGRESS, Claim, State
from .skills import Skill
from .specskill import EXTRA, CalcError, Called, SpecError, SpecSkill, _num

_log = log.get("own")

NAME = "own"
MAX_FORMULAS = 40      # in one conversation
MAX_NAME = 30
MAX_RESULT = 10 ** 30  # what a power of a formula may come to
def _computed(op: str) -> Any:
    """How `arith` works out `op`, for `specskill.evaluate`: one meaning in a formula and in a sum asked for."""
    def run(val: Any, lang: str) -> Any:
        args = val if isinstance(val, list) else [val]
        try:
            out = arith.tidy(arith.exact({op: [_num(x) for x in args] if len(args) > 1 else _num(args[0])}))
        except ZeroDivisionError:
            raise CalcError("zero") from None
        except (arith.ParseError, OverflowError):
            raise CalcError("range") from None
        if abs(out) > MAX_RESULT:
            raise CalcError("range")
        return out
    return run


EXTRA.update({op: _computed(op) for op in ("power", "sqrt", "abs", "floor", "gt", "lt", "ne")})
_ID = lazy(r"own\.[fipr]\d+_\d+$")
_CUT = lazy(r",(?!\d{3}(?!\d))|[;\n]+|\.(?=\s|$)|(?<=\s)(?:그리고|and)(?=\s)", re.IGNORECASE)
_LEAD = lazy(r"^(?:(?:내|새|이|my|a|new|the)\s+)?(?:계산식|공식|수식|formula|계산)\s*(?:은|는|:)\s*|^(?:그리고|and|let|define|정의)\s*:?\s+", re.IGNORECASE)
_TRAIL = lazy(r"\s*(?:(?:으로|로)?\s*(?:계산|정의|저장|추가|설정)\s?(?:해|할게|하자)?\s*(?:줘|주세요|둬|놔)?|(?:이야|야|이에요|예요|입니다|이다)|(?:으로|로)\s*(?:해|하자)\s*(?:줘)?)\s*$")
_SAID = lazy(rf"^(?P<name>.*?[^\s:=])\s*(?::|=|\bis\b|\bare\b)?\s*(?P<sign>[-−])?[₩$]?(?P<num>{arith.AMOUNT})(?P<pct>\s?(?:%|퍼센트|percent\b))?"
                   r"\s?(?:[가-힣]{1,3}|[a-z]{1,8})?$", re.IGNORECASE)
_JOSA = lazy(r"(?:은|는|이|가|을|를|의)$")
_WORDED = lazy(r"^(?P<name>[^=]{1,40}?)(?:은|는|\s+is|\s+equals)\s+(?P<body>.+)$", re.IGNORECASE)
_WORD_OP = lazy(r"곱하기|더하기|빼기|나누기|\b(?:times|plus|minus|divided by|multiplied by)\b|[+*/×÷]|\s[-−]\s", re.IGNORECASE)
# "매출에서 원가를 뺀 값"
_KO_FORMS = ((lazy(r"^(.+?)에서 (.+?)(?:을|를) (?:뺀|빼는|제한)(?: ?(?:값|것|금액|거))?$"), "-"), (lazy(r"^(.+?)(?:와|과|에|이랑|랑) (.+?)(?:을|를) (?:더한|합한|합친)(?: ?(?:값|것|금액|거))?$"), "+"),
             (lazy(r"^(.+?)(?:와|과|에) (.+?)(?:을|를) 곱한(?: ?(?:값|것|금액|거))?$"), "*"), (lazy(r"^(.+?)(?:을|를) (.+?)(?:으로|로) 나눈(?: ?(?:값|것|금액|거))?$"), "/"))


class Formula(NamedTuple):
    name: str
    body: str      # as it was written
    names: List[str]


class Definition(NamedTuple):
    formulas: List[Formula]
    values: Dict[str, Tuple[Any, bool]]    # name -> (number, whether it is a percentage)
    trouble: str                           # why it cannot be read: "" or a reason of arith.ParseError, "twice", "many"


def _key(name: str) -> str:
    return " ".join(name.lower().split())


def _names_of(body: str) -> List[str]:
    out: List[str] = []

    def name(n: str) -> Any:
        if _key(n) not in map(_key, out):
            out.append(n)
        return {"ref": n}

    if not arith.is_sum(arith.parse(body, name)) and not out:
        raise arith.ParseError("syntax")
    return out


# "세금 계산식을 소득 * 5%로 바꿔줘": the formula of a name there is, written again
_REWRITTEN = lazy(r"^\s*([^\W\d][^=,]*?)(?:의)?\s*(?:계산 ?식|공식|수식|식)(?:을|를|은|는)?\s+(.*[-+*/×÷^(].*?)(?:으로|로)\s*(?:바꿔|바꾸|변경|고쳐|수정|정정)[가-힣 ]*[.!]?\s*$"
                        r"|^\s*(?:please )?(?:change|set|update) (?:the )?(?:formula (?:for|of) )(?:the )?([a-z][\w ]*?) to (.*[-+*/×÷^(].*?)[.!]?\s*$", re.IGNORECASE)


def _cut(text: str) -> List[str]:
    """The parts of a message; a comma inside brackets separates what a function takes, not two parts."""
    depth, inside = 0, []
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if depth > 0:
            inside.append(i)
        if depth < 0:
            return _CUT.split(text)
    if depth:
        return _CUT.split(text) if len(text) <= arith.MAX_CHARS else [text]
    within, out, last = set(inside), [], 0
    for m in _CUT.finditer(text):
        if m.start() not in within:
            out.append(text[last:m.start()])
            last = m.end()
    return [*out, text[last:]]


_WHEN = {"넘으면": ">", "넘을": ">", "초과": ">", "크면": ">", "많으면": ">", "높으면": ">", "이상": ">=", "이하": "<=", "미만": "<", "작으면": "<", "적으면": "<", "낮으면": "<", "같으면": "=", "이면": "="}
_IF_KO = lazy(rf"=\s*(?:만약\s*)?(?P<a>[^\W\d][^=,.]*?)(?:이|가|은|는)\s*(?P<n>{arith.AMOUNT}\s?%?)\s?(?:원|개|명|점|건)?(?:을|를|보다|과|와)?\s*(?P<how>{'|'.join(_WHEN)})(?:이면|이라면|하면|면| 때| ?경우)?(?:는|에는)?[\s,]+"
                    r"(?P<then>.+?)(?:이고|,|고)?\s+(?:아니면|아니라면|그렇지 ?않으면|그 ?외(?:에는|엔|는)?|나머지는)\s*(?P<other>[^,\n]+?)(?=\.(?:\s|$)|,|\n|$)", re.IGNORECASE)
_IF_EN = (lazy(r"=\s*if\s+(?P<test>[^,()]+?)\s*(?:,|then)\s*(?P<then>[^,]+?)\s*,?\s*(?:else|otherwise)\s+(?P<other>[^,\n]+?)(?=\.(?:\s|$)|,|\n|$)", re.IGNORECASE),
          lazy(r"=\s*(?P<then>[^,=;]+?)\s+(?:if|when)\s+(?P<test>[^,()]+?)\s*,?\s*(?:else|otherwise)\s+(?P<other>[^,;\n]+?)(?=\.(?:\s|$)|[,;]|\n|$)", re.IGNORECASE))
_TEST_EN = ((lazy(r"\s+(?:is )?(?:at least|no less than)\s+", re.I), " >= "), (lazy(r"\s+(?:is )?(?:at most|no more than)\s+", re.I), " <= "),
            (lazy(r"\s+(?:is )?(?:over|above|more than|greater than|exceeds)\s+", re.I), " > "), (lazy(r"\s+(?:is )?(?:under|below|less than)\s+", re.I), " < "))
_PART_OF = lazy(rf"([^\W\d][\w ]*?)의\s*({arith.AMOUNT}\s?(?:%|퍼센트))")
_PART_OF_EN = lazy(rf"({arith.AMOUNT}\s?(?:%|percent)) of (?:the )?", re.IGNORECASE)


def _conditions(text: str) -> str:
    """`text` with a condition said in words as a function: "매출이 1000 넘으면 매출의 10%, 아니면 0" is
    "if(매출 > 1000, 매출 * 10%, 0)"."""
    if "=" not in text:
        return text

    def share(s: str) -> str:
        return _PART_OF_EN.sub(r"\1 * ", _PART_OF.sub(r"\1 * \2", s)).strip()

    def ko(m: "re.Match[str]") -> str:
        return f"= if({m.group('a').strip()} {_WHEN[m.group('how')]} {m.group('n').strip()}, {share(m.group('then'))}, {share(m.group('other'))})"

    def en(m: "re.Match[str]") -> str:
        test = m.group("test")
        for pat, sign in _TEST_EN:
            test = pat.sub(sign, test)
        return f"= if({test}, {share(m.group('then'))}, {share(m.group('other'))})"

    out = _IF_KO.sub(ko, text)
    for pat in _IF_EN:
        out = pat.sub(en, out)
    return share(out) if out == text else out


def _worded(part: str) -> Tuple[str, str]:
    """("이익", "매출 - 원가") for "이익은 매출 빼기 원가" and "이익은 매출에서 원가를 뺀 값"; ("", "") for anything else."""
    m = _WORDED.match(part)
    if not m or re.search(r"[?？]|얼마|몇|\d+\s*[-/]\s*\d+", part):
        return "", ""
    body = m.group("body").strip()
    for pat, sign in _KO_FORMS:
        hit = pat.match(body)
        if hit:
            return m.group("name").strip(), f"{hit.group(1)} {sign} {hit.group(2)}"
    return (m.group("name").strip(), body) if _WORD_OP.search(body) else ("", "")


def read(text: str) -> Optional[Definition]:
    """The formulas a message defines with the values it gives them, or None when it defines none."""
    if len(text) > 2000:
        return None
    text = _REWRITTEN.sub(lambda m: f"{m.group(1) or m.group(3)} = {m.group(2) or m.group(4)}", text)
    if "=" not in text and not _WORDED.search(text.strip()):
        return None
    if re.search(r"[=!]=|[{}\[\]\\`\"]|=>|[?？]\s*$", text):  # code, or a question
        return None
    parts = [_TRAIL.sub("", _LEAD.sub("", p.strip())).strip() for p in _cut(_conditions(text))]
    formulas: List[Formula] = []
    values: Dict[str, Tuple[Any, bool]] = {}
    plain: List[str] = []
    trouble = ""
    for part in filter(None, parts):
        name, eq, body = part.partition("=")
        if not eq:
            name, body = _worded(part)
            if not name:
                plain.append(part)
                continue
        name, body = name.strip(), body.strip()
        if not re.fullmatch(r"[^\W\d_][\w ]*", name) or len(name) > MAX_NAME:
            return None
        said = _SAID.match(f"{name} {body}") if re.match(r"[-−₩$]?\d", body) else None
        if said and _key(said.group("name")) == _key(name):
            values[name] = _value(said)
            continue
        try:
            names = _names_of(body)
        except arith.ParseError as e:
            if not eq or not arith.CALL.search(body) and not re.search(r"[-+*/×÷−^]|곱하기|빼기|더하기|나누기", body) or re.search(r":|^\W*/", body):
                return None
            trouble = trouble or e.reason
            names = []
        if any(_key(f.name) == _key(name) for f in formulas):
            trouble = trouble or "twice"
        formulas.append(Formula(name, body, names))
    if not any(arith.CALL.search(f.body) or re.search(r"[-+*/×÷−^]|곱하기|빼기|더하기|나누기|\b(?:times|plus|minus|divided|multiplied|over)\b", f.body) for f in formulas):
        return None
    known = {_key(n) for f in formulas for n in f.names}
    for part in plain:
        m = _SAID.match(part)
        if not m:
            _log.debug("words beside the formulas are not read: %r", part)
            continue
        name = m.group("name").strip()
        short = _JOSA.sub("", name).strip()
        hit = name if _key(name) in known else short if _key(short) in known else ""
        if hit:
            values[hit] = _value(m)
    if len(formulas) > MAX_FORMULAS:
        trouble = trouble or "many"
    return Definition(formulas, values, trouble)


def _value(m: "re.Match[str]") -> Tuple[Any, bool]:
    x = arith.amount(m.group("num"))
    return (-x if m.group("sign") else x), bool(m.group("pct"))


def loop(formulas: Sequence[Formula]) -> List[str]:
    """The names of the first circle there is among `formulas` ("가", "나", "가"), or []."""
    by = {_key(f.name): f for f in formulas}
    done: Set[str] = set()
    for start in by:
        path: List[str] = []
        todo: List[Tuple[str, Iterator[str]]] = []

        def enter(k: str) -> None:
            path.append(k)
            todo.append((k, iter([_key(n) for n in by[k].names])))

        if start not in done:
            enter(start)
        while todo:
            k, rest = todo[-1]
            nxt = next(rest, None)
            if nxt is None:
                todo.pop()
                done.add(path.pop())
            elif nxt in path:
                return [by[p].name for p in [*path[path.index(nxt):], nxt]]
            elif nxt in by and nxt not in done:
                enter(nxt)
    return []


# --- the claims ------------------------------------------------------------------------------------------------------------
def claims_for(d: Definition, taken: Dict[str, str], n: int, req: str, at: int, lang: str) -> List[Claim]:
    """The claims of a definition. `taken` gives the id of every name that means something already; a name with neither an
    id nor a value becomes a value the user still has to tell. The body is kept twice: as it was written, for answers,
    and with ids for its names, so nothing said later changes what it means."""
    ids = {k: v for k, v in taken.items()}
    out: List[Claim] = []
    for i, f in enumerate(d.formulas, 1):
        old = ids.get(_key(f.name), "")
        ids[_key(f.name)] = old if old.startswith("own.r") else f"own.r{n}_{i}"
    given = {_key(k): v for k, v in d.values.items()}
    said = {_key(k): k for k in d.values}
    names = [(_key(x), x) for f in d.formulas for x in f.names] + list(said.items())
    i = 0
    for key, name in dict(names).items():
        if key in ids and key not in given or ids.get(key, "").startswith("own.r"):
            continue
        value, pct = given.get(key, (None, False))
        cid = ids.get(key, "")
        if not cid.startswith("own.p" if pct else "own.i"):
            i += 1
            cid = f"own.{'p' if pct else 'i'}{n}_{i}"
        ids[key] = cid
        out.append(Claim(cid, ASSUMPTION, value, req, CONFIRMED if value is not None else IN_PROGRESS, [], name, at))
    tail = " 계산식" if i18n.template_lang(lang) == "ko" else " formula"
    for f in d.formulas:
        body = _with_ids(f.body, ids)
        out.append(Claim(ids[_key(f.name)].replace("own.r", "own.f"), CONSTRAINT, f.body, req, CONFIRMED, [], f.name + tail, at,
                         source_ref=f"{f.name} = {body}"))
    return out


def _with_ids(body: str, ids: Dict[str, str]) -> str:
    """`body` written with the id of each name in brackets-free form ("own.i3_1 - 200000")."""
    text = arith.spelled(body)
    names: List[str] = []
    arith.parse(text, lambda n: names.append(n) or {"ref": n})
    for name in sorted(set(names), key=len, reverse=True):
        pat = r"(?<![\w.])" + r"\s+".join(map(re.escape, name.split())) + r"(?![\w.])"
        text = re.sub(pat, "\0" + ids[_key(name)] + "\0", text)
    return text.replace("\0", "")


def formulas_on(state: State) -> List[Claim]:
    return [c for c in state if c.id.startswith("own.f") and _ID.match(c.id) and c.value is not None and c.source_ref]


def _signature(claims: Iterable[Claim], state: State) -> Tuple[Any, ...]:
    return tuple((c.id, c.source_ref, tuple(sorted(_deps(c)))) for c in claims) + tuple(
        (c.id, c.label) for c in state if c.id.startswith(("own.i", "own.p")) and _ID.match(c.id))


def _deps(c: Claim) -> List[str]:
    return list(dict.fromkeys(re.findall(r"(?<![\w.])[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+", c.source_ref.partition(" = ")[2])))


def _percent_id(cid: str, skills: Sequence[Skill]) -> bool:
    return cid.startswith("own.p") or any(cid in s._percents for s in skills if isinstance(s, SpecSkill))


def _work(c: Claim, skills: Sequence[Skill]) -> Dict[str, Any]:
    """The spec claim of one formula."""
    name, _, body = c.source_ref.partition(" = ")

    def ref(cid: str) -> Any:
        return {"div": [{"ref": cid}, 100]} if _percent_id(cid, skills) else {"ref": cid}

    return {"id": c.id.replace("own.f", "own.r"), "type": DECISION, "label": name, "depends_on": [c.id, *_deps(c)],
            "value": arith.parse(body, ref)}


class _Formulas(SpecSkill):
    def _todo(self, state: State) -> List[str]:
        """Without the formulas `state` does not have: a branch opened before one was made knows nothing of it."""
        return [c for c in super()._todo(state) if not c.startswith("own.r") or state.get(c.replace("own.r", "own.f")) is not None]


class OwnSkill(_Formulas):
    """The calculations of this conversation, as one spec whose claims come from its state."""

    def __init__(self, state: State, skills: Sequence[Skill], lang: str):
        formulas = formulas_on(state)
        inputs = [{"id": c.id, "type": ASSUMPTION, "label": c.label, "parse": "number", "keywords": [c.label.lower()],
                   **({"unit": "%"} if c.id.startswith("own.p") else {})}
                  for c in state if c.id.startswith(("own.i", "own.p")) and _ID.match(c.id)]
        self.formulas = {c.id: c.label for c in formulas}
        super().__init__({"name": NAME, "title": {"en": "your calculation", "ko": "직접 만든 계산"},
                          "triggers": ["직접 만든 계산", "your calculation", "my calculation"], "inputs": inputs,
                          "claims": [_work(c, skills) for c in formulas]}, lang, NAME)

    def _number_words(self, item: Dict[str, Any]) -> List[str]:
        return [Called(w) for w in super()._number_words(item)]

    def names(self, cid: str) -> List[str]:
        return [self.formulas[cid]] if cid in self.formulas else super().names(cid)


class LinkedSkill(_Formulas):
    """A spec with the formulas of this conversation that are built on its values: a change of it computes them again."""

    def __init__(self, base: Skill, claims: List[Dict[str, Any]]):
        super().__init__({**base.spec, "claims": [*base.spec["claims"], *claims]}, base.lang, base.source)
        self.base = base


def _following(own: SpecSkill, base: SpecSkill) -> List[Dict[str, Any]]:
    """The formulas built on a value of `base`, directly or through another one."""
    reach = {i["id"] for i in base.inputs} | set(base.work)
    out = []
    for cid in own.order:
        if reach.intersection(own.work[cid]["depends_on"]):
            reach.add(cid)
            out.append(own.work[cid])
    return out


class Shelf:
    """The skills of one conversation: the built-in ones and what its formulas add to them."""

    def __init__(self, skills: Sequence[Skill], lang: str):
        self.fixed, self.lang = list(skills), lang     # `base` adds the lists of the conversation to these
        self.base = list(skills)
        self._lists_seen: Any = ()
        self._seen: Any = ()
        self.now: List[Skill] = list(skills)

    def update(self, states: Sequence[State]) -> List[Skill]:
        """The skills with the lists and the formulas `states` hold, the later states before the earlier ones."""
        self.now = self._update(states)
        for s in self.now:
            s.peers = lambda: self.now  # type: ignore[method-assign,attr-defined]
        return self.now

    def _update(self, states: Sequence[State]) -> List[Skill]:
        seen = lists.signature(states)
        if seen != self._lists_seen:
            made = lists.skills(states, self.lang)
            for s in made:
                s.conversation = self.fixed[0].conversation if self.fixed else s.conversation
            self._lists_seen, self._seen = seen, ()
            self.base = [*self.fixed[:-1], *made, *self.fixed[-1:]]
        if not any("\nown.f" in "\n" + "\n".join(s.claims) for s in states):   # every step asks: one look at all the ids
            self._seen, self.now = (), list(self.base)
            return self.now
        merged = State()
        for s in states:
            for c in s:
                if c.id.startswith("own.") and "#" not in c.id:
                    merged.put(c)
        seen = _signature(formulas_on(merged), merged)
        if seen == self._seen:
            return self.now
        try:
            own = OwnSkill(merged, self.base, self.lang)
        except (SpecError, arith.ParseError) as e:  # a state edited by hand
            _log.error("the formulas of this conversation cannot be read: %s", e)
            return self.now
        self._seen = seen
        out: List[Skill] = []
        for s in self.base:
            more = _following(own, s) if isinstance(s, SpecSkill) else []
            out.append(lists.ListSkill(s._from, s.name, s.lang, more) if more and isinstance(s, lists.ListSkill) else LinkedSkill(s, more) if more else s)
        for s in out:
            s.conversation = self.base[0].conversation if self.base else s.conversation
        self.now = [*out[:-1], own, out[-1]]
        _log.info("%d formula(s) of this conversation read", len(own.formulas))
        return self.now


def circle(d: Definition, own: Optional[SpecSkill]) -> List[str]:
    """The circle a definition would make, with the formulas there are already."""
    new = {_key(f.name) for f in d.formulas}
    old = [Formula(own.label(cid), "", [own.label(x) for x in w["depends_on"][1:] if x in own.work])
           for cid, w in (own.work.items() if own else ()) if _key(own.label(cid)) not in new]
    return loop([*d.formulas, *old])


__all__ = ["Definition", "Formula", "NAME", "OwnSkill", "Shelf", "circle", "claims_for", "formulas_on", "loop", "read"]


def prune(state: State) -> List[str]:
    """Drop the results whose formula was taken back."""
    gone = [cid for cid in state.claims if cid.startswith("own.r") and state.get(cid.partition("#")[0].replace("own.r", "own.f")) is None]
    for cid in gone:
        del state.claims[cid]
    return gone


class _Any(Skill):
    """Stands for the formulas of a conversation where no skill has them any more, after they were taken back."""

    name, settled = NAME, True

    def names(self, cid: str) -> List[str]:
        return [cid] if cid.startswith("own.") else []


ANY = _Any()
