"""Answer writing. Facts come from git (branch head or merge commit); the claim status picks the phrasing:

confirmed -> stated as decided, in_progress -> "working on", invalid -> never said,
superseded -> what changed and which request changed it, conflict -> both values and a question.
An online LLM writes the prose; offline (or on LLM failure) the templates below do.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from . import i18n, log
from .llm import LLM

_log = log.get("respond")

RULES = (
    "Write a short chat answer for the user in language '{lang}'. Use only the facts given. "
    "Say confirmed facts plainly. Say in-progress work as ongoing; never present it as settled. "
    "Never mention invalid claims. For changes, say what changed and which request (by ordinal) changed it. "
    "Values listed as unchanged were already so: say that, never that they changed. "
    "Only work listed as redoing is done again; work listed as working_on is ongoing, never redone. "
    "Words listed as noted were only written down: quote them and say you noted them, never that they were applied. "
    "For kind idle, say only that nothing is in progress; when asked is cancel, add that there is nothing to stop. "
    "For kind failed, say the request could not be started (with the reason, if given), that nothing was changed, "
    "and that sending it again starts it over. "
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

# A name that starts with a determiner or a possessive ("tomorrow's", "users'") takes no "the" before it.
_DETERMINED = re.compile(r"(?:(?:the|a|an|this|that|these|those|my|your|his|her|its|our|their|each|every|all|both|"
                         r"some|any|another)\s|“|\S*(?:['’]s|s['’])(?:\s|$))", re.IGNORECASE)


def _to(value) -> str:
    """`value` with 으로 or 로. Only a value that ends in a word takes 으로 ("60만원으로"): one that ends in a time or
    a parenthesis keeps 로, as what it is read by is not its last character ("KTX(서울→부산)로")."""
    v = str(value)
    return i18n.josa(v, "으로/로") if "가" <= v[-1:] <= "힣" else f"{v}로"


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
    def __init__(self, llm: LLM, lang: str):
        self.llm, self.lang, self.t = llm, lang, i18n.template_lang(lang)

    def write(self, facts: Dict[str, Any]) -> str:
        # "started", "nothing in progress", "failed", and explicit stop/cancel commands must be instant:
        # templates cover them, so no LLM round trip unless the language needs one
        instant = (facts.get("kind") in ("start", "idle", "failed") or bool(facts.get("instant"))) and self.t == self.lang
        if not self.llm.offline and not instant:
            try:
                text = self.llm.complete(RULES.format(lang=self.lang), json.dumps(facts, ensure_ascii=False), None,
                                         ANSWER_TOKENS)
                if text.strip():
                    return text.strip()
            except Exception as e:  # keep answering even when the provider is down
                _log.warning("LLM answer failed, using template: %s", e)
        return self.template(facts)

    # --- templates ------------------------------------------------------------
    def template(self, f: Dict[str, Any]) -> str:
        return getattr(self, "_" + f["kind"].replace("-", "_"))(f, self.t == "ko")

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
        return i18n.join((f"{l} {v}" for l, v in got), self.t) if ko else _the(*(f"{l} of {v}" for l, v in got))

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
            return s.strip()
        s = " ".join([f"Changed {_the(l)} to {n}." for l, o, n in ch] + added
                     + [_cap(f"{_the(l)} is already {v}.") for l, v in same])
        redo = _the(*f.get("redoing") or [])
        if redo and basis:
            s += f" Dropping {_the(*f.get('dropped') or f['redoing'])} found for {was} and redoing them for {now}."
        elif redo:
            s += f" Redoing {redo}."
        if work:
            s += f" Still working on {_the(*f['working_on'])}."
        return s.strip()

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
        q = (lambda x: f"‘{x}’") if ko else (lambda x: f"“{x}”")
        title, still = q(f["started"]), i18n.join(map(q, f.get("still_working") or []), self.t)
        if ko:
            if still:
                return f"{title} 건은 따로 확인할게요. {still} 작업은 계속 진행합니다."
            return f"{title} 작업을 시작했습니다. 진행되는 대로 알려 드릴게요."
        if still:
            return f"Got it. I'll check {title} separately and keep working on {still}."
        return f"Got it, I've started on {title}. I'll keep you posted as it goes."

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
        out = self._final_body(f, ko)
        return f"{picked} {out}" if picked else out

    def _final_body(self, f, ko):
        unapplied, cannot = self._unapplied(f, ko), self._cannot(f, ko)
        if cannot and not f["plan"]:
            return cannot + unapplied + self._disagree(f, ko)
        if f.get("lookup") and f["plan"]:
            found = ", ".join(f"{i18n.josa(l, '은/는')} {v}" if ko else f"{l} {v}" for l, v in f["plan"])
            out = f"확인했습니다. {found}입니다." if ko else f"Here is what I found: {found}."
            return " ".join(p for p in (out, cannot) if p) + unapplied + self._disagree(f, ko)
        plan = " → ".join(v for _, v in f["plan"])
        out = (f"일정입니다. {plan}." if ko and f.get("is_plan") else
               f"결과입니다. {plan}." if ko else f"Here is the result: {plan}.")
        if not ko and f.get("is_plan"):
            out = f"Here is your plan: {plan}."
        for label, value, nth, how in f.get("provenance") or []:
            if ko:
                out += (f" {i18n.josa(label, '은/는')} {nth} 요청에서 {_to(value)} 바꿨습니다." if how == "changed"
                        else f" {label} 조건은 {nth} 요청에서 반영했습니다.")
            else:
                out += " " + _cap(f"{_the(label)} was changed to {value} in your {nth} request." if how == "changed"
                                  else f"{_the(label)} ({value}) came from your {nth} request.")
        return out + (f" {cannot}" if cannot else "") + unapplied + self._disagree(f, ko)
