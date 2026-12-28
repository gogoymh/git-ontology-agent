"""Declarative skills: a new offline domain from one JSON file, no Python.

A spec names the claims of a domain and how each one is computed; `SpecSkill` turns it into a `Skill` the agent
routes, corrects, partially recomputes and merges exactly like the built-in trip and calendar skills:

    {
      "name": "event",
      "title": {"en": "Event preparation", "ko": "행사 준비"},
      "triggers": ["event", "행사"],                      # words that make a request this skill's work
      "inputs": [                                          # what a request sets: Constraint or Assumption claims
        {"id": "event.guests", "type": "Constraint", "label": "guests", "default": 40,
         "parse": "number", "keywords": ["guests", "people", "명"]},
        {"id": "event.venue", "type": "Assumption", "label": "venue", "default": "Hall A",
         "parse": "choice", "options": ["Hall A", "Rooftop"]}
      ],
      "claims": [                                          # what the work finds or decides, in any order
        {"id": "catering.cost", "type": "Finding", "label": "catering", "depends_on": ["event.guests"],
         "value": {"mul": [{"ref": "event.guests"}, 25000]}}
      ]
    }

A value is a JSON literal or one operation from a small fixed set (OPS below): constants, references, sums,
products, differences, min/max, counts, list filters, joins, lookups, comparisons, `if`, and `format` with
`{name}` placeholders, plus `{"div": [a, b]}`, `{"ceil": x}`, `{"round": x}` or `{"round": [x, digits]}` (half away
from zero), `{"pow": [a, b]}` and `{"cash": [amount, currency]}` (whole won, or cents). Nothing is evaluated as code: no eval, no exec, no attribute access in templates.
A division by zero or a result that is not a finite number confirms nothing: the request waits and says why.

Text a user reads (a `format` template, a `const` or literal string, a `lookup` entry) may be {"en": ..., "ko": ...}
instead of one string: the answer uses the language of the conversation, English when it has no other.

The `options` of a choice are its values, the same in every language; `"option_names": {"ko": {"Rooftop": "루프톱"}}`
says what an answer calls them.

A number input may carry `min` and `max` (both inclusive) and `currency` ("KRW" unless its keywords say otherwise).
A value outside them, or in another currency, is never stored and never replaced by the default: the answer says
why and the work built on it waits for a new value. `"unit": "%"` marks an input that is itself a percentage, so
"raise it 10%" is asked about: ten percent of it, or ten points.

`"measure": "cm"` names the one unit an input is counted in, and nothing more: every other unit of that kind is read and
converted (goa.quantity), "1m 75cm", 5'9" and "1.75 m" alike, and one of another kind is asked about. `"measure": "%/year"`
marks a rate told for a year, so "월 0.5%" is 6. `"convert": {"연봉": [1, 12]}` is for what no unit says: a word before the
number ("연봉 6000만원" for a monthly pay), or the days a work counts for a month. `"short": [50, 100000]` reads a bare number in that range as so many 만
won, and `"flag": ["(부가세 포함)"]` makes the input 1 when one of the texts is in the message. A number in a unit an input neither has nor converts
("3박스" of a quantity), money for a percentage ("할인 3만원"), a bare 0.035 for one, and two numbers for one input ("20개
아니면 30개") are asked about.

A change may be said against the value there is: "10개 늘려줘", "raise it by 10%", "두 배로", "절반으로" (see
`relative_changes`). "10개로 늘려줘" names the new value. Korean number words ("스무 개", "만오천원") are read like digits.

Optional `unless` lists phrases a trigger does not count in: "operating expenses" is no "expenses" report.
Optional `yields` lists other work a trigger is only a condition of: "퇴직금 계산: 월급 300만원" is no payroll.

Optional `examples` say how the spec should read its own sentences; `goa tools --check-specs` checks them (never the
loader, so loading costs nothing more). Each text must read exactly the inputs its `expect` names and nothing else;
`"mentions": true` also asks that the spec notices the text:

      "examples": [{"text": "행사 60명, 예산 200만원", "lang": "ko",
                    "expect": {"event.guests": 60, "event.budget": 2000000}}]

Numbers ("2,000,000", "200만", "1억 5천만", "2m", "15k") bind to a keyword next to them in the same clause, one
number to one input: a unit word (원, won, 명, %) only to the number right before it, and never across another
number, another input's keyword, a comma, "and" or "그리고". A tie between two readings reads neither. "-5" is
negative; a range ("20-30"), a fraction ("1/2") and a misplaced comma ("15,00") are not one number and are not read;
an amount turned down ("20개 말고 30개", "not 20 but 30") is skipped.

A spec is checked when it loads: unknown operations, ids that do not exist, references a claim does not list in
`depends_on`, dependency cycles, more than _MAX_CLAIMS claims, and patterns whose matching time can explode (a repeat
inside a repeat) are refused with an English error naming the file and the claim.

Built-in specs live in goa/specs/*.json; GOA_SPECS adds folders of the user's own (os.pathsep-separated).
"""
from __future__ import annotations

import bisect
import itertools
import json
import math
import os
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Set, Tuple

try:
    from re import _constants as _sre, _parser as _sre_parse  # Python 3.11+
except ImportError:  # pragma: no cover - depends on the interpreter
    import sre_constants as _sre  # type: ignore[no-redef]
    import sre_parse as _sre_parse  # type: ignore[no-redef]

from . import converted, i18n, links, log, numerals, quantity, relative, restated, rules, unplaced
from .ontology import (ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, Claim, State,
                       canonical_id, same_value)
from .skills import Skill

_log = log.get("specs")

BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "specs")
INPUT_TYPES = (CONSTRAINT, ASSUMPTION)
WORK_TYPES = (FINDING, DECISION)
PARSERS = ("number", "choice", "choices", "pattern")
_ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
_MAX_SPEC_BYTES = 256 * 1024
_MAX_DEPTH = 32
_MAX_CLAIMS = 150      # each claim is one commit of work, and one run takes at most 200 steps
_MAX_REPEATS = 8       # variable repeats in one pattern
_PATTERN_TEXT = 2000   # characters of a message a pattern reads
_MAX_NUMBER = 10 ** 15  # what a number input takes at most when its spec sets no `max`

# op -> the other keys it may carry. The op's own key holds its argument(s).
OPS: Dict[str, Tuple[str, ...]] = {
    "const": (), "ref": (), "sum": (), "mul": (), "sub": (), "min": (), "max": (), "count": (),
    "filter": ("where", "pick"), "join": ("sep",), "lookup": ("table", "default"),
    "lte": (), "gte": (), "eq": (), "if": (), "format": ("args",),
    "div": (), "ceil": (), "round": (), "pow": (), "money": (), "cash": (),
}
# op -> how it is computed, from its evaluated argument and the language: what only the work a conversation makes itself
# is computed with (goa.lists, goa.ownformula). A spec file cannot name them.
EXTRA: Dict[str, Callable[[Any, str], Any]] = {}
SIGNS = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "CN¥"}


def _money(val: Any, lang: str) -> str:
    """[amount, currency code or None] -> "₩330,000", "$407", "$18.50"."""
    x, code = val
    sign = SIGNS.get(str(code), "₩")
    return sign + (f"{x:,.2f}" if code in ("USD", "EUR", "GBP") and abs(x - round(x)) > 0.004 else i18n.number(x))

_WHERE = ("field", "has", "lte", "gte", "eq")
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class SpecError(ValueError):
    """A spec that cannot be loaded; the message names the file and what is wrong."""


class CalcError(ValueError):
    """A value that cannot be computed from the inputs as they are. `reason` is "zero" or "range"."""

    def __init__(self, reason: str):
        super().__init__("division by zero" if reason == "zero" else "the result is not a finite number")
        self.reason = reason


# --- loading and checking -----------------------------------------------------------
def _shared(seen: Dict[Any, Any]) -> Callable[[List[Tuple[str, Any]]], Dict[str, Any]]:
    """A JSON hook that keeps one copy of what a spec repeats, `{"ref": id}` above all: a spec is read and never changed."""
    def keep(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        if len(pairs) == 1 and pairs[0][0] == "ref" and isinstance(pairs[0][1], str):
            return seen.setdefault(pairs[0][1], {"ref": sys.intern(pairs[0][1])})
        return {k: seen.setdefault((v,), v) if type(v) is str else v for k, v in pairs}
    return keep


def load_spec(path: str) -> Dict[str, Any]:
    """Read and check one spec file; raises SpecError with an English reason."""
    name = os.path.basename(path)
    try:
        if os.path.getsize(path) > _MAX_SPEC_BYTES:
            raise SpecError(f"spec {name}: larger than {_MAX_SPEC_BYTES // 1024} KiB")
        with open(path, encoding="utf-8") as f:
            spec = json.load(f, object_pairs_hook=_shared({}))
    except OSError as e:
        raise SpecError(f"spec {name}: cannot read it: {e}") from e
    except json.JSONDecodeError as e:
        raise SpecError(f"spec {name}: not valid JSON: {e}") from e
    except (ValueError, RecursionError) as e:
        raise SpecError(f"spec {name}: cannot parse it: {type(e).__name__}") from e
    check_spec(spec, name)
    return spec


def check_spec(spec: Any, name: str = "spec") -> None:
    def fail(msg: str) -> None:
        raise SpecError(f"spec {name}: {msg}")

    if not isinstance(spec, dict):
        fail("must be a JSON object")
    if not isinstance(spec.get("name"), str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", spec["name"]):
        fail("`name` must be a short lowercase word")
    triggers = spec.get("triggers")
    if not isinstance(triggers, list) or not triggers or not all(isinstance(t, str) and t.strip() for t in triggers):
        fail("`triggers` must be a non-empty list of words")
    unless = spec.get("unless", [])
    if not isinstance(unless, list) or not all(isinstance(t, str) and t.strip() for t in unless):
        fail("`unless` must be a list of phrases")
    if not isinstance(spec.get("yields", []), list) or not all(isinstance(t, str) and t.strip() for t in spec.get("yields", [])):
        fail("`yields` must be a list of phrases")
    inputs, claims = spec.get("inputs", []), spec.get("claims")
    if not isinstance(inputs, list) or not isinstance(claims, list) or not claims:
        fail("`inputs` must be a list and `claims` a non-empty list")
    if len(claims) > _MAX_CLAIMS or len(inputs) > _MAX_CLAIMS:
        fail(f"{max(len(claims), len(inputs))} claims make the dependency chain too long; "
             f"a spec can have at most {_MAX_CLAIMS}")
    ids: Dict[str, Dict[str, Any]] = {}
    for item in inputs + claims:
        if not isinstance(item, dict):
            fail("every input and claim must be an object")
        cid = item.get("id")
        if not isinstance(cid, str) or not _ID.match(cid):
            fail(f"claim id {cid!r} must be dotted lowercase, like event.guests")
        if cid in ids:
            fail(f"claim {cid} is defined twice")
        ids[cid] = item
    for item in inputs:
        cid = item["id"]
        if item.get("type") not in INPUT_TYPES:
            fail(f"input {cid}: type must be one of {', '.join(INPUT_TYPES)}")
        parse = item.get("parse")
        if parse not in PARSERS:
            fail(f"input {cid}: unknown parse {parse!r}; expected one of {', '.join(PARSERS)}")
        if parse in ("choice", "choices") and not (isinstance(item.get("options"), list) and item["options"]
                                                  and all(isinstance(o, str) and o for o in item["options"])):
            fail(f"input {cid}: `options` must list the values it can take")
        names = item.get("option_names", {})
        if not isinstance(names, dict) or not all(
                isinstance(d, dict) and set(d) <= set(item.get("options", [])) and all(isinstance(v, str) for v in d.values())
                for d in names.values()):
            fail(f"input {cid}: `option_names` must map a language to the names of its `options`")
        if parse == "number" and not (isinstance(item.get("keywords"), list) and item["keywords"]):
            fail(f"input {cid}: a number needs `keywords` that stand next to it")
        _check_bounds(item, fail)
        if parse == "pattern":
            pat = item.get("pattern")
            if not isinstance(pat, str) or len(pat) > 200:
                fail(f"input {cid}: `pattern` must be a regular expression of at most 200 characters")
            try:
                if re.compile(pat).groups != 1:
                    fail(f"input {cid}: `pattern` must have exactly one group")
            except re.error as e:
                fail(f"input {cid}: bad pattern: {e}")
            why = _slow_pattern(pat)
            if why:
                fail(f"input {cid}: unsafe pattern: {why}, so matching could take exponential time")
        if item.get("depends_on"):
            fail(f"input {cid}: an input is the user's word and depends on nothing")
    for item in claims:
        cid = item["id"]
        if item.get("type") not in WORK_TYPES:
            fail(f"claim {cid}: type must be one of {', '.join(WORK_TYPES)}")
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            fail(f"claim {cid}: `depends_on` must be a list of ids")
        for d in deps:
            if d not in ids:
                fail(f"claim {cid}: depends on unknown id {d!r}")
            if d == cid:
                fail(f"claim {cid}: depends on itself")
        if "value" not in item:
            fail(f"claim {cid}: needs a `value`")
        refs: Set[str] = set()
        _check_expr(item["value"], f"claim {cid}", refs, fail, 0)
        for r in sorted(refs):
            if r not in ids:
                fail(f"claim {cid}: refers to unknown id {r!r}")
            if r not in deps:
                fail(f"claim {cid}: refers to {r} without listing it in depends_on")
    _topo(claims, fail)


def _is_text(e: Any) -> bool:
    """Whether `e` is one text in several languages: {"en": ..., "ko": ...}."""
    return isinstance(e, dict) and "en" in e and set(e) <= set(i18n.SUPPORTED) and all(
        isinstance(v, str) for v in e.values())


def _say(e: Any, lang: str) -> Any:
    """`e` with every text in several languages, at any depth, in `lang`."""
    if _is_text(e):
        return e.get(lang) or e["en"]
    if isinstance(e, list):
        return [_say(x, lang) for x in e]
    if isinstance(e, dict):
        return {k: _say(v, lang) for k, v in e.items()}
    return e


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and _finite(v)


def _finite(v: Any) -> bool:
    try:
        return math.isfinite(v)
    except OverflowError:  # an int too large for a float
        return False


def _check_bounds(item: Dict[str, Any], fail) -> None:
    """`min`, `max` and `currency` belong to number inputs, and the default obeys them."""
    cid = item["id"]
    named = [k for k in ("min", "max", "currency", "unit", "convert", "counts", "units", "phrases", "ways", "flag", "short", "measure") if k in item]
    if not named:
        return
    if item.get("parse") != "number":
        fail(f"input {cid}: `{named[0]}` belongs to number inputs only")
    for k in ("min", "max"):
        if k in item and not _is_number(item[k]):
            fail(f"input {cid}: `{k}` must be a finite number")
    if "currency" in item and not (isinstance(item["currency"], str) and re.fullmatch(r"[A-Z]{3}", item["currency"])):
        fail(f"input {cid}: `currency` must be a three-letter code, like KRW")
    if "unit" in item and item["unit"] != "%":
        fail(f"input {cid}: `unit` can only be \"%\"")
    if "measure" in item and item["measure"] != restated.YEARLY and (not isinstance(item["measure"], str) or quantity.measure(item["measure"]) is None):
        fail(f"input {cid}: `measure` must be a unit GOA knows, like \"cm\", \"hour\" or \"{restated.YEARLY}\"")
    for k in ("units", "phrases", "ways"):
        if not isinstance(item.get(k, []), list) or not all(isinstance(w, str) and w.strip() for w in item.get(k, [])):
            fail(f"input {cid}: `{k}` must be a list of words")
    if "measure" not in item and item.get("parse") == "number" and restated.base_unit(item) is None:
        aliases = [quantity.measure(w) for w in item.get("units", ()) if isinstance(w, str)]
        if aliases and all(aliases):
            fail(f"input {cid}: its units need a base unit declared with `measure`")
    for w in item.get("phrases", []):
        why = converted.check_phrase(w)
        if why:
            fail(f"input {cid}: phrase {w!r}: {why}")
    for w in item.get("ways", []):
        if w not in converted.WAYS:
            fail(f"input {cid}: unknown way {w!r}; expected one of {', '.join(converted.WAYS)}")
    convert = item.get("convert", {})
    if not isinstance(convert, dict) or not all(isinstance(w, str) and w.strip() and isinstance(r, list) and len(r) == 2 and all(
            _is_number(x) and x > 0 for x in r) for w, r in convert.items()):
        fail(f"input {cid}: `convert` must map a unit to [numerator, denominator], both above 0")
    low, high, default = item.get("min"), item.get("max"), item.get("default")
    if low is not None and high is not None and low > high:
        fail(f"input {cid}: `min` {low} is above `max` {high}")
    if _is_number(default) and ((low is not None and default < low) or (high is not None and default > high)):
        fail(f"input {cid}: the default {default} is outside `min` and `max`")


def _slow_pattern(pattern: str) -> str:
    """Why matching `pattern` could blow up with the length of the text, or "".

    Refused: a repeat of something that itself varies in length or offers alternatives ("(?:a+)+", "(?:a|ab)*",
    "(?:a?){30}"), two open-ended repeats side by side ("a*a*"), more than one repeated wildcard, and more than
    _MAX_REPEATS variable repeats. Some harmless patterns are refused too; every accepted one is quick."""
    repeats = (_sre.MAX_REPEAT, _sre.MIN_REPEAT)
    counts = {"repeat": 0, "wild": 0}

    def children(op, arg) -> Iterator[Any]:
        if op in repeats:
            yield arg[2]
        elif op is _sre.SUBPATTERN:
            yield arg[-1]
        elif op is _sre.BRANCH:
            yield from arg[1]
        elif op in (_sre.ASSERT, _sre.ASSERT_NOT):
            yield arg[1]
        elif op is _sre.GROUPREF_EXISTS:
            yield from (a for a in arg[1:] if a is not None)
        elif op not in (_sre.LITERAL, _sre.NOT_LITERAL, _sre.IN, _sre.ANY, _sre.AT, _sre.GROUPREF):
            for a in arg if isinstance(arg, (list, tuple)) else (arg,):  # atomic groups and possessive repeats
                if isinstance(a, _sre_parse.SubPattern):
                    yield a

    def walk(seq, inside: bool) -> str:
        open_ended = False
        for op, arg in seq:
            again = False
            if op in repeats:
                low, high = arg[0], arg[1]
                again = high > 3
                if low != high:
                    if inside:
                        return "a repeat inside a repeat"
                    counts["repeat"] += 1
                    if counts["repeat"] > _MAX_REPEATS:
                        return f"more than {_MAX_REPEATS} variable repeats"
                    if again and open_ended:
                        return "two repeats side by side"
                    if again and any(o in (_sre.ANY, _sre.NOT_LITERAL) for o, _ in arg[2]):
                        counts["wild"] += 1
                        if counts["wild"] > 1:
                            return "more than one repeated wildcard"
                open_ended = low != high and again
            elif op is not _sre.AT:
                open_ended = False
            if op is _sre.BRANCH and inside:
                return "alternatives inside a repeat"
            for sub in children(op, arg):
                why = walk(sub, inside or again)
                if why:
                    return why
        return ""

    return walk(_sre_parse.parse(pattern), False)


def _check_expr(e: Any, where: str, refs: Set[str], fail, depth: int) -> None:
    if depth > _MAX_DEPTH:
        fail(f"{where}: value nested deeper than {_MAX_DEPTH}")
    if isinstance(e, (int, float)) and not _finite(e):
        fail(f"{where}: {e!r} is not a finite number")
    if isinstance(e, (str, int, float, bool)) or e is None:
        return
    if isinstance(e, list):
        for x in e:
            _check_expr(x, where, refs, fail, depth + 1)
        return
    if not isinstance(e, dict):
        fail(f"{where}: unsupported value {e!r}")
    if _is_text(e):
        return
    ops = [k for k in e if k in OPS]
    if len(ops) != 1:
        unknown = [k for k in e if k not in OPS]
        fail(f"{where}: unknown operation {unknown[0] if unknown else '(none)'!r}; "
             f"expected one of {', '.join(sorted(OPS))}")
    op = ops[0]
    extra = [k for k in e if k != op and k not in OPS[op]]
    if extra:
        fail(f"{where}: operation {op!r} does not take {extra[0]!r}")
    arg = e[op]
    if op == "ref":
        if not isinstance(arg, str):
            fail(f"{where}: `ref` takes a claim id")
        refs.add(arg)
        return
    if op == "const":
        return
    if op in ("sub", "lte", "gte", "eq", "div", "pow", "money", "cash") and not (isinstance(arg, list) and len(arg) == 2):
        fail(f"{where}: `{op}` takes two values")
    if op == "round" and isinstance(arg, list) and not (
            len(arg) == 2 and type(arg[1]) is int and 0 <= arg[1] <= 10):
        fail(f"{where}: `round` takes a value or [value, digits] with 0 to 10 digits")
    if op == "ceil" and isinstance(arg, list):
        fail(f"{where}: `ceil` takes one value")
    if op == "if" and not (isinstance(arg, list) and len(arg) == 3):
        fail(f"{where}: `if` takes [condition, then, else]")
    if op == "format":
        if not isinstance(arg, str) and not _is_text(arg):
            fail(f"{where}: `format` takes a template string, or one per language as {{\"en\": ..., \"ko\": ...}}")
        args = e.get("args", {})
        if not isinstance(args, dict):
            fail(f"{where}: `format` args must be an object of name -> value")
        for template in [arg] if isinstance(arg, str) else arg.values():
            for key in _PLACEHOLDER.findall(template):
                if key not in args:
                    fail(f"{where}: template names {{{key}}} but args has no {key!r}")
            if re.search(r"\{(?![A-Za-z_][A-Za-z0-9_]*\})", template.replace("{{", "").replace("}}", "")):
                fail(f"{where}: templates take only {{name}} placeholders")
        for v in args.values():
            _check_expr(v, where, refs, fail, depth + 1)
        return
    if op == "lookup":
        if not isinstance(e.get("table"), dict):
            fail(f"{where}: `lookup` needs a `table` object")
        for v in e["table"].values():
            _check_expr(v, where, refs, fail, depth + 1)
        if "default" in e:
            _check_expr(e["default"], where, refs, fail, depth + 1)
    if op == "filter":
        w = e.get("where")
        if not isinstance(w, dict) or not isinstance(w.get("field"), str) or \
                [k for k in w if k not in _WHERE] or sum(k in w for k in ("has", "lte", "gte", "eq")) != 1:
            fail(f"{where}: `filter` needs `where` with a `field` and one of has, lte, gte, eq")
        for k in ("has", "lte", "gte", "eq"):
            if k in w:
                _check_expr(w[k], where, refs, fail, depth + 1)
        if "pick" in e and not isinstance(e["pick"], str):
            fail(f"{where}: `pick` names one field")
    if op == "join" and "sep" in e and not isinstance(e["sep"], str):
        fail(f"{where}: `sep` must be a string")
    _check_expr(arg, where, refs, fail, depth + 1)


def _topo(claims: List[Dict[str, Any]], fail) -> List[str]:
    """Claim ids so that each comes after the work claims it depends on; a cycle is refused. A loop, not recursion:
    a long chain must not exhaust the stack."""
    ids = {c["id"] for c in claims}
    work = {c["id"]: [d for d in c.get("depends_on", []) if d in ids] for c in claims}
    order: List[str] = []
    done: Set[str] = set()
    for c in claims:
        if c["id"] in done:
            continue
        path, on_path, edges = [c["id"]], {c["id"]}, [iter(work[c["id"]])]
        while path:
            nxt = next(edges[-1], None)
            if nxt is None:
                edges.pop()
                cid = path.pop()
                on_path.discard(cid)
                done.add(cid)
                order.append(cid)
            elif nxt in on_path:
                fail(f"dependency cycle: {' -> '.join(path[path.index(nxt):] + [nxt])}")
            elif nxt not in done:
                path.append(nxt)
                on_path.add(nxt)
                edges.append(iter(work[nxt]))
    return order


# --- evaluation ---------------------------------------------------------------------
def _num(v: Any) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, list):  # a Constraint the 3-way merge kept twice: the strictest (smallest) one counts
        nums = [_num(x) for x in v]
        return min(nums) if nums else 0
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0


def _tidy(x: Any) -> Any:
    """A computed number: finite or CalcError, an int when it is whole, without binary noise (0.1 * 3 is 0.3)."""
    if not _finite(x):
        raise CalcError("range")
    if isinstance(x, float):
        x = float(f"{x:.12g}") if abs(x) < 1e12 else x
        return int(x) if x.is_integer() else x
    return x


def _calc(op: str, a: Any, b: Any) -> Any:
    """div and pow in floating point, so no input can start a huge integer computation."""
    try:
        if op == "div":
            return _tidy(a / b)
        out = float(a) ** float(b)
    except ZeroDivisionError:
        raise CalcError("zero") from None
    except OverflowError:
        raise CalcError("range") from None
    if isinstance(out, complex):  # a root of a negative number
        raise CalcError("range")
    return _tidy(out)


def _list(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    if v is None or v == "":
        return []
    return [v]


class _Option(str):
    """The value of a choice with the name an answer gives it; it compares as the value."""
    shown = ""


def _show(v: Any) -> str:
    if isinstance(v, _Option):
        return v.shown
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return i18n.number(v)
    if isinstance(v, list):
        return ", ".join(_show(x) for x in v)
    return str(v)


def evaluate(e: Any, env: Dict[str, Any], lang: str = "en") -> Any:
    """The value of a checked expression, with `env` holding the current value of each referenced claim."""
    if not isinstance(e, dict):
        return [evaluate(x, env, lang) for x in e] if isinstance(e, list) else e
    if _is_text(e):
        return _say(e, lang)
    op = next(k for k in e if k in OPS or k in EXTRA)
    arg = e[op]
    if op in EXTRA:
        return EXTRA[op](evaluate(arg, env, lang), lang)
    if op == "const":
        return _say(arg, lang)
    if op == "ref":
        return env.get(arg)
    if op == "format":
        args = {k: _show(evaluate(v, env, lang)) for k, v in e.get("args", {}).items()}
        return _PLACEHOLDER.sub(lambda m: args[m.group(1)], _say(arg, lang)).replace("{{", "{").replace("}}", "}")
    if op == "lookup":
        key = evaluate(arg, env, lang)
        key = key[0] if isinstance(key, list) and key else key
        table = e["table"]
        if str(key) in table:
            return evaluate(table[str(key)], env, lang)
        return evaluate(e.get("default"), env, lang)
    if op == "if":
        cond, then, other = arg
        return evaluate(then, env, lang) if evaluate(cond, env, lang) else evaluate(other, env, lang)
    val = evaluate(arg, env, lang)
    if op in ("sum", "mul", "min", "max"):
        items = [x for v in _list(val) for x in _list(v)]
        nums = [_num(x) for x in items]
        if op == "sum":
            return _tidy(sum(nums))
        if op == "mul":
            out = 1
            for n in nums:
                out *= n
            return _tidy(out)
        return _tidy((min if op == "min" else max)(nums)) if nums else 0
    if op == "sub":
        return _tidy(_num(val[0]) - _num(val[1]))
    if op == "money":
        return _money(val, lang)
    if op == "cash":   # [amount, currency code or None]: there is no part of a won, and none of a cent
        return evaluate({"round": [_num(val[0]), 0 if str(val[1] or "KRW") in ("KRW", "JPY") else 2]}, env, lang)
    if op in ("div", "pow"):
        return _calc(op, _num(val[0]), _num(val[1]))
    if op == "ceil":
        return math.ceil(_tidy(_num(val)))
    if op == "round":
        x, digits = (val[0], arg[1]) if isinstance(arg, list) else (val, 0)
        return _tidy(float(Decimal(repr(_tidy(_num(x)))).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP))
                     if abs(_num(x)) < 1e15 else _num(x))
    if op in ("lte", "gte", "eq"):
        a, b = val
        if op == "eq":
            return str(a) == str(b) if not isinstance(a, (int, float)) else _num(a) == _num(b)
        return _num(a) <= _num(b) if op == "lte" else _num(a) >= _num(b)
    if op == "count":
        return len(_list(val))
    if op == "join":
        return e.get("sep", ", ").join(_show(x) for x in _list(val))
    if op == "filter":
        w = e["where"]
        field = w["field"]
        test = next(k for k in ("has", "lte", "gte", "eq") if k in w)
        want = evaluate(w[test], env, lang)
        out = []
        for item in _list(val):
            got = item.get(field) if isinstance(item, dict) else item
            if test == "has":
                wanted = {str(x) for x in _list(want)}
                ok = bool(wanted & {str(x) for x in _list(got)})
            elif test == "eq":
                ok = str(got) == str(want[0] if isinstance(want, list) and want else want)
            else:
                ok = _num(got) <= _num(want) if test == "lte" else _num(got) >= _num(want)
            if ok:
                out.append(item.get(e["pick"]) if isinstance(item, dict) and "pick" in e else item)
        return out
    raise SpecError(f"unknown operation {op!r}")  # checked at load: never reached


# --- reading numbers ----------------------------------------------------------------
# A run of digits with the commas and points inside it; what kind of number it is, is decided in `_split_run`.
_RUN = re.compile(r"\d+(?:[.,]\d+)*")
_WELL_FORMED = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_SCALE_WORD = re.compile(r"\s*(천만|백만|십만|만|천|억|k(?![a-z])|m(?![a-z])|thousand\b|million\b|mil\b)")
_SCALE = {"천": 10 ** 3, "만": 10 ** 4, "십만": 10 ** 5, "백만": 10 ** 6, "천만": 10 ** 7, "억": 10 ** 8,
          "k": 10 ** 3, "thousand": 10 ** 3, "m": 10 ** 6, "mil": 10 ** 6, "million": 10 ** 6}
_KO_SCALE = ("천", "만", "십만", "백만", "천만", "억")
# Unit words name what the number right before them counts: "60명", "2,000,000 won". They bind to nothing else.
UNITS = frozenset(("원", "won", "krw", "명", "%", "percent", "달러", "usd", "dollars", "개", "건", "개월", "시간",
                   "hours", "주", "weeks", "일", "days", "명분", "인분", "년", "years", "year", "퍼센트", "프로"))
# Words that close a clause: a number never binds to a keyword across one.
_CLAUSE = re.compile(r"[,;.!?\n]|\band\b|\bbut\b|\bthen\b|\bplus\b|그리고|하고|이고|및|또한")
_GAP_MAX = 24  # characters between a keyword and its number, as before
_LOOK_BACK = 24  # characters before a number that can change what it means
_MINUS = "-−"
_DASH = r"[-−–—~〜∼～]"
_CURRENCIES = {"$": "USD", "us$": "USD", "usd": "USD", "달러": "USD", "불": "USD", "dollar": "USD", "dollars": "USD",
               "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "유로": "EUR", "£": "GBP", "gbp": "GBP",
               "pounds": "GBP", "pound": "GBP", "파운드": "GBP", "¥": "JPY", "jpy": "JPY", "yen": "JPY", "엔": "JPY", "위안": "CNY",
               "cny": "CNY", "yuan": "CNY", "₩": "KRW", "krw": "KRW", "won": "KRW", "원": "KRW"}
_MONEY_BEFORE = re.compile(r"(us\$|[$€£¥₩]|(?<![a-z])(?:usd|eur|gbp|jpy|cny|krw))\s?$")
_MONEY_AFTER = re.compile(r"\s*(달러|유로|파운드|(?:불|엔|위안)(?![가-힣]{2})|(?:usd|dollars?|eur|euros?|gbp|pounds?"
                          r"|jpy|yen|cny|yuan)(?![a-z]))")
_MONEY_AFTER_WON = re.compile(r"\s?(?:원|won\b|krw\b)")
_CHANGES = re.compile(r"\b(?:chang|rais|lower|increas|decreas|reduc|cut|bump|mov|switch|updat|adjust)\w*|\bgo(?:ing)?\b")
_KO_JOSA = r"(?:은|는|이|가|을|를|도)?"


class Called(str):
    """A name of an input that is also a unit word ("hours", "시간") in a formula of the user's own: it is a name there."""


class _Num(NamedTuple):
    start: int
    end: int
    value: Any              # None: it is written in a way that names no single number
    currency: str = ""      # the currency said with it
    told: bool = True       # whether an unreadable one is reported (a date or a version is not)


def _split_run(run: str) -> List[Tuple[int, int, bool]]:
    """(start, end, well formed) of the numbers in one run of digits, commas and points."""
    if _WELL_FORMED.fullmatch(run):
        return [(0, len(run), True)]
    if len(run) > 60:
        return [(0, len(run), False)]
    # "250000,80000": a comma between two whole numbers when neither side can be a group of the other's thousands
    for m in re.finditer(",", run):
        left, right = run[:m.start()], run[m.end():]
        if (_WELL_FORMED.fullmatch(left) and _WELL_FORMED.fullmatch(right) and not right.startswith("0")
                and min(sum(c.isdigit() for c in x.split(".")[0]) for x in (left, right)) > 3):
            return [(0, m.start(), True), (m.end(), len(run), True)]
    return [(0, len(run), False)]


def _amount(digits: str, scale: str) -> Any:
    if len(digits) > 40:  # no such quantity: over every limit, and never turned into a huge integer
        return math.inf
    x = Decimal(digits.replace(",", "")) * _SCALE.get(scale, 1)
    return int(x) if x == x.to_integral_value() else float(x)


def _runs(t: str) -> List[Tuple[int, int, bool, Optional[numerals.Word]]]:
    """(start, end, well formed, number word or None) of every number in `t`, digits and Korean words, in order."""
    out: List[Tuple[int, int, bool, Optional[numerals.Word]]] = []
    for run in _RUN.finditer(t):
        for i, (ps, pe, good) in enumerate(_split_run(run.group())):
            before = t[max(0, run.start() - _LOOK_BACK):run.start()]
            if i == 0 and re.search(r"[a-z]$", before) and not _MONEY_BEFORE.search(before):
                continue  # part of a name: "v2", "mp3"
            out.append((run.start() + ps, run.start() + pe, good, None))
    english = numerals.find_en(t)
    if english:
        out = sorted([*out, *((w.start, w.end, True, w) for w in english)], key=lambda r: r[0])
    if re.search(r"[가-힣]", t):
        out += [(w.start, w.end, w.value is not None, w) for w in numerals.find(t)]
        out.sort(key=lambda r: r[0])
    return out


def _raw_tokens(t: str) -> List[Tuple[_Num, str]]:
    """Every number in `t` with its scale word, each on its own."""
    out: List[Tuple[_Num, str]] = []
    for start, end, good, word in _runs(t):
        before = t[max(0, start - _LOOK_BACK):start]
        digits = t[start:end]
        if digits.count(".") > 1:  # "2.4.1", "192.168.0.1"
            out.append((_Num(start, end, None, told=False), ""))
            continue
        scale_m = None if word else _SCALE_WORD.match(t, end)
        scale = word.scale if word else scale_m.group(1) if scale_m else ""
        end = scale_m.end() if scale_m else end
        currency = ""
        money = _MONEY_BEFORE.search(before)
        if money:
            currency = _CURRENCIES[money.group(1)]
            start -= len(before) - money.start()
        after = _MONEY_AFTER.match(t, end)
        if after:
            currency = _CURRENCIES[after.group(1)]
        value = word.value if word else _amount(digits, scale) if good else None
        if re.search(r"(?:^|\s)\.$", t[max(0, start - 2):start]):  # ".5"
            value, start = None, start - 1
        sign = t[start - 1] if start else ""
        if sign and sign in _MINUS and digits:
            lead = t[start - 2] if start > 1 else " "
            if lead.isspace() or lead in "(:=,[":
                value, start = None if value is None else -value, start - 1
            elif not (out and _RANGE_GAP.fullmatch(t[out[-1][0].end:start])):
                value, start = None, start - 1  # "수량-5": a dash or a minus sign
        else:
            before = t[max(0, start - _LOOK_BACK):start]
            word = re.search(r"(?:(?<![a-z])(?:minus|negative)|마이너스)\s*$", before)
            if word:
                value, start = None if value is None else -value, start - len(before) + word.start()
        told = True
        if re.match(r"\s*(?:배(?![가-힣])|배(?:로|까지|만큼)|times\b)|x(?![a-z])", t[end:]):
            value = None  # "2배로": a factor, not an amount
        elif numerals.goes_on(t, end):
            value = None  # "3천백억": only the front part would be read
        elif re.match(r"\s?번째|(?:st|nd|rd|th)\b", t[end:]):
            value, told = None, False
        out.append((_Num(start, end, value, currency, told), scale))
    return out


_UNIT_GAP = r"\s*(?:" + "|".join(sorted(map(re.escape, UNITS | {"units", "people", "guests"}), key=len,
                                        reverse=True)) + r")?"
_RANGE_GAP = re.compile(rf"{_UNIT_GAP}\s*{_DASH}\s*")


def _tokens(t: str) -> List[_Num]:
    """Every number in `t`: "1억 5천만" is one number; a range or a fraction is one that cannot be read."""
    out: List[Tuple[_Num, str]] = []
    for num, scale in _raw_tokens(t):
        prev, prev_scale = out[-1] if out else (None, "")
        if prev is None:
            out.append((num, scale))
            continue
        gap = t[prev.end:num.start]
        whole = prev.value is not None and num.value is not None and num.value >= 0
        if whole and prev_scale in _KO_SCALE and not gap.strip() and prev.value > 0 and num.value < _SCALE[prev_scale] \
                and (scale in _KO_SCALE and _SCALE[scale] < _SCALE[prev_scale]
                     or not scale and re.fullmatch(r"\d{4}", t[num.start:num.end])
                     and re.match(r"\s*원", t[num.end:])):  # "1억 5천만", "3만 5000원"
            out[-1] = (_Num(prev.start, num.end, prev.value + num.value, num.currency or prev.currency), scale or "원")
            continue
        joined = None  # told, or not, as an amount that cannot be read
        signed = t[num.start] in _MINUS
        if re.fullmatch(r"\s*[/⁄]\s*|\s*분의\s*", gap):
            joined = prev.value is not None  # "1/2"; "2026/12/25" is a date
        elif _RANGE_GAP.fullmatch(gap) or signed and not gap.strip():
            joined = prev.value is not None  # "20-30", "20개~30개"; "2026-12-25" is a date
        elif re.fullmatch(_UNIT_GAP + r"\s*부터\s*", gap):
            joined = True
        elif re.fullmatch(_UNIT_GAP + r"\s*에서\s*", gap):
            if re.match(_UNIT_GAP + r"\s*(?:으로|로)(?![가-힣])", t[num.end:]):
                out[-1] = (num, scale)  # "20개에서 30개로": moved away from the first
                continue
            joined = True
        elif re.fullmatch(_UNIT_GAP + r"\s*to\s*", gap):
            if _CHANGES.search(t):
                out[-1] = (num, scale)
                continue
            joined = True
        elif re.fullmatch(_UNIT_GAP + r"\s*and\s*", gap) and re.search(
                r"\bbetween\s*$", t[max(0, prev.start - _LOOK_BACK):prev.start]):
            joined = True
        if joined is None:
            out.append((num, scale))
        else:
            out[-1] = (_Num(prev.start, num.end, None, told=joined), "")
    return [n for n, _ in out]


# "30개로, 아니 40개로" and "30개로 바꿨다가 다시 20개로": the first amount is taken back by the next one.
_TOOK_BACK = (r"(?:(?:으로|로)?\s*(?:(?:바꿔|해|변경해|고쳐)\s?(?:줘|주세요)?)?\s*[,.…]*\s*(?:아니(?:다|야|지)?(?![가-힣])|아냐|아뇨|\bno\b|\bwait\b|\bactually\b"
              r"|\bi mean\b|\bmake that\b|\bsorry\b)|(?:으로|로)?\s*(?:바꿨|했|고쳤|변경했|올렸|내렸|늘렸|줄였|하려)다가)")


def _without_dropped(t: str, words: List[str]) -> str:
    """`t` with the amounts it turns down blanked out: "20개 말고 30개", "not 20 but 30", "30 instead of 20".

    The blanks are bounded: three runs of them side by side would try every way to share out a long one."""
    unit = r"\s{0,8}(?:" + "|".join(sorted(map(re.escape, set(words) | UNITS), key=len, reverse=True)) + r")?"
    for num in _tokens(t):
        after = re.match(unit + rf"\s{{0,8}}{_KO_JOSA}\s{{0,8}}(?:말고|아니라|아니고|대신(?:에)?)", t[num.end:])
        lead = t[max(0, num.start - _LOOK_BACK):num.start]
        before = re.search(r"(?:(?<!why )\bnot|\binstead of|\brather than)\s+$", lead)
        taken_back = None if after or before else re.match(unit + r"\s{0,8}" + _TOOK_BACK, t[num.end:])
        if taken_back and re.search(r"\d", re.split(r"[.!?\n](?:\s|$)", t[num.end + taken_back.end():])[0]):
            after = taken_back
        if not after and not before:
            continue
        start = num.start - len(lead) + before.start() if before else num.start
        end = num.end + (after or re.match(unit + r"(?:\s*,?\s*but\b)?", t[num.end:])).end()
        t = t[:start] + " " * (end - start) + t[end:]
    return t


_IS_SET = re.compile(r"\s?(?:to|is|are|=|:)(?![a-z])|(?:을|를|은|는|이|가)(?![가-힣])")
_COUNTED = re.compile(r"[\d₩$천만억k%]\s?$|[가-힣a-z]$")


def _set_by_name(t: str, start: int, end: int) -> bool:
    """Whether the unit word there is the name of an input that gets a value ("change the days to 8"), not what a number
    before it counts ("8 days to go")."""
    return _IS_SET.match(t, end) is not None and not _COUNTED.search(t[max(0, start - 3):start])


def _keyword_hits(t: str, keywords: List[Tuple[str, List[str]]]) -> List[Tuple[int, int, str, bool]]:
    """(start, end, input id, is unit) of every keyword in `t`; a hit inside a longer one is dropped. A word two
    inputs share is a hit of both, so the number next to it stays ambiguous."""
    hits = []
    for cid, words in keywords:
        for w in words:
            if w not in t:
                continue   # most words are not there: none of them needs a pattern
            if re.search(r"[a-z0-9]", w):
                pat = rf"(?<![a-z]){re.escape(w)}(?![a-z])"
            else:
                pat = re.escape(w)
            unit = w in UNITS and not isinstance(w, Called)
            for m in re.finditer(pat, t):
                hits.append((m.start(), m.end(), cid, unit and not (len(w) > 1 and _set_by_name(t, m.start(), m.end()))))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    kept: List[Tuple[int, int, str, bool]] = []
    for h in hits:
        if kept and h[0] < kept[-1][1] and h[:2] != kept[-1][:2]:
            continue
        if h not in kept:
            kept.append(h)
    return kept


def bind_numbers(t: str, keywords: List[Tuple[str, List[str]]], known: Iterable[str] = ()) -> Dict[str, Tuple[_Num, str]]:
    """Input id -> (number, its words) for the number inputs `t` (lowercased) names, readable or not.

    A number binds to a keyword next to it in the same clause, with no other number or keyword between: a unit
    word ("명", "won") only to the number right before it, any other keyword on either side. The closest binding
    wins; when two bindings tie and disagree, neither is read (ambiguous -> None). Each number goes to one input.
    `known`: the inputs whose value was read already."""
    t = _without_dropped(t, [w for _, words in keywords for w in words])
    every = _tokens(t)
    nums = [n for n in every if n.value is not None or n.told]
    if not nums:
        return {}
    hits = _keyword_hits(t, keywords)
    # a number token must not be inside a keyword ("2m" read as a keyword) or vice versa
    spans = sorted((n.start, n.end) for n in every)
    begins, reach = [a for a, _ in spans], list(itertools.accumulate((b for _, b in spans), max))   # how far the tokens up to each one go
    hits = [h for h in hits for k in [bisect.bisect_left(begins, h[1])] if not k or reach[k - 1] <= h[0]]
    marks = sorted({(n.start, n.end) for n in every} | {(h[0], h[1]) for h in hits})
    cands = []  # (rank, gap, number index, input id)
    starts, longest = [h[0] for h in hits], max((h[1] - h[0] for h in hits), default=0)
    for ni, num in enumerate(nums):
        s, e = num.start, num.end
        # what stands past the next number or keyword on either side can not be meant: only those near are looked at
        at = bisect.bisect_left(marks, (e, 0))
        after = min((b for _, b in marks[at:at + 1]), default=len(t))
        at = bisect.bisect_left(marks, (s, 0))
        before = max((a for a, b in marks[max(0, at - 2):at] if b <= s), default=0)
        for ks, ke, cid, unit in hits[bisect.bisect_left(starts, before - longest):bisect.bisect_right(starts, after)]:
            if ks >= e:
                gap_s, gap_e = e, ks
            elif ke <= s and not unit:
                gap_s, gap_e = ke, s
            else:
                continue
            gap = " ".join(t[gap_s:gap_e].split())
            if len(gap) > _GAP_MAX or _CLAUSE.search(t[gap_s:gap_e]) or re.search(r"\d", gap):
                continue
            at = bisect.bisect_left(marks, (gap_s, 0))
            if any(b <= gap_e for _, b in itertools.takewhile(lambda m: m[0] <= gap_e, itertools.islice(marks, at, None))):
                continue  # another number or keyword stands between
            if unit and gap:
                continue
            rank = 0 if unit else (1 if len(gap) <= 2 else 2)
            cands.append((rank, len(gap), ni, cid, int(ks >= e)))
        # "배송비 3만원": the name right before it says whose money it is, whatever input "원" alone would mean
        mine = {c[3] for c in cands if c[2] == ni and c[0] == 1}
        if len(mine) == 1 and re.match(r"\s?(?:원|won\b|krw\b)", t[e:e + 5]):
            cands = [c for c in cands if c[2] != ni or c[0] != 0 or c[3] in mine]
    cands.sort()
    out: Dict[str, Tuple[_Num, str]] = {}
    used_n: Set[int] = set()
    used_i: Set[str] = set()
    for rank, gap, ni, cid, after in cands:
        if ni in used_n or cid in used_i:
            continue
        tied = [c for c in cands if c[:3] == (rank, gap, ni) and c[3] not in used_i]
        led = [c for c in tied if not c[4]]
        if len(tied) == 2 and len(led) == 1 and any(x[3] in known or c[3] == x[3] and c[2] != ni and c[2] not in used_n and not c[4] for x in tied if x[4] for c in cands):
            cid = led[0][3]   # "키 1.72m 몸무게 70kg": each name comes before its number
            tied = led
        rivals = [c for c in cands if not (len(tied) == 1 and c[2] == ni) and c[:2] == (rank, gap) and c[2] not in used_n and c[3] not in used_i
                  and ((c[3] == cid and nums[c[2]].value != nums[ni].value) or (c[2] == ni and c[3] != cid))]
        used_n.add(ni)
        used_i.add(cid)
        if rivals:
            for c in rivals:
                used_n.add(c[2])
                used_i.add(c[3])
            _log.debug("number %r is ambiguous between %s; not read", nums[ni].value,
                       sorted({cid, *[c[3] for c in rivals]}))
            continue
        out[cid] = (nums[ni], t[nums[ni].start:nums[ni].end].strip())
    return out


def read_numbers(t: str, keywords: List[Tuple[str, List[str]]]) -> Dict[str, Any]:
    """Input id -> value for the number inputs `t` names (see `bind_numbers`), without what names no one number."""
    return {cid: num.value for cid, (num, _) in bind_numbers(t, keywords).items() if num.value is not None}


_WON = {"원", "won", "krw"}
DEFAULT = "default"  # the `source_ref` of an input nobody set: the answer says which ones stand on it


def _clip(words: str, n: int = 24) -> str:
    return words if len(words) <= n else words[:n - 1] + "…"


# A unit no input takes for its own: a pack of things, or a stretch of time where another one is counted.
_PACKS = "박스|상자|세트|묶음|팩|다스|케이스|팔레트|boxes|box|sets?|packs?|dozens?|dozen|cases?|pallets?"
_TIMES = "개월|달|년|주|일|시간|분|years?|months?|weeks?|days?|hours?|minutes?"
_UNIT_AFTER = re.compile(rf"\s?({_PACKS}|{_TIMES})(?=(?:으로|로|이|은|는|을|를|이면|짜리|간|동안|이고|에|씩|만)?(?:[\s,.!?)]|$))")
_PAIR = re.compile(r"\s*(?P<unit>[^\W\d_]{1,8}?|%)?\s*(?P<how>아니면|또는|혹은|이나|나|이랑|랑|하고|와|과|및|or|and)\s+$")
_NO_AMOUNT = re.compile(r"\s?(?:번|차|호|월|층|시(?!간)|분기|학년|기(?![가-힣])|판|회차|st\b|nd\b|rd\b|th\b|am\b|pm\b)")


class _Scan(NamedTuple):
    """What the numbers of one text (lowercased) say, whatever the state is."""
    text: Optional[str]
    read: Dict[str, Any]                          # input id -> number
    refused: List[Tuple[str, str, str, Any]]      # (input id, its words, why, the limit)
    changes: List[relative.Change]                # "10개 늘려줘": what they come to depends on the value there is
    loose: List[Tuple[str, _Num]] = []            # numbers no input took, with their words
    strange: List[str] = []                       # what is given to a name this work does not know ("배송비 3000원")
    notes: List[Tuple[str, str]] = []             # what was converted, in Korean and in English (goa.converted)
    spans: List[Tuple[int, int]] = []             # the words goa.converted read them from


# --- the skill ------------------------------------------------------------------------
class SpecSkill(Skill):
    """A Skill defined by a checked JSON spec (see the module docstring)."""

    settled = True

    def __init__(self, spec: Dict[str, Any], lang: str = "en", source: str = ""):
        super().__init__(lang)
        self.spec, self.source = spec, source
        self.name = spec["name"]
        self.inputs = list(spec.get("inputs", []))
        self.work = {c["id"]: c for c in spec["claims"]}
        self.order = _topo(spec["claims"], lambda msg: (_ for _ in ()).throw(SpecError(msg)))
        self.produces = tuple(self.order)
        self.triggers = [t.lower() for t in spec["triggers"]]
        self.unless = [t.lower() for t in spec.get("unless", ())]   # phrases of other work a trigger is part of
        self.yields = [t.lower() for t in spec.get("yields", ())]   # other work whose conditions a trigger is one of
        words = set(self.triggers)
        for i in self.inputs:
            words.update(k.lower() for k in i.get("keywords", []))
            words.update(o.lower() for o in i.get("options", []))
        for item in self.inputs + spec["claims"]:
            lab = item.get("label")
            words.update(str(v).lower() for v in (lab.values() if isinstance(lab, dict) else [lab]) if v)
        self._mention_words = sorted(w.strip() for w in words if w and w.strip())
        title = spec.get("title", self.name)
        self._titles = {str(v).lower().strip() for v in (title.values() if isinstance(title, dict) else [title])}
        self._items = {i["id"]: i for i in self.inputs}
        # an input is also called by its label ("상환 기간을 20으로"), which wins over a shorter word inside it
        self._num_keywords = [(i["id"], self._number_words(i)) for i in self.inputs if i["parse"] == "number"]
        self._percents = [i["id"] for i in self.inputs if i["parse"] == "number" and (
            i.get("unit") == "%" or {"%", "percent"} & set(i["keywords"]))]
        self._computed: Optional[List[Tuple[str, List[str]]]] = None
        self._num_cache: _Scan = _Scan(None, {}, [], [])
        # values stored as text that hold a list: an input with several options, or a filtered list
        self._lists = {i["id"] for i in self.inputs if i["parse"] == "choices"} | {
            c["id"] for c in spec["claims"] if isinstance(c["value"], dict) and "filter" in c["value"]}

    # what text is this skill's
    @staticmethod
    def _has(text: str, word: str) -> bool:
        if word not in text:   # most words of most specs: no pattern is looked up for them
            return False
        if re.search(r"[A-Za-z0-9]", word):
            return re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text) is not None
        return True  # Korean and other scripts: particles attach to the word

    def heads(self, text: str) -> bool:
        head = re.match(r"[^:：\n]{1,40}[:：]", text.lstrip()[:41])
        if head is None:
            return False
        name = re.sub(r"^\W+|\s*계산(?:해\s?줘)?\s*$", "", head.group()[:-1].lower()).strip()
        return name in self._titles

    def owns(self, text: str) -> bool:
        """Whether a message asks for this work; the last one is remembered, as many readers ask about the same message."""
        last = getattr(self, "_owned", None)
        if last is None or last[0] != text:
            last = self._owned = (text, self._owns(text))
        return last[1]

    def _owns(self, text: str) -> bool:
        t = text.lower()
        for phrase in self.unless:
            t = t.replace(phrase, " ")
        if any(self._has(t, w) for w in self.yields):
            return False
        if self.heads(t) or len(t) <= 44 and t.strip(" .!?") in self._titles:   # what GOA itself calls this work
            return True
        return any(self._has(t, w) for w in self.triggers)

    def mentions(self, text: str) -> bool:
        t = text.lower()
        return any(self._has(t, w) for w in self._mention_words)

    def title(self, text: str) -> str:
        title = self.spec.get("title", self.name)
        if isinstance(title, dict):
            return title.get(self.lang) or title.get("en") or self.name
        return str(title)

    def peers(self) -> Sequence["SpecSkill"]:
        """The skills of the conversation, for the work that leans on a value of this one (see goa.links)."""
        return ()

    @property
    def kind_title(self) -> str:
        """What this work is called, in one or two words, without the values of its title."""
        t = self.spec.get("title", self.name)
        t = str(t.get(self.lang) or t.get("en") if isinstance(t, dict) else t)
        return re.sub(r"\s*[({].*$", "", t).strip() or self.name

    def on(self, state: State) -> "SpecSkill":
        links.heal(self, state)
        return self

    def names(self, cid: str) -> List[str]:
        if rules.input_of(cid) in self._items:
            return [f"{self.label(rules.input_of(cid))} " + (("원래 값" if self.lang == "ko" else "own value") if ".own" in cid else "규칙" if self.lang == "ko" else "rule")]
        if links.fed(cid) in self._items:
            return [f"{self.label(links.fed(cid))} " + ("출처" if self.lang == "ko" else "source")]
        item = self.work.get(cid) or self._items.get(cid, {})
        lab = item.get("label")
        full = [str(v) for v in (lab.values() if isinstance(lab, dict) else [lab]) if v]
        # "예비비(%)" is called "예비비" too
        full += [short for short in (re.sub(r"\s*\([^)]*\)$", "", v) for v in full) if short and short not in full]
        words = {w for v in full for w in v.lower().split()}
        # an input's keyword that is a word of its label is its short name: "인원" for "참석 인원", never a unit
        return full + [k for k in item.get("keywords") or () if k.lower() in words and k not in full]

    def called(self, cid: str) -> List[str]:
        words = [w.lower() for w in self._items.get(cid, {}).get("keywords") or () if self._items[cid]["parse"] == "number"]
        others = {w for other, ws in self._num_keywords for w in ws if other != cid}
        return [w for w in words if len(w) > 1 and w not in UNITS and w not in others and not re.search(r"[%₩$]", w)]

    def _number_words(self, item: Dict[str, Any]) -> List[str]:
        words = [k.lower() for k in item["keywords"]]
        if item["id"] in self._items and {"%", "percent"} & set(words):
            words += ["퍼센트", "프로"]
        words += [w.lower() for w in item.get("convert", {})]
        return list(dict.fromkeys(words + [n.lower() for n in self.names(item["id"])]))

    def label(self, cid: str) -> str:
        cid = canonical_id(cid)
        item = self.work.get(cid) or self._items.get(cid, {})
        lab = item.get("label", cid)
        if isinstance(lab, dict):
            return lab.get(self.lang) or lab.get("en") or cid
        return str(lab)

    def start_facts(self, text: str) -> Dict[str, Any]:
        return {"first_step": self.label(self.order[0]), "intent": "plan"}

    # reading a request
    def _read(self, item: Dict[str, Any], text: str) -> Optional[Any]:
        t, parse = text.lower(), item["parse"]
        if parse == "number":
            return self._numbers(t).read.get(item["id"])
        if parse == "pattern":
            m = re.search(item["pattern"], text[:_PATTERN_TEXT], re.IGNORECASE)
            return m.group(1) if m else None
        called = item.get("option_names", {})
        hits = [(min(t.find(w) for w in words), o) for o in item["options"]
                for words in [[w for w in (o.lower(), *(d[o].lower() for d in called.values() if len(d.get(o, "")) > 1)) if self._has(t, w)]] if words]
        if not hits:
            return None
        if parse == "choice":
            return min(hits)[1]
        return [o for o in item["options"] if any(o == h for _, h in hits)]

    def _numbers(self, t: str) -> _Scan:
        """What every number of `t` (lowercased) says; one number goes to one input only."""
        cache = self._num_cache  # one tuple, swapped whole: safe when steps of two requests read at once
        if cache.text != t:
            read: Dict[str, Any] = {}
            refused: List[Tuple[str, str, str, Any]] = []
            left, beside = t, []  # type: str, List[str]
            said = converted.Got({}, [], [], [])
            owned = bool(self._num_keywords) and self.owns(t)
            measured = restated.readings(self, t) if self._num_keywords else []
            sizes = [r for r in measured if r.named or owned]
            changes, unit_refused = self._measured_changes(t, measured)
            refused.extend(unit_refused)
            for c in changes:
                left = left[:c.start] + " " * (c.end - c.start) + left[c.end:]
            relative_spans = [(c.start, c.end) for c in changes]
            sizes = [r for r in sizes if not any(a < r.end and r.start < b for a, b in relative_spans)]
            for r in sizes:
                if r.plain:
                    continue
                left = left[:r.start] + " " * (r.end - r.start) + left[r.end:]
                if r.value is None:
                    refused.append((r.cid, r.said, r.why, None))
            if owned:
                plain = _without_dropped(left, [w for _, words in self._num_keywords for w in words])
                said = converted.read(self, plain, _tokens(plain))
                for a, b in said.spans:
                    left = left[:a] + " " * (b - a) + left[b:]
            for r in sizes:
                if r.plain or r.value is None or r.cid in said.values:
                    continue
                said.values[r.cid] = r.value
                said.spans.append((r.start, r.end))
                if restated.told(r):
                    said.notes.append(restated.note(r))
            if len(self._num_keywords) and not self.name.startswith(("own", "list")):
                for x in unplaced.strangers(left, [*(w for w in self._mention_words if w not in UNITS), *self.part_names()], lambda text: set(bind_numbers(text, self._num_keywords))):
                    if any(r.plain and r.start < x.end and x.start < r.end for r in sizes):   # "72 kilos" is an amount, and "kilos" no name
                        continue
                    left = left[:x.start] + " " * (x.end - x.start) + left[x.end:]
                    beside.append(x.said)
            refused += said.refused
            for item in self.inputs:
                if any(w in t for w in item.get("flag", ())):
                    read[item["id"]] = 1
            for cid, value in said.values.items():
                why = self._outside(cid, value) if value is not None else ("asked", None)
                if why:
                    refused.append((cid, _show(value) if value is not None else "?", *why))
                else:
                    read[cid] = value
            changes.extend(self._relative(left))
            for c in changes:  # not amounts: blanked, so everything else keeps its place
                left = left[:c.start] + " " * (c.end - c.start) + left[c.end:]
            left, odd = self._odd(left)
            refused += odd
            bound = bind_numbers(left, self._num_keywords, said.values)
            for cid, (num, words) in bound.items():
                if cid in said.values:   # its value was said by a unit or a phrase already: this number is nobody's
                    continue
                home = self._home(cid)
                result = self._said_of_result(left, num.start)
                num, strange = self._in_unit(cid, num, left)
                if strange and not result:
                    refused.append((cid, words + (strange if strange != "fraction" else ""), "fraction" if strange == "fraction" else "unit", None))
                elif result:
                    refused.append((result, words, "computed", None))
                elif num.value is None:
                    refused.append((cid, words, "unreadable", None))
                elif num.currency and home and num.currency != home:
                    refused.append((cid, words, "currency", home))
                else:
                    why = self._outside(cid, num.value)
                    if why:
                        refused.append((cid, words, *why))
                    else:
                        read[cid] = num.value
            if refused:
                _log.info("spec %s: refused %s", self.name, [(c, _clip(w), why) for c, w, why, _ in refused])
            for r in sizes:      # said in its own unit, which no word of the spec names ("35리터")
                if r.plain and r.cid not in read and not any(c == r.cid for c, *_ in refused) and not any(c.start < r.end and r.start < c.end for c in changes) and left[r.start:r.end] == t[r.start:r.end] \
                        and not any(n.start < r.end and r.start < n.end for n, _ in bound.values()):
                    why = self._outside(r.cid, r.value)
                    if why:
                        refused.append((r.cid, r.said, *why))
                    else:
                        read[r.cid] = r.value
                    left = left[:r.start] + " " * (r.end - r.start) + left[r.end:]
            loose = self._loose(left, [n for cid, (n, _) in bound.items() if cid not in said.values])
            done = {c for c, *_ in refused} | {c.cid for c in changes}
            self._last_money(loose, read, done, t)
            if owned and not re.search(r"[:：]", t) and not read and not done and len(loose) == len(self._num_keywords) >= 2:
                measured = restated.measured(self)
                codes = [cid for cid, _ in self._num_keywords]
                if len({m.kind for m in measured.values()}) == len(codes) and all(
                        t[n.start:n.end].isdigit() and words == t[n.start:n.end] and n.value is not None and not n.currency
                        and not self._outside(cid, n.value) for cid, (words, n) in zip(codes, loose)):
                    read.update({cid: n.value for cid, (_, n) in zip(codes, loose)})
                    loose.clear()
            cache = self._num_cache = _Scan(t, read, refused, changes, loose, beside, said.notes, said.spans + relative_spans + [(r.start, r.end) for r in sizes if r.value is not None and r.cid in read])
        return cache

    def _odd(self, t: str) -> Tuple[str, List[Tuple[str, str, str, Any]]]:
        """`t` without the amounts that cannot be one input's value, with why: money for a percentage ("할인 3만원") and
        two numbers for one input ("20개 아니면 30개")."""
        out: List[Tuple[str, str, str, Any]] = []
        nums = [n for n in _tokens(t) if n.value is not None]
        if not nums:
            return t, out

        def blank(a: int, b: int) -> None:
            nonlocal t
            t = t[:a] + " " * (b - a) + t[b:]

        for n in nums:
            money = n.currency or _MONEY_AFTER_WON.match(t, n.end)
            if not money:
                continue
            for cid in self._percents:
                words = sorted((w for w in dict(self._num_keywords)[cid] if w not in UNITS and not w.startswith("%")), key=len, reverse=True)
                said = "|".join(map(re.escape, words))
                lead = re.search(rf"(?:{said})(?:은|는|을|를|이|가|액)?\s*(?:(?:of|is|to|at|=|:)\s*)?$", t[:n.start]) if said else None
                after = re.match(rf"\s?(?:원|won\b|krw\b)?\s*(?:{said})(?![가-힣]*\s*\d)", t[n.end:]) if said and not lead else None
                if lead or after:
                    won = _MONEY_AFTER_WON.match(t, n.end)
                    end = n.end + after.end() if after else won.end() if won else n.end
                    out.append((cid, t[n.start:end].strip(), "money", None))
                    blank(lead.start() if lead else n.start, end)
                    break
        for a, b in zip(nums, nums[1:]):
            m = _PAIR.match(t[a.end:b.start])
            if not m or not t[a.start:b.end].strip():
                continue
            unit = m.group("unit") or ""
            if m.group("how") not in ("아니면", "또는", "혹은", "이나", "나", "or") and not (unit and t[b.end:].lstrip().startswith(unit)):
                continue
            alone = t[:a.end] + (unit or "") + " " * (b.end - a.end - len(unit)) + t[b.end:]
            took = [cid for cid, (n, _) in bind_numbers(alone, self._num_keywords).items() if n.start == a.start]
            if took:
                end = b.end + (len(unit) if unit and t[b.end:].startswith(unit) else 0)
                out.append((took[0], t[a.start:end].strip(), "unreadable", None))
                blank(a.start, end)
        return t, out

    def _in_unit(self, cid: str, num: _Num, t: str) -> Tuple[_Num, str]:
        """(the number in the unit of the input, "") or, when it is said in one the input has no use for, that unit."""
        item, after, before = self._items[cid], t[num.end:], t[max(0, num.start - 12):num.start]
        measure = restated.measured(self).get(cid)
        said = next((q for q in quantity.find(t) if q.start <= num.start < q.end), None) if measure or num.value is not None else None
        if measure is not None and num.value is not None:
            if said is not None:
                value = restated.in_unit(item, said, measure)
                return (num._replace(value=value), "") if value is not None else (num, t[num.end:said.end].strip() or said.unit)
            if num.currency or _MONEY_AFTER_WON.match(t, num.end):
                return num._replace(currency=""), "원" if self.lang == "ko" else "won"
        elif said is not None and restated.foreign(self, cid, said):
            return num, t[num.end:said.end].strip() or said.unit    # "금리 5년"
        num = num._replace(value=self.in_full(cid, num.value, t[num.start:num.end] + after[:2], num.currency))
        convert = {w.lower(): r for w, r in item.get("convert", {}).items()}
        ratio = None
        for w in sorted(convert, key=len, reverse=True):
            if re.match(r"\s?" + re.escape(w) + r"(?![a-z])", after) or w not in UNITS and re.search(
                    re.escape(w) + r"\s*(?:은|는|을|를|이|가|of|is|:)?\s*$", before):
                ratio = convert[w]
                break
        if ratio is not None and num.value is not None:
            value = _tidy(float(Decimal(repr(num.value)) * Decimal(repr(ratio[0])) / Decimal(repr(ratio[1])))) if math.isfinite(num.value) else num.value
            if self._home(cid) and math.isfinite(num.value):
                value = _tidy(float(Decimal(repr(value)).quantize(Decimal(1), ROUND_HALF_UP)))
            _log.info("spec %s: %s said in another unit: %s -> %s", self.name, cid, num.value, value)
            return num._replace(value=value), ""
        unit = _UNIT_AFTER.match(after)
        if unit and unit.group(1) not in dict(self._num_keywords)[cid] and cid[:4] != "own.":
            return num, unit.group(1)
        if cid in self._percents and isinstance(num.value, float) and 0 < num.value < 1 and not re.match(
                r"\s?(?:%|퍼센트|프로|percent|p\b)", after) and not cid.startswith("own."):
            return num, "fraction"
        return num, ""

    def in_full(self, cid: str, value: Any, words: str, currency: str = "") -> Any:
        """A pay said without its 만 ("기본급 320") in full. An input has `short` when a number in that range is no amount of won."""
        low, high = self._items.get(cid, {}).get("short") or (1, 0)
        if type(value) not in (int, float) or not low <= value <= high or currency or not re.fullmatch(r"[\d,.]+\s?\D?", words.strip()) or re.search(r"[원만천억]", words):
            return value
        _log.info("spec %s: %s is %s in units of 10,000", self.name, cid, value)
        return _tidy(value * 10 ** 4)

    def _loose(self, t: str, taken: List[_Num]) -> List[Tuple[str, _Num]]:
        """The amounts of `t` no input took. A date, an ordinal and a number that is part of a name are none."""
        out = []
        for n in _tokens(_without_dropped(t, [w for _, words in self._num_keywords for w in words])):
            if n.value is None or any(n.start < x.end and x.start < n.end for x in taken) or _NO_AMOUNT.match(t, n.end):
                continue
            if re.search(r"(?:제|no\.?|#|월)\s?$", t[:n.start]) or 1900 <= n.value <= 2100 and re.match(r"\s?(?:년|[,.)\s]|$)", t[n.end:]):
                continue
            unit = re.match(r"\s?(?:%|[가-힣]{1,3}|(?!(?:over|at|and|to|for|of|in|with|on|by|please)\b)[a-z]{1,10})?", t[n.end:]).group()
            unit = re.sub(r"(?:으로|로|에|을|를|은|는)$", "", unit)
            out.append((t[n.start:n.end] + unit.rstrip(), n))
        return out

    def _last_money(self, loose: List[Tuple[str, _Num]], read: Dict[str, Any], done: Set[str], t: str) -> None:
        """"대출 2억 20년", "1년권 60만원": the one amount of money without a name is the one input of money nothing was said of."""
        money = [x for x in loose if x[1].currency == "KRW" or not x[1].currency and re.search(r"(?:원|won|krw|[천만억])$", x[0])]
        if len(money) != 1 or self.name.startswith(("own", "list")) or not self.owns(t):
            return
        homes = [cid for cid, _ in self._num_keywords if self._home(cid) == "KRW" and "default" in self._items[cid] and cid not in read and cid not in done]
        if len(homes) == 1 and not self._outside(homes[0], money[0][1].value):
            read[homes[0]] = money[0][1].value
            loose.remove(money[0])

    def blamed(self, text: str) -> List[str]:
        """The inputs `text` gives by a word of theirs a value they cannot take ("할인 3만원")."""
        t, words = text.lower(), dict(self._num_keywords)
        return [cid for cid, *_ in self._numbers(t).refused if any(w not in UNITS and w in t for w in words.get(cid, ()))]

    def _doubts(self, text: str, state: Optional[State], bare: bool = False) -> Tuple[List[str], List[str]]:
        """(inputs whose default must wait, sentences) for the numbers of a new request that no input took. `bare`: of a
        change that says nothing but a number ("2박스로 바꿔줘")."""
        scan = self._numbers(text.lower())
        if not (scan.loose or scan.strange) or not self._num_keywords or not (bare or self.owns(text)) or state is None:
            return [], []
        done = {*scan.read, *(cid for cid, *_ in scan.refused), *(c.cid for c in scan.changes)}
        left = [cid for cid, _ in self._num_keywords if cid not in done]
        ids: List[str] = []
        said: List[str] = []
        for x in scan.strange:
            may = self._waits(x, left, ids, state) if not bare else []
            ids += may[:1]
            said.append(self._which(x, may))
        for words, n in scan.loose:
            money = n.currency or ("KRW" if re.search(r"원$|won$|krw$", words) else "")
            pct = bool(re.search(r"%|퍼센트|프로$|percent", words))
            pack = _UNIT_AFTER.match(text.lower(), n.end)
            if pack and re.fullmatch(_PACKS, pack.group(1)):
                counted = [cid for cid in left if not self._home(cid) and cid not in self._percents]
                ids += [c for c in counted[:1] if c not in ids]
                if counted:
                    said.append(self._why(counted[0], words, "unit", None))
                continue
            plain = not money and not pct and words == text.lower()[n.start:n.end] or not money and not pct and re.fullmatch(r"[\d.,]+\s?(?:천만|백만|십만|만|천|억|k|m)?", words) is not None
            if plain and 0 < n.value < 1:
                share = [cid for cid in left if cid in self._percents]
                ids += [c for c in share[:1] if c not in ids and state.get(c) is None]
                if share:
                    said.append(self._why(share[0], words, "fraction", None))
                continue
            kind = "" if plain or money or pct else quantity.kind_of(text.lower()[n.end:n.end + 12])
            fits = [cid for cid in left if cid not in ids and "default" in self._items[cid] and not self._outside(cid, n.value) and (
                self._home(cid) == money if money else cid in self._percents if pct else plain or bool(kind) and kind in converted.kinds_of(self._items[cid]))]
            if fits:
                ids += [c for c in fits[:1] if state.get(c) is None]  # one waits, the question names them all
                names = ", ".join(self.label(c) for c in fits[:4])
                if len(fits) == 1 and not bare and state.get(fits[0]) is None:
                    said.append(self._is_it(fits[0], words))
                else:
                    said.append(f"‘{_clip(words)}’ 값을 어디에 쓸지 알 수 없습니다. {names} 가운데 무엇인가요?" if self.lang == "ko" else
                                f"I can't tell what “{_clip(words)}” is for: {names}?")
            elif not bare and not plain:
                may = self._waits(words, left, ids, state)
                ids += may[:1]
                said.append(self._which(words, may))
        return ids, said

    def _waits(self, words: str, left: Sequence[str], ids: Sequence[str], state: State) -> List[str]:
        """The inputs defaults would fill although `words`, which found no place, may be the value of one: nothing is settled on them."""
        n = next((x for x in reversed(_tokens(words.lower())) if x.value is not None), None)
        if n is None:
            return []
        after = words.lower()[n.end:]
        pct = bool(re.match(r"\s?(?:%|퍼센트|프로|percent)", after))
        cash = n.currency or ("KRW" if re.match(r"\s?(?:원|won|krw)", after) or re.search(r"[천만억]$", words[n.start:n.end]) else "")
        unit = _UNIT_AFTER.match(words.lower(), n.end)
        kind = quantity.kind_of(after[:12]) if unit or after.strip() else ""
        if unit and not kind and not cash and not pct and not _PARTICLE.match(after.strip()):   # "3층": what it counts is no input of this work
            return []
        may = [cid for cid in left if cid not in ids and state.get(cid) is None and "default" in self._items[cid] and not self._outside(cid, n.value) and (
            self._home(cid) == cash if cash else cid in self._percents if pct else kind in converted.kinds_of(self._items[cid]) if kind else True)]
        if not may and not cash and not pct and quantity.known(words):   # "24명" of work that counts none: it stood for something a default must not
            may = [cid for cid in restated.measured(self) if cid in left and cid not in ids and state.get(cid) is None and "default" in self._items[cid]][:1]
        if may:
            _log.info("spec %s: %s waits, %r may be its value", self.name, may[0], words[:40])
        return may

    def _which(self, words: str, may: Sequence[str]) -> str:
        names = ", ".join(self.label(c) for c in may[:4])
        return (f"‘{_clip(words)}’ 값을 어디에 쓸지 알 수 없습니다. {names} 가운데 무엇인가요?" if self.lang == "ko" else
                f"I can't tell what “{_clip(words)}” is for: {names}?") if len(may) > 1 else self._no_place(words)

    def _is_it(self, cid: str, words: str) -> str:
        """The one question about a number that can only be the value of `cid`; "응" answers it (see goa.finished)."""
        return (f"{i18n.josa(self.label(cid), '이/가')} {_clip(words)}인가요? 맞으면 ‘응’, 아니면 값을 알려 주세요." if self.lang == "ko" else
                f"Is “{_clip(words)}” the {self.label(cid)}? Say yes, or tell me the value.")

    def unread(self, text: str) -> bool:
        """Whether a new request says a number that may belong to an input a default would stand in for."""
        return bool(self._doubts(text, State())[0] or [r for r in self._numbers(text.lower()).refused if r[0] in self._items])

    def conversions(self, text: str) -> List[str]:
        """What of `text` was read by working something out, one sentence each."""
        return [ko if self.lang == "ko" else en for ko, en in self._numbers(text.lower()).notes]

    def read_within(self, text: str) -> List[Tuple[int, int]]:
        """The words of `text` this work read as values by a phrase, a unit or a conversion."""
        return self._numbers(text.lower()).spans

    def _no_place(self, words: str) -> str:
        return (f"‘{_clip(words)}’ 값은 이 작업에 쓰는 곳이 없어 계산에 넣지 않았습니다." if self.lang == "ko" else
                f"Nothing in this work uses “{_clip(words)}”, so I left it out.")

    def _home(self, cid: str) -> str:
        item = self._items[cid]
        return item.get("currency") or ("KRW" if _WON & set(item["keywords"]) else "")

    def _outside(self, cid: str, v: Any) -> Optional[Tuple[str, Any]]:
        """("below" or "above", the limit) when the input `cid` cannot take `v`."""
        low, high = self._items[cid].get("min"), self._items[cid].get("max", _MAX_NUMBER)
        if low is not None and v < low:
            return "below", low
        if v > high or v < -_MAX_NUMBER:
            return ("above", high) if v > high else ("below", -_MAX_NUMBER)
        return None

    def part_names(self) -> Dict[str, str]:
        """One word of an input's longer name -> the input, when no other input has it ("rate" of "interest rate")."""
        full = {w for _, words in self._num_keywords for w in words}
        parts: Dict[str, set] = {}
        for item in self.inputs:
            for name in self.names(item["id"]):
                for word in name.lower().split():
                    if " " in name and len(word) > 1 and word not in full and word.isalpha():
                        parts.setdefault(word, set()).add(item["id"])
        return {word: min(ids) for word, ids in parts.items() if len(ids) == 1}

    def _computed_names(self) -> List[Tuple[str, List[str]]]:
        """(work id, its names) of the results, a last word such as "합계" included: they are computed, never set."""
        if self._computed is None:
            taken = {w for _, words in self._num_keywords for w in words} | set(self.part_names())
            self._computed = []
            for cid in self.work:
                names = [n.lower() for n in self.names(cid)]
                names += [w for n in names for w in n.split() if len(w) > 1 and w in ("합계", "총액", "total")]
                self._computed.append((cid, [n for n in dict.fromkeys(names) if n not in taken]))
        return self._computed

    def _said_of_result(self, t: str, start: int) -> str:
        """The result named right before the number at `start` ("합계를 100만원"), or ""."""
        lead = t[max(0, start - 48):start]
        for cid, names in self._computed_names():
            for n in names:
                if re.search((r"(?<![a-z])" if n.isascii() else "") + re.escape(n)
                             + r"(?:이|가|을|를|은|는)?(?:\s+(?:to|is|at|of|be|under|below|over|stays?))*\s*[₩$]?\s*$", lead):
                    return cid
        return ""

    def _measured_changes(self, text: str, readings: Sequence[restated.Reading]) -> Tuple[List[relative.Change], List[Tuple[str, str, str, Any]]]:
        """Give relative.find the whole measured amount and resolve it in the input's unit."""
        amounts = [(r.start, r.end, 1) for r in readings if r.measure is not None]
        if not amounts:
            return [], []
        hits = [relative.Hit(*h) for h in _keyword_hits(text, self._num_keywords)]
        found = relative.find(text, amounts, hits, self._percents)
        changes, refused = [], []
        for c in found:
            r = next((r for r in readings if r.start == c.start and r.measure is not None), None)
            if r is None or c.op not in (relative.UP, relative.DOWN, relative.ADD):
                continue
            if r.value is None:
                refused.append((r.cid, r.said, r.why, None))
                continue
            if r.value < 0:
                refused.append((r.cid, r.said, "below", 0))
                continue
            changes.append(c._replace(cid=r.cid, amount=r.value))
        return changes, refused

    def _relative(self, t: str) -> List[relative.Change]:
        if not self._num_keywords:
            return []
        numbers = [(n.start, n.end, n.value) for n in _tokens(t)]
        names = [*self._num_keywords, *((cid, [w]) for w, cid in self.part_names().items()), *self._computed_names()]
        hits = [relative.Hit(*h) for h in _keyword_hits(t, names)]
        found = relative.find(t, numbers, [h for h in hits if t[h.start:h.end] != "%"], self._percents)
        only = self._num_keywords[0][0] if len(self._num_keywords) == 1 else ""
        for k, c in enumerate(found):  # "두께를 5cm 늘려줘": the amount is in a unit of its own
            item = self._items.get(c.cid or only, {})
            by = next((n for n in _tokens(t) if c.start <= n.start < c.end and n.value is not None and n.value == abs(c.amount)), None) if item.get("convert") or item.get("measure") else None
            if by is not None and c.op not in (relative.PERCENT, relative.RATIO, relative.TIMES):
                now = self._in_unit(c.cid or only, by, t)[0].value
                found[k] = c._replace(amount=now if c.amount >= 0 else -now)
        return [c._replace(cid=c.cid or only) for c in found]

    def _changed(self, text: str, state: Optional[State]) -> Tuple[Dict[str, Any], List[Tuple[str, str, str, Any]]]:
        """(input id -> new value, refusals) for the relative changes `text` asks of the values in `state`."""
        new: Dict[str, Any] = {}
        refused: List[Tuple[str, str, str, Any]] = []
        for c in self._numbers(text.lower()).changes:
            old = state.get(c.cid) if state is not None and c.cid else None
            now = new.get(c.cid, self._load(c.cid, old.value) if old is not None and old.status == CONFIRMED else None)
            if c.op == relative.ADD and not _is_number(now):  # "예산 200만원 추가": there was none
                now = 0
            if c.cid in self.work:
                refused.append((c.cid, c.words, "computed", None))
            elif not c.cid:
                refused.append(("", c.words, "which", None))
            elif not _is_number(now):
                refused.append((c.cid, c.words, "nothing", None))
            elif c.op == relative.PERCENT:
                refused.append((c.cid, c.words, "percent", (now, c.amount)))
            else:
                value = _tidy(relative.resolve(c, now))
                if self._home(c.cid) and isinstance(now, int):  # there is no part of a won
                    value = _tidy(float(Decimal(repr(value)).quantize(Decimal(1), ROUND_HALF_UP)))
                why = self._outside(c.cid, value)
                if why:
                    refused.append((c.cid, f"{_clip(c.words)} → {_show(value)}", *why))
                else:
                    new[c.cid] = value
        return new, refused

    def percent_doubt(self, text: str, state: State) -> Optional[Tuple[relative.Change, Any]]:
        """The first change of `text` that could mean a part of a percentage or points of it, with the value there
        is: "금리를 10% 올려줘" on 4% is 4.4% or 14%."""
        for c in self._numbers(text.lower()).changes:
            old = state.get(c.cid) if c.cid else None
            if c.op == relative.PERCENT and old is not None and old.status == CONFIRMED and _is_number(old.value):
                return c, old.value
        return None

    def refused(self, text: str, state: Optional[State] = None) -> List[str]:
        """One sentence for each value `text` gives an input that cannot take it."""
        rows = self._numbers(text.lower()).refused + (self._changed(text, state)[1] if state is not None else [])
        return [self._why(*r) for r in rows] + self._doubts(text, state)[1]

    def unplaced(self, text: str, state: State) -> List[str]:
        """What to ask about a change that only says a number none of the inputs is counted in."""
        return self._doubts(text, state, bare=True)[1]

    def left_out(self, text: str, claims: Sequence[Claim]) -> List[str]:
        """One sentence for each value a change gives that no input of this work took ("수량은 12로, 마진은 30으로 바꿔줘")."""
        scan, took = self._numbers(text.lower()), [c.value for c in claims] if self.name.startswith("list") else []   # a list reads its items itself
        return [f"‘{_clip(x)}’ 부분은 어느 값인지 알 수 없어 바꾸지 않았습니다." if self.lang == "ko" else
                f"I can't tell which value “{_clip(x)}” is, so I did not change it." for x in [*scan.strange, *(w for w, n in scan.loose if n.value not in took)][:3]]

    def _why(self, cid: str, words: str, why: str, limit: Any) -> str:
        label, said = self.label(cid) if cid else "", _clip(words, 48)
        shown = _show(limit) if isinstance(limit, (int, float)) else str(limit or "")
        if self.lang == "ko":
            return {
                "unreadable": f"{label} 값을 숫자 하나로 읽을 수 없습니다: ‘{said}’.",
                "unit": f"{i18n.josa(label, '을/를')} ‘{said}’ 단위로는 계산할 수 없습니다. 몇 {self._unit_name(cid)}인지 알려 주세요.",
                "money": f"{i18n.josa(label, '은/는')} %로 받습니다. ‘{said}’ 대신 몇 %인지 알려 주세요.",
                "fraction": f"‘{said}’ 값이 비율인지 %인지 알 수 없습니다. {i18n.josa(label, '은/는')} ‘3.5%’처럼 %를 붙여 알려 주세요.",
                "currency": f"{i18n.josa(label, '은/는')} {'원화' if shown == 'KRW' else shown}로만 계산하므로 ‘{said}’ 값을 쓰지 않았습니다. ‘환율 1400원’처럼 환율을 함께 알려 주시면 바꿔 계산합니다.",
                "asked": f"{i18n.josa(label, '을/를')} 말씀하신 값으로는 정하지 못했습니다.",
                "below": f"{i18n.josa(label, '은/는')} {shown} 이상이어야 해서 ‘{said}’ 값을 쓰지 않았습니다.",
                "above": f"{i18n.josa(label, '은/는')} {shown} 이하여야 해서 ‘{said}’ 값을 쓰지 않았습니다.",
                "computed": f"{i18n.josa(label, '은/는')} 계산한 결과라 직접 바꿀 수 없습니다. 바꿀 조건을 알려 주세요.",
                "which": f"‘{said}’ 값이 어느 항목의 것인지 알 수 없어 반영하지 않았습니다.",
                "nothing": f"{i18n.josa(label, '은/는')} 아직 값이 없어 ‘{said}’ 변경을 계산할 수 없습니다.",
                "percent": f"{i18n.josa(label, '은/는')} 단위가 %라서 ‘{said}’ 값이 비율인지 %p인지 알 수 없습니다.",
            }[why]
        return {
            "unreadable": f"I can't read “{said}” as one number for {label}.",
            "unit": f"I can't count the {label} in “{said}”. How many{self._unit_name(cid)} is that?",
            "money": f"The {label} is a percentage, so I did not use “{said}”. What percent is it?",
            "fraction": f"I can't tell whether “{said}” is a fraction or a percentage. Write the {label} with %, like “3.5%”.",
            "currency": f"The {label} is worked out in {shown} only, so I did not use “{said}”. Give the exchange rate with it, like “at 1400 won per dollar”, and I'll convert it.",
            "asked": f"I could not work out the {label} from what you said.",
            "below": f"The {label} must be at least {shown}, so I did not use “{said}”.",
            "above": f"The {label} must be at most {shown}, so I did not use “{said}”.",
            "computed": f"The {label} is worked out from other values, so I can't set it. Tell me which value to change.",
            "which": f"I can't tell which value “{said}” changes, so I left them all as they are.",
            "nothing": f"The {label} has no value yet, so I can't work out “{said}”.",
            "percent": f"The {label} is a percentage itself: “{said}” could be a part of it or points.",
        }[why]

    def _unit_name(self, cid: str) -> str:
        """What the input `cid` is counted in, for a question about it."""
        measure = restated.measured(self).get(cid)
        if measure is not None:
            return measure.name if self.lang == "ko" else " " + quantity.ENGLISH[measure.name]
        words = [w for w in self._items[cid]["keywords"] if w.lower() in UNITS and w.isascii() == (self.lang != "ko")] if cid in self._items else []
        if self.lang == "ko":
            return words[-1] if words else "개"
        return " " + words[0] if words else ""

    def _store(self, cid: str, value: Any) -> Any:
        return ", ".join(_show(x) for x in value) if cid in self._lists and isinstance(value, list) else value

    def _load(self, cid: str, value: Any) -> Any:
        if cid in self._lists and isinstance(value, (str, list)):  # a merge may have kept two lists: both count
            parts = value if isinstance(value, list) else [value]
            return list(dict.fromkeys(x.strip() for p in parts for x in str(p).split(",") if x.strip()))
        if isinstance(value, list) and self._items.get(cid, {}).get("parse") == "number":
            return _num(value)  # two limits the merge kept: the stricter one, never both multiplied together
        return value

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        """The inputs a request names; a new request also gets the defaults the state does not hold yet."""
        out: List[Claim] = []
        fresh = req != "probe" and self.owns(text)
        changed, unmet = self._changed(text, state)
        refused = {cid: words for cid, words, _, _ in self._numbers(text.lower()).refused + unmet if cid} if fresh else {}
        if fresh:
            doubts, asked = self._doubts(text, state)
            loose = self._numbers(text.lower()).loose   # the one number asked about, kept as the words "응" stands for
            sure = len(doubts) == 1 and len(loose) == 1 and asked == [self._is_it(doubts[0], loose[0][0])]
            only = loose[0][0] if sure else "?"
            refused.update({cid: only for cid in doubts})
        for item in self.inputs:
            if item["id"] in refused:  # said, but no value it can take: the default must not stand in for it
                out.append(Claim(item["id"], item["type"], None, req, IN_PROGRESS, [], self.label(item["id"]), at,
                                 source_ref=_clip(refused[item["id"]])))
                continue
            value, source = changed.get(item["id"], self._read(item, text)), ""
            if value is None and fresh and state.get(item["id"]) is None and "default" in item:
                value, source = item["default"], DEFAULT
            if value is None:
                continue
            out.append(Claim(item["id"], item["type"], self._store(item["id"], value), req, CONFIRMED, [],
                             self.label(item["id"]), at, source_ref=source))
        if out:
            _log.info("spec %s: %s read %s", self.name, req, [(c.id, c.value) for c in out])
        return out

    # the work
    def shown(self, cid: str, value: Any) -> Any:
        """The value of the claim `cid` as an answer in this language names it."""
        names = self._items.get(cid, {}).get("option_names", {}).get(self.lang, {})
        return names.get(value, value) if isinstance(value, str) else value

    def _value(self, state: State, cid: str) -> Any:
        c, item = state.get(cid), self._items.get(cid)
        value = self._load(cid, c.value) if c is not None and c.status != INVALID else item.get("default") if item else None
        if isinstance(value, str) and item and item["parse"] == "choice":
            value = _Option(value)
            value.shown = self.shown(cid, str(value))
        return value

    def _todo(self, state: State) -> List[str]:
        return [cid for cid in self.order if state.get(cid) is None or state.get(cid).status == INVALID]

    def _next(self, state: State) -> Tuple[Optional[str], Any, List[str]]:
        """(claim id, value, reasons): the first claim that can be computed now, else why each root one cannot."""
        todo = self._todo(state)
        _, off = links.due(self, state)
        blocked = {cid for cid, _ in off} | set(rules.due(self, state)[1]) | {i["id"] for i in self.inputs
                   if state.get(i["id"]) is not None and state.get(i["id"]).status == IN_PROGRESS}
        why = [(f"{i18n.josa(self.label(c), '이/가')} 정해지지 않았습니다." if self.lang == "ko"
                else f"The {self.label(c)} is not set.") for c in self._items if c in blocked and c not in dict(off)]
        why += [links.missing(self, state, cid, how) for cid, how in off]
        for cid in todo:
            deps = self.work[cid].get("depends_on", [])
            if blocked.intersection(deps):
                blocked.add(cid)
                continue
            try:
                return cid, self._store(cid, evaluate(
                    self.work[cid]["value"], {d: self._value(state, d) for d in deps}, self.lang)), []
            except (CalcError, OverflowError) as e:
                blocked.add(cid)
                zero = isinstance(e, CalcError) and e.reason == "zero"
                label = self.label(cid)
                _log.info("spec %s: %s cannot be computed: %s", self.name, cid, e)
                if self.lang == "ko":
                    why.append(f"{i18n.josa(label, '을/를')} 계산할 수 없습니다. "
                               + ("0으로 나누게 됩니다." if zero else "결과가 너무 크거나 수가 아닙니다."))
                else:
                    why.append(f"The {label} cannot be computed: "
                               + ("it divides by zero." if zero else "the result is not a usable number."))
        return None, None, why

    def next_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        return self.own_step(state, req, at) or links.follow(self, state, req, at)

    def own_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        """The next claim of this work itself, without the work that leans on it."""
        taken, _ = links.due(self, state)
        taken = taken or rules.due(self, state)[0]
        if taken:
            taken[0].from_, taken[0].at = taken[0].from_ or req, at
            return taken[:1]
        cid, value, _ = self._next(state)
        if cid is None:
            return None
        item = self.work[cid]
        _log.info("spec %s step %s -> %s", self.name, cid, value)
        return [Claim(cid, item["type"], value, req, CONFIRMED, list(item.get("depends_on", [])), self.label(cid), at)]

    def waiting(self, state: State) -> List[str]:
        return self._next(state)[2]

    def pending(self, state: State) -> List[str]:
        return [self.label(c) for c in self._todo(state)]


# --- checking a spec's own examples -------------------------------------------------
def check_examples(spec: Dict[str, Any], name: str = "spec") -> Tuple[int, List[str]]:
    """(examples checked, English failures) for a spec's `examples`: each text must read exactly the inputs its
    `expect` names, with those values, and nothing else; `"mentions": true` also asks that the spec notices it.
    Run by `goa tools --check-specs`, never when a spec loads."""
    examples = spec.get("examples", [])
    if not isinstance(examples, list):
        return 0, [f"spec {name}: `examples` must be a list"]
    fails: List[str] = []
    ids = {i["id"] for i in spec.get("inputs", [])}
    skills: Dict[str, SpecSkill] = {}
    for key in ("units", "phrases"):   # one points at one input only
        rows = [(w.lower(), i["id"]) for i in spec.get("inputs", []) for w in i.get(key, ())]
        for w, cid in rows:
            others = [other for x, other in rows if x == w and other != cid] + ([i["id"] for i in spec["inputs"] if i["id"] != cid and w in [str(k).lower() for k in i.get("keywords", ())]] if key == "units" else [])
            if others:
                fails.append(f"spec {name}: {key[:-1]} {w!r} of {cid} is of {others[0]} too")
    for n, ex in enumerate(examples, 1):
        if not isinstance(ex, dict) or not isinstance(ex.get("text"), str) or not isinstance(ex.get("expect", {}), dict):
            fails.append(f"spec {name}: example {n} must be an object with `text` and an `expect` object")
            continue
        unknown = sorted(set(ex.get("expect", {})) - ids)
        if unknown:
            fails.append(f"spec {name}: example {n} {ex['text']!r}: expects unknown input {unknown[0]!r}")
            continue
        lang = str(ex.get("lang") or "en")
        skill = skills.get(lang) or skills.setdefault(lang, SpecSkill(spec, lang, name))
        for item in skill.inputs:
            want = ex.get("expect", {}).get(item["id"])
            got = skill._read(item, ex["text"])
            if not same_value(got, want):
                fails.append(f"spec {name}: example {n} {ex['text']!r}: {item['id']} got {got!r}, expected {want!r}")
        if ex.get("mentions") and not skill.mentions(ex["text"]):
            fails.append(f"spec {name}: example {n} {ex['text']!r}: not noticed by mentions(), expected it to be")
    return len(examples), fails


def check_spec_files(paths: List[str]) -> Tuple[List[str], List[str]]:
    """(passed lines, failures) for spec files and folders; empty `paths` checks the built-in and GOA_SPECS specs."""
    files: List[str] = []
    for p in paths or spec_paths():
        p = os.path.abspath(os.path.expanduser(p))
        files += [os.path.join(p, f) for f in sorted(os.listdir(p)) if f.endswith(".json")] if os.path.isdir(p) else [p]
    passed: List[str] = []
    fails: List[str] = []
    for path in files:
        base = os.path.basename(path)
        try:
            spec = load_spec(path)
        except SpecError as e:
            fails.append(str(e))
            continue
        count, bad = check_examples(spec, f"{base} ({spec['name']})")
        if bad:
            fails += bad
        else:
            passed.append(f"{spec['name']}: {count} example{'s' if count != 1 else ''} read as expected")
        _log.info("check-specs %s: %d examples, %d failures", base, count, len(bad))
    return passed, fails


# --- finding specs ------------------------------------------------------------------
def spec_paths() -> List[str]:
    """Built-in specs, then every *.json in the GOA_SPECS folders, sorted by name within each folder."""
    folders = [BUILTIN_DIR] + [p for p in os.environ.get("GOA_SPECS", "").split(os.pathsep) if p.strip()]
    out: List[str] = []
    for folder in folders:
        folder = os.path.abspath(os.path.expanduser(folder.strip()))
        if not os.path.isdir(folder):
            if folder != BUILTIN_DIR:
                _log.warning("GOA_SPECS folder %s does not exist", folder)
            continue
        out += [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".json")]
    return out


_cache: Dict[str, Tuple[float, int, Optional[Dict[str, Any]], str]] = {}


def load_all() -> List[Tuple[str, Optional[Dict[str, Any]], str]]:
    """(path, spec or None, error) for every spec found; a file is read again only when it changed."""
    out: List[Tuple[str, Optional[Dict[str, Any]], str]] = []
    names: Set[str] = set()
    for path in spec_paths():
        try:
            st = os.stat(path)
        except OSError:
            continue
        hit = _cache.get(path)
        if hit is None or hit[:2] != (st.st_mtime, st.st_size):
            try:
                spec, err = load_spec(path), ""
            except SpecError as e:
                spec, err = None, str(e)
                _log.error("%s; it is not loaded", e)
            _cache[path] = hit = (st.st_mtime, st.st_size, spec, err)
        spec, err = hit[2], hit[3]
        if spec is not None and spec["name"] in names:
            spec, err = None, f"spec {os.path.basename(path)}: name {spec['name']!r} is already taken"
            _log.error("%s; it is not loaded", err)
        if spec is not None:
            names.add(spec["name"])
        out.append((path, spec, err))
    return out


def spec_skills(lang: str = "en") -> List[SpecSkill]:
    return [SpecSkill(spec, lang, path) for path, spec, _ in load_all() if spec is not None]


def describe() -> List[Dict[str, Any]]:
    """What `goa tools` lists: each spec's name, title, file, triggers, or why it was refused."""
    rows = []
    for path, spec, err in load_all():
        src = "built-in" if os.path.dirname(path) == BUILTIN_DIR else path
        if spec is None:
            rows.append({"file": src, "error": err})
            continue
        title = spec.get("title", spec["name"])
        rows.append({"name": spec["name"], "title": title.get("en", spec["name"]) if isinstance(title, dict) else title,
                     "file": src, "triggers": spec["triggers"], "claims": len(spec["claims"]),
                     "inputs": len(spec.get("inputs", []))})
    return rows


__all__ = ["SpecSkill", "SpecError", "CalcError", "check_spec", "check_examples", "check_spec_files", "read_numbers", "bind_numbers", "load_spec", "spec_skills", "describe", "evaluate", "OPS"]
