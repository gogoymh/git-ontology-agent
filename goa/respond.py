"""Answer writing. Facts come from git (branch head or merge commit); the claim status picks the phrasing:

confirmed -> stated as decided, in_progress -> "working on", invalid -> never said,
superseded -> what changed and which request changed it, conflict -> both values and a question.
An online LLM writes the prose; offline (or on LLM failure) the templates below do.
"""
from __future__ import annotations

import math
import json
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional

from . import i18n, log, oauth
from .llm import LLM
from .patterns import later

_log = log.get("respond")
grounds = later("grounds")

RULES = (
    "Write a short chat answer for the user in language '{lang}'. Use only the facts given. "
    "Say confirmed facts plainly. Say in-progress work as ongoing; never present it as settled. "
    "Never mention invalid claims. For changes, say what changed and which request (by ordinal) changed it. "
    "Values listed as unchanged were already so: say that, never that they changed. "
    "Only work listed as redoing is done again; work listed as working_on is ongoing, never redone. "
    "Words listed as noted were only written down: quote them and say you noted them, never that they were applied. "
    "For kind start, briefly acknowledge starting work on the requested task using the concrete facts given "
    "(title/started, first_step, targets, constraints, intent, and still_working if another task continues) in 1-2 natural sentences without generic boilerplate. "
    "For kind step, briefly report the newly confirmed decisions and findings and what is next (working_on) in 1-2 concise sentences while making clear work is still ongoing. "
    "For kind idle, say only that nothing is in progress; when asked is cancel, add that there is nothing to stop. "
    "For kind value, answer the question with the values given and the request each comes from; nothing is computed. "
    "For kind held, say the work waits for the user. Sentences listed as refused say which value was not used and why: "
    "always pass them on and never present such a value as applied. "
    "For kind failed, say the request could not be started (with the reason, if given), that nothing was changed, "
    "and that sending it again starts it over. "
    "For kind stopped_incomplete, state that the task did not complete and was not merged into main, naming the outcome, reason, and remaining items if given. "
    "When previous_interim is given, phrase the new interim update differently and never repeat previous_interim verbatim. "
    "When previous_interims is given on a final answer, those progress updates were already shown to the user above: "
    "continue naturally without repeating the same sentences, plan, or waiting boilerplate verbatim. "
    "When created_missions is given, YOU created those missions while handling this request: state plainly that you "
    "created them (for example in Korean: '작업 PRE-n을 만들었습니다'), and NEVER say they were already in progress, "
    "already existed, or that no new mission was created, even if another claim mentions them as running. "
    "Interim answers make clear the work is still going, EXCEPT kind check_failed (which is paused waiting for the user) and kind cancel (which stopped the task). Final answers give the complete result, name "
    "which later request added or changed each part, and ask the user to pick when a conflict is listed. "
    "For kind chosen, say which value the user picked and what is redone; for kind choose, ask again which "
    "value to keep. "
    "For kind check_failed, say which claim's check failed (with its command and exit status), that the "
    "branch was not merged into main, and that work is paused (not still running) until the user sends a "
    "follow-up fix or cancels it with /stop or Esc. "
    "For kind resolve_failed, say the workspace conflict could not be resolved (with the reason), that the "
    "conflict remains open, and nothing was changed. "
    "A conversation field holds earlier turns only as context: use it to understand what the latest request refers "
    "to and to answer it as a follow-up, but never repeat an earlier answer as this request's result. "
    "Files listed as changed or commands listed as run were done in the user's folder: name them. "
    "Format answers with clean Markdown for readability in a terminal. "
    "Keep short interim updates, acknowledgements, and single-fact lookups concise (1-2 plain sentences, no unnecessary headings). "
    "For structured, multi-part, or comparative final answers, organize clearly with short headings (##/###), bullet or numbered lists, "
    "**bold** key terms, `inline code` for commands, file paths, branches, and identifiers, and compact Markdown tables or fenced code blocks when helpful."
)


# Room for reasoning tokens, which count against the limit; the LLM retries with more on truncation.
ANSWER_TOKENS = 1024

# Interim kinds use a short timeout before falling back to templates so chat stays responsive.
INTERIM_KINDS = frozenset({"start", "step", "idle", "failed", "stopped_incomplete"})
INTERIM_TIMEOUT = 5.0

# A name that starts with a determiner or a possessive ("tomorrow's", "users'") takes no "the" before it.
_DETERMINED = re.compile(r"(?:(?:the|a|an|this|that|these|those|my|your|his|her|its|our|their|each|every|all|both|"
                         r"some|any|another)\s|“|\S*(?:['’]s|s['’])(?:\s|$))", re.IGNORECASE)


# A value that starts with where it is ("near the station", "in Haeundae").
_PLACED = r"(?i)(?:near|close to|next to|around|in|at|by|within|walking distance)\b"


def _to(value) -> str:
    """`value` with 으로 or 로. Only a value that ends in a word or is a number takes 으로 ("60만원으로", "30으로"):
    one that ends in a time or a parenthesis keeps 로, as what it is read by is not its last character
    ("KTX(서울→부산)로")."""
    v = str(value)
    return i18n.josa(v, "으로/로") if "가" <= v[-1:] <= "힣" or re.search(r"(?:^|\s)-?[\d,]+(?:\.\d+)?$", v) else f"{v}로"


# Facts that hold claim values: a number among them is shown with thousands commas, a list with commas between.
_VALUED = ("decided", "found", "new", "unchanged", "changed", "basis", "plan", "answer", "provenance", "conflicts",
           "chosen", "findings", "decisions", "values")


def shown(v: Any) -> Any:
    """A claim value as an answer shows it."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return i18n.number(v)
    if isinstance(v, (list, tuple)):
        return ", ".join(str(shown(x)) for x in v)
    return v


def _the(*names: str) -> str:
    """English names joined, with "the" where one needs it; one "the" covers the plain names that follow it."""
    out, covered = [], False
    for name in map(str, names):
        determined = bool(_DETERMINED.match(name))
        out.append(name if determined or covered else f"the {name}")
        covered = not determined
    return i18n.join(out, "en")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


class Responder:
    def __init__(self, llm: LLM, lang: str, interim_timeout: Optional[float] = None):
        self.llm, self.lang, self.t = llm, lang, i18n.template_lang(lang)
        if interim_timeout is None:
            raw = os.environ.get("GOA_INTERIM_TIMEOUT", "").strip()
            try:
                interim_timeout = float(raw) if raw else INTERIM_TIMEOUT
            except ValueError:
                interim_timeout = INTERIM_TIMEOUT
        self.interim_timeout = interim_timeout
        self._start_variant = 0
        # what an answer may say besides its facts, and the ids of the claims there are; the agent sets both
        self.known: Callable[[], List[str]] = list
        self.ids: Callable[[], List[str]] = list

    def _complete(self, system: str, prompt: str, timeout: Optional[float]) -> str:
        if timeout is None or timeout <= 0:
            return self.llm.complete(system, prompt, None, ANSWER_TOKENS)
        outer = oauth.current_cancel()
        if outer is not None and outer.cancelled:
            raise oauth.Cancelled(outer.reason or "cancelled")
        local_token = oauth.CancelToken("interim answer")
        done = threading.Event()
        box: Dict[str, Any] = {}

        def _run() -> None:
            try:
                with oauth.cancel_scope(local_token):
                    box["text"] = self.llm.complete(system, prompt, None, ANSWER_TOKENS)
            except BaseException as exc:  # noqa: BLE001
                box["err"] = exc
            finally:
                done.set()

        t = threading.Thread(target=_run, name="goa-interim-llm", daemon=True)
        t.start()
        if not done.wait(timeout):
            local_token.cancel(f"interim timeout ({timeout:.1f}s)")
            raise TimeoutError(f"LLM interim answer timed out after {timeout:.1f}s")
        if "err" in box:
            raise box["err"]
        return box.get("text") or ""

    def write(self, facts: Dict[str, Any]) -> str:
        # Only explicit stop/cancel commands stay instant; all other kinds (including start, step,
        # idle, failed, stopped_incomplete) are written by the LLM whenever online, with templates
        # used only as fallback when offline or when the LLM fails, times out, or returns empty.
        instant = facts.get("kind") == "cancel" and bool(facts.get("instant")) and self.t == self.lang
        if not self.llm.offline and not instant and not facts.get("template"):
            timeout = self.interim_timeout if facts.get("kind") in INTERIM_KINDS else None
            try:
                text = self._complete(
                    RULES.format(lang=self.lang),
                    json.dumps(facts, ensure_ascii=False),
                    timeout,
                )
                if text and text.strip():
                    why = grounds.trouble(text, facts, self.known(), self.lang, self.ids())
                    if not why:
                        return text.strip()
                    _log.warning("the model's answer is not sent, a template is: %s", why)
            except oauth.Cancelled:
                raise
            except Exception as e:  # keep answering even when the provider is down or slow
                _log.warning("LLM answer failed, using template: %s", e)
        return self.template(facts)

    def brief(self, f: Dict[str, Any]) -> str:
        """A correction in one short line, for a screen: what it was and what it is now. "" for anything else."""
        if f.get("kind") != "correction" or not f.get("changed") or f.get("refused"):
            return ""
        ko = self.t == "ko"
        rows = [(label, shown(old), shown(new)) for label, old, new in f["changed"]]
        more = len(rows) - 3
        if ko:
            said = ", ".join(f"{i18n.josa(label, '을/를')} {old}에서 {_to(new)}" for label, old, new in rows[:3]) + (f" 등 {len(rows)}가지를" if more > 0 else "") + " 바꿨습니다."
            said = f"{f['undone']} 요청을 되돌렸습니다. {said}" if f.get("undone") else said
        else:
            said = "Changed " + i18n.join([f"{_the(label)} from {old} to {new}" for label, old, new in rows[:3]] + ([f"{more} more"] if more > 0 else []), "en") + "."
            said = f"I took back your {f['undone']} request. {said}" if f.get("undone") else said
        new = self._new({"new": [(label, shown(v)) for label, v in f.get("new") or []]}, ko)
        return " ".join(p for p in (said, self._applied(new, ko) if new else "") if p)

    # --- templates ------------------------------------------------------------
    def template(self, f: Dict[str, Any]) -> str:
        ko = self.t == "ko"
        if f["kind"] == "value":  # asked for by name: every digit main holds, not a rounded one
            f = {**f, "values": [(n, format(v, ",") if type(v) is float and math.isfinite(v) else v, src)
                                 for n, v, src in f.get("values") or []]}
        f = {k: [tuple(shown(x) for x in row) for row in v] if k in _VALUED and v else v for k, v in f.items()}
        text = getattr(self, "_" + f["kind"].replace("-", "_"))(f, ko)
        refused = f.get("refused")
        if not refused:
            return text
        # a value the work cannot take is always said, and asked for again where the work waits for it
        left_out = all(r.endswith(("계산에 넣지 않았습니다.", "so I left it out.")) for r in refused)
        ask = "" if left_out or f["kind"] not in ("start", "held", "progress") else \
            "값을 다시 알려 주시면 이어서 계산합니다." if ko else "Tell me the value and I'll carry on."
        return " ".join(p for p in (text, *refused, ask) if p)

    def _held(self, f, ko):
        return f"{f['title']} 작업을 마치려면 확인이 필요합니다." if ko else f"{_cap(_the(f['title']))} needs your input to finish."

    def _value(self, f, ko):
        """What main holds, with the request each value comes from."""
        rows = f.get("values") or []
        nths = [nth for _, _, nth in rows]
        one = len(set(nths)) == 1 and nths[0]
        parts = []
        for label, v, nth in rows:
            src = "" if one or not nth else f"({nth} 요청)" if ko else f" (from your {nth} request)"
            parts.append(f"{i18n.josa(label, '은/는')} {v}{src}입니다." if ko else _cap(f"{_the(label)} is {v}{src}."))
        if one:
            parts.append(f"{one} 요청에서 나온 값입니다." if ko else f"That comes from your {one} request.")
        for label in f.get("unsettled") or []:
            parts.append(f"{i18n.josa(label, '은/는')} 아직 정해지지 않았습니다." if ko
                         else _cap(f"{_the(label)} is not settled yet."))
        return (" ".join(parts) + self._disagree(f, ko)).strip()

    def _pairs(self, pairs, ko: bool) -> List[str]:
        if ko:
            return [f"{i18n.josa(l, '은/는')} {v}" for l, v in pairs]
        return [f"{l}: {v}" for l, v in pairs]

    def _decided_sentence(self, f, ko) -> str:
        d = f.get("decided") or []
        if not d:
            return ""
        if ko:
            return " ".join(f"{i18n.josa(l, '은/는')} {_to(v)} 정했습니다." for l, v in d)
        return " ".join(f"{l} is set: {v}." for l, v in d)

    def _notes(self, f, ko) -> str:
        # no claim was read from these requests, so their words are quoted as noted, never as applied
        return i18n.join((f"‘{v}’" if ko else f"“{v}”" for v in f.get("noted") or []), self.t)

    def _unapplied(self, f, ko) -> str:
        # an answer must not pass over words that were only noted: one sentence says they were not applied
        notes, many = self._notes(f, ko), len(f.get("noted") or []) > 1
        if not notes:
            return ""
        return (f" 말씀하신 {notes} 요청은 메모만 해 두었고 반영하지 못했습니다." if ko
                else f" I noted {notes} but could not apply {'them' if many else 'it'}.")

    def _cannot(self, f, ko) -> str:
        # offline, nothing was done for these requests: say so instead of an empty result
        names = f.get("unhandled") or []
        if not names:
            return ""
        quoted = i18n.join((f"‘{v}’" if ko else f"“{v}”" for v in names), self.t)
        return f"{quoted} 요청은 오프라인에서는 처리할 수 없습니다." if ko else f"I can't handle {quoted} offline."

    def _new(self, f, ko) -> str:
        got = f.get("new") or []
        # a place says itself where it is ("the hotel area near the station"), anything else is the value of the name
        return i18n.join((f"{l} {v}" for l, v in got), self.t) if ko else _the(
            *(f"{l} {v}" if re.match(_PLACED, str(v)) else f"{l} of {v}" for l, v in got))

    def _applied(self, new: str, ko: bool) -> str:
        return f"말씀하신 {new} 조건을 반영했습니다." if ko else f"Noted {new}."

    def _supplement(self, f, ko):
        new = self._new(f, ko)
        notes = self._notes(f, ko)
        redo = i18n.join(f.get("redoing") or [], self.t) if ko else _the(*f.get("redoing") or [])
        work = i18n.join(f.get("working_on") or [], self.t) if ko else _the(*f.get("working_on") or [])
        # a condition said again with the value it already has: nothing is applied or redone for it
        parts = [self._decided_sentence(f, ko)] + [
            f"{i18n.josa(l, '은/는')} 이미 {v}입니다." if ko else _cap(f"{_the(l)} is already {v}.")
            for l, v in f.get("unchanged") or []]
        if new and ko:
            parts.append(f"말씀하신 {new} 조건을 반영해 {i18n.josa(redo, '을/를')} 다시 고르는 중입니다." if redo
                         else self._applied(new, ko))
        elif new:
            parts.append(f"Applying {new} you mentioned, I'm redoing {redo}." if redo else self._applied(new, ko))
        if notes:
            parts.append(f"말씀하신 {notes} 요청은 메모해 두었습니다." if ko else f"Noted {notes}.")
        if work:
            parts.append(f"지금 {i18n.josa(work, '을/를')} 진행하는 중입니다." if ko else f"Still working on {work}.")
        return " ".join(p for p in parts if p)

    def _correction(self, f, ko):
        ch = f["changed"]
        # the corrected values the dropped work was built on; every changed value when nothing says which
        basis = f.get("basis") or ch
        redo = i18n.join(f.get("redoing") or [], self.t)
        old = i18n.join(f.get("dropped") or [], self.t)
        was = i18n.join((str(o) for _, o, _ in basis), self.t)
        now = i18n.join((str(n) for _, _, n in basis), self.t)
        work = i18n.join(f.get("working_on") or [], self.t)
        same = f.get("unchanged") or []
        # conditions the same request added beside the ones it changed
        new = self._new(f, ko)
        added = [self._applied(new, ko)] if new else []
        if ko:
            s = " ".join([f"{i18n.josa(l, '을/를')} {_to(n)} 바꿨습니다." for l, o, n in ch] + added
                         + [f"{i18n.josa(l, '은/는')} 이미 {v}입니다." for l, v in same])
            if redo and basis:
                s += f" {was} 기준으로 찾던 {i18n.josa(old or redo, '은/는')} 버리고 {now} 기준으로 다시 찾고 있습니다."
            elif redo:  # nothing changed value, yet work is still open
                s += f" {i18n.josa(redo, '을/를')} 다시 찾고 있습니다."
            if work:
                s += f" 지금 {i18n.josa(work, '을/를')} 진행하는 중입니다."
            return (f"{f['undone']} 요청의 정정을 되돌렸습니다. {s}" if f.get("undone") else s).strip()
        s = " ".join([f"Changed {_the(l)} to {n}." for l, o, n in ch] + added
                     + [_cap(f"{_the(l)} is already {v}.") for l, v in same])
        redo = _the(*f.get("redoing") or [])
        if redo and basis:
            s += f" Dropping {_the(*f.get('dropped') or f['redoing'])} found for {was} and redoing them for {now}."
        elif redo:
            s += f" Redoing {redo}."
        if work:
            s += f" Still working on {_the(*f['working_on'])}."
        return (f"I took back the correction in your {f['undone']} request. {s}" if f.get("undone") else s).strip()

    def _independent(self, f, ko):
        ans = " ".join(f"{i18n.josa(l, '은/는')} {v}입니다." if ko else f"{l} is {v}." for l, v in f["answer"])
        # nothing found leaves only what was not done or not applied
        ans = (" ".join(p for p in (ans, self._cannot(f, ko)) if p) + self._unapplied(f, ko)
               + self._disagree(f, ko)).strip()
        still = i18n.join(f.get("still_working") or [], self.t)
        if still:
            ans += f" {i18n.josa(still, '은/는')} 계속 짜고 있습니다." if ko else f" Still working on {_the(*f['still_working'])}."
        return ans

    def _start(self, f, ko):
        explicit = f.get("variant")
        if explicit is not None:
            return self._start_for_variant(f, ko, int(explicit) % 2)
        prev = str(f.get("previous_interim") or "").strip()
        v = self._start_variant % 2
        self._start_variant += 1
        text = self._start_for_variant(f, ko, v)
        if prev and text == prev:
            text = self._start_for_variant(f, ko, (v + 1) % 2)
        return text

    def _start_for_variant(self, f, ko, variant: int):
        q = (lambda x: f"‘{x}’") if ko else (lambda x: f"“{x}”")
        raw_title = str(f["started"])
        title = q(raw_title)
        still = i18n.join(map(q, f.get("still_working") or []), self.t)
        first_step = str(f.get("first_step") or "").strip()
        targets = [str(t).strip() for t in (f.get("targets") or []) if str(t).strip()]
        constraints = f.get("constraints") or []
        intent = str(f.get("intent") or "").strip()
        target_str = ", ".join(f"`{t}`" for t in targets)

        if still:
            if ko:
                if first_step:
                    return f"{title} 건은 {first_step}부터 따로 확인합니다. {still} 작업은 이어갑니다."
                if target_str:
                    return f"{title} 건은 {target_str}부터 따로 봅니다. {still} 작업은 이어갑니다."
                return f"{title} 건은 따로 확인합니다. {still} 작업은 이어갑니다."
            if first_step:
                return f"Checking {title} separately ({first_step} first); keeping {still} running."
            if target_str:
                return f"Checking {title} separately (starting with {target_str}); keeping {still} running."
            return f"Checking {title} separately while keeping {still} running."

        if first_step:
            if ko:
                c_str = f"({', '.join(f'{l} {v}' for l, v in constraints)})" if constraints else ""
                if variant == 0:
                    return f"{raw_title}{c_str}: {first_step}부터 확인합니다."
                return f"{raw_title}{c_str} 처리 중입니다. 먼저 {i18n.josa(first_step, '을/를')} 봅니다."
            c_str = f" ({', '.join(f'{l} {v}' for l, v in constraints)})" if constraints else ""
            if variant == 0:
                return f"{_cap(raw_title)}{c_str}: checking {first_step} first."
            return f"Starting {raw_title}{c_str}. Looking at {first_step} first."

        if target_str:
            if ko:
                by_intent = {
                    "fix": (
                        f"{title}: {target_str}에서 원인을 먼저 찾습니다.",
                        f"{target_str} 코드를 열어 {title} 원인을 확인합니다.",
                    ),
                    "test": (
                        f"{title}: {target_str} 기준으로 테스트를 먼저 확인합니다.",
                        f"{target_str} 상태를 확인해 {title} 검증을 진행합니다.",
                    ),
                    "write": (
                        f"{title}: {target_str} 주변 구조를 먼저 읽습니다.",
                        f"{target_str}부터 살펴 {title} 초안을 잡습니다.",
                    ),
                    "update": (
                        f"{title}: {target_str}의 현재 구현부터 읽습니다.",
                        f"{target_str} 변경 범위를 먼저 확인합니다({title}).",
                    ),
                }
                pair = by_intent.get(intent, (
                    f"{title}: {target_str}부터 읽어 확인합니다.",
                    f"{target_str} 내용을 먼저 확인합니다({title}).",
                ))
                return pair[variant]
            by_intent = {
                "fix": (
                    f"{title}: inspecting {target_str} for the cause first.",
                    f"Opening {target_str} to trace {title}.",
                ),
                "test": (
                    f"{title}: checking tests around {target_str} first.",
                    f"Checking {target_str} to verify {title}.",
                ),
                "write": (
                    f"{title}: reading {target_str} context first.",
                    f"Reviewing {target_str} before drafting {title}.",
                ),
                "update": (
                    f"{title}: reading current code in {target_str} first.",
                    f"Checking {target_str} to scope {title}.",
                ),
            }
            pair = by_intent.get(intent, (
                f"{title}: reading {target_str} first.",
                f"Inspecting {target_str} for {title}.",
            ))
            return pair[variant]

        if ko:
            by_intent = {
                "fix": (
                    f"{title}: 관련 위치와 원인부터 확인합니다.",
                    f"{title} 원인을 먼저 짚어 봅니다.",
                ),
                "test": (
                    f"{title}: 테스트 실행 조건부터 확인합니다.",
                    f"{title} 검증을 먼저 돌립니다.",
                ),
                "write": (
                    f"{title}: 필요한 구성과 조건부터 정리합니다.",
                    f"{title} 초안에 들어갈 항목부터 잡습니다.",
                ),
                "update": (
                    f"{title}: 바꿀 범위와 현재 상태부터 확인합니다.",
                    f"{title} 대상 상태를 먼저 봅니다.",
                ),
                "explain": (
                    f"{title}: 관련 사실부터 확인합니다.",
                    f"{title} 내용을 먼저 찾아봅니다.",
                ),
            }
            pair = by_intent.get(intent, (
                f"{title}: 요청 조건과 첫 단계부터 확인합니다.",
                f"{title} 처리에 필요한 정보부터 모읍니다.",
            ))
            return pair[variant]

        by_intent = {
            "fix": (
                f"{title}: tracing the cause first.",
                f"Checking what triggers {title} first.",
            ),
            "test": (
                f"{title}: checking the test setup first.",
                f"Preparing to verify {title} first.",
            ),
            "write": (
                f"{title}: outlining the key points first.",
                f"Drafting the structure for {title} first.",
            ),
            "update": (
                f"{title}: reviewing the current state before changing it.",
                f"Checking the scope for {title} first.",
            ),
            "explain": (
                f"{title}: looking up the relevant facts first.",
                f"Checking the details for {title} first.",
            ),
        }
        pair = by_intent.get(intent, (
            f"{title}: checking the requirements and first step.",
            f"Reviewing what {title} needs first.",
        ))
        return pair[variant]

    def _step(self, f, ko):
        def _val(v: Any) -> str:
            s = " ".join(str(v).split())
            return s if len(s) <= 80 else s[:79] + "…"

        parts: List[str] = []
        for l, v in (f.get("decisions") or [])[:2]:
            ls, vs = str(l), _val(v)
            if ko:
                if vs.lower().startswith(ls.lower()):
                    parts.append(f"{_to(vs)} 정했습니다.")
                else:
                    parts.append(f"{i18n.josa(ls, '은/는')} {_to(vs)} 정했습니다.")
            else:
                if vs.lower().startswith(ls.lower()):
                    parts.append(f"Set {vs}.")
                else:
                    parts.append(f"{_cap(ls)}: {vs}.")
        for l, v in (f.get("findings") or [])[:2]:
            ls, vs = str(l), _val(v)
            if ko:
                if vs.lower().startswith(ls.lower()):
                    parts.append(f"{_to(vs)} 확인했습니다.")
                else:
                    parts.append(f"{i18n.josa(ls, '은/는')} {_to(vs)} 확인했습니다.")
            else:
                if vs.lower().startswith(ls.lower()):
                    parts.append(f"Found {vs}.")
                else:
                    parts.append(f"Found {ls}: {vs}.")
        work = [str(w) for w in (f.get("working_on") or []) if str(w).strip()]
        if work and parts:
            nxt = work[0]
            parts.append(f"다음은 {i18n.josa(nxt, '을/를')} 확인합니다." if ko else f"Next: {nxt}.")
        return " ".join(parts).strip()

    def _failed(self, f, ko):
        # a request whose start failed: nothing of it was kept, so it is sent again as a new request
        why = f.get("reason") or ""
        if ko:
            title = f"‘{f['started']}’"
            return (f"{title} 작업을 시작하지 못했습니다." + (f" 오류: {why}." if why else "")
                    + " 바뀐 것은 없으니 다시 보내 주시면 새로 시작합니다.")
        title = f"“{f['started']}”"
        return f"I couldn't start {title}" + (f": {why}." if why else ".") \
            + " Nothing was changed, so send it again to start over."

    def _idle(self, f, ko):
        if f.get("asked") == "cancel":
            return "진행 중인 요청이 없어 멈출 것이 없습니다." if ko else "Nothing is in progress, so there is nothing to stop."
        return "지금 진행 중인 요청이 없습니다." if ko else "Nothing is in progress right now."

    def _progress(self, f, ko):
        head = self._decided_sentence(f, ko)
        found = f.get("found") or []
        work = i18n.join(f.get("working_on") or [], self.t)
        if ko:
            parts = [head]
            if found:
                parts.append(" ".join(f"{i18n.josa(l, '은/는')} {v}까지 찾았습니다." for l, v in found))
            if work:
                parts.append(f"지금 {i18n.josa(work, '을/를')} 진행하는 중입니다.")
        else:
            parts = [head] + [f"Found {l}: {v}." for l, v in found]
            if work:
                parts.append(f"Now working on {_the(*f['working_on'])}.")
        return " ".join(p for p in [*parts, self._cannot(f, ko)] if p).strip()

    def _cancel(self, f, ko):
        kept = i18n.join(f.get("kept") or [], self.t)
        if ko:
            s = f"{i18n.josa(f['stopped'], '을/를')} 멈췄습니다."
            return s + (f" 지금까지 찾은 {i18n.josa(kept, '은/는')} 기록으로만 남겨 두었습니다." if kept else "")
        return f"Stopped {_the(f['stopped'])}." + (f" What I found so far ({kept}) stays in history only." if kept else "")

    def _disagree(self, f, ko) -> str:
        return "".join(f" {i18n.josa(label, '이/가')} 두 요청에서 다르게 나왔습니다. {i18n.josa(str(a), '과/와')} {b} 중 어느 쪽으로 할까요?" if ko
                       else f" Your requests disagree on {_the(label)}: {a} or {b}?"
                       for label, a, b in f.get("conflicts") or [])

    def _picked(self, f, ko) -> str:
        if ko:
            return " ".join(f"{i18n.josa(l, '은/는')} {_to(v)} 정했습니다." for l, v in f.get("chosen") or [])
        return " ".join(f"Going with {v} for {_the(l)}." for l, v in f.get("chosen") or [])

    def _chosen(self, f, ko):
        redo = f.get("redoing") or []
        if not redo:
            return self._picked(f, ko)
        if ko:
            return f"{self._picked(f, ko)} 이에 맞춰 {i18n.josa(i18n.join(redo, self.t), '을/를')} 다시 계산하고 있습니다."
        return f"{self._picked(f, ko)} Redoing {_the(*redo)} to match."

    def _choose(self, f, ko):
        return ("어느 값으로 할지 확실하지 않습니다." if ko else "I'm not sure which value you meant.") + self._disagree(f, ko)

    def _clarify(self, f, ko):
        if ko:
            return f"지금 하던 {f['target']}에 반영할까요, 별도로 처리할까요?"
        return f"Should I apply this to {_the(f['target'])} in progress, or handle it separately?"

    def _check_failed(self, f, ko):
        items = f.get("failed") or []
        parts = [f"{label} (`{cmd}`, exit {rc})" for label, cmd, rc, _ in items]
        detail = ", ".join(parts)
        if ko:
            return (f"‘{f['title']}’ 확인 명령이 통과하지 않아 main에 병합하지 않았습니다."
                    + (f" 실패: {detail}." if detail else "")
                    + " 작업은 일시 정지되었습니다. 수정 요청을 보내거나 Esc 또는 /stop으로 취소할 수 있습니다.")
        return (f"Checks failed for “{f['title']}”, so it was not merged into main."
                + (f" Failed: {detail}." if detail else "")
                + " Work is paused; send a follow-up to fix it, or press Esc or run /stop to cancel.")

    def _stopped_incomplete(self, f, ko):
        outcome = f.get("outcome") or "stalled"
        reason = f.get("reason") or ""
        rem = f.get("remaining") or []
        title = f.get("title") or ""
        labels = {
            "stalled": ("진전이 멈췄습니다", "stalled"),
            "budget_exhausted": ("단계 예산을 모두 사용했습니다", "exhausted its step budget"),
            "failed": ("실행 중 오류가 발생했습니다", "failed"),
            "cancelled": ("작업이 중단되었습니다", "was cancelled"),
        }
        ko_lbl, en_lbl = labels.get(outcome, ("완료 조건을 충족하지 못했습니다", f"stopped ({outcome})"))
        rem_str = ", ".join(str(x) for x in rem[:5])
        if ko:
            msg = f"'{title}' 작업을 완료하지 못해 main에 병합하지 않았습니다({ko_lbl})."
            if reason:
                msg += f" 사유: {reason}."
            if rem_str:
                msg += f" 남은 항목: {rem_str}."
            return msg
        msg = f"Did not complete “{title}”, so it was not merged into main ({en_lbl})."
        if reason:
            msg += f" Reason: {reason}."
        if rem_str:
            msg += f" Remaining: {rem_str}."
        return msg

    def _resolve_failed(self, f, ko):
        items = f.get("errors") or []
        detail = "; ".join(f"{label} ({reason})" if reason else label for label, reason in items)
        if ko:
            return ("워크스페이스 충돌을 처리하지 못해 변경을 보류했습니다."
                    + (f" 원인: {detail}." if detail else "")
                    + " 작업 폴더를 정리한 뒤 다시 선택해 주세요.")
        return ("Could not resolve the workspace conflict, so nothing was changed."
                + (f" Reason: {detail}." if detail else "")
                + " Clean up your workspace and choose again.")

    def _final(self, f, ko):
        picked = self._picked(f, ko)
        out = " ".join(p for p in (self._final_body(f, ko), self._defaults(f, ko)) if p)
        return f"{picked} {out}" if picked else out

    def _defaults(self, f, ko) -> str:
        """The inputs nobody set, in one line: the result stands on them."""
        rows = ", ".join(f"{label} {v}" for label, v in f.get("defaults") or [])
        if not rows:
            return ""
        return f"말씀하지 않은 항목은 기본값으로 계산했습니다: {rows}." if ko else f"You did not set these, so I used the defaults: {rows}."

    def _created_missions_sentence(self, f, ko: bool) -> str:
        created = f.get("created_missions") or []
        labels: List[str] = []
        for item in created:
            if isinstance(item, dict):
                lbl = str(item.get("ticket") or "").strip()
                if not lbl and item.get("mission") is not None:
                    lbl = f"mission:{item['mission']}"
            else:
                lbl = str(item).strip()
            if lbl and lbl not in labels:
                labels.append(lbl)
        if not labels:
            return ""
        if ko:
            joined = ", ".join(labels)
            return f"작업 {i18n.josa(joined, '을/를')} 만들었습니다."
        noun = "mission" if len(labels) == 1 else "missions"
        return f"Created {noun} {', '.join(labels)}."

    def _final_body(self, f, ko):
        unapplied, cannot = self._unapplied(f, ko), self._cannot(f, ko)
        created_line = self._created_missions_sentence(f, ko)
        if created_line and not f["plan"]:
            return created_line + (f" {cannot}" if cannot else "") + unapplied + self._disagree(f, ko)
        if cannot and not f["plan"]:
            return cannot + unapplied + self._disagree(f, ko)
        if f.get("lookup") and f["plan"]:
            found = ", ".join(f"{i18n.josa(l, '은/는')} {v}" if ko else f"{l} {v}" for l, v in f["plan"])
            out = f"확인했습니다. {found}입니다." if ko else f"Here is what I found: {found}."
            return " ".join(p for p in (created_line, out, cannot) if p) + unapplied + self._disagree(f, ko)
        plan = " → ".join(str(v) for _, v in f["plan"])
        out = (f"일정입니다. {plan}." if ko and f.get("is_plan") else
               f"결과입니다. {plan}." if ko else f"Here is the result: {plan}.")
        if not ko and f.get("is_plan"):
            out = f"Here is your plan: {plan}."
        if not plan and (f.get("provenance") or f.get("files")):  # a correction nothing depends on: what changed is the whole answer
            out = ""
        if created_line:
            out = f"{created_line} {out}" if plan else created_line
        for label, value, nth, how in f.get("provenance") or []:
            if ko:
                # a condition the plan does not show by itself ("교통편(KTX)") is named with its value
                text = str(value)
                named = label if text in plan else f"{label}({text})"
                out += (f" {i18n.josa(label, '은/는')} {nth} 요청에서 {_to(value)} 바꿨습니다." if how == "changed"
                        else f" {named} 조건은 {nth} 요청에서 반영했습니다.")
            else:
                out += " " + _cap(f"{_the(label)} was changed to {value} in your {nth} request." if how == "changed"
                                  else f"{_the(label)} ({value}) came from your {nth} request.")
        return out.strip() + (f" {cannot}" if cannot else "") + unapplied + self._disagree(f, ko)
