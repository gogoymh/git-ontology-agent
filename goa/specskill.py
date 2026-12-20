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
`{name}` placeholders. Nothing is evaluated as code: no eval, no exec, no attribute access in templates.

A spec is checked when it loads: unknown operations, ids that do not exist, references a claim does not list in
`depends_on`, and dependency cycles are refused with an English error naming the file and the claim.

Built-in specs live in goa/specs/*.json; GOA_SPECS adds folders of the user's own (os.pathsep-separated).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from . import log
from .ontology import ASSUMPTION, CONFIRMED, CONSTRAINT, DECISION, FINDING, INVALID, Claim, State
from .skills import Skill

_log = log.get("specs")

BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "specs")
INPUT_TYPES = (CONSTRAINT, ASSUMPTION)
WORK_TYPES = (FINDING, DECISION)
PARSERS = ("number", "choice", "choices", "pattern")
_ID = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
_MAX_SPEC_BYTES = 256 * 1024
_MAX_DEPTH = 32

# op -> the other keys it may carry. The op's own key holds its argument(s).
OPS: Dict[str, Tuple[str, ...]] = {
    "const": (), "ref": (), "sum": (), "mul": (), "sub": (), "min": (), "max": (), "count": (),
    "filter": ("where", "pick"), "join": ("sep",), "lookup": ("table", "default"),
    "lte": (), "gte": (), "eq": (), "if": (), "format": ("args",),
}
_WHERE = ("field", "has", "lte", "gte", "eq")
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class SpecError(ValueError):
    """A spec that cannot be loaded; the message names the file and what is wrong."""


# --- loading and checking -----------------------------------------------------------
def load_spec(path: str) -> Dict[str, Any]:
    """Read and check one spec file; raises SpecError with an English reason."""
    name = os.path.basename(path)
    try:
        if os.path.getsize(path) > _MAX_SPEC_BYTES:
            raise SpecError(f"spec {name}: larger than {_MAX_SPEC_BYTES // 1024} KiB")
        with open(path, encoding="utf-8") as f:
            spec = json.load(f)
    except OSError as e:
        raise SpecError(f"spec {name}: cannot read it: {e}") from e
    except json.JSONDecodeError as e:
        raise SpecError(f"spec {name}: not valid JSON: {e}") from e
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
    inputs, claims = spec.get("inputs", []), spec.get("claims")
    if not isinstance(inputs, list) or not isinstance(claims, list) or not claims:
        fail("`inputs` must be a list and `claims` a non-empty list")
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
        if parse == "number" and not (isinstance(item.get("keywords"), list) and item["keywords"]):
            fail(f"input {cid}: a number needs `keywords` that stand next to it")
        if parse == "pattern":
            pat = item.get("pattern")
            if not isinstance(pat, str) or len(pat) > 200:
                fail(f"input {cid}: `pattern` must be a regular expression of at most 200 characters")
            try:
                if re.compile(pat).groups != 1:
                    fail(f"input {cid}: `pattern` must have exactly one group")
            except re.error as e:
                fail(f"input {cid}: bad pattern: {e}")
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


def _check_expr(e: Any, where: str, refs: Set[str], fail, depth: int) -> None:
    if depth > _MAX_DEPTH:
        fail(f"{where}: value nested deeper than {_MAX_DEPTH}")
    if isinstance(e, (str, int, float, bool)) or e is None:
        return
    if isinstance(e, list):
        for x in e:
            _check_expr(x, where, refs, fail, depth + 1)
        return
    if not isinstance(e, dict):
        fail(f"{where}: unsupported value {e!r}")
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
    if op in ("sub", "lte", "gte", "eq") and not (isinstance(arg, list) and len(arg) == 2):
        fail(f"{where}: `{op}` takes two values")
    if op == "if" and not (isinstance(arg, list) and len(arg) == 3):
        fail(f"{where}: `if` takes [condition, then, else]")
    if op == "format":
        if not isinstance(arg, str):
            fail(f"{where}: `format` takes a template string")
        args = e.get("args", {})
        if not isinstance(args, dict):
            fail(f"{where}: `format` args must be an object of name -> value")
        for key in _PLACEHOLDER.findall(arg):
            if key not in args:
                fail(f"{where}: template names {{{key}}} but args has no {key!r}")
        if re.search(r"\{(?![A-Za-z_][A-Za-z0-9_]*\})", arg.replace("{{", "").replace("}}", "")):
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
    """Claim ids so that each comes after the work claims it depends on; a cycle is refused."""
    work = {c["id"]: [d for d in c.get("depends_on", []) if d in {x["id"] for x in claims}] for c in claims}
    order: List[str] = []
    state: Dict[str, int] = {}  # 1 visiting, 2 done

    def visit(cid: str, path: List[str]) -> None:
        if state.get(cid) == 2:
            return
        if state.get(cid) == 1:
            loop = path[path.index(cid):] + [cid]
            fail(f"dependency cycle: {' -> '.join(loop)}")
        state[cid] = 1
        for d in work[cid]:
            visit(d, path + [cid])
        state[cid] = 2
        order.append(cid)

    for c in claims:
        visit(c["id"], [])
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
    return int(x) if isinstance(x, float) and x.is_integer() else x


def _list(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    if v is None or v == "":
        return []
    return [v]


def _show(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, list):
        return ", ".join(_show(x) for x in v)
    return str(v)


def evaluate(e: Any, env: Dict[str, Any]) -> Any:
    """The value of a checked expression, with `env` holding the current value of each referenced claim."""
    if not isinstance(e, dict):
        return [evaluate(x, env) for x in e] if isinstance(e, list) else e
    op = next(k for k in e if k in OPS)
    arg = e[op]
    if op == "const":
        return arg
    if op == "ref":
        return env.get(arg)
    if op == "format":
        args = {k: _show(evaluate(v, env)) for k, v in e.get("args", {}).items()}
        return _PLACEHOLDER.sub(lambda m: args[m.group(1)], arg).replace("{{", "{").replace("}}", "}")
    if op == "lookup":
        key = evaluate(arg, env)
        key = key[0] if isinstance(key, list) and key else key
        table = e["table"]
        if str(key) in table:
            return evaluate(table[str(key)], env)
        return evaluate(e.get("default"), env)
    if op == "if":
        cond, then, other = arg
        return evaluate(then, env) if evaluate(cond, env) else evaluate(other, env)
    val = evaluate(arg, env)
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
        want = evaluate(w[test], env)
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


# --- the skill ------------------------------------------------------------------------
class SpecSkill(Skill):
    """A Skill defined by a checked JSON spec (see the module docstring)."""

    def __init__(self, spec: Dict[str, Any], lang: str = "en", source: str = ""):
        super().__init__(lang)
        self.spec, self.source = spec, source
        self.name = spec["name"]
        self.inputs = list(spec.get("inputs", []))
        self.work = {c["id"]: c for c in spec["claims"]}
        self.order = _topo(spec["claims"], lambda msg: (_ for _ in ()).throw(SpecError(msg)))
        self.produces = tuple(self.order)
        self.triggers = [t.lower() for t in spec["triggers"]]
        words = set(self.triggers)
        for i in self.inputs:
            words.update(k.lower() for k in i.get("keywords", []))
            words.update(o.lower() for o in i.get("options", []))
        words.update(str(c.get("label", "")).lower() for c in spec["claims"] if c.get("label"))
        self._mention_words = sorted(w for w in words if w)
        # values stored as text that hold a list: an input with several options, or a filtered list
        self._lists = {i["id"] for i in self.inputs if i["parse"] == "choices"} | {
            c["id"] for c in spec["claims"] if isinstance(c["value"], dict) and "filter" in c["value"]}

    # what text is this skill's
    @staticmethod
    def _has(text: str, word: str) -> bool:
        if re.search(r"[A-Za-z0-9]", word):
            return re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", text) is not None
        return word in text  # Korean and other scripts: particles attach to the word

    def owns(self, text: str) -> bool:
        t = text.lower()
        return any(self._has(t, w) for w in self.triggers)

    def mentions(self, text: str) -> bool:
        t = text.lower()
        return any(self._has(t, w) for w in self._mention_words)

    def title(self, text: str) -> str:
        title = self.spec.get("title", self.name)
        if isinstance(title, dict):
            return title.get(self.lang) or title.get("en") or self.name
        return str(title)

    def label(self, cid: str) -> str:
        item = self.work.get(cid) or next((i for i in self.inputs if i["id"] == cid), {})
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
            kws = "|".join(re.escape(k.lower()) for k in sorted(item["keywords"], key=len, reverse=True))
            num = r"(\d[\d,]*(?:\.\d+)?)\s*(만)?"
            m = re.search(rf"{num}\s*(?:[^\d\s]+\s+){{0,2}}?(?:{kws})", t) or \
                re.search(rf"(?:{kws})[^\d]{{0,24}}?{num}", t)
            if not m:
                return None
            value = float(m.group(1).replace(",", "")) * (10000 if m.group(2) else 1)
            return _tidy(value)
        if parse == "pattern":
            m = re.search(item["pattern"], text, re.IGNORECASE)
            return m.group(1) if m else None
        hits = [(t.find(o.lower()), o) for o in item["options"] if self._has(t, o.lower())]
        if not hits:
            return None
        if parse == "choice":
            return min(hits)[1]
        return [o for o in item["options"] if any(o == h for _, h in hits)]

    def _store(self, cid: str, value: Any) -> Any:
        return ", ".join(_show(x) for x in value) if cid in self._lists and isinstance(value, list) else value

    def _load(self, cid: str, value: Any) -> Any:
        if cid in self._lists and isinstance(value, str):
            return [x.strip() for x in value.split(",") if x.strip()]
        return value

    def interpret(self, text: str, req: str, state: State, at: int) -> List[Claim]:
        """The inputs a request names; a new request also gets the defaults the state does not hold yet."""
        out: List[Claim] = []
        fresh = req != "probe" and self.owns(text)
        for item in self.inputs:
            value = self._read(item, text)
            if value is None and fresh and state.get(item["id"]) is None and "default" in item:
                value = item["default"]
            if value is None:
                continue
            out.append(Claim(item["id"], item["type"], self._store(item["id"], value), req, CONFIRMED, [],
                             self.label(item["id"]), at))
        if out:
            _log.info("spec %s: %s read %s", self.name, req, [(c.id, c.value) for c in out])
        return out

    # the work
    def _value(self, state: State, cid: str) -> Any:
        c = state.get(cid)
        if c is not None and c.status != INVALID:
            return self._load(cid, c.value)
        item = next((i for i in self.inputs if i["id"] == cid), None)
        return item.get("default") if item else None

    def _todo(self, state: State) -> List[str]:
        return [cid for cid in self.order if state.get(cid) is None or state.get(cid).status == INVALID]

    def next_step(self, state: State, req: str, at: int) -> Optional[List[Claim]]:
        todo = self._todo(state)
        if not todo:
            return None
        cid = todo[0]
        item = self.work[cid]
        deps = list(item.get("depends_on", []))
        env = {d: self._value(state, d) for d in deps}
        value = self._store(cid, evaluate(item["value"], env))
        _log.info("spec %s step %s -> %s", self.name, cid, value)
        return [Claim(cid, item["type"], value, req, CONFIRMED, deps, self.label(cid), at)]

    def pending(self, state: State) -> List[str]:
        return [self.label(c) for c in self._todo(state)]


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


__all__ = ["SpecSkill", "SpecError", "check_spec", "load_spec", "spec_skills", "describe", "evaluate", "OPS"]
