"""What GOA did to the user's files, as claims of the conversation, and what is said and asked about it.

Every request that worked on files leaves one claim on main, `worktree.files.<n>`: which files were added, changed or deleted,
whether they are in the user's folder, kept beside it or taken back, and why. Answers are written from that claim and from Git,
never from what the model said it did.

    무슨 파일 바꿨어? / diff 보여줘 / a.txt는 왜 바뀌었어? / b.txt 원래 내용이 뭐였어?      answered without the model, nothing stored
    적용해줘 / 버려줘                    what is held goes into the folder, or is thrown away
    되돌려줘 / 첫 번째 요청만 되돌려줘 / b.txt만 원래대로 / 다시 적용해줘       taken back and put in again, a commit each time

This is the only place such words are read as being about files."""
from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import i18n, inquiry, log, notes, timeline
from .intake import whole
from .ontology import CONFIRMED, CONFLICT, DECISION, FINDING, IN_PROGRESS, REQUEST, Claim, State
from .patterns import lazy
from .safety import redact_secrets

if TYPE_CHECKING:
    from .agent import Agent, Answer, Task
    from .worktree import MergeResult

_log = log.get("filework")
PREFIX = "worktree.files."
SHOWN = 6            # files named in one line; the rest is counted
DIFF_LINES = 40      # lines of a change shown
MAX_CHARS = 200

_NAME = r"[\w가-힣][\w가-힣./-]{0,80}\.[A-Za-z][A-Za-z0-9]{0,7}(?![A-Za-z0-9])"
# a request to change files, not one to write something in the answer
_EDITS = lazy(r"고쳐|고치|수정|만들|추가|바꿔|바꾸|지워|삭제|작성|옮겨|정리|리팩터|리팩토링|구현|저장|\b(?:fix|edit|create|make|add|change|write|update|remove|delete|rename|move|refactor|implement|save)\b", re.IGNORECASE)
_ABOUT_FILES = lazy(_NAME + r"|파일|코드|함수|버그|테스트|\b(?:files?|code|bugs?|tests?|functions?|scripts?|modules?)\b", re.IGNORECASE)
_LOOK = lazy(r"(?:적용|반영)(?:은|을)?\s?(?:하기|되기)\s?전에.{0,12}(?:보여|확인|보고)|(?:바로|아직|먼저)?\s?(?:적용|반영)(?:은|을)?\s?하지\s?(?:말|마)|(?:적용|반영)은\s?(?:나중|이따|아직)|미리\s?보여"
             r"|\bbefore (?:you )?(?:apply|appl|merg|chang)|\b(?:do not|don['’]?t|without) (?:yet )?(?:apply|appl)(?:y|ying)\b|\bpreview\b", re.IGNORECASE)


# --- the claim --------------------------------------------------------------------------------------------------------------------
class Work(NamedTuple):
    n: int
    claim: Claim

    @property
    def v(self) -> Dict[str, Any]:
        return self.claim.value   # type: ignore[return-value]

    @property
    def files(self) -> List[List[Any]]:
        """[A|M|D, path, "" | "disk" | "undone", request that last did that]"""
        return self.v.get("files") or []

    @property
    def held(self) -> bool:
        return self.v.get("state") == "held"

    @property
    def on(self) -> List[List[Any]]:
        return [f for f in self.files if f[2] != "undone"] if self.v.get("state") == "applied" else []

    @property
    def off(self) -> List[List[Any]]:
        return [f for f in self.files if f[2] == "undone"] if self.v.get("state") == "applied" else []


def works(state: State) -> List[Work]:
    """What each request did to files, oldest first."""
    out = [Work(int(c.id[len(PREFIX):]), c) for c in state if c.id.startswith(PREFIX) and c.id[len(PREFIX):].isdigit() and isinstance(c.value, dict)]
    return sorted(out, key=lambda w: w.n)


def _claim(n: int, value: Dict[str, Any], req: str, at: int = 0) -> Claim:
    status = CONFIRMED if value["state"] != "held" else CONFLICT if value.get("why") == "clash" else IN_PROGRESS
    return Claim(f"{PREFIX}{n}", FINDING, value, req, status, [], "files", at, evidence="observed")


def _value(res: "MergeResult", by: int) -> Dict[str, Any]:
    """The value of the claim for what became of an edit."""
    state = {"clean": "applied", "noop": "none", "lost": "lost"}.get(res.status, "held")
    v: Dict[str, Any] = {"state": state, "files": [[k, p, "disk" if disk and state == "applied" else "", by] for k, p, disk in res.changes]}
    if state == "held":
        v.update(why=res.why or "error", detail=redact_secrets(res.detail), on=res.on)
    if res.clashes:
        v["clash"] = [[c.path, c.how, redact_secrets(c.ours), redact_secrets(c.theirs)] for c in res.clashes[:SHOWN]]
    for key, got in (("commit", res.commit), ("ref", res.ref), ("leaks", [list(x) for x in res.leaks]), ("ignored", res.ignored)):
        if got:
            v[key] = got
    return v


def wants_look(texts: Iterable[str]) -> bool:
    """Whether the user asked to see the change before it is applied."""
    return any(_LOOK.search(t[:4000]) for t in texts)


def record(a: "Agent", task: "Task", merged: State, main: State, res: "MergeResult") -> bool:
    """Note on `merged` what became of the edits of `task`; what the model said it did to files that are not there is left out.
    Returns whether the work is held back."""
    texts = [str(merged.get(r).value) for r in task.requests if merged.get(r) is not None]
    v = _value(res, task.n)
    told = [c for c in merged if c.from_ in task.requests and c.type in (FINDING, DECISION) and not c.id.startswith("worktree.")]
    names = {os.path.basename(f[1]) for f in v["files"]} | {os.path.basename(x) for t in texts for x in re.findall(_NAME, t[:4000])}
    untrue = [c for c in told if c.id.startswith(("files.", "file.")) or any(x in f"{c.id} {c.value} {c.label}" for x in names)]
    if v["state"] == "none" and not v.get("ignored") and not untrue and not any(_EDITS.search(t[:4000]) and _ABOUT_FILES.search(t[:4000]) for t in texts):
        return False   # nobody asked for a change of files
    if v["state"] != "applied" and untrue:
        for c in untrue:
            old = main.get(c.id)
            merged.claims.pop(c.id, None)
            if old is not None:
                merged.put(old.clone())
        v["said"] = [c.id for c in untrue]   # still on req/<n>: back on main once the edit is applied
        _log.info("%s: %s say(s) what is not in the user's files, left out of main", task.req, v["said"])
    a.clock += 1
    merged.put(_claim(task.n, v, task.req, a.clock))
    _log.info("%s: files are %s %s (%d)", task.req, v["state"], v.get("why", ""), len(v["files"]))
    return v["state"] == "held"


# --- the words ----------------------------------------------------------------------------------------------------------------------
class _Say:
    def __init__(self, a: "Agent"):
        self.a, self.ko = a, i18n.template_lang(a.lang) == "ko"

    def __call__(self, ko: str, en: str) -> str:
        return ko if self.ko else en

    def path(self, path: str) -> str:
        """The name from the folder the user works in."""
        rel = self.a.worktrees.relpath.replace(os.sep, "/")
        return path[len(rel) + 1:] if rel and path.startswith(rel + "/") else path

    def names(self, paths: Iterable[str]) -> str:
        rows = [self.path(p) for p in dict.fromkeys(paths)]
        more = len(rows) - SHOWN
        if more > 0:
            return ", ".join(rows[:SHOWN]) + self(f" 외 {more}개", f" and {more} more")
        return ", ".join(rows) if self.ko else i18n.join(rows, "en")

    def kinds(self, files: Sequence[Sequence[Any]]) -> str:
        """"바꾼 파일: a.txt. 새 파일: b.txt." """
        parts = [(self.names(f[1] for f in files if f[0] == k), ko, en) for k, ko, en in (("M", "바꾼 파일", "Changed"), ("A", "새 파일", "Added"), ("D", "지운 파일", "Deleted"))]
        return " ".join(self(f"{ko}: {got}.", f"{en}: {got}.") for got, ko, en in parts if got)

    def op(self, why: str) -> str:
        return self({"merge": "병합", "rebase": "리베이스", "cherry-pick": "체리픽", "revert": "리버트"}[why], f"a {why}")


def note(a: "Agent", state: State, reqs: Iterable[int]) -> str:
    """What the answer to these requests says about the user's files; "" when they had nothing to do with any."""
    say = _Say(a)
    return " ".join(x for w in works(state) if w.n in set(reqs) for x in [_note(a, w, say)] if x)


def _note(a: "Agent", w: Work, say: _Say) -> str:
    v, state = w.v, w.v.get("state")
    out = ""
    if state == "applied":
        out = say.kinds(w.on)
        disk = [f[1] for f in w.on if f[2] == "disk"]
        leaks = {p for p, _ in v.get("leaks") or []}
        mine = [p for p in disk if p not in leaks]
        if mine and a.worktrees.available:
            out += say(f" {i18n.josa(say.names(mine), '은/는')} 아직 커밋하지 않은 편집이 있어 파일에만 넣고 커밋하지 않았습니다.",
                       f" You have uncommitted edits in {say.names(mine)}, so I put the change in the file and did not commit it.")
        if leaks and a.worktrees.available:
            out += say(f" {say.names(leaks)}에는 비밀키로 보이는 값이 있어 커밋하지 않았습니다.", f" {say.names(leaks)} holds what looks like a secret key, so I did not commit it.")
    elif state == "none":
        out = say("바뀐 파일이 없습니다.", "No files were changed.")
    elif state == "lost":
        out = say("작업 폴더가 사라져 파일을 바꾸지 못했습니다. 다시 요청해 주세요.", "My work folder is gone, so no files were changed. Please ask again.")
    elif state == "held":
        out = _held(a, w, say)
    if v.get("ignored"):
        names = say.names(v["ignored"])
        out += say(f" 커밋에 넣지 않는 파일인 {i18n.josa(names, '은/는')} 작업 폴더에서만 바뀌었고 원본에는 넣지 않았습니다.",
                   f" {names} is kept out of commits: it changed in my work folder only, and yours is as it was.")
    return out.strip()


def _held(a: "Agent", w: Work, say: _Say) -> str:
    v, why = w.v, str(w.v.get("why"))
    names = say.names(f[1] for f in w.files)
    later = say("‘적용해줘’라고 하시면 넣고, ‘버려줘’라고 하시면 버립니다.", "Say “apply it” to put it in, or “discard it” to drop it.")
    kept = say(f"{names} 변경은 적용하지 않고 보관했습니다.", f"The change to {names} is not applied; I kept it.")
    if not w.files:   # it could not even be kept
        return say(f"고친 파일을 옮기지 못해 GOA의 작업 폴더에 그대로 두었습니다. Git이 남긴 말: “{v.get('detail')}”. ‘적용해줘’라고 하시면 다시 해 봅니다.",
                   f"I could not take the files out of my work folder, so they stay there. Git said: “{v.get('detail')}”. Say “apply it” and I'll try again.")
    if why == "look":
        return say("아직 적용하지 않았습니다. 바꿀 내용입니다.", "Not applied yet. This is the change:") + _diff(a, a.worktrees.kept_changes(w.n), say) + "\n" + later
    if why in ("merge", "rebase", "cherry-pick", "revert"):
        op = say.op(why)
        return say(f"{i18n.josa(op, '이/가')} 진행 중이라 {kept} {i18n.josa(op, '을/를')} 끝낸 뒤 ‘적용해줘’라고 하시면 넣습니다.",
                   f"You are in the middle of {op}. {kept} Say “apply it” once that is finished.")
    if why == "branch":
        on, now = v.get("on") or say("브랜치 없는 상태", "no branch"), v.get("detail") or say("브랜치 없는 상태", "no branch")
        return say(f"{on}에서 시작한 작업인데 지금은 {now}입니다. {kept} {i18n.josa(on, '으로/로')} 돌아가 ‘적용해줘’라고 하시면 넣습니다.",
                   f"This was made for {on}, and you are on {now} now. {kept} Go back to {on} and say “apply it”.")
    if why == "hook":
        return say(f"저장소의 커밋 훅이 막아 {kept} 훅이 남긴 말: “{v.get('detail')}”. 고친 뒤 ‘적용해줘’라고 해 주세요.",
                   f"A commit hook of the repository refused it: “{v.get('detail')}”. {kept} Say “apply it” once the hook lets it through.")
    if why == "secret":
        where = i18n.join([say(f"{say.path(p)} {line}번째 줄", f"{say.path(p)} line {line}") for p, line in (v.get("leaks") or [])[:3]], "ko" if say.ko else "en")
        return say(f"{where}에 비밀키로 보이는 값이 있습니다. 커밋하지 않도록 {kept} ‘적용해줘’라고 하시면 그 파일은 커밋 없이 넣습니다.",
                   f"{where} holds what looks like a secret key. {kept} Say “apply it” to put that file in without a commit.")
    if why == "clash":
        return f"{_clash(v.get('clash') or [], say)} {kept} " + say("‘적용해줘’라고 하시면 제가 고친 내용으로 바꾸고, ‘버려줘’라고 하시면 버립니다.",
                                                                      "Say “apply it” to take my version, or “discard it” to drop it.")
    if why == "busy":
        return say(f"적용하는 동안 파일이나 브랜치가 계속 바뀌었습니다. {kept} {later}", f"Your files or your branch kept moving while I applied it. {kept} {later}")
    return say(f"Git이 막아 {kept} Git이 남긴 말: “{v.get('detail')}”. {later}", f"Git refused it: “{v.get('detail')}”. {kept} {later}")


def _clash(rows: Sequence[Sequence[str]], say: _Say) -> str:
    out = []
    for path, how, ours, theirs in rows[:3]:
        name, gone = say.path(path), say("(지움)", "(deleted)")
        if how == "lines":
            out.append(say(f"{name}에서 같은 줄을 서로 다르게 고쳤습니다. 지금 파일: “{ours or gone}”, 제가 고친 줄: “{theirs or gone}”.",
                           f"We both changed the same line of {name}: the file has “{ours or gone}”, my change has “{theirs or gone}”."))
        else:
            out.append(say(f"그사이 {i18n.josa(name, '이/가')} {({'exists': '새로 생기거나 바뀌어', 'deleted': '지워지거나 바뀌어', 'binary': '달라져'})[how]} 제 변경과 충돌합니다.",
                           f"{name} was {({'exists': 'added or changed', 'deleted': 'deleted or changed', 'binary': 'changed'})[how]} in the meantime, which conflicts with my change."))
    return " ".join(out)


def _lines(a: "Agent", entry: Any) -> Optional[List[str]]:
    data = a.worktrees.place.blob(entry)
    return None if b"\0" in data[:8000] else data.decode("utf-8", "replace").splitlines()


def _diff(a: "Agent", changes: Dict[str, Any], say: _Say) -> str:
    """The changed lines, a few of them, with every key masked."""
    import difflib

    out, left = [], DIFF_LINES
    for path, (old, new) in changes.items():
        before, after = _lines(a, old), _lines(a, new)
        head = say.path(path) + (say(" (새 파일)", " (new)") if old is None else say(" (지움)", " (deleted)") if new is None else "")
        if left <= 0:
            out.append(head)
            continue
        if before is None or after is None:
            out.append(head + say(": 글이 아닌 파일입니다", ": not a text file"))
            continue
        rows = [r[:200] for r in list(difflib.unified_diff(before, after, n=1, lineterm=""))[2:]]
        more, rows = len(rows) - left, rows[:left]
        left -= len(rows)
        out += [head, *rows] + ([say(f"… {more}줄 더", f"… {more} more lines")] if more > 0 else [])
    return "\n```diff\n" + redact_secrets("\n".join(out)) + "\n```"


# --- reading what the user says --------------------------------------------------------------------------------------------------------
_KO = lazy(r"(?:이제|그럼|그러면|그|이|저|그거|그건|이거|좀|네|넵|응|예|좋아|좋아요|오케이|방금|마지막|최근|직전|아까|지금까지|여태|여태까지|전부|모두|모든|전체|다|싹|먼저|다시|파일|변경|변경사항|변경분|수정|수정사항"
           r"|편집|작업|내용|요청|원래|원래대로|처음대로|이전|상태|것|거|걸|건|게|제가|네가|니가|너가|한|바꾼|바꿨던|바뀐|고친|고쳤던|수정한|변경한|작업한|편집한|적용한|보관한|보관해|보류한|남겨|둔|남겨둔|되돌린|되돌렸던|되돌리기|첫|두|세|네|\d+|번째|\d+번째"
           r"|부탁해|부탁|줘|해줘|주세요|해주세요)(?:들)?(?:을|를|은|는|이|가|에|도|만|로|으로|에서|에서만|의|요)?")
_EN = lazy(r"please|can|could|you|now|ok|okay|yes|then|so|just|go|ahead|and|it|that|this|them|those|these|the|a|an|my|your|our|all|every|everything|files?|changes?|changed|edits?|edited|work|last|latest|recent|only|of|in|to|for|from"
           r"|requests?|request['’]s|made|did|do|again|back|me|held|kept|ones?|way|was|were|as|before|were|what|with|by|i|sure|great|good|same|state|original|originally")
_VERBS = {
    "undo": lazy(r"되돌려(?:줘|주세요|라|놔|놔줘|줄래|주라|요)?|되돌리자|되돌릴게|돌려(?:줘|놔|놔줘|주세요|놓아줘)|원복(?:해줘|해|해주세요|하자|시켜줘)?|복구(?:해줘|해|해주세요|하자)|undo|revert|restore|put|roll|take"),
    "apply": lazy(r"(?:적용|반영)(?:해|해줘|해주세요|해라|하자|하세요|해주라|해도|시켜줘|시켜|할게|하면|해봐|부탁해)?(?:요)?|돼|합쳐줘|넣어줘|apply|merge|reapply|redo"),
    "drop": lazy(r"버려(?:줘|주세요|라|도|줄래)?|버리자|폐기(?:해줘|해|해주세요|하자)|discard|drop|throw|away|reject"),
    "cancel": lazy(r"취소(?:해줘|해|해주세요|하자|할게)|없던|일로|cancel"),
}
_ALL = lazy(r"전부|모두|모든|전체|(?:^|\s)다(?=\s|$)|싹|지금까지|여태|\b(?:all|every|everything)\b", re.IGNORECASE)
_FILE = lazy(r"파일|\bfiles?\b", re.IGNORECASE)
_OLD_KEEP = lazy(r"\W*(?:현재 작업 ?폴더(?:를)? 유지\S*|keep (?:the )?current workspace)\W*", re.IGNORECASE)
_OLD_APPLY = lazy(r"\W*(?:goa/req/(?P<a>\d+)\S*\s?브랜치(?:를)? 적용\S*|apply (?:the )?branch goa/req/(?P<b>\d+)\S*)\W*", re.IGNORECASE)
_ORDINAL = lazy(rf"(?P<ko>{'|'.join(inquiry._ORDINAL_KO)}|\d{{1,3}})\s?번째|(?P<dig>\d{{1,3}})번\s?요청|\b(?P<en>{'|'.join(inquiry._ORDINAL_EN)})\b", re.IGNORECASE)
_CHANGED = r"(?:바꿨|바꾼|바꾸|바뀌|바뀐|바뀔|고쳤|고친|수정|변경|편집|손댔|손댄|건드|만들었|만든|지웠|지운)"
_LIST = lazy(rf"(?:무슨|어떤|어느|뭔|몇)\s?(?:개(?:의)?\s?)?파일.{{0,30}}{_CHANGED}|{_CHANGED}\S*\s?(?:파일|파일들)(?:은|이|을|의|에)?\s*(?:목록|리스트|뭐|뭔|무엇|어떤|보여|알려|있|어디|\?|$)"
             r"|\b(?:what|which) files? .{0,40}(?:chang|edit|modif|touch|creat|delet|updat)|\bfiles? (?:did you|have you|you) (?:chang|edit|modif|touch)|\b(?:list|show)(?: me)? (?:of )?(?:all )?(?:the )?(?:changed|edited|modified) files?\b", re.IGNORECASE)
_DIFF = lazy(rf"\bdiff\b|디프|(?:방금|마지막|최근|파일|코드|요청에서|지금까지)\S*\s.{{0,20}}{_CHANGED}\S*\s?(?:내용|부분|점|거|것|게|줄|코드|데)|^\W*(?:방금\s)?(?:바꾼|바뀐|고친|수정한|변경한)\s?(?:내용|부분|줄|코드)"
             r"|\bwhat (?:you|did you|have you) (?:just )?(?:change|edit|modif)|\bshow(?: me)? (?:the |your |all )?(?:last |latest )?(?:changes?|edits?)\b", re.IGNORECASE)
_WHY = lazy(rf"(?:왜|어떤 요청|어느 요청|무슨 요청|몇 번째 요청|언제|누가).{{0,40}}{_CHANGED}|{_CHANGED}.{{0,20}}(?:이유|왜|언제)|\b(?:why|when|who|which request|what request)\b.{{0,60}}(?:chang|edit|modif|touch|creat|delet)", re.IGNORECASE)
_WAS = lazy(r"원래\s?(?:내용|상태|모습|어땠|뭐|무엇|어떻게)|(?:바꾸기|바뀌기|고치기|수정하기)\s?전|이전\s?(?:내용|버전)|전에는|\bwas in\b.{0,60}\bbefore\b|\b(?:original|previous|old) (?:content|text|version)|\b(?:look|contain|say)\w* .{0,60}\bbefore\b", re.IGNORECASE)


def concerns(text: str) -> bool:
    """Whether `text` can be about files at all; asked before anything is read for it."""
    return len(text) <= MAX_CHARS and "\n" not in text.strip()


def _found(text: str, paths: Iterable[str], say: _Say) -> Tuple[List[str], str]:
    """(the paths `text` names, by full name or by the last part, the text without them)."""
    hit: List[str] = []
    rest = text
    forms = sorted({(form, p) for p in paths for form in (p, say.path(p), os.path.basename(p)) if form}, key=lambda x: -len(x[0]))
    for form, p in forms:
        at = re.compile(rf"(?<![\w./-]){re.escape(form)}(?![\w-]*[A-Za-z0-9_])", re.IGNORECASE)
        if at.search(text) and p not in hit:
            hit.append(p)
        rest = at.sub(" \0 ", rest)
    return hit, rest


def _does(rest: str) -> Set[str]:
    """What `rest` asks to be done, when it holds nothing else than that; empty when it is about something more."""
    did: Set[str] = set()
    for token in re.findall(r"[^\s,.!?~\"'“”‘’]+", rest.lower()):
        token = token.lstrip("\0")
        if not token or re.fullmatch(r"(?:을|를|은|는|이|가|도|만|에|의)", token):
            continue
        verb = next((k for k, r in _VERBS.items() if r.fullmatch(token)), "")
        if verb:
            did.add(verb)
        elif not (_KO.fullmatch(token) or _EN.fullmatch(token) or token in inquiry._ORDINAL_EN):
            return set()
    return did


def answer(a: "Agent", text: str) -> Optional[List["Answer"]]:
    """The answer to a message about what was done to files; None when it is about something else."""
    if a.pending or not concerns(text):
        return None
    say, main = _Say(a), a.repo.read_state("main")
    rows = works(main)
    if not rows and (a.llm.offline or not a.worktrees.usable):
        return None
    t = " ".join(text.split())
    named, rest = _found(t, [f[1] for w in rows for f in w.files], say)
    at = _ORDINAL.search(rest)
    nth = timeline.ordinal((at.group("ko") or at.group("dig") or at.group("en")).lower()) if at else 0
    asked = _question(a, t, rows, named, nth, main, say)
    if asked is not None:
        return notes.tell(a, text, _begin(a, text), "files", asked)
    if not rows:
        return None
    old = _OLD_APPLY.fullmatch(t)
    if old or _OLD_KEEP.fullmatch(t):
        held = [w for w in rows if w.held and (not old or w.n == int(old.group("a") or old.group("b")))][-1:]
        return (_apply(a, text, held, say) if old else _drop(a, text, held, say)) if held else None
    does = _does(rest)
    if not does or notes.last(a).get("Offers") and not named and not _FILE.search(t):   # values worked out just before come first
        return None
    again = "undo" not in does and ("cancel" in does and re.search(r"되돌", t) or "apply" in does and re.search(r"다시|\bre(?:do|apply)\b|\bagain\b", t.lower()))
    if again:
        off = _last([(w, f) for w in rows for f in w.off if not named or f[1] in named])
        if off:
            return _turn(a, text, off, False, say)
    held = [w for w in rows if w.held and (not named or any(f[1] in named for f in w.files)) and (not nth or w.n == nth)]
    if does == {"apply"} and held:
        return _apply(a, text, held, say)
    if does == {"drop"} and held:
        return _drop(a, text, held if named or nth or _ALL.search(t) else held[-1:], say)
    if does == {"undo"} or does == {"cancel"} and (named or _FILE.search(t)):
        return _undo(a, text, t, rows, named, nth, say)
    return None


def _begin(a: "Agent", text: str) -> int:
    a.n += 1
    a._incoming = (f"req.{a.n}", text)
    return a.n


def _last(entries: List[Tuple[Work, List[Any]]]) -> List[Tuple[Work, List[str]]]:
    """The entries the latest request made what they are, by the work they belong to."""
    top = max((f[3] for _, f in entries), default=0)
    out: Dict[int, Tuple[Work, List[str]]] = {}
    for w, f in entries:
        if f[3] == top:
            out.setdefault(w.n, (w, []))[1].append(f[1])
    return list(out.values())


# --- questions ------------------------------------------------------------------------------------------------------------------------
def _question(a: "Agent", t: str, rows: List[Work], named: List[str], nth: int, main: State, say: _Say) -> Optional[str]:
    done = [w for w in rows if w.on and (not nth or w.n == nth)]
    if named and _WHY.search(t):
        by = [w for w in rows if any(f[1] in named for f in w.on)]
        if not by:
            return None
        quoted = [say(f"{i18n.ordinal(w.n, 'ko')} 요청 “{_words(main, w.n)}”", f"your {i18n.ordinal(w.n, 'en')} request, “{_words(main, w.n)}”")
                  + (f" ({w.v['commit'][:7]})" if w.v.get("commit") else "") for w in by]
        return say(f"{i18n.josa(say.names(named), '은/는')} {', '.join(quoted)}에서 바뀌었습니다.", f"{say.names(named)} changed with {i18n.join(quoted, 'en')}.")
    if named and _WAS.search(t):
        for w in rows:
            pair = a.worktrees.changed(w.n) if w.v.get("state") == "applied" else {}
            if named[0] in pair:
                old = pair[named[0]][0]
                name = say.path(named[0])
                if old is None:
                    return say(f"{i18n.josa(name, '은/는')} 원래 없던 파일입니다. {i18n.ordinal(w.n, 'ko')} 요청에서 만들었습니다.", f"{name} was not there before: your {i18n.ordinal(w.n, 'en')} request made it.")
                lines = _lines(a, old)
                if lines is None:
                    return say(f"{i18n.josa(name, '은/는')} 글이 아닌 파일이라 보여 드릴 수 없습니다.", f"{name} is not a text file, so I can't show it.")
                more = len(lines) - DIFF_LINES
                body = redact_secrets("\n".join(lines[:DIFF_LINES])) + (say(f"\n… {more}줄 더", f"\n… {more} more lines") if more > 0 else "")
                return say(f"{i18n.ordinal(w.n, 'ko')} 요청에서 바꾸기 전 {name}입니다.", f"{name} before your {i18n.ordinal(w.n, 'en')} request:") + f"\n```\n{body}\n```"
        return None
    if _LIST.search(t):
        return _listed(rows, nth, say)
    if _DIFF.search(t) and rows:
        held = [w for w in rows if w.held and (not nth or w.n == nth)]
        if held and (not done or held[-1].n > max(f[3] for w in done for f in w.on)):
            return _held(a, held[-1], say) if held[-1].v.get("why") == "look" else _held(a, held[-1], say) + _diff(a, a.worktrees.kept_changes(held[-1].n), say)
        if named:
            done = [w for w in done if any(f[1] in named for f in w.on)]
        if not done:
            return _listed(rows, nth, say)
        some = done if _ALL.search(t) or nth else [max(done, key=lambda w: max(f[3] for f in w.on))]
        out = []
        for w in some:
            on = {f[1] for f in w.on if not named or f[1] in named}
            out.append(say(f"{i18n.ordinal(w.n, 'ko')} 요청에서 바꾼 내용입니다.", f"What your {i18n.ordinal(w.n, 'en')} request changed:")
                       + _diff(a, {p: c for p, c in a.worktrees.changed(w.n).items() if p in on}, say))
        return "\n".join(out)
    return None


def _words(main: State, n: int) -> str:
    c = main.get(f"req.{n}")
    text = " ".join(redact_secrets(whole(str(c.value))).split()) if c is not None and c.type == REQUEST else ""
    return text if len(text) <= 80 else text[:79] + "…"


def _listed(rows: List[Work], nth: int, say: _Say) -> str:
    rows = [w for w in rows if not nth or w.n == nth]
    now: Dict[str, List[Any]] = {}
    for w in rows:
        for f in w.on:
            was = now.get(f[1])
            now[f[1]] = f if was is None else ["A" if was[0] == "A" and f[0] == "M" else f[0], *f[1:]]
    of = say(f"{i18n.ordinal(nth, 'ko')} 요청에서 ", f"Your {i18n.ordinal(nth, 'en')} request: ") if nth else ""
    out = [of + say.kinds(list(now.values()))] if now else [of + say("바뀐 파일이 없습니다.", "no files were changed." if nth else "No files were changed.")]
    for files, ko, en in (([f[1] for w in rows if w.held for f in w.files], "보관 중인 변경", "Kept, not applied"),
                          ([f[1] for w in rows for f in w.off if f[1] not in now], "되돌린 변경", "Taken back"),
                          ([f[1] for w in rows if w.v.get("state") == "dropped" for f in w.files], "버린 변경", "Discarded")):
        if files:
            out.append(say(f"{ko}: {say.names(files)}.", f"{en}: {say.names(files)}."))
    return " ".join(out)


# --- changing what is in the folder ----------------------------------------------------------------------------------------------------
def _store(a: "Agent", text: str, n: int, said: str, new: List[Tuple[Work, Dict[str, Any]]]) -> List["Answer"]:
    """The new claims on main, and with them what the model said of an edit that is applied only now."""
    def rewrite(state: State) -> None:
        for w, v in new:
            state.put(_claim(w.n, v, f"req.{n}", a.clock))
            if v["state"] == "applied" and v.get("said"):
                was = a.repo.read_state(f"req/{w.n}") if a.repo.rev(f"req/{w.n}") else State()
                for cid in v.pop("said"):
                    if was.get(cid) is not None:
                        state.put(was.get(cid).clone())

    return notes.keep(a, text, n, "files", said, [_claim(w.n, v, f"req.{n}") for w, v in new], rewrite=rewrite)


def _apply(a: "Agent", text: str, held: List[Work], say: _Say) -> List["Answer"]:
    n, new, said = _begin(a, text), [], []
    for w in held:
        why = w.v.get("why")
        res = a.worktrees.apply(w.n, _words(a.repo.read_state("main"), w.n), force=why == "clash" and len(held) == 1, leaks_ok=why == "secret")
        v = {**{k: w.v[k] for k in ("said", "ignored") if k in w.v}, **_value(res, n)}
        if res.status == "error":   # what was kept is gone from the repository
            v = {**w.v, "why": "error", "detail": res.detail}
        now = Work(w.n, _claim(w.n, v, f"req.{n}"))
        said.append(_note(a, Work(w.n, _claim(w.n, {k: x for k, x in v.items() if k != "ignored"}, f"req.{n}")), say) if v["state"] != "held" else _held(a, now, say))
        if v != w.v:
            new.append((w, v))
    _log.info("req.%d applies %s: %s", n, [w.n for w in held], [v["state"] for _, v in new])
    return _store(a, text, n, " ".join(said), new) if new else notes.tell(a, text, n, "files", " ".join(said))


def _drop(a: "Agent", text: str, held: List[Work], say: _Say) -> List["Answer"]:
    n = _begin(a, text)
    for w in held:
        a.worktrees.drop(w.n)
    names = say.names(f[1] for w in held for f in w.files)
    return _store(a, text, n, say(f"보관하던 {names} 변경을 버렸습니다. 파일은 그대로입니다.", f"I discarded the change to {names} that I was keeping. Your files are as they were."),
                  [(w, {**{k: x for k, x in w.v.items() if k not in ("why", "detail", "clash")}, "state": "dropped"}) for w in held])


def _undo(a: "Agent", text: str, t: str, rows: List[Work], named: List[str], nth: int, say: _Say) -> Optional[List["Answer"]]:
    on = [(w, f) for w in rows for f in w.on if (not named or f[1] in named) and (not nth or w.n == nth)]
    clear = bool(named or _FILE.search(t))
    if not on:
        if not clear:
            return None   # a value may be meant
        return notes.tell(a, text, _begin(a, text), "files", say("되돌릴 파일 변경이 없습니다.", "There is no file change to take back."))
    pick = _last(on)
    value = _last_value(a)
    if not clear and not nth and value > max(f[3] for _, f in on):
        return None   # the last thing done was to a value
    if _ALL.search(t) or nth or named and not re.search(r"방금|마지막|최근|직전|\b(?:last|latest)\b", t.lower()):
        by: Dict[int, Tuple[Work, List[str]]] = {}
        for w, f in on:
            by.setdefault(w.n, (w, []))[1].append(f[1])
        pick = [by[n] for n in sorted(by, reverse=True)]   # the newest first, each on top of the one before
    out = _turn(a, text, pick, True, say)
    if not clear and value and value == pick[0][0].n:   # one request changed both
        out += a._on("goa", text)
    return out


def _last_value(a: "Agent") -> int:
    """The latest request whose change of a value, or whose deletion, an undo would take back; 0 when there is none."""
    skills = a.goa_skills if a.shares else a.skills
    got = inquiry.last_correction("", a.repo, [(t.branch, t.base, t.skill) for t in a.open_tasks()], skills)
    last = notes.request_of(got.request) if got is not None else 0
    undone: Set[str] = set()
    for _, body in a.repo.log("main", n=60):
        tr = inquiry.trailers(body)
        undone.add(tr.get("Undoes", ""))
        if tr.get("Snap") and not tr.get("Undoes") and tr.get("Request") not in undone:
            return max(last, notes.request_of(tr.get("Request", "")))
    return last


def _turn(a: "Agent", text: str, pick: List[Tuple[Work, List[str]]], back: bool, say: _Say) -> List["Answer"]:
    """Take edits back, or put them in again."""
    n = _begin(a, text)
    did: List[List[Any]] = []
    new: List[Tuple[Work, Dict[str, Any]]] = []
    left: List[str] = []
    for w, paths in pick if back else sorted(pick, key=lambda x: x[0].n):
        res = a.worktrees.turn(w.n, paths, back, f"goa: {'undo' if back else 'redo'} req/{w.n}")
        if res.status != "clean":
            left.append(_not_turned(res, paths, back, say))
            continue
        disk = {p: d for _, p, d in res.changes}
        files = [[k, p, ("undone" if back else "disk" if disk.get(p) else ""), n] if p in paths else [k, p, f, by] for k, p, f, by in w.files]
        did += [f for f in files if f[1] in paths]
        new.append((w, {**w.v, "files": files}))
    said = []
    if did:
        names = say.names(f[1] for f in did)
        said.append(say(f"{names} 변경을 되돌렸습니다. ‘다시 적용해줘’라고 하시면 다시 넣습니다.", f"I took back the change to {names}. Say “redo that” to put it in again.") if back else
                    say(f"{names} 변경을 다시 넣었습니다.", f"I put the change to {names} back in."))
    _log.info("req.%d %s %s: %d file(s), %d left", n, "takes back" if back else "puts in again", [w.n for w, _ in pick], len(did), len(left))
    said += left
    return _store(a, text, n, " ".join(said), new) if new else notes.tell(a, text, n, "files", " ".join(said))


def _not_turned(res: "MergeResult", paths: Sequence[str], back: bool, say: _Say) -> str:
    names = say.names(c.path for c in res.clashes) if res.clashes else say.names(paths)
    end = say(f"그래서 {'되돌리지' if back else '다시 넣지'} 않았고, 파일은 그대로입니다.", f"So I did not {'take it back' if back else 'put it in again'}, and your files are as they were.")
    if res.clashes:
        c = res.clashes[0]
        lines = say(f" 지금 줄: “{redact_secrets(c.ours)}”.", f" The line is now “{redact_secrets(c.ours)}”.") if c.ours else ""
        return say(f"{names}에서 그 뒤에 바꾸신 줄과 겹칩니다.{lines} {end}", f"That overlaps with what you changed later in {names}.{lines} {end}")
    why = say(f"{i18n.josa(say.op(res.why), '이/가')} 진행 중입니다.", f"You are in the middle of {say.op(res.why)}.") if res.why in ("merge", "rebase", "cherry-pick", "revert") else \
        say(f"저장소가 막았습니다: “{redact_secrets(res.detail)}”.", f"The repository refused it: “{redact_secrets(res.detail)}”.")
    return f"{names}: {why} {end}"


__all__ = ["PREFIX", "Work", "answer", "concerns", "note", "record", "wants_look", "works"]
