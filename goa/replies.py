"""What a model replied, checked before anything uses it.

Every JSON reply passes `ask`: a reply that cannot be read, or that does not have the shape asked for, is asked for
again with the reason; what can be read of a partly wrong reply is kept. A model that goes on answering wrong raises `BadReply`,
which holds no text of the reply, so nothing of it reaches the user."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Tuple

from . import log

_log = log.get("replies")

ASKS = 5   # how many times one reply is asked for at most, the first time included

_KINDS: Dict[str, Any] = {"object": dict, "array": list, "string": str, "boolean": bool, "number": (int, float), "integer": int}


class BadReply(RuntimeError):
    """The model kept answering in a form nothing can be read from. `why` is an English reason for the log."""

    def __init__(self, why: str, asks: int = ASKS):
        super().__init__(f"the model's reply could not be read ({why}), asked {asks} times")
        self.why = why


def parse(text: str) -> Any:
    """The JSON of a model's reply, out of a code fence or the prose around it. ValueError when there is none."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for m in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE):
        try:
            return json.loads(m.group(1).strip())
        except ValueError:
            pass
    dec, tries = json.JSONDecoder(), 0
    for i, ch in enumerate(text):
        if ch in "{[":
            tries += 1
            if tries > 200:   # a long text of brackets: each try may read to its end
                break
            try:
                return dec.raw_decode(text, i)[0]
            except (ValueError, RecursionError):
                continue
    raise ValueError(f"no JSON in model output: {text[:200]!r}")


def fit(data: Any, schema: Dict[str, Any], at: str = "the reply") -> Tuple[Any, List[str]]:
    """(`data` with what does not fit `schema` left out, problems). A list keeps the items that fit; a number or a boolean
    where a text is asked for becomes text; a missing optional field, or one that is null, is nothing."""
    kind = schema.get("type")
    want = _KINDS.get(kind or "")
    if kind == "string" and isinstance(data, (int, float)) and not isinstance(data, bool):
        data = str(data)
    if kind == "string" and isinstance(data, bool):
        data = "true" if data else "false"
    if want is not None and (not isinstance(data, want) or kind in ("number", "integer") and isinstance(data, bool)):
        return None, [f"{at} must be {'an' if kind[0] in 'aio' else 'a'} {kind}"]
    if "enum" in schema and data not in schema["enum"]:
        return None, [f"{at} must be one of {', '.join(map(str, schema['enum']))}"]
    problems: List[str] = []
    if kind == "object":
        out = dict(data)
        for key, sub in (schema.get("properties") or {}).items():
            if data.get(key) is None:
                out.pop(key, None)
                if key in schema.get("required", ()):
                    problems.append(f"{at} needs `{key}`")
                continue
            out[key], bad = fit(data[key], sub, f"`{key}`")
            if bad and key not in schema.get("required", ()):
                out.pop(key)
                _log.info("left out of a reply: %s", "; ".join(bad))
            else:
                problems += bad
        return out, problems
    if kind == "array" and isinstance(schema.get("items"), dict):
        kept, bad = [], []
        for x in data:
            got, why = fit(x, schema["items"], f"an item of {at}")
            if why:
                bad += why
            else:
                kept.append(got)
        if bad and not kept:
            return kept, list(dict.fromkeys(bad))
        if bad:
            _log.warning("%d item(s) of %s left out: %s", len(data) - len(kept), at, "; ".join(dict.fromkeys(bad))[:200])
        return kept, []
    return data, problems


def again(prompt: str, why: str) -> str:
    """`prompt` with why the last reply could not be used."""
    return (f"{prompt}\n\nYour last reply could not be used: {why}. Do not repeat work that is done. "
            "Reply with one JSON object only, in the form asked for.")


def lenient(schema: Dict[str, Any]) -> Dict[str, Any]:
    """`schema` as replies are held to it: a claim needs an id, a type and a value, and may leave the rest out."""
    if schema.get("type") == "array":
        return {**schema, "items": lenient(schema.get("items") or {})}
    if schema.get("type") != "object":
        return schema
    props = {k: lenient(v) for k, v in (schema.get("properties") or {}).items()}
    if "claims" in props:  # a step without `remaining` has nothing left to name
        return {**schema, "properties": props, "required": [k for k in schema.get("required", ()) if k != "remaining"]}
    if {"id", "depends_on"} <= set(props):
        props["depends_on"] = {}   # one id instead of a list of them is read too (see goa.admit)
        props["value"] = {}        # so is a list of values, and an empty one is refused there with its id
        return {**schema, "properties": props, "required": ["id", "type"]}
    return {**schema, "properties": props}


def ask(complete: Callable[[str], str], prompt: str, schema: Dict[str, Any], who: str = "model") -> Any:
    """The JSON that `complete(prompt)` replies, checked against `schema`; asked for again, at most ASKS times, when it cannot be used."""
    held, why, said = lenient(schema), "", prompt
    for n in range(1, ASKS + 1):
        text = complete(said)
        try:
            data = parse(text)
        except (ValueError, RecursionError):
            why = "it is empty" if not (text or "").strip() else "it holds no complete JSON"
        else:
            if data == {} and schema.get("required") == ["claims"]:   # nothing was read in the message
                return {"claims": []}
            data, problems = fit(data, held)
            if not problems:
                return data
            why = "; ".join(problems)[:400]
        _log.warning("%s: reply %d of %d cannot be used: %s", who, n, ASKS, why)
        said = again(prompt, why)
    raise BadReply(why)


__all__ = ["ASKS", "BadReply", "again", "ask", "fit", "parse"]
