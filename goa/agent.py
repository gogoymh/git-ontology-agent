"""The engine: requests become branches, follow-ups are judged by a decision model,
interim answers read the branch, the final answer reads the merge commit.

    0 conflict left?  (decision)  a reply picking a value main holds as conflict confirms it; its dependents are redone
    1 open request?   (git)       no -> a cancel (k4) or progress check (k5) is answered from main; else branch req/<n>, go to 4
    2 relation        (decision)  supplement k1 / correction k2 / independent k3 / cancel k4 / progress k5
    3 interim answer  (LLM)       from the branch head as it is right now
    4 process         (LLM+ontology) one claim commit per step; only dependents of a change are redone
                                     (a request asked again redoes what the earlier one left on main)
    5 merge           (git+decision) claim-level 3-way merge, type rules, noul for the rest
    6 final answer    (LLM)       from the merge commit, base..M, with provenance
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Union

from . import confirm, dialog, edits, lists, i18n, inquiry, language, limits, links, listing, log, moves, notes, oauth, offers, opening, orders, ownformula, pasted, recent, relative, repair, restated, rules, quantity, screen, settled, smalltalk, speech, spoken, tables, tails, texts, tuning, typos, unplaced, unread, verify, waiting, whatif
from .intake import READ_CHARS, Message, Taken, reading, take, whole
from .correction import REQUEST_ID, csv_email_scopes, match_scope_reply, target_id
from .decision import DecisionModel, LocalDecision, _fresh_task, _named_target, is_reply_word, decide, make_decision
from .execution import BudgetManager, ExecutionCheckpoint, RepairLoop, TaskDecomposer, run_with_recovery
from .intent import IntentSplitter, ScopeWidener
from .review import IndependentReviewer, PerfAnalyzer, compare_images
from .runtime import ArtifactCache, CostTracker, ModelRouter, ParallelScheduler, UserModelPolicy
from .safety import (IdempotencyLedger, detect_semantic_conflicts, filter_cancelled_context,
                     redact_claim_secrets, redact_secrets, scan_secrets)
from . import earlier as shelf, gitstore
from .gitstore import Repo
from .patterns import later, lazy
from .llm import LLM, make_llm
from .oauth import CancelToken, Cancelled, cancel_scope
from .ontology import (ASSUMPTION, CONFIRMED, CONFLICT, CONSTRAINT, DECISION, FINDING, IN_PROGRESS, INVALID, PROGRESS,
                       REQUEST, SUPERSEDED, Claim, State, _copy_val, _readable_alias, _same_effective_claim, link_id,
                       merge3, same_value, stale_after_merge)
from .respond import Responder, shown
from .skills import (CITIES, _LEFT, Skill, TripSkill, UnownedSkill, _merge_created_missions, count_turn_mission_lines,
                     LLMSkill, default_skills, goa_skills, extract_created_missions_from_claims, find_all_agents_md, read_turn_missions,
                     workspace)
from .specskill import DEFAULT, SpecSkill
from .proclock import ConversationLock
from .worktree import NOTES, Worktree, WorktreeManager

_log = log.get("agent")
apart, brief, codegraph, listfollow, phrased, rewind, shortly, steering = map(later, ("apart", "brief", "codegraph", "listfollow", "phrased", "rewind", "shortly", "steering"))
_DO_IT = lazy(r"(?:줘|주세요|줄래|주라|해라|하자|할래|주실래요|부탁[가-힣]*|바꿔|고쳐|줄여|늘려|빼|넣어)\W*$|^\W*(?:please |can you |could you |let['’]?s |just )?(?:make|set|change|tone|cut|lower|raise|reduce|increase|add|remove|drop|move|use|switch|keep|put|try|give|do|redo|fix|update|adjust|trim)\b|\bplease\W*$", re.IGNORECASE)
_REVIVES = lazy(r"살려|취소\s?(?:취소|철회)|\b(?:bring .{0,30}back|revive|un-?cancel)\b", re.IGNORECASE)   # may be said of work no stop took away
_HEADED = lazy(r"\s*[^\W\d][^:\n]{0,20}:\s")   # "견적서: 수량 20개": a form filled in, not a fact told or a sum asked for
butone, frames, reworded, together, trips, truth, workmore = map(later, ("butone", "frames", "reworded", "together", "trips", "truth", "workmore"))   # nothing to read before there is a conversation

# only work with a model needs these
admit, excuse, filework, http, modelled, replies, taking, worked = map(later, ("admit", "excuse", "filework", "http", "modelled", "replies", "taking", "worked"))
_FILES = lazy(r"파일|적용|반영|버려|버리|폐기|돌려|되돌|원복|원래|다시|취소|바꾼|바뀐|바뀌|바꿨|고친|브랜치|작업 ?폴더|[^\W\d_]\.[A-Za-z]|diff|undo|redo|undid|revert|restore|appl|merge|discard|drop|throw|back|files?|chang|workspace", re.IGNORECASE)   # may be about files: goa.filework reads it

RELATIONS = {
    "k1": "It adds a condition or information to the request in progress",
    "k2": "It changes a premise of the request in progress",
    "k3": "It is a separate request unrelated to the request in progress",
    "k4": "It asks to stop the request in progress",
    "k5": "It asks how far the request in progress has got",
}
NAMES = {"k1": "supplement", "k2": "correction", "k3": "independent", "k4": "cancel", "k5": "progress"}
WITHDRAW = ("이번 정정은 취소", "cancel correction")   # replies that take a waiting correction back
DEFAULT_POLICY = "# thresholds are policy: versioned in git with the conversation\nrelation_confidence: 0.8\nintent_change: 0.7\n"


@dataclass
class Answer:
    kind: str            # interim | final
    text: str
    request: str         # request id that triggered it
    relation: str = ""   # k1..k5 when a follow-up triggered it
    source: str = ""     # branch@sha or main@sha the answer was written from
    commit: str = ""     # commit on the `answers` branch
    quick: bool = field(default=False, compare=False, repr=False)   # a step that took no time: a screen may leave it out (goa.screen)
    brief: str = field(default="", compare=False, repr=False)       # the same in one short line, for a screen


@dataclass
class Task:
    n: int
    text: str
    skill: Skill
    base: str
    independent: bool = False
    status: str = "open"            # open | merged | cancelled | stalled | budget_exhausted | failed
    requests: List[str] = field(default_factory=list)
    title: str = ""
    finalized: bool = False
    picked: List[Tuple[str, Any]] = field(default_factory=list)   # (label, value) the user chose for a conflict
    check_blocked: Optional[Tuple[str, str]] = None               # (main_head, branch_head) held after failed check
    worktree: Optional[Worktree] = None
    last_interim: str = ""
    interims: List[str] = field(default_factory=list)
    created_missions: List[Dict[str, Any]] = field(default_factory=list)
    turn_missions_baseline: int = 0
    outcome: str = "open"           # open | completed | stalled | failed | cancelled | budget_exhausted | paused_checks
    conversation_merged: bool = False
    code_applied: str = "none"      # none | clean | noop | conflict | error
    verification_status: str = "not_required"   # not_required | passed | failed | unverified_disabled | stale
    verified_target: str = ""       # target fingerprint when required checks last passed
    failure_reason: str = ""
    held_on: Optional[Tuple[str, str]] = None   # (main_head, branch_head) while its work waits for a value from the user
    corrects: bool = False          # it changes inputs of work already on main
    said_failed: str = ""           # the kind of error the user was told of, until a step works again
    step_seconds: float = 0.0       # how long the last step took to work out, without its commit
    synced_main_head: str = ""      # main commit head last synced for cross-branch dependency drift

    @property
    def req(self) -> str:
        return f"req.{self.n}"

    @property
    def branch(self) -> str:
        return f"req/{self.n}"


class Agent:
    def __init__(self, repo: str, llm: Union[str, LLM] = "offline", decision: Union[str, DecisionModel] = "local",
                 lang: str = "", skills: Optional[List[Skill]] = None,
                 on_answer: Optional[Callable[[Answer], None]] = None,
                 on_step: Optional[Callable[[str, str], None]] = None,
                 on_progress: Optional[Callable[[str, str], None]] = None,
                 checker: Optional[verify.Checker] = None):
        # on_answer fires the moment an answer exists (before slow work that follows it);
        # on_step(branch, subject) fires after every work commit, so a UI can show it is alive;
        # on_progress(branch, text) fires while a sign-in CLI streams live output during a step.
        # All are set once the repo is open: what opening writes is read as history, never announced.
        self.on_answer = self.on_step = self.on_progress = None
        # one writer at a time across processes: the file lock in the conversation folder, taken before the
        # repository is even created (two first runs would both initialize it otherwise)
        self.lock = ConversationLock(repo, gitstore.writes, self._reload, self._hold_refs)
        self.lock.acquire()
        try:
            self._open(repo, llm, decision, lang, skills, checker)
        finally:
            self.lock.release()
        self.on_answer, self.on_step, self.on_progress = on_answer, on_step, on_progress
        _log.info("agent ready repo=%s llm=%s decision=%s lang=%s open=%d", self.repo.path, self.llm.name,
                  self.decision.name, self.lang, len(self.open_tasks()))

    def _open(self, repo: str, llm: Union[str, LLM], decision: Union[str, DecisionModel], lang: str,
              skills: Optional[List[Skill]], checker: Optional[verify.Checker]) -> None:
        self.repo = repair.on_open(repo)
        self._checker: verify.Checker = checker or verify.run_check
        self._check_cwd = workspace(repo) or os.path.abspath(repo)
        self.llm = make_llm(llm) if isinstance(llm, str) else llm
        self.decision = make_decision(decision) if isinstance(decision, str) else decision
        self.lang = i18n.detect(lang)
        self.workspace_dir = workspace(repo)
        self.worktrees = WorktreeManager(self.repo.path, self.workspace_dir)
        self.checkpoints = ExecutionCheckpoint(self.repo.path)
        self.decomposer = TaskDecomposer()
        self.budget_manager = BudgetManager()
        self.idempotency = IdempotencyLedger()
        self.cost_tracker = CostTracker()
        self.cache = ArtifactCache()
        self.model_router = ModelRouter()
        raw_conc = os.environ.get("GOA_MAX_CONCURRENCY", "4").strip()
        self.max_concurrency = max(1, int(raw_conc)) if raw_conc.isdigit() else 4
        self._wt_inflight: Dict[int, int] = {}
        self._discard_pending: Dict[int, Worktree] = {}
        self.lang_given = bool(lang)    # asked for on opening: the one kept in the conversation does not replace it
        self._own_skills = skills
        self._read_states: Dict[str, Tuple[str, State]] = {}   # what the last look at the work read (see _held)
        self._lookup_index = (None, {})  # answers head and request-to-commit map
        self._turns: Dict[Tuple[str, int], str] = {}   # (answers head, request number) -> earlier turns as text
        self._link_states: Dict[str, Tuple[str, State]] = {}   # what _relink read, by ref with its commit; never changed
        self._answered_to: Tuple[str, int] = ("", 0)   # an `answers` commit and the highest request answered up to it
        self.set_skills()
        self.tasks: List[Task] = []
        self._unopened: List[Tuple[int, str]] = []   # req/<n> branches a start left without a commit of their own
        self.pending: Optional[Dict[str, Any]] = None
        self._incoming: Optional[Tuple[str, str]] = None
        self.over_limit = False         # the user asked for a change a limit held back (see goa.limits)
        self.says_sample = True   # a demo is about sample data as a whole, and turns this off
        self._notices: List[str] = []   # what the first answer to a message says besides its own text
        self._aside_of = 0     # the request whose open question the message now handled is no reply to
        self._progressed = False
        self._last_start_text = ""
        self._now = threading.local()   # of the message or the step this thread works on: who judged it, who takes it
        self._gen = 0          # incremented on clear(), so an in-flight unlocked step discards its result
        self._answering = 0    # merge answers currently being written outside self.lock
        self._inflight: Dict[str, List[CancelToken]] = {}   # branch or "__answer__" -> active cancel tokens
        self.answers: List[Answer] = []
        self._load()

    def set_skills(self) -> None:
        """The skills and the responder, in the language of the answers."""
        self._skills = self._own_skills or default_skills(self.llm, self.lang, self.workspace_dir)
        for s in self._skills:
            s.conversation = self.conversation
            if isinstance(s, LLMSkill):
                s.guarded = self._guarded
        self._worded: Any = None   # the last message goa.worded marked
        self._goa_now: List[Skill] = []      # with a model: the skills GOA computes with, made when a message needs them
        self._ids: frozenset = frozenset()
        self._shelf = ownformula.Shelf(self._skills, self.lang)
        self.responder = Responder(self.llm, self.lang)
        self.responder.known, self.responder.ids = self._stored, lambda: [c.id for s in self._states() for c in s if c.type != REQUEST]

    # With a model connected each message is read on one side: GOA's, as if no model were there, or the model's.
    @property
    def _side(self) -> str:
        return getattr(self._now, "side", "")

    @property
    def offline(self) -> bool:
        """Whether the message now handled is read without a model."""
        return self.llm.offline or self._side == "goa"

    @property
    def skills(self) -> List[Skill]:
        return self.goa_skills if self._side == "goa" and not self.llm.offline else self._skills

    @skills.setter
    def skills(self, skills: List[Skill]) -> None:
        self._skills = skills

    @property
    def shares(self) -> bool:
        """Whether GOA does part of the work itself beside a model."""
        return not self.llm.offline and self._own_skills is None

    @property
    def goa_skills(self) -> List[Skill]:
        if not self._goa_now and self.shares:
            fixed = goa_skills(self.lang)
            for s in fixed:
                s.conversation = self.conversation
            self._ids = frozenset(cid for s in fixed if isinstance(s, SpecSkill) for cid in (*s.work, *s._items))
            self._shelf = ownformula.Shelf(fixed, self.lang)
            self._goa_now = fixed
        return self._goa_now

    def _guarded(self, cid: str) -> bool:
        """Whether `cid` names a value of work GOA computes itself, which no model writes."""
        return self.shares and bool(self.goa_skills) and (cid in self._ids or any(s.names(cid) for s in self._goa_now if isinstance(s, lists.ListSkill)))

    def _every_skill(self) -> List[Skill]:
        return [*self.goa_skills[:-1], *self._skills] if self.shares else self.skills

    def _states(self) -> List[State]:
        with self.lock, self.repo.reading():
            return [self.repo.read_state("main"), *(self.repo.read_state(t.branch) for t in self.tasks if t.status in ("open", "failed"))]

    def _stored(self) -> List[str]:
        """The values and requests an answer may repeat: those of main and of the open work."""
        sent = [str(self._incoming[1])] if self._incoming else []
        return sent + [str(v) for s in self._states() for c in s if c.type != PROGRESS for v in (c.value, c.prev, c.label, *c.alternatives) if v is not None]

    def goa_work(self) -> bool:
        """Whether there is work a message to GOA can be about."""
        return any(isinstance(t.skill, SpecSkill) for t in self.tasks if t.status == "open") or \
            bool(settled.jobs(self.goa_skills, self.repo.read_state("main")))

    def waits_for_goa(self) -> bool:
        """Whether the question that waits for a reply is one GOA asked about its own work."""
        p = self.pending
        if not p:
            return False
        if "percent" in p or "jobs" in p:
            return True
        if p.get("candidates"):
            ours = {str(t.n) for t in self.tasks if isinstance(t.skill, SpecSkill)}
            return all(n in ours for n in p["candidates"])
        return p.get("target") is not None and isinstance(p["target"].skill, SpecSkill)

    def reopen(self) -> None:
        """Read this conversation from git again: the open work carries on with the skills there are now."""
        self._reload()

    def _hold_refs(self, held: bool, unchanged: bool) -> None:
        repo = getattr(self, "repo", None)
        if repo is not None:
            repo.hold_refs(held, unchanged)

    def _reload(self) -> None:
        """Another process wrote this conversation since this one let go of the lock: rebuild the open tasks,
        request counter, clock and pending question from git, as a restart would."""
        if getattr(self, "repo", None) is None:
            return
        old = {t.n: t for t in self.tasks}
        self.tasks = []
        self._unopened = []
        said = (self.on_answer, self.on_step, self.on_progress)
        self.on_answer = self.on_step = self.on_progress = None  # what reloading writes is history, not news
        try:
            self._load()
        finally:
            self.on_answer, self.on_step, self.on_progress = said
        for t in self.tasks:  # what git does not keep (interims said so far) carries over for the same request
            prev = old.get(t.n)
            if prev is not None and prev.branch == t.branch:
                t.interims = prev.interims
                t.last_interim = prev.last_interim
        _log.info("reloaded conversation %s: next request %d, %d open", self.repo.path, self.n + 1,
                  len(self.open_tasks()))

    def _load(self) -> None:
        self.repo.pack_loose(opening=True)  # a long conversation's loose objects go into a pack before they are read
        # reopening reads refs, loose and packed objects in Python; a pack Python cannot read shares one git process
        self.pending = None
        with self.repo.reading():
            damage = repair.check(self.repo)
            if not damage:
                answered = self._load_state()
        if damage:
            repair.mend(self.repo, damage)
            with self.repo.reading():
                answered = self._load_state()
        self._close_unopened(answered)

    def _load_state(self) -> List[Tuple[str, str]]:
        """The open work, counters and pending question as git holds them; returns the answers log."""
        self.repo.ensure_main(DEFAULT_POLICY)
        self.policy = _policy(self._read_policy())
        language.restore(self)
        branches = self.repo.branches("req/")
        merged = self.repo.merged_into("main", branches)  # main's history is walked once
        self._relink([self.repo.read_state(b) for b in branches if self.llm.offline and b not in merged])
        self._restore(merged)
        answered = self._answers_log()
        main = self.repo.read_state("main")
        states = [main] + [self.repo.read_state(t.branch) for t in self.open_tasks()]
        # answered numbers count too: a progress check with nothing open leaves no claim and no branch
        self.n = max([_req_num(c.id) for st in states for c in st.of(REQUEST)] +
                     [_max_req(answered)] +
                     [int(b.split("/")[-1]) for b in self.repo.branches() if b.split("/")[-1].isdigit()] + [0])
        self.clock = max((st.clock() for st in states), default=0)
        self.pending = self._restore_pending(answered)
        return answered

    # --- public -------------------------------------------------------------------
    def clear(self) -> str:
        """Reset this conversation to a fresh empty repository while keeping model, effort, and workspace.
        If the conversation had answers, archive a copy first so `/resume` can bring it back."""
        with self.lock:
            self.cancel_inflight("conversation cleared")
            active_wts = [t.worktree for t in self.tasks if t.worktree is not None]
            active_wts += list(self._discard_pending.values())
            self._discard_pending.clear()
            for t in self.tasks:
                t.worktree = None
            self.worktrees.cleanup_all(active_wts)   # what they hold is kept in the user's repository
            archived = recent.archive(self.repo.path)
            settings_bytes: Optional[bytes] = None
            settings_path = tuning.path(self.repo)
            try:
                with open(settings_path, "rb") as f:
                    settings_bytes = f.read()
            except OSError:
                settings_bytes = None
            if self.repo._cat is not None:
                try:
                    self.repo._cat.terminate()
                except OSError:
                    pass
                self.repo._cat = None
            git_dir = os.path.join(self.repo.path, ".git")
            if os.path.isdir(git_dir):
                shutil.rmtree(git_dir)
            elif os.path.isfile(os.path.join(self.repo.path, "HEAD")):
                for name in ("HEAD", "config", "description", "hooks", "info", "logs", "objects",
                             "packed-refs", "refs", "index", "COMMIT_EDITMSG", tuning.FILE, NOTES):
                    target = os.path.join(self.repo.path, name)
                    if os.path.isdir(target):
                        shutil.rmtree(target)
                    elif os.path.exists(target):
                        os.unlink(target)
            self.repo = Repo(self.repo.path)
            self.worktrees = WorktreeManager(self.repo.path, self.workspace_dir)
            if settings_bytes is not None:
                try:
                    with open(tuning.path(self.repo), "wb") as f:
                        f.write(settings_bytes)
                except OSError as e:
                    _log.warning("could not restore chat settings after clear: %s", e)
            self.repo.ensure_main(DEFAULT_POLICY)
            self.policy = _policy(self._read_policy())
            self.tasks = []
            self._unopened = []
            self.pending = None
            self._turns.clear()
            self._lookup_index = (None, {})
            self._incoming = None
            self._progressed = False
            self._last_start_text = ""
            self.responder._start_variant = 0
            self._gen += 1
            self.answers.clear()
            self.n = 0
            self.clock = 0
            _log.info("cleared conversation %s%s", self.repo.path, f" (archived to {archived})" if archived else "")
            return archived

    def stop_tasks(self, target: str = "") -> List[Dict[str, Any]]:
        """Cancel one open task (latest by default, or named `req/<n>` / `<n>`) or `all` open tasks.

        Cancelled branches move to `cancelled/req/<n>` without merging into `main`, preserving history.
        """
        with self.lock:
            open_ = self.open_tasks()
            if not open_:
                return []
            want = target.strip()
            if not want:
                chosen = [open_[-1]]
            elif want.lower() == "all":
                chosen = list(open_)
            else:
                norm = f"req/{want}" if want.isdigit() else want
                chosen = [t for t in open_ if t.branch == norm]
                if not chosen:
                    raise ValueError(f"no open task for {want!r}")
            stopped: List[Dict[str, Any]] = []
            for task in chosen:
                state = self.repo.read_state(task.branch)
                kept = [c.label or c.id for c in state if c.type in (FINDING, DECISION) and c.status == CONFIRMED]
                trailers = {"Request": task.req, "Relation": "k4 cancel (command)", "Branch": task.branch,
                            "Base": self.repo.short(task.base), "Decision-Model": self._decider}
                self.repo.commit_state(task.branch, state, f"{task.req}: cancel", trailers)
                cancelled_ref = f"cancelled/{task.branch}"
                self.repo.close(task.branch, cancelled_ref)
                task.status = "cancelled"
                task.outcome = "cancelled"
                task.check_blocked = None
                self._cancel_inflight(task.branch, "stop command")
                self._discard_worktree(task)
                if self.pending and self.pending.get("target") is task:
                    self.pending = None
                self._say("interim", {"kind": "cancel", "instant": True, "stopped": self._name(task), "kept": _uniq(kept)},
                          task, task.req, "k4", 1.0, source_ref=cancelled_ref)
                stopped.append({"n": task.n, "branch": task.branch, "title": task.title,
                                "cancelled_ref": cancelled_ref})
                _log.info("stopped task %s -> %s", task.branch, cancelled_ref)
            return stopped

    def restore_task(self, target: str) -> Task:
        """Restore a selectively cancelled task (`cancelled/req/<n>`, `req/<n>`, or `<n>`) back to open `req/<n>`.

        Independent changes merged into `main` meanwhile are preserved; the restored branch keeps its history
        and can continue partial recomputation and 3-way merge cleanly.
        """
        with self.lock, self.repo.reading():
            want = str(target).strip()
            if want.isdigit() and int(want) > 0:
                n = int(want)
                cancelled_ref = f"cancelled/req/{n}"
                branch = f"req/{n}"
            elif want.startswith("cancelled/req/"):
                branch = want[len("cancelled/"):]
                parts = branch.split("/")
                if len(parts) != 2 or not parts[1].isdigit() or int(parts[1]) <= 0:
                    raise ValueError(f"invalid cancelled task ref: {want!r}")
                cancelled_ref = want
                n = int(parts[1])
            elif want.startswith("req/"):
                parts = want.split("/")
                if len(parts) != 2 or not parts[1].isdigit() or int(parts[1]) <= 0:
                    raise ValueError(f"invalid cancelled task ref: {want!r}")
                branch = want
                cancelled_ref = f"cancelled/{want}"
                n = int(parts[1])
            else:
                raise ValueError(f"invalid cancelled task ref: {want!r}")
            sha = self.repo.rev(cancelled_ref)
            if not sha:
                raise ValueError(f"no cancelled task at {cancelled_ref!r}")
            if self.repo.rev(branch):
                raise ValueError(f"branch {branch!r} is already open")
            self.repo.close(cancelled_ref, branch)
            self._discard_pending.pop(n, None)   # its last step is still ending: the work folder is taken up as it is
            base = self.repo.merge_base("main", branch) or self.repo.rev("main") or sha
            restored = self._restore_task(n, branch, base, status="open")
            if restored is None:
                state = self.repo.read_state(branch)
                req_c = state.get(f"req.{n}")
                text = reading(str(req_c.value)) if req_c and req_c.value else branch
                skill = self._route(text)
                restored = Task(n=n, text=text, skill=skill, base=base, status="open",
                                requests=[f"req.{n}"], title=skill.title(text))
            restored.status = "open"
            restored.outcome = "open"
            # Replace any prior cancelled Task object with the same n
            self.tasks = [t for t in self.tasks if t.n != n]
            self.tasks.append(restored)
            self.tasks.sort(key=lambda t: t.n)
            _log.info("restored %s -> %s", cancelled_ref, branch)
            return restored

    def submit_multi(self, text: str) -> List[Answer]:
        """Split a compound message with multiple intents and submit each atomic intent in order."""
        parts = IntentSplitter().split(text)
        if len(parts) <= 1:
            return self.submit(text)
        answers: List[Answer] = []
        for part in parts:
            answers.extend(self.submit(part.text))
        return answers

    def explain_decision(self, claim_id: str, ref: str = "main") -> Dict[str, Any]:
        """Trace the upstream causes, provenance, history, and downstream impact of `claim_id`."""
        with self.lock, self.repo.reading():
            state = self.repo.read_state(ref)
            return state.trace_causes(claim_id)

    def trace_graph(self, ref: str = "main") -> Dict[str, Any]:
        """Build the end-to-end Request -> Constraint/Assumption -> Decision -> Finding -> Verification graph."""
        with self.lock, self.repo.reading():
            return codegraph.TraceabilityGraph().build(self.repo.read_state(ref))

    def analyze_project(self, root: str = "") -> Dict[str, Any]:
        """Analyze project environment, run/test commands, symbols, types, and call graph."""
        target = root or self.workspace_dir or self._check_cwd
        analyzer = codegraph.ProjectAnalyzer(target)
        profile = analyzer.detect_environment()
        stats = analyzer.index()
        return {"profile": profile, "stats": stats, "analyzer": analyzer}

    def review_task(self, ref: str = "main", **kwargs: Any):
        """Run the independent post-work review stage on `ref`'s state and workspace changes."""
        with self.lock, self.repo.reading():
            state = self.repo.read_state(ref)
        return IndependentReviewer().review(state, root=self.workspace_dir or self._check_cwd, **kwargs)

    def set_policy(self, key: str, value: float) -> Dict[str, float]:
        """Update a decision threshold in policy.yaml and commit it to `main`."""
        valid = ("relation_confidence", "intent_change")
        if key not in valid:
            raise ValueError(f"unknown policy key {key!r}; expected one of {', '.join(valid)}")
        if value != value or value < 0.0 or value > 1.0:
            raise ValueError(f"policy value for {key} must be between 0.0 and 1.0")
        rounded = round(float(value), 4)
        with self.lock:
            self.policy[key] = rounded
            self.repo.policy = (
                "# thresholds are policy: versioned in git with the conversation\n"
                f"relation_confidence: {self.policy['relation_confidence']}\n"
                f"intent_change: {self.policy['intent_change']}\n"
            )
            state = self.repo.read_state("main")
            self.repo.commit_state("main", state, f"policy: set {key} to {rounded}",
                                   {"Policy": f"{key}={rounded}"})
            _log.info("policy updated: %s=%.4f", key, rounded)
            return dict(self.policy)

    def diff_ref(self, ref: str = "") -> Dict[str, Any]:
        """Structured claim diff for a branch against its base (or `main` against its previous commit)."""
        with self.lock, self.repo.reading():
            if any(ch in ref for ch in "\r\n\0"):
                raise ValueError(f"invalid ref {ref!r}")
            want = ref.strip()
            if ref and not want:
                raise ValueError(f"invalid ref {ref!r}")
            if not want:
                open_ = self.open_tasks()
                want = open_[-1].branch if open_ else "main"
            if want.startswith("-"):
                raise ValueError(f"invalid ref {want!r}")
            head = _resolve_commit(self.repo, want)
            if not head:
                raise ValueError(f"unknown ref {want!r}")
            base = ""
            if want.startswith("req/") or want.startswith("cancelled/req/"):
                try:
                    base = self.repo.merge_base("main", head) or ""
                except RuntimeError:
                    base = ""
                if base == head:
                    base = self.repo.resolve(f"{head}^") or ""
            else:
                base = self.repo.resolve(f"{head}^") or ""
            base_state = self.repo.read_state(base) if base else State()
            head_state = self.repo.read_state(head)
            added: List[Dict[str, Any]] = []
            changed: List[Dict[str, Any]] = []
            removed: List[Dict[str, Any]] = []
            for c in head_state:
                if c.type == PROGRESS:
                    continue
                old = base_state.get(c.id)
                if old is None:
                    added.append({"id": c.id, "type": c.type, "value": c.value,
                                  "label": c.label, "status": c.status, "from": c.from_})
                elif not same_value(old.value, c.value) or old.status != c.status or old.check != c.check:
                    changed.append({"id": c.id, "type": c.type, "label": c.label,
                                    "old_value": old.value, "new_value": c.value,
                                    "old_status": old.status, "new_status": c.status, "from": c.from_})
            for old in base_state:
                if old.type == PROGRESS:
                    continue
                if head_state.get(old.id) is None:
                    removed.append({"id": old.id, "type": old.type, "value": old.value, "label": old.label})
            subject = (self.repo.message(head) or "").splitlines()[0] if head else ""
            return {
                "ref": want,
                "base": self.repo.short(base) if base else "",
                "head": self.repo.short(head),
                "subject": subject,
                "added": added,
                "changed": changed,
                "removed": removed,
            }

    def simulate(self, changes: Iterable[Dict[str, Any]], *, ref: str = "main",
                 mode: str = "correct", merge_into: str = "") -> Dict[str, Any]:
        """Pure read-only counterfactual change simulation without modifying Git refs or working tree."""
        with self.lock, self.repo.reading():
            return simulate_state(self.repo, changes, ref=ref, mode=mode, merge_into=merge_into)

    def simulate_batch(self, alternatives: List[Dict[str, Any]], *, ref: str = "main",
                       mode: str = "correct", merge_into: str = "") -> Dict[str, Any]:
        """Compare independent named change sets using the same committed snapshots."""
        with self.lock:
            return simulate_batch(self.repo, alternatives, ref=ref, mode=mode, merge_into=merge_into)

    def trace(self, claim_id: str = "", *, ref: str = "main", history: int = 50) -> Dict[str, Any]:
        """Read-only requirement-to-verification traceability graph or commit lineage for `claim_id`."""
        with self.lock, self.repo.reading():
            return trace_lineage(self.repo, ref=ref, claim_id=claim_id, history=history)

    def preview_merge(self, branch: str = "") -> Dict[str, Any]:
        """Read-only 3-way merge preview for the latest open `req/*` or a named `req/<n>` / `cancelled/req/<n>` branch."""
        with self.lock, self.repo.reading():
            open_list = [t.branch for t in self.open_tasks()]
            want = (branch or "").strip()
            if want.isdigit():
                norm = (f"req/{want}" if self.repo.rev(f"req/{want}")
                        else (f"cancelled/req/{want}" if self.repo.rev(f"cancelled/req/{want}") else f"req/{want}"))
            else:
                norm = want or (open_list[-1] if open_list else "")
            task = next((t for t in self.open_tasks() if t.branch == norm), None)
            pending_steps = False
            if task is not None:
                st = self.repo.read_state(task.branch)
                pending_steps = (
                    bool(task.skill.pending(st))
                    or self._awaits_selection(task)
                    or bool(self.pending and self.pending.get("target") is task)
                )
            return preview_branch_merge(self.repo, branch, open_branches=open_list, pending_steps=pending_steps)

    def status_info(self) -> Dict[str, Any]:
        """Runtime diagnostics for `/status`: provider, workspace, branches, claim counts, policy, skills."""
        with self.lock, self.repo.reading():
            main_state = self.repo.read_state("main")
            non_meta = [c for c in main_state if c.type not in (REQUEST, PROGRESS)]
            counts = {
                "total": len(non_meta),
                "confirmed": sum(1 for c in non_meta if c.status == CONFIRMED),
                "in_progress": sum(1 for c in non_meta if c.status == IN_PROGRESS),
                "conflict": sum(1 for c in non_meta if c.status == CONFLICT),
                "invalid": sum(1 for c in non_meta if c.status == INVALID),
                "superseded": sum(1 for c in non_meta if c.status == "superseded"),
            }
            global_agents, project_agents = find_all_agents_md(self.workspace_dir)
            home_dir = os.path.expanduser("~")
            def _display_agents_path(p: str, is_global: bool) -> str:
                if not is_global and self.workspace_dir:
                    return os.path.relpath(p, self.workspace_dir)
                if home_dir and (p == home_dir or p.startswith(home_dir + os.sep)):
                    return "~" + p[len(home_dir):]
                return p
            agents_rel = (
                [_display_agents_path(p, True) for p in global_agents]
                + [_display_agents_path(p, False) for p in project_agents]
            )
            open_list = [
                {"n": t.n, "title": t.title, "branch": t.branch,
                 "requests": list(t.requests), "check_blocked": t.check_blocked is not None,
                 "outcome": t.outcome, "conversation_merged": t.conversation_merged,
                 "code_applied": t.code_applied, "verification_status": t.verification_status}
                for t in self.open_tasks()
            ]
            tinfo = oauth.tools_info()
            return {
                "llm": self.llm.name,
                "model": getattr(self.llm, "model", "") or "",
                "effort": getattr(self.llm, "effort", "") or "",
                "decision": self.decision.name,
                "lang": self.lang,
                "repo": self.repo.path,
                "workspace": self.workspace_dir,
                "writes": tinfo["writes"],
                "guarded": tinfo["guarded"],
                "checks": tinfo["checks"],
                "tools": tinfo["tools"],
                "mcp": tinfo["mcp"],
                "agents_md": agents_rel,
                "skills": [s.name for s in self.skills],
                "requests": self.n,
                "claims": counts,
                "open": open_list,
                "cancelled": sorted(self.repo.branches("cancelled/")),
                "pending": {"n": self.pending["n"], "question": self.pending.get("question", "")} if self.pending else None,
                "policy": dict(self.policy),
                "cost": self.cost_tracker.summary(),
                "head": self.repo.short(self.repo.rev("main") or ""),
            }

    def tools_info(self) -> Dict[str, Any]:
        """Active built-in tools, MCP servers, write mode, and guard state for `/tools` and `/mcp`."""
        with self.lock:
            return {
                "llm": self.llm.name,
                "workspace": self.workspace_dir,
                **oauth.tools_info(),
            }

    def branches_info(self) -> Dict[str, Any]:
        """Overview of `main`, open `req/*`, and `cancelled/*` branches with head commit subjects."""
        with self.lock, self.repo.reading():
            main_sha = self.repo.rev("main") or ""
            main_sub = (self.repo.message(main_sha) or "").splitlines()[0] if main_sha else ""
            main_claims = sum(1 for c in self.repo.read_state("main") if c.type not in (REQUEST, PROGRESS))
            open_items = []
            for t in self.open_tasks():
                sha = self.repo.rev(t.branch) or ""
                sub = (self.repo.message(sha) or "").splitlines()[0] if sha else ""
                cnt = sum(1 for c in self.repo.read_state(t.branch) if c.type not in (REQUEST, PROGRESS))
                open_items.append({
                    "n": t.n, "branch": t.branch, "title": t.title,
                    "sha": self.repo.short(sha), "subject": sub, "claims": cnt,
                    "check_blocked": t.check_blocked is not None,
                })
            cancelled_items = []
            for b in sorted(self.repo.branches("cancelled/")):
                sha = self.repo.rev(b) or ""
                sub = (self.repo.message(sha) or "").splitlines()[0] if sha else ""
                cancelled_items.append({"branch": b, "sha": self.repo.short(sha), "subject": sub})
            return {
                "main": {"sha": self.repo.short(main_sha), "subject": main_sub, "claims": main_claims},
                "open": open_items,
                "cancelled": cancelled_items,
            }

    def split_intents(self, text: str) -> List[str]:
        """Return atomic intent texts when `text` is a clear compound message safe to split, else [text].

        Never splits replies to a pending clarification, conflict choices on `main`, or single-intent messages.
        """
        raw = (text or "").strip()
        if len(raw) > READ_CHARS:
            raw = take(raw).text
        if not raw:
            return []
        if self.shares and not self._side:   # asked for by a screen before the message is handled
            with self.lock, self.repo.reading():
                self._relink()
                self._now.side = "goa" if taking.takes(self, raw) else "model"
                try:
                    return self.split_intents(text)
                finally:
                    self._now.side = ""
        with self.lock, self.repo.reading():
            if self.pending:
                return [raw]
            open_ = self.open_tasks()
            if not open_ and self._held("main")[1].held():
                return [raw]
        if self.offline:
            if self.n and rewind.keeps_whole(raw):
                return [raw]
            pieces = apart.split(raw, self.skills)
            if len(pieces) > 1 or pieces[0] != raw:
                return pieces
        if self.offline and listing.begins(raw, self.skills):
            return [raw]
        if self.offline:
            renamed = listing.swapped(raw, self._jobs())
            if renamed:
                return renamed
            jobs = settled.split_jobs(raw, self.skills)
            if len(jobs) > 1:
                if isinstance(raw, Message) and raw.whole.startswith(str(raw)):  # the last part keeps the rest of a long message
                    jobs[-1] = Message(jobs[-1], jobs[-1] + raw.whole[len(raw):], raw.redacted)
                return jobs
        parts = IntentSplitter().split(raw)
        if len(parts) <= 1:
            return [raw]
        if not any(p.hint in ("cancel", "independent", "progress") for p in parts):
            return [raw]
        return [p.text for p in parts]

    def _pays(self, pay: Skill, text: str, at: int) -> bool:
        """Whether the hourly wage at `at` of `text` is of a payslip, not of work that counts in hours itself."""
        end, part = 0, text
        for job in settled.split_jobs(text, self.skills):
            end = text.find(job, end) + len(job)
            if at < end:
                part = job
                break
        main = self.repo.read_state("main")
        hourly = [s for s in self.skills if s is not pay for i in getattr(s, "inputs", ()) if "시급" in i.get("keywords", ())
                  and (s.owns(part) or not pay.owns(part) and main.get(i["id"]) is not None)]
        return not hourly and (pay.owns(part) or main.get("payroll.base") is not None)

    def _mended(self, work: Callable[[], List[Answer]]) -> List[Answer]:
        """`work()`, once more after the conversation was put back when a file of its history turns out damaged."""
        try:
            return work()
        except gitstore.Damaged as e:
            with self.lock:
                if not repair.mend(self.repo, str(e)):
                    raise
                self._reload()
            return work()

    def submit(self, text: str) -> List[Answer]:
        """A user message arrives (possibly while other requests are being processed)."""
        return self._mended(lambda: self._submit(text))

    def _submit(self, text: str) -> List[Answer]:
        with self.lock, self.repo.reading(), oauth.on_progress(lambda p: self._progress("", p)):
            taken = take(text)
            text = taken.text
            if not text:
                return []
            self._notices = self._intake_notices(taken)
            self._relink()
            wrote = texts.answer(self, text)
            if wrote is not None:
                return wrote
            text, shown = pasted.read(self, text)
            if shown is not None:  # a pasted text asks for nothing, and answers no question either
                return shown
            about_files = filework.answer(self, text) if self.n and len(text) <= 200 and _FILES.search(text) else None
            if about_files is not None:
                return about_files
            steered = steering.answer(self, text) if self.open_tasks() or self.repo.branches("cancelled/") or self.n and _REVIVES.search(text) else None
            if steered is not None:
                return steered
            text = tails.cut(text)
            if not self.shares:
                return self._read(text)
            if taking.takes(self, text):
                n, notices = self.n, list(self._notices)
                try:
                    return self._on("goa", text)
                except taking.Pass:
                    _log.info("GOA reads nothing of its own in the message: the model takes it")
                    self.n, self._notices, self._incoming = n, notices, None
            return self._on("model", text)

    def _on(self, side: str, text: str) -> List[Answer]:
        """`_read` with the message on one side."""
        self._now.side = side
        try:
            return self._read(text)
        finally:
            self._now.side = ""

    def _read(self, text: str) -> List[Answer]:
        """Handle a message whose words are settled: the reply to a question, or one request or more."""
        with self.lock:
            if self.pending and "percent" in self.pending:
                meant = self._clarified_percent(text)
                if meant is not None:
                    return meant
            if self.pending:
                aside = self._aside(text)
                if aside is None and self._side == "goa" and not self.waits_for_goa():
                    raise taking.Pass()
                return aside if aside is not None else self._clarified(text)
            self._relink()
            if self.offline:
                text = self._not_that(self._prepared(text))
                framed = frames.answer(self, text) if self.n else None   # a wording of a change or a question, whatever words name
                if framed is not None:
                    return framed
                text = brief.full(self, text) if self.n else text
                waited = waiting.answer(self, text) or (brief.answer(self, text) or whatif.answer(self, text) if self.n else None)
                if self.n:   # about the work there is
                    waited = waited if waited is not None else reworded.answer(self, text)
                    waited = waited if waited is not None else butone.answer(self, text)
                    waited = waited if waited is not None else workmore.answer(self, text)
                waited = waited if waited is not None or not self.n and _HEADED.match(text) else truth.answer(self, text)
                if waited is not None:
                    return waited
                changed = dialog.cross_work(self, text) or trips.answer(self, text) or together.answer(self, text) or spoken.answer(self, text) or edits.answer(self, text) if self.n else None
                if changed is None and self.n:
                    changed = confirm.answer(self, text)
                if changed is not None:
                    return changed
                text = phrased.full(self, text)
                text = shortly.full(self, text) if self.n else text   # nothing is done before the first message
            text, kept = dialog.forbidden(self, text)
            if kept is not None:
                return kept
            clauses = [text] if getattr(self._now, "whole", False) or isinstance(text, Message) and str(text) not in text.whole and len(text.whole) > READ_CHARS else self.split_intents(text)
            if len(clauses) == 1:
                return self._handled(clauses[0])
            _log.info("compound submit split into %d intents: %s", len(clauses), clauses)
            answers: List[Answer] = []
            sure = self._side == "goa" and self.shares and taking.several(self, text)   # GOA computes every part
            for i, clause in enumerate(clauses):
                if i:
                    self._relink()   # what the part before it made, or named, is there for this one
                self._now.sure = sure
                try:
                    answers.extend(self.offline and self._jobs() and edits.answer(self, clause) or self._handled(clause))
                except taking.Pass:
                    if not i:
                        raise   # nothing was written: the model takes the whole message
                    self.n -= 1
                    answers.extend(self._on("model", clause))   # the parts before it are begun: only this one goes on
                    self._now.side = "goa"
                finally:
                    self._now.sure = False
                if self.pending:
                    break
            return answers

    def _handled(self, text: str) -> List[Answer]:
        """`_submit_one`; when it fails, the user is told before the error goes on to the caller."""
        try:
            return self._submit_one(text)
        except (gitstore.Damaged, Cancelled, taking.Pass, waiting.Caught):
            raise
        except Exception as e:
            _log.error("req.%d failed: %s", self.n, http.masked(str(e))[:300])
            self._tell_failed(e)
            raise

    def _not_that(self, text: str) -> str:
        """"구독 말고 손익분기점 알려줘: ..." without the work it says not to do, when another one owns the rest."""
        m = re.match(r"\s*([^\d\s,.:]{1,12}(?: [^\d\s,.:]{1,8})?) (?:말고|아니고|아니라) (?=\S+)|\s*(?:not |don['’]?t want )(?:a |the )?([a-z ]{2,20}?)[,;] (?=[a-z])", text) if len(text) < 1000 else None
        if m is None:
            return text
        left = settled.owners(self.skills, (m.group(1) or m.group(2)))
        rest = text[m.end():]
        kept = [s for s in settled.owners(self.skills, rest) if s not in left]
        return Message(rest, whole(text), getattr(text, "redacted", False)) if kept and (left or ":" in rest) else text

    def in_digits(self, text: str) -> "unplaced.Prepared":
        """`text` with its numbers written as digits, and what to tell the user about them."""
        skills = self.goa_skills if self.shares else self.skills
        pay = next((s for s in skills if s.name == "payroll"), None)
        text, read_as = restated.of(quantity.notation(text), skills, self._jobs)
        got = unplaced.prepare(text, self.lang, lambda t, at: pay is not None and self._pays(pay, t, at), self._own_currency)
        return got._replace(notices=[ko if i18n.template_lang(self.lang) == "ko" else en for ko, en in read_as] + got.notices) if read_as else got

    def _prepared(self, text: str) -> str:
        """`text` with its numbers written as digits (see goa.unplaced); what was sent stays as `whole`."""
        got = self.in_digits(speech.without_courtesy(text))
        put, typed = typos.fix(got.text, self.skills, self._jobs(), self.lang)
        self._notices += got.notices + typed
        if put == text:
            return text
        _log.info("read as: %s", put)
        return Message(put, whole(text), getattr(text, "redacted", False))

    def _own_currency(self, text: str, won: bool) -> bool:
        """Whether the work `text` begins or changes keeps the currency its amounts are in."""
        kept = lambda s: any(i["id"].partition("@")[0].endswith(".currency") for i in getattr(s, "inputs", ()))  # noqa: E731
        own = settled.owners(self.skills, text)
        if own and not settled.CHANGE.search(text.lower()):
            return not won and any(kept(s) for s in own)
        if re.search(r"[?？]|얼마|몇", text):
            return False
        held = [c.value for j in self._jobs() if kept(j.skill) for c in j.state if c.id.partition("@")[0].endswith(".currency") and "#" not in c.id and c.value]
        return bool(held) and (held[0] != "KRW" if won else True) and bool(settled.CHANGE.search(text.lower()))

    def _intake_notices(self, taken: Taken) -> List[str]:
        """What the user is told about how the message was taken: a key was masked, or only its first part is read."""
        ko, out = i18n.template_lang(self.lang) == "ko", []
        healed = repair.notice(self.repo.path, self.lang)
        if healed:
            out.append(healed)
        if taken.redacted:
            _log.warning("a message held a key: it was masked before anything was stored")
            out.append("메시지에 든 비밀키나 개인정보는 가리고 저장하지 않았습니다." if ko
                       else "Your message held a secret key or a personal number; I masked it and did not store it.")
        if taken.cut and self.llm.offline:
            n = i18n.number(READ_CHARS)
            _log.info("a message of %d characters is read up to %s", len(whole(taken.text)), n)
            out.append(f"메시지가 길어 앞 {n}자까지만 읽고 처리했습니다. 원문은 모두 보관했습니다." if ko
                       else f"Your message is long, so I read only its first {n} characters. All of it is kept.")
        return out

    def _relink(self, more: Sequence[State] = ()) -> None:
        """Read the formulas this conversation made back from its states: a skill whose values they use computes them."""
        if not self.llm.offline and not self.shares:
            return
        open_ = [t for t in self.tasks if t.status == "open"]
        if self.shares:
            main = self.repo.read_state("main")
            fixed = self.goa_skills   # made here, and the shelf with them
            now_ = self._shelf.update([main, *(self.repo.read_state(t.branch) for t in open_), *more])
            made = modelled.skill_on(main, now_, self.lang)
            self._goa_now = [*now_[:-1], made, now_[-1]] if made is not None else now_ or fixed
            for t in open_:
                now = next((s for s in self._goa_now if s.name == t.skill.name), None)
                if isinstance(now, SpecSkill):
                    t.skill = now
            return
        kept, self._link_states = self._link_states, {}
        for ref in ("main", *(t.branch for t in open_)):   # most steps leave main as it was: its state is not read again
            sha, was = self.repo.rev(ref) or "", kept.get(ref)
            self._link_states[ref] = was if was is not None and sha and was[0] == sha else (sha, self.repo.read_state(ref, shared=True))
        self.skills = self._shelf.update([*(state for _, state in self._link_states.values()), *more])
        for t in open_:
            now = next((s for s in self.skills if s.name == t.skill.name), None)
            if now is not None and isinstance(now, SpecSkill):
                t.skill = now

    def _held(self, ref: str) -> Tuple[str, State]:
        """(commit, state) of `ref`, to read only. The commit is looked up each time, so what another process wrote is read;
        while it is the same, the state read before serves, with what was computed from it."""
        try:
            sha = self.repo.rev(ref)
        except RuntimeError:
            return "", State()
        was = self._read_states.get(ref)
        return was if was is not None and sha and was[0] == sha else (sha or "", self.repo.read_state(ref, shared=True))

    def _jobs(self) -> List["inquiry.Job"]:
        """The work a question or a relative change can be about: open work first, then what main holds."""
        tasks = [t for t in self.open_tasks() if t.skill.settled]
        held = {ref: self._held(ref) for ref in ["main", *(t.branch for t in tasks)]}
        self._read_states = held   # the states of the refs asked about now, and no others
        main = held["main"][1]
        out = [j for t in tasks for j in inquiry.running(t.skill, held[t.branch][1], t.branch, self.skills, main)]
        for k, j in enumerate(out):   # a link to work that runs too is answered with what that work comes to now
            if links.awaited(j.skill, j.state):
                lent = links.lent(j.skill, held[j.ref][1], [x.state for x in out if x is not j] + [main], [trips.source(self, t) for t in self.open_tasks()])
                out[k] = inquiry.running(j.skill.on(lent), lent, j.ref, self.skills, main)[0]
        busy = {j.skill.name for j in out}
        return out + [inquiry.Job(s, main, "main") for s in settled.jobs(self.skills, main) if s.name not in busy]

    def _inquire(self, text: str, n: int) -> Optional[List[Answer]]:
        """The answer to a question about work there is, computed in memory: no state is written. None: no such question."""
        found = inquiry.answer(text, self._jobs(), self.skills, self.repo, self.lang)
        if found is None:
            return None
        self._incoming = None
        _log.info("req.%d is a %s question: answered, nothing stored", n, found.kind)
        return [self._record_answer("interim", found.text, f"req.{n}", "", 1.0, found.ref, self.repo.rev(found.ref) or "",
                                    user_text=text, extra={"Inquiry": found.kind})]

    def _undo(self, text: str, n: int) -> List[Answer]:
        """Take back the latest correction: a new k2 correction puts the values before it in, and history stays."""
        open_ = self.open_tasks()
        of = edits.taken_back(self, text) if self.offline else None
        last = inquiry.last_correction(text, self.repo, [(t.branch, t.base, t.skill) for t in open_ if of is None or t.skill.name == of.name],
                                       self.skills if of is None else [of], of is not None)
        req = f"req.{n}"
        if last is None:
            _log.info("%s: no correction to take back", req)
            self._incoming = None
            note = "되돌릴 정정이 없습니다. 값은 그대로입니다." if i18n.template_lang(self.lang) == "ko" else \
                "There is no correction to take back, so nothing was changed."
            return [self._record_answer("interim", note, req, "", 1.0, "main", self.repo.rev("main") or "", user_text=text)]
        _log.info("%s takes back %s on %s: %s", req, last.request, last.branch, [cid for cid, _ in last.before])
        back = [c.clone() for _, c in last.before if c is not None and c.value is not None]
        if last.branch == "main":
            return self._correct_main(settled.Reading(last.skill, back, []), text, n, bool(open_), last)
        task = next(t for t in open_ if t.branch == last.branch)
        return self._correct_open(task, back, text, n, {"Undoes": last.request}, last)

    def _correct_open(self, task: Task, back: List[Claim], text: str, n: int, trailers: Dict[str, str],
                      undo: Optional["inquiry.Correction"] = None, relation: str = "k2") -> List[Answer]:
        """Put `back` on the branch of an open request as a correction of its own (or a supplement, k1)."""
        req = f"req.{n}"
        state = self.repo.read_state(task.branch)
        held = unread.guard(self, task.skill, state, back, text, n, task.branch, undo) or limits.guard(self, task.skill, state, back, text, n, task.branch, undo)
        if held is not None:
            return held
        self.clock += 1
        state.put(Claim(req, REQUEST, whole(text), req, label=_short(text), at=self.clock))
        task.requests.append(req)
        claims = [Claim.from_dict({**c.to_dict(), "from": req, "at": self.clock}) for c in back]
        for c in claims:  # a value given at last for an input that had none is added, not corrected
            old = state.get(c.id)
            if old is not None and old.status == IN_PROGRESS and old.value is None:
                del state.claims[c.id]
        state.claims.pop("progress.held", None)
        facts = self._commit_correction(task, state, claims, text, {
            "Request": req, "Relation": f"{relation} {NAMES[relation]}", "Branch": task.branch, "Base": self.repo.short(task.base),
            "Decision-Model": self._decider, **trailers}, undo)
        return [self._say("interim", facts, task, req, relation, 1.0)]

    def _ask_apart(self, text: str, n: int) -> Optional[List[Answer]]:
        """Ask for one message per job when the values of two are told in one sentence; None when they are not."""
        mixed = settled.tangled(text, self.skills)
        if not mixed:
            return None
        titles = [s.title(text) for s in mixed]
        _log.info("req.%d mixes values of %s: nothing is opened", n, [s.name for s in mixed])
        self._incoming = None
        note = (f"한 문장에 {i18n.join(titles, 'ko')} 값이 섞여 있어 어느 쪽 값인지 확실하지 않습니다. 업무마다 문장을 나눠 다시 보내 주세요."
                if i18n.template_lang(self.lang) == "ko" else
                f"One sentence holds values for {i18n.join(titles, 'en')}, and I can't tell which belong to which. "
                "Please send one sentence for each.")
        return [self._record_answer("interim", note, f"req.{n}", "", 1.0, "main", self.repo.rev("main") or "", user_text=text)]

    def _ask_percent(self, text: str, n: int) -> Optional[List[Answer]]:
        """Ask whether "raise the rate 10%" means a tenth of it or ten points; None when nothing is in doubt."""
        if inquiry.supposes(text.lower()):
            return None
        jobs = self._jobs()
        own = {s.name for s in settled.owners(self.skills, text)}
        doubts = [(j, d) for j in jobs if isinstance(j.skill, SpecSkill) and (not own or j.skill.name in own)
                  for d in [j.skill.percent_doubt(text, j.state)] if d is not None]
        if len(doubts) > 1:
            called = {s.name for s in settled.named(text, [j.skill for j, _ in doubts], self.repo.read_state("main"))}
            doubts = [d for d in doubts if d[0].skill.name in called]
        if len(doubts) != 1:
            return None
        (job, (change, now)), = doubts
        if now == 0:   # a tenth of nothing is nothing: "add a 10% discount" where there is none can only mean 10%
            return self._submit_one(Message(relative.as_points(text, change), whole(text), getattr(text, "redacted", False)), n)
        label = job.state.get(change.cid).label or change.cid
        size, up = i18n.number(abs(change.amount)), change.amount > 0
        part = i18n.number(round(now * (100 + change.amount) / 100, 6))
        points = i18n.number(round(now + change.amount, 6))
        was = i18n.number(now)
        if i18n.template_lang(self.lang) == "ko":
            verb = "올릴까요" if up else "내릴까요"
            question = (f"{label} {was}%를 어떻게 {verb}? 비율로 {size}%면 {part}%, {size}%p면 {points}%입니다. "
                        "‘비율’ 또는 ‘%p’로 답해 주세요.")
        else:
            question = (f"The {label} is {was}% now. {size}% of itself makes it {part}%, {size} points make it {points}%. "
                        "Which one? Reply “ratio” or “points”.")
        ask = self._record_answer("interim", question, f"req.{n}", "k2", 0.0, job.ref, self.repo.rev(job.ref) or "",
                                  user_text=text, extra={"Clarify": "percent", "Percent": job.skill.name})
        self.pending = {"text": text, "n": n, "target": None, "percent": job.skill.name, "question": ask.text}
        self._incoming = None
        return [ask]

    def _clarified_percent(self, reply: str) -> Optional[List[Answer]]:
        """The reply to `_ask_percent`. None, with the question closed, when the message is something else."""
        p, t = self.pending, reply.casefold().strip()
        if t in WITHDRAW:
            self.pending = None
            message = "변경을 철회했습니다." if i18n.template_lang(self.lang) == "ko" else "Change withdrawn."
            return [self._record_answer("interim", message, f"req.{p['n']}", "", 1, "main", self.repo.rev("main") or "")]
        points = bool(re.search(r"%\s?p(?![a-z])|포인트|\bpoints?\b|\bpp\b", t))
        ratio = bool(re.search(r"비율|\bratio\b|\bof itself\b|\brelative\b", t))
        job = next((j for j in self._jobs() if j.skill.name == p["percent"]), None)
        doubt = job.skill.percent_doubt(p["text"], job.state) if job is not None else None
        if points == ratio or len(t) > 40 or doubt is None:
            _log.info("req.%d: the percentage question is dropped, the reply is a message of its own", p["n"])
            self.pending = None
            return None
        self.pending = None
        text = (relative.as_points if points else relative.as_ratio)(p["text"], doubt[0])
        return self._submit_one(text, p["n"])

    def _change_and_show(self, look: "orders.Shown", text: str, n: int) -> List[Answer]:
        """"수량 30개로 바꿔주고 표로 보여줘": the change first, then what it leads to, worked out in memory from its branch."""
        out = self._submit_one(Message(look.change, whole(text), getattr(text, "redacted", False)), n)
        jobs = [inquiry.Job(j.skill, inquiry._finish(j.skill, j.state.copy()), j.ref) if j.ref != "main" and isinstance(j.skill, SpecSkill) else j for j in self._jobs()]
        changed = [j for j in jobs if j.ref == f"req/{n}"] or jobs
        shown = tables.answer(look.look, changed[:1], self.skills, self.lang) or listfollow.chart(look.look, changed[0], self.lang)
        return out + (notes.tell(self, look.look, n, shown.kind, shown.text, shown.ref) if shown is not None else [])

    def _submit_one(self, text: str, n: int = 0) -> List[Answer]:
        """Handle one message as the request `n`, a new one by default."""
        if not n:
            self.n += 1
            n = self.n
        req = f"req.{n}"
        self._incoming = (req, text)  # the first answer to it keeps the message (user.txt) for history
        self._now.decider = ""
        offers.clear()
        open_ = self.open_tasks()
        _log.info("submit %s (%d open): %s", req, len(open_), text)
        if not open_:
            chosen = self._choose(text, n)
            if chosen is not None:
                return chosen
        failed = next((t for t in reversed(self.tasks) if t.status == "failed" and taking.repeats(text, t.text)), None)
        if failed is not None:   # sent again: the work that stopped carries on where it was
            _log.info("%s carries on with %s, which had failed", req, failed.branch)
            failed.status = failed.outcome = "open"
            return self._apply("k1", 1.0, text, n, failed)
        told = dialog.kept(self, text, n) if not getattr(self._now, "whole", False) else None   # what a text is about is no fact
        if told is not None:
            return told
        look = orders.shown(text) if self.offline else orders.Shown("", "")
        if look.look and self._jobs():
            return self._change_and_show(look, text, n)
        if self.offline:
            told = dialog.answer(self, text, n)
            if told is not None:
                return told
            if inquiry.undo_asked(text) or edits.taken_back(self, text) is not None:
                return self._undo(text, n)
            answered = self._inquire(text, n) or self._ask_percent(text, n) or self._ask_apart(text, n)
            if answered is None and self._jobs():
                answered = moves.untold(self, text, n) or opening.again(self, text, n)
            if answered is not None:
                return answered
        if not open_ and self._side == "goa":
            return self._begin(text, n, independent=self._busy_elsewhere())
        if not open_:
            rel, conf = self._idle_relation(pasted.own_words(text))
            if conf >= self.policy["relation_confidence"]:  # nothing to report on or to stop: nothing is opened
                return [self._say("interim", {"kind": "idle", "asked": NAMES[rel]}, None, req, rel, conf,
                                  source_ref="main")]
            return self._begin(text, n, independent=self._busy_elsewhere())
        if isinstance(text, apart.Piece):   # cut from one message: beside the pieces before it, never more of one
            _log.info("%s is a piece of work of its own beside %s", req, [t.branch for t in open_])
            return self._begin(text, n, independent=True)
        if self.offline and opening.anew(text, self.skills, open_):
            _log.info("%s asks for one more piece of the work that runs", req)
            return self._begin(text, n, independent=True)
        target, rel, conf, probed = self._judge(pasted.own_words(text), open_)
        if self._side == "goa" and not getattr(self._now, "sure", False) and self._not_ours(text, open_, rel, probed):
            raise taking.Pass()
        wrong_id = len(open_) == 1 and self._has_single_target_conflict(text, open_[0])
        ambiguous = len(open_) > 1 and (target is None or conf < self.policy["relation_confidence"])
        if rel in ("k1", "k2") and (wrong_id or ambiguous):
            candidates = {str(t.n): [t.title, t.text] for t in open_}
            return self._ask_target({"n": n, "text": text, "target": None,
                                     "rel": rel, "confidence": conf, "candidates": candidates})
        if len(open_) > 1 and conf < self.policy["relation_confidence"] and any(
                csv_email_scopes(text, self.repo.read_state(t.branch), self.lang) for t in open_):
            return self._ask_target({"n": n, "text": text, "target": None, "rel": "k2", "confidence": conf,
                                     "candidates": {str(t.n): [t.title, t.text] for t in open_}})
        if target and (rel in ("k1", "k2") or conf < self.policy["relation_confidence"]):
            scopes = csv_email_scopes(text, self.repo.read_state(target.branch), self.lang)
            if scopes:
                return self._ask_target({"n": n, "text": text, "target": None, "rel": "k2", "confidence": conf,
                                         "candidates": {str(target.n): [target.title, target.text]},
                                         "scope_request": str(target.n), "scopes": scopes})
        if conf < self.policy["relation_confidence"] and self.offline and rel != "k4" and self._beside(text, open_, probed):
            _log.info("%s says nothing of the open work: it is handled on its own", req)
            return self._begin(text, n, independent=True)
        if conf < self.policy["relation_confidence"]:
            # the Clarify trailer keeps the question open in git, so a restarted agent still waits for the reply
            ask = self._say("interim", {"kind": "clarify", "target": self._name(target)}, target, req, rel, conf,
                            user_text=text, extra={"Clarify": target.branch})
            # `question` is what a front end shows while the reply is awaited (serve: ready and tasks events)
            self.pending = {"text": text, "n": n, "target": target, "question": ask.text}
            return [ask]
        return self._apply(rel, conf, text, n, target, probed=probed.get(target.branch))

    def _beside(self, text: str, open_: List[Task], probed: Dict[str, List[Claim]]) -> bool:
        """Whether a message that could not be placed is a note or a question that says nothing of the open work: no value of
        it, no name of it. What asks for something to be done ("조금 더 싸게 해줘") may be meant for that work, and is asked about."""
        return not _DO_IT.search(text) and not any(probed.values()) and bool(text.strip()) and not any(
            t.skill.mentions(text) or t.skill.refused(text, self.repo.read_state(t.branch)) or not isinstance(t.skill, SpecSkill) for t in open_) \
            and not settled.refers_to_open(text) and not is_reply_word(text)

    def _corrects_clearly(self, text: str) -> bool:
        """Whether `text` gives new values to work there is, whatever question is still open: it waits for no reply."""
        if is_reply_word(text) or len(text) > 200:
            return False
        for t in self.open_tasks():
            if isinstance(t.skill, SpecSkill) and t.skill.interpret(text, "probe", self.repo.read_state(t.branch), 0):
                return True
        return len(settled.corrections(text, self.skills, self.repo.read_state("main"))) == 1

    def _not_ours(self, text: str, open_: List[Task], rel: str, probed: Dict[str, List[Claim]]) -> bool:
        """Whether a message GOA read beside its open work is about something else after all."""
        if rel == "k3" or any(probed.values()):
            return False
        named = any(t.skill.mentions(text) or t.skill.refused(text, self.repo.read_state(t.branch)) for t in open_)
        return not named and (self._busy_elsewhere() or rel in ("k1", "k2"))

    def tick(self, recheck: bool = False) -> List[Answer]:
        """Run one unit of work on every open request in parallel; merge the ones that are done.

        Model calls (`run_step`, merge conflict checks, answer prose) run outside `self.lock` so a user
        message sent mid-work (`submit`) is handled at once instead of waiting for the step to finish.
        Commits re-acquire `self.lock` and discard any result whose branch or conversation moved meanwhile.
        The conversation's file lock stays held for the whole tick, so no other process writes in between."""
        with self.lock.hold():
            return self._mended(lambda: self._tick(recheck))

    def _step_of(self, task: Task, state: State, at: int, folder: str) -> Optional[List[Claim]]:
        """The next claims of `task`. What a model made from a value GOA corrected is done after GOA's own part: formulas by
        GOA, the rest by the model."""
        claims = task.skill.run_step(state, task.req, at, folder)
        if claims or not self.shares or not isinstance(task.skill, SpecSkill) or task.skill.waiting(state):
            return claims
        left = [c.id for c in state if c.status == INVALID and c.type not in (REQUEST, PROGRESS)]
        if not left:
            return claims
        again = worked.redo(state, task.req, at) or self._as_before(state, left, task.req, at)
        if again:
            return again
        _log.info("%s: %s are left for the model", task.req, left)
        task.skill = self._skills[-1]
        return task.skill.run_step(state, task.req, at, folder)

    def _as_before(self, state: State, left: List[str], req: str, at: int) -> List[Claim]:
        """Results main once held on the very values that are there now: a correction taken back brings them back."""
        out: List[Claim] = []
        with self.lock, self.repo.reading():
            for sha, _ in self.repo.first_parents("main", 40):
                past = self.repo.read_state(sha)
                for cid in [c for c in left if c not in {o.id for o in out}]:
                    old = past.get(cid)
                    if old is None or old.status != CONFIRMED or not old.depends_on or old.depends_on != state.get(cid).depends_on:
                        continue
                    if all(settled.same(state.get(d), past.get(d)) and state.get(d).status == CONFIRMED for d in old.depends_on):
                        out.append(Claim.from_dict({**old.to_dict(), "from": req, "at": at}))
        if out:
            _log.info("%s: %s are as they were on the same values", req, [c.id for c in out])
        return out

    def _tick(self, recheck: bool) -> List[Answer]:
        with self.lock:
            self._progressed = False
            self._relink()
            gen = self._gen
            open_ = self.open_tasks()
            if not open_:
                self.repo.pack_loose()
                return []
            with self.repo.reading():
                main_head = self.repo.rev("main")
                snapshots: List[Tuple[Task, Optional[str], State, int, str, CancelToken]] = []
                for task in open_:
                    if self._awaits_selection(task) or self._wt_inflight.get(task.n, 0) > 0:
                        continue
                    head = self.repo.rev(task.branch)
                    if not recheck and (main_head, head) in (task.check_blocked, task.held_on):
                        continue
                    state = self.repo.read_state(task.branch)
                    step_clock = self.clock + 1
                    folder = task.worktree.workdir if task.worktree else ""
                    self._wt_inflight[task.n] = self._wt_inflight.get(task.n, 0) + 1
                    token = self._start_inflight(task.branch, f"{task.branch} step")
                    snapshots.append((task, head, state, step_clock, folder, token))

        if not snapshots:
            return []

        def _run_one(item: Tuple[Task, Optional[str], State, int, str, CancelToken]):
            task, head, state, step_clock, folder, token = item
            began = time.monotonic()
            try:
                with cancel_scope(token), oauth.on_progress(lambda p, b=task.branch: self._progress(b, p)):
                    claims = run_with_recovery(
                        lambda: self._step_of(task, state, step_clock, folder),
                        max_retries=2,
                        base_delay=0.02,
                        token=token,
                        on_retry=lambda attempt, exc: _log.warning(
                            "%s: transient error on step (retry %d): %s", task.branch, attempt, exc
                        ),
                    )
                return task, head, state, claims, None
            except BaseException as exc:
                return task, head, state, None, exc
            finally:
                task.step_seconds = time.monotonic() - began
                with self.lock:
                    self._finish_inflight(task.branch, token)
                    left = self._wt_inflight.get(task.n, 1) - 1
                    if left <= 0:
                        self._wt_inflight.pop(task.n, None)
                        pending_wt = self._discard_pending.pop(task.n, None)
                    else:
                        self._wt_inflight[task.n] = left
                        pending_wt = None
                if pending_wt is not None:
                    self.worktrees.discard(pending_wt)

        if len(snapshots) == 1:
            results = [_run_one(snapshots[0])]
        else:
            workers = min(len(snapshots), max(1, self.max_concurrency))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="goa-step") as pool:
                results = list(pool.map(_run_one, snapshots))

        out: List[Answer] = []
        to_merge: List[Task] = []
        first_err: Optional[BaseException] = None
        with self.lock, self.repo.reading():
            if self._gen != gen:
                return out
            for task, snap_head, state, claims, err in results:
                if self._awaits_selection(task):
                    continue
                if isinstance(err, Cancelled):
                    if task.status != "open":
                        _log.info("interrupted step for %s: task is now %s (%s)", task.branch, task.status, err)
                        continue
                    if self.repo.rev(task.branch) != snap_head:
                        _log.info("interrupted stale step for %s: branch advanced during work (%s)", task.branch, err)
                        self._progressed = True
                        continue
                    _log.info("interrupted step for %s (%s)", task.branch, err)
                    continue
                if err is not None:
                    if task.status != "open":
                        _log.info("discarding failed step for %s (task is now %s): %s", task.branch, task.status, err)
                        continue
                    if self.repo.rev(task.branch) != snap_head:
                        _log.info("discarding failed stale step for %s (branch advanced): %s", task.branch, err)
                        self._progressed = True
                        continue
                    if first_err is None:
                        first_err = err
                    if isinstance(err, replies.BadReply):   # asking on would only repeat it: the work stops, and its branch stays
                        self.clock += 1
                        state.put(Claim("progress.outcome", PROGRESS, json.dumps({"status": "failed", "since": max((c.at for c in state.of(REQUEST)), default=0), "remaining": []}),
                                        task.req, label="outcome", at=self.clock))
                        snap_head = self.repo.commit_state(task.branch, state, f"{task.req}: stopped, the model's replies cannot be read", {
                            "Request": task.req, "Branch": task.branch, "Base": self.repo.short(task.base), "Failed": _short(str(err), 200)})
                        out += self._stop_incomplete(task, state, {"status": "failed", "reason": self._why(err)}, snap_head or "")
                        err.told = True  # type: ignore[attr-defined]
                    elif task.said_failed != type(err).__name__ and not isinstance(err, gitstore.Damaged):
                        task.said_failed = type(err).__name__   # said once, however often it is tried again
                        out += self._tell_failed(err, task.req)
                    continue
                if task.status != "open":
                    _log.info("discarding step result for %s: task is now %s", task.branch, task.status)
                    continue
                cur_head = self.repo.rev(task.branch)
                if cur_head != snap_head:
                    _log.info("discarding stale step result for %s: branch moved %s -> %s",
                              task.branch, self.repo.short(snap_head or ""), self.repo.short(cur_head or ""))
                    self._progressed = True
                    continue
                if claims:
                    self.clock = max(self.clock, state.clock()) + 1
                    redo = [c.id for c in claims if state.get(c.id) is not None and state.get(c.id).status == INVALID]
                    new_results: List[Claim] = []
                    for c in claims:
                        prev = state.get(c.id)
                        if c.type in (FINDING, DECISION) and c.status == CONFIRMED:
                            if prev is None or prev.status != CONFIRMED or not same_value(prev.value, c.value):
                                new_results.append(c)
                        c.at = self.clock
                        state.put(c)
                    stale = state.invalidate_stale_results()
                    new_facts = [(c.type, c.label or c.id, c.value) for c in new_results
                                 if state.get(c.id) is c]
                    main = next((c for c in claims if c.type != PROGRESS), claims[0])
                    verb = "redo" if main.id in redo else {FINDING: "find", DECISION: "decide"}.get(main.type, "update")
                    subject = f"{main.id}: {verb} ({_short(main.value)})"
                    sha = self.repo.commit_state(task.branch, state, subject, {
                        "Request": task.req, "Branch": task.branch, "Base": self.repo.short(task.base)})
                    self.checkpoints.save(task.n, {
                        "branch": task.branch, "head": sha, "requests": list(task.requests),
                        "outcome": task.outcome, "verification_status": task.verification_status,
                        "verified_target": task.verified_target,
                    })
                    task.said_failed = ""
                    self._step(task.branch, subject)
                    self._sync_created_missions(task, state, claims)
                    outcome_info = _outcome_from_state(state)
                    step_completed = (
                        any(c.id == "progress.done" for c in claims)
                        and outcome_info.get("status") == "completed"
                    )
                    pending_on_task = bool(self.pending and self.pending.get("target") is task)
                    if new_facts and not pending_on_task and not step_completed:
                        step_facts: Dict[str, Any] = {
                            "kind": "step",
                            "title": task.title,
                            "findings": [(lbl, val) for typ, lbl, val in new_facts if typ == FINDING],
                            "decisions": [(lbl, val) for typ, lbl, val in new_facts if typ == DECISION],
                            "working_on": task.skill.pending(state),
                            "answer_type": "interim",
                        }
                        if task.created_missions:
                            step_facts["created_missions"] = list(task.created_missions)
                        if task.last_interim:
                            step_facts["previous_interim"] = task.last_interim
                        step_facts["template"] = isinstance(task.skill, SpecSkill) and self.shares
                        step_text = self.responder.write(step_facts).strip()
                        step_norm = _norm_text(step_text)
                        seen_norms = {_norm_text(t) for t in task.interims}
                        if task.last_interim:
                            seen_norms.add(_norm_text(task.last_interim))
                        if step_text and step_norm not in seen_norms:
                            task.last_interim = step_text
                            task.interims.append(step_text)
                            quick = task.step_seconds < screen.QUICK
                            out.append(self._record_answer("interim", step_text, task.req, "", 1.0, task.branch, sha, extra={"Step": "quick" if quick else "long"}, quick=quick))
                        elif step_text:
                            _log.debug("suppressing duplicate step interim for %s: %s", task.branch, step_text)
                    if stale and any(c.id in stale for c in claims):
                        outcome_info = _stale_outcome(stale)
                    if outcome_info.get("status") in ("stalled", "budget_exhausted", "failed"):
                        out += self._stop_incomplete(task, state, outcome_info, sha)
                    else:
                        self._progressed = True
                elif self._awaits_selection(task) or (self.pending and self.pending["target"] is task):
                    _log.debug("holding merge of %s while clarification is pending", task.branch)
                elif task.skill.waiting(state):
                    fed = links.feed(self, task, state) if isinstance(task.skill, SpecSkill) else None
                    out += fed if fed is not None else self._hold(task, state, task.skill.waiting(state), main_head or "")
                else:
                    gate_err = self._check_completion_gate(task, state)
                    if gate_err is not None:
                        out += self._stop_incomplete(task, state, gate_err, cur_head or "")
                    else:
                        to_merge.append(task)
        for task in to_merge:
            out += self._merge(task, gen, recheck=recheck)
        with self.lock:
            if self._gen == gen:
                self.repo.pack_loose()
        if first_err is not None:
            raise first_err
        return out

    def run(self, max_ticks: int = 200) -> List[Answer]:
        out: List[Answer] = []
        for i in range(max_ticks):
            if not self.open_tasks():
                break
            out += self.tick(recheck=(i == 0))
            if not self._progressed:
                break
        return out

    def recheck(self) -> List[Answer]:
        """Re-run claim checks on open tasks currently held after a failed check."""
        with self.lock:
            for t in self.open_tasks():
                t.check_blocked = None
        return self.tick(recheck=True)

    def held_on_checks(self) -> bool:
        """True when every open task is held, on a failed claim check or on a value only the user can give, and no
        answer is in flight."""
        with self.lock:
            open_ = self.open_tasks()
            if not open_ or self._answering != 0:
                return False
            main_head = self.repo.rev("main")
            return all((main_head, self.repo.rev(t.branch)) in (t.check_blocked, t.held_on) for t in open_)

    def run_repair_loop(self, repro_cmd: str, patch_fn, cwd: str = "", max_attempts: int = 5,
                        max_seconds: float = 120.0, token: Optional[CancelToken] = None):
        """Execute an automated reproduce -> analyze -> patch -> re-verify repair loop."""
        loop = RepairLoop(checker=self._checker, max_attempts=max_attempts, max_seconds=max_seconds,
                          cwd=cwd or self._check_cwd)
        return loop.run(repro_cmd, patch_fn, token=token)

    def open_tasks(self) -> List[Task]:
        """The open requests; while a message is read on one side, those of that side."""
        side = self._side
        return [t for t in self.tasks if t.status == "open" and (not side or isinstance(t.skill, SpecSkill) == (side == "goa"))]

    def _busy_elsewhere(self) -> bool:
        """Whether a request of the other side is open."""
        return bool(self._side) and sum(t.status == "open" for t in self.tasks) > len(self.open_tasks())

    def busy(self) -> bool:
        return bool(self.open_tasks()) or self._answering > 0

    def cancel_inflight(self, reason: str = "stopped") -> int:
        """Immediately abort all in-flight CLI/model calls (used on clear() and serve quit)."""
        with self.lock:
            tokens = [t for lst in self._inflight.values() for t in lst]
        return sum(1 for t in tokens if t.cancel(reason))

    def _start_inflight(self, key: str, label: str = "") -> CancelToken:
        token = CancelToken(label or key)
        self._inflight.setdefault(key, []).append(token)
        return token

    def _finish_inflight(self, key: str, token: CancelToken) -> None:
        tokens = self._inflight.get(key)
        if tokens and token in tokens:
            tokens.remove(token)
            if not tokens:
                del self._inflight[key]

    def _cancel_inflight(self, key: str, reason: str) -> int:
        with self.lock:
            tokens = list(self._inflight.get(key, ()))
        return sum(1 for t in tokens if t.cancel(reason))

    def history(self, limit: int = 50, before: str = "", *, lookup: bool = False) -> List[Dict[str, Any]]:
        """Conversation turns (user messages and answers) read from git in chronological order.

        `limit` answers commits, newest first, or the ones older than the `answers` commit `before`.
        A user turn is shown at the first answer to its request: request numbers only grow, so a request
        is new when its number beats every request answered before it (older commits included).
        Its text is the commit's `user.txt`; only repos written before that file existed fall back
        to reading the one branch the answer names, never every cancelled branch.
        Lookup reads the whole conversation and matches each request independently of replay order."""
        if limit <= 0:
            return []
        with self.lock, self.repo.reading():
            if not self.repo.rev("answers"):
                return []
            try:
                commits = list(reversed(self.repo.log(f"{before}^" if before else "answers", n=limit)))
            except RuntimeError:  # `before` is the first answer (no parent) or unknown
                return []
            if not commits:
                return []
            max_n = 0 if lookup else self._max_answered(f"{commits[0][0]}^", not before)
            specs = [f"{sha}:{name}" for sha, _ in commits for name in ("answer.txt", "user.txt")]
            blobs = self.repo.read_blobs(specs)
            states: Dict[str, State] = {}
            items: List[Dict[str, Any]] = []
            originals: Dict[int, Dict[str, Any]] = {}
            recorded: Set[int] = set()
            for sha, body in commits:
                tr = _trailers(body)
                kind = tr.get("Answer", "")
                if kind not in ("interim", "final"):
                    continue
                req_field = tr.get("Request", "")
                req_ids = [r.strip() for r in req_field.split(",") if r.strip()]
                user_blob = blobs.get(f"{sha}:user.txt") or ""
                user_blob = user_blob.removesuffix("\n") if lookup else user_blob.rstrip("\n")
                for rid in sorted(req_ids, key=_req_num):
                    n = _req_num(rid)
                    if lookup:
                        if not n or n in recorded:
                            continue
                        original = originals.get(n)
                        if original is None:
                            original = originals[n] = {"type": "user", "n": n, "text": ""}
                            items.append(original)
                            if not user_blob or len(req_ids) != 1:
                                original["text"] = self._legacy_request_text(rid, tr.get("Source", ""), states)
                        if user_blob and len(req_ids) == 1:
                            original["text"] = user_blob
                            recorded.add(n)
                        continue
                    if not n or n <= max_n:
                        continue
                    max_n = n
                    text = user_blob if user_blob and len(req_ids) == 1 else \
                        self._legacy_request_text(rid, tr.get("Source", ""), states)
                    if text:
                        items.append({"type": "user", "n": n, "text": text})
                ans_blob = blobs.get(f"{sha}:answer.txt") or ""
                ans_text = ans_blob.removesuffix("\n") if lookup else ans_blob.rstrip("\n")
                items.append(_answer_item(sha, tr, ans_text))
            if states:
                _log.info("history: read %d branch state(s) for answers without user.txt", len(states))
            return items

    def conversation(self, before: int) -> str:
        """The latest turns before request `before` (user messages and final answers, oldest first) as text, read
        from git: a follow-up ("make that shorter") is worked on and answered knowing what it refers to. Interim
        answers are left out; they only say the work goes on. Cached per `answers` head."""
        with self.lock:
            key = (self.repo.rev("answers") or "", before)
            if key in self._turns:
                return self._turns[key]
            turns: List[str] = []
            cancelled_reqs = {f"req.{b.split('/')[-1]}" for b in self.repo.branches("cancelled/req/") if b.split("/")[-1].isdigit()}
            for item in filter_cancelled_context(self.history(limit=CONTEXT_COMMITS), cancelled_reqs):
                if item["type"] == "user" and item["n"] < before and f"req.{item['n']}" not in cancelled_reqs:
                    turns.append(f"User (req.{item['n']}): {_clip(item['text'])}")
                elif item["type"] == "answer" and item["kind"] == "final":
                    nums = [_req_num(r) for r in item["request"].split(",") if r.strip()]
                    if nums and max(nums) < before:
                        turns.append(f"Agent ({', '.join(f'req.{n}' for n in nums)}): {_clip(item['text'])}")
            text = "\n".join(turns[-CONTEXT_TURNS:])
            if len(self._turns) > 32:
                self._turns.clear()
            self._turns[key] = text
            _log.debug("conversation before req.%d: %d turn(s), %d chars", before, min(len(turns), CONTEXT_TURNS),
                       len(text))
            return text

    def has_older(self, sha: str) -> bool:
        """Whether the `answers` commit `sha` has older answers behind it."""
        try:
            return bool(sha) and bool(self.repo.resolve(f"{sha}^"))
        except RuntimeError:
            return False

    # --- steps --------------------------------------------------------------------
    def _should_use_worktree(self, skill: Skill) -> bool:
        return self.worktrees.usable and oauth.writes() and bool(getattr(skill, "uses_workspace", False))

    def _discard_worktree(self, task: Task) -> None:
        wt = task.worktree
        task.worktree = None
        if wt is None:
            return
        if self._wt_inflight.get(task.n, 0) > 0:
            self._discard_pending[task.n] = wt
            _log.debug("deferring worktree discard for %s while step is in flight", task.branch)
        else:
            self.worktrees.discard(wt)

    def _route(self, text: str, beside: Sequence[Task] = ()) -> Skill:
        """The skill that does `text`. Work of its own `beside` open requests goes to another skill when one owns it."""
        busy = {t.skill.name for t in beside}
        owning = [*settled.owners(self.skills, text), *(s for s in self.skills if s.fallback and s.owns(text))]
        return next((s for s in owning if not s.fallback and s.name not in busy), owning[0] if owning else self.skills[-1])

    def _begin(self, text: str, n: int, independent: bool) -> List[Answer]:
        """A request that is about no open one: a question main's confirmed values answer, a correction of finished
        work on main, else new work on its own branch."""
        main = self.repo.read_state("main")
        asked = settled.asked_values(text, self.skills, main)
        if asked:
            return [self._tell_values(asked, main, n, independent)]
        found = settled.corrections(text, self.skills, main)
        if len(found) > 1:
            return self._ask_job({"n": n, "text": text, "target": None, "jobs": [r.skill.name for r in found]})
        if found:
            if self.shares and isinstance(found[0].skill, modelled.ModelledSkill) and not (found[0].claims and taking.plainly(text, found[0].skill, main)):
                raise taking.Pass()   # more is asked than a new value
            return self._correct_main(found[0], text, n, independent)
        if self._side == "goa" and not getattr(self._now, "sure", False) and not taking.starts(text, self._route(text, self.open_tasks() if independent else ())):
            raise taking.Pass()
        if self.offline and not getattr(self._now, "waits", False):
            unread_ = whatif.unowned(self, text, n)
            if unread_ is not None:
                return unread_
        if self.offline:
            talk = opening.answer(self, text, n, self._route(text, self.open_tasks() if independent else ()))
            if talk is not None:
                return talk
        return self._start(text, n, independent)[1]

    def _tell_values(self, asked: List[Tuple[Skill, Claim]], main: State, n: int, independent: bool) -> Answer:
        """Say what main holds: nothing is computed and nothing is written but the answer."""
        many = len({s.name for s, _ in asked}) > 1
        facts: Dict[str, Any] = {"kind": "value", "values": [], "conflicts": [], "unsettled": []}
        for skill, c in asked:
            label = c.label or c.id
            if many:
                label = f"{skill.title_on('', main)} {label}"
            if c.status == CONFIRMED:
                value = skill.shown(c.id, c.value) if isinstance(skill, SpecSkill) else c.value
                facts["values"].append((label, value, i18n.ordinal(_req_num(c.from_), i18n.template_lang(self.lang))
                                        if _req_num(c.from_) else ""))
            elif c.status == CONFLICT and len(c.alternatives) > 1:
                facts["conflicts"].append((label, c.alternatives[0], c.alternatives[-1]))
            else:
                facts["unsettled"].append(label)
        _log.info("req.%d asks for values main holds: %s", n, [c.id for _, c in asked])
        return self._say("interim", facts, None, f"req.{n}", "k3" if independent else "", 1.0, source_ref="main")

    def _ask_job(self, p: Dict[str, Any]) -> List[Answer]:
        """Ask which finished work on main a correction is about: several hold the condition it names."""
        main = self.repo.read_state("main")
        titles = ", ".join(s.title_on("", main) for s in self.skills if s.name in p["jobs"])
        ko = i18n.template_lang(self.lang) == "ko"
        question = f"어느 작업을 고칠까요? {titles}" if ko else f"Which one should I correct? {titles}"
        ask = self._record_answer("interim", question, f"req.{p['n']}", "k2", 0.0, "main", self.repo.rev("main") or "",
                                  user_text=p["text"], extra={"Clarify": "main", "Jobs": json.dumps(p["jobs"])})
        self.pending = {**p, "question": ask.text}
        self._incoming = None
        return [ask]

    def _correct_main(self, found: "settled.Reading", text: str, n: int, independent: bool,
                      undo: Optional["inquiry.Correction"] = None, state: Optional[State] = None,
                      redoes: str = "") -> List[Answer]:
        """Correct inputs of work already on main: a new req/<n> takes them, invalidates only their `depends_on`
        closure, and merges back once that is computed again. `state` is main with an earlier piece of work put on it."""
        skill, req = found.skill, f"req.{n}"
        state = state if state is not None else self.repo.read_state("main")
        if undo is None and all(state.restated(c) for c in found.claims):  # nothing changes, so nothing is opened
            facts = {"kind": "correction", "changed": [], "refused": found.refused,
                     "unchanged": [(state.get(c.id).label or c.id, state.get(c.id).value) for c in found.claims]}
            return [self._say("interim", facts, None, req, "k2", 1.0, source_ref="main")]
        held = unread.guard(self, skill, state, found.claims, text, n, "main", undo) or limits.guard(self, skill, state, found.claims, text, n, "main", undo)
        if held is not None:
            return held
        base = self.repo.rev("main")
        task = Task(n, text, skill, base, independent, requests=[req], title=skill.title_on(text, state),
                    turn_missions_baseline=count_turn_mission_lines(), corrects=True)
        self.repo.branch(task.branch, "main")
        try:
            self.clock += 1
            state.put(Claim(req, REQUEST, whole(text), req, label=task.title, at=self.clock))
            claims = [Claim.from_dict({**c.to_dict(), "from": req, "at": self.clock}) for c in found.claims]
            facts = self._commit_correction(task, state, claims, text, {
                "Request": req, "Relation": "k3 independent" if independent else "k2 correction",
                "Branch": task.branch, "Base": self.repo.short(base), "Decision-Model": self._decider,
                "Corrects": ", ".join(c.id for c in claims) if undo is None else ", ".join(cid for cid, _ in undo.before),
                "Skill": skill.name, "Undoes": undo.request if undo else "", "Redoes": redoes}, undo)
        except BaseException as e:
            _log.error("req.%d: correcting main failed, closing %s: %s", n, task.branch, e)
            self._fail(task, e)
            raise
        self._step(task.branch, f"{req}: correct")
        self.tasks.append(task)
        _log.info("req.%d corrects %s on main (%s)", n, [c.id for c in claims], skill.name)
        return [self._say("interim", {**facts, "refused": found.refused}, task, req, "k2", 1.0)]

    def _hold(self, task: Task, state: State, reasons: List[str], main_head: str) -> List[Answer]:
        """Keep a request open whose work needs a value from the user. The reason is a Progress claim on its branch,
        so it is said once, across restarts too, and never reaches main."""
        reason = " ".join(reasons)
        said = state.get("progress.held")
        if said is None or said.value != reason:
            self.clock += 1
            state.put(Claim("progress.held", PROGRESS, reason, task.req, label="held", at=self.clock))
            self.repo.commit_state(task.branch, state, f"{task.req}: wait for a value", {
                "Request": task.req, "Branch": task.branch, "Base": self.repo.short(task.base)})
            self._step(task.branch, f"{task.req}: wait for a value")
            _log.info("%s waits for the user: %s", task.branch, reason)
        task.held_on = (main_head, self.repo.rev(task.branch) or "")
        if said is not None and said.value == reason:
            return []
        return [self._say("interim", {"kind": "held", "title": self._name(task), "refused": reasons}, task, task.req,
                          "", 1.0)]

    def _start(self, text: str, n: int, independent: bool, skill: Optional[Skill] = None,
               claims: Sequence[Claim] = ()) -> Tuple[Task, List[Answer]]:
        """Open req/<n> for new work. `skill` and `claims` are given for a list, which is made from the message itself."""
        waiting.stop(self, writes=True)
        made = skill is not None
        skill = skill or self._route(text, self.open_tasks() if independent else ())
        if self._side == "goa" and isinstance(skill, UnownedSkill):
            raise taking.Pass()
        base = self.repo.rev("main")
        task = Task(n, text, skill, base, independent, requests=[f"req.{n}"], title=skill.title(pasted.own_words(text)),
                    turn_missions_baseline=count_turn_mission_lines())
        self.repo.branch(task.branch, "main")
        try:
            # say "started" before any slow work (interpret, steps), so the user is never left waiting in silence
            still = [t.title for t in self.open_tasks()]
            if isinstance(skill, UnownedSkill):
                _log.info("req.%d: no offline skill owns it", n)
                self._notices.append(smalltalk.hint(text, self.skills, self.lang, self._jobs()))
            start_facts = skill.start_facts(text)
            facts: Dict[str, Any] = {
                "kind": "start",
                "title": task.title,
                "started": task.title,
                "still_working": still,
                "refused": [] if made else skill.refused(text, self.repo.read_state("main")),
                **start_facts,
            }
            if self._last_start_text:
                facts["previous_interim"] = self._last_start_text
            if self._should_use_worktree(skill) and self.worktrees.too_large() and self.worktrees.say_once("too_large"):
                self._notices.append("폴더가 커서 이전 상태를 저장하지 않습니다. 이 폴더에서 바꾼 파일은 되돌릴 수 없습니다." if i18n.template_lang(self.lang) == "ko" else
                                     "This folder is too large to keep a copy of, so changes to its files cannot be undone.")
            if isinstance(skill, SpecSkill) and not made:
                self._notices += skill.conversions(text)
            ack = self._say("interim", facts, task, task.req, "k3" if independent else "", 1.0)
            self._last_start_text = ack.text
            state = self.repo.read_state(task.branch)
            if isinstance(skill, SpecSkill):  # another piece of that work: the one main holds stays there, under ids of its own
                held = settled.jobs([skill], state)
                before = shelf.current(skill, state, self.repo) if held else 0
                kept = shelf.shelve(state, skill, before) if before else []
                if kept and settled.another(text, skill):  # a new one starts from the defaults, not from the last one
                    for cid in kept:
                        del state.claims[cid]
            # asked again: the result an earlier request left on main is not this request's answer, so it is redone
            stale = [c.id for c in state if c.id in skill.produces and c.status != INVALID]
            for cid in stale:
                state.get(cid).status = INVALID
            if stale:
                _log.info("req.%d: redoing what an earlier request left: %s", n, stale)
            self.clock += 1
            state.put(Claim(task.req, REQUEST, whole(text), task.req, label=task.title, at=self.clock,
                            source_ref=shelf.STARTS + skill.name if isinstance(skill, SpecSkill) else shelf.BESIDE if made and isinstance(skill, TripSkill) else ""))
            first = [Claim.from_dict({**c.to_dict(), "from": task.req, "at": self.clock}) for c in claims] or skill.interpret(text, task.req, state, self.clock)
            if isinstance(skill, LLMSkill):   # what main holds is corrected, with its history, and only what follows it is redone
                stale += self._reread(state, first, text, task.req)
            else:
                for c in first:
                    state.put(c)
                    if not c.depends_on:  # a value of the new work itself follows nothing
                        state.claims.pop(link_id(c.id), None)
            name = shelf.name_in(text, skill) if isinstance(skill, SpecSkill) and not hasattr(skill, "items") else ""
            if name:
                state.put(Claim(shelf.name_id(n), CONSTRAINT, name, task.req, label="작업 이름" if i18n.template_lang(self.lang) == "ko" else "work name", at=self.clock))
            if facts["refused"]:  # said with the start: the hold that follows has nothing new to say
                state.put(Claim("progress.held", PROGRESS, " ".join(skill.waiting(state)), task.req, label="held",
                                at=self.clock))
            if self.repo.rev(task.branch, fresh=True) != base:  # another goa opened this repo and took the branch for unopened
                raise RuntimeError(f"{task.branch} was closed while it was being opened")
            if self._should_use_worktree(skill):
                task.worktree = self.worktrees.create(n)
            self.repo.commit_state(task.branch, state, f"{task.req}: open ({_short(text)})", {
                "Request": task.req, "Relation": "k3 independent" if independent else "",
                "Branch": task.branch, "Base": self.repo.short(base), "Invalidates": ", ".join(stale),
                "Worktree-Branch": task.worktree.branch if task.worktree else "",
                "Worktree-Base": task.worktree.base if task.worktree else "",
                "Worktree-On": task.worktree.on or "" if task.worktree else "",
                "Skill": skill.name if made or self._side == "goa" else ""})
        except BaseException as e:  # Ctrl-C too: a branch with no open commit is never worked on, merged or cancelled
            _log.error("req.%d: start failed, closing %s: %s", n, task.branch, e)
            self._discard_worktree(task)
            self._fail(task, e)
            raise
        self._step(task.branch, f"{task.req}: open")
        self.tasks.append(task)
        return task, [ack]

    def _reread(self, state: State, claims: List[Claim], text: str, req: str) -> List[str]:
        """Put what a model read in a new request on `state`; returns what has to be done again. When the request only
        changes values there are and GOA can work out all that follows, no model is needed for the rest."""
        there = [c for c in claims if state.get(c.id) is not None]
        olds, invalid = state.correct_all(claims)
        if claims and len(there) == len(claims) and any(o is not None and state.get(o.id) is not o for o in olds) \
                and all(state.get(i).formula for i in invalid) and invalid and taking.only_corrects(text):
            state.put(Claim("progress.correction", PROGRESS, str(self.clock), req, label="correction", at=self.clock))
        return invalid

    def _choose(self, text: str, n: int) -> Optional[List[Answer]]:
        """A reply to the question a final answer asked about a conflict main still holds.

        Each conflict asked about is a neutral choice: k1 picks neither value, k2 the earlier, k3 the later.
        A pick at the relation threshold or above settles it on a new req/<n> branch; a pick below it asks
        again and changes nothing. None when the message picks nothing: it is a request of its own."""
        held = self._held("main")[1].held()
        if not held:
            return None
        questions: Dict[str, Any] = {}
        values: Dict[str, List[Any]] = {}
        for i, c in enumerate(held, 1):
            a, b = c.alternatives[0], c.alternatives[-1]
            values[f"pick{i}"] = [a, b]
            questions[f"pick{i}"] = {
                "type": "choice",
                "instructions": f"The user was asked which value to keep for '{c.label or c.id}'. "
                                "What does the new message do?",
                "criteria": {"k1": "It picks neither value: it asks for something else or keeps both open",
                             "k2": f"It picks {a}", "k3": f"It picks {b}"}}
        ans = self.decision.decide({"new": text, "values": values}, questions)
        picks: List[Tuple[Claim, Any]] = []
        unsure = False
        for i, c in enumerate(held, 1):
            a = ans[f"pick{i}"]
            if a["choice"] == "k1":
                continue
            if a["confidence"] < self.policy["relation_confidence"]:
                unsure = True
                continue
            picks.append((c, c.alternatives[0] if a["choice"] == "k2" else c.alternatives[-1]))
        _log.info("conflict pick for req.%d: %s%s", n, [(c.id, v) for c, v in picks], " (unsure)" if unsure else "")
        if picks:
            return self._settle(text, n, picks)
        if unsure:  # not sure which value was meant: main stays as it is and the question is asked again
            conflicts = [(c.label or c.id, c.alternatives[0], c.alternatives[-1]) for c in held]
            return [self._say("interim", {"kind": "choose", "conflicts": conflicts}, None, f"req.{n}", "", 0.0,
                              source_ref="main", user_text=text)]
        return None

    def _settle(self, text: str, n: int, picks: List[Tuple[Claim, Any]]) -> List[Answer]:
        """Confirm the picked values on a new req/<n> branch and invalidate only what depends on them.
        tick() redoes those claims and merges the branch, then the final answer gives the result."""
        state = self.repo.read_state("main")
        req = f"req.{n}"
        settled: List[Tuple[Claim, Any]] = []
        failed_wt: List[Tuple[str, str]] = []
        for c, v in picks:
            if c.id.startswith("worktree.conflict."):
                branch = _conflict_branch(c)
                apply = bool(c.alternatives) and v == c.alternatives[-1]
                if not branch:
                    detail = "missing conflict branch"
                    _log.warning("%s: cannot resolve %s: %s", req, c.id, detail)
                    failed_wt.append((c.label or c.id, detail))
                    continue
                try:
                    res = self.worktrees.resolve_conflict(branch, apply=apply)
                except ValueError as exc:
                    _log.warning("%s: invalid worktree conflict branch for %s: %s", req, c.id, exc)
                    failed_wt.append((c.label or c.id, str(exc)))
                    continue
                if res.status == "error":
                    _log.warning("%s: failed to resolve worktree conflict %s (%s): %s",
                                 req, c.id, branch, res.detail)
                    failed_wt.append((c.label or c.id, res.detail))
                    continue
            settled.append((c, v))
        if not settled:
            return [self._say("interim", {"kind": "resolve_failed", "errors": failed_wt}, None, req, "", 1.0,
                              source_ref="main", user_text=text)]
        picks = settled
        ids = [c.id for c, _ in picks]
        base = self.repo.rev("main")
        skill = self._redoer(text, state, ids)
        task = Task(n, text, skill, base, requests=[req], title=self._chosen_title(skill, text, picks[0][0]),
                    picked=[(c.label or c.id, v) for c, v in picks])
        self.repo.branch(task.branch, "main")
        self.clock += 1
        state.put(Claim(req, REQUEST, whole(text), req, label=task.title, at=self.clock))
        for c, v in picks:
            chosen = Claim.from_dict(c.to_dict())
            chosen.value, chosen.status, chosen.alternatives = v, CONFIRMED, []
            chosen.from_, chosen.at = req, self.clock
            state.put(chosen)
        invalid = state.invalidate(ids)
        if self._should_use_worktree(skill):
            task.worktree = self.worktrees.create(n)
        self.repo.commit_state(task.branch, state, "; ".join(f"{c.id}: choose ({_short(v)})" for c, v in picks), {
            "Request": req, "Branch": task.branch, "Base": self.repo.short(base), "Chooses": ", ".join(ids),
            "Invalidates": ", ".join(invalid), "Decision-Model": self._decider,
            "Worktree-Branch": task.worktree.branch if task.worktree else "",
            "Worktree-Base": task.worktree.base if task.worktree else ""})
        self._step(task.branch, f"{req}: choose")
        self.tasks.append(task)
        _log.info("req.%d settles %s, redoing %s with %s", n, ids, invalid, skill.name)
        facts = {"kind": "chosen", "chosen": task.picked,
                 "redoing": _uniq(state.get(i).label or i for i in invalid)}
        out = [self._say("interim", facts, task, req, "", 1.0)]
        if failed_wt:
            out.append(self._say("interim", {"kind": "resolve_failed", "errors": failed_wt}, None, req, "", 1.0,
                                 source_ref="main"))
        return out

    def _redoer(self, text: str, state: State, ids: List[str]) -> Skill:
        """The skill that redoes what a choice invalidates: the one producing those claims, else the one
        the reply routes to. A request no skill owns does no work, so nothing is said to be unhandled."""
        deps = state.dependents(ids)
        if ids and all(i.startswith("worktree.conflict.") for i in ids) and not deps:
            return Skill(self.lang)
        hit = set(ids) | set(deps)
        for s in self._every_skill():
            if hit & set(s.produces):
                return s
        skill = self._route(text)
        return Skill(self.lang) if isinstance(skill, UnownedSkill) else skill

    def _chosen_title(self, skill: Skill, text: str, claim: Claim) -> str:
        return skill.title(text) if skill.owns(text) else (claim.label or claim.id)

    def _idle_relation(self, text: str) -> Tuple[str, float]:
        """What a message sent with nothing open asks for: a stop (k4) or a progress check (k5) with its
        confidence, or ("", 0.0) when it is a new request.

        The offline heuristic screens first, so an ordinary request is acknowledged without a model call."""
        state = {"in_progress": "", "new": text}
        question = {"type": "choice", "instructions": "Nothing is in progress. What is the new message?",
                    "criteria": {k: RELATIONS[k] for k in ("k3", "k4", "k5")}}
        if LocalDecision().decide(state, {"relation": dict(question)})["relation"]["choice"] == "k3":
            return "", 0.0
        ans = self._decide(state, {"relation": question})["relation"]
        _log.info("idle relation %s (%s) confidence %.2f", ans["choice"], NAMES[ans["choice"]], ans["confidence"])
        return (ans["choice"], ans["confidence"]) if ans["choice"] != "k3" else ("", 0.0)

    def _decide(self, state: Dict[str, Any], questions: Dict[str, Any], hints: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The decision model's answers, or the offline reader's when it is down; the trailers name the one used."""
        answers, self._now.decider = decide(self.decision, state, questions, hints)
        return answers

    @property
    def _decider(self) -> str:
        return getattr(self._now, "decider", "") or self.decision.name

    def _judge(self, text: str, open_: List[Task]) -> Tuple[Optional[Task], str, float, Dict[str, List[Claim]]]:
        touches: List[str] = []
        hint = None
        probed: Dict[str, List[Claim]] = {}
        owned = settled.owners(self.skills, text)
        if owned and not {s.name for s in owned} & {t.skill.name for t in open_} and settled.sets_input(text, [(t.skill, self.repo.read_state(t.branch)) for t in open_]):
            owned = []  # "월급을 300만원으로 바꿔줘" while severance pay is worked out: a condition of it, not a payroll
        pointed = settled.refers_to_open(text)
        # the one skill whose work the message is: what another skill's words read in it is not said to that one
        sole = owned[0] if len(owned) == 1 and not pointed else None
        for i, t in enumerate(open_):
            mine = sole is None or t.skill.name == sole.name
            held = self.repo.read_state(t.branch)
            claims = t.skill.interpret(text, "probe", held, 0) if mine else []
            probed[t.branch] = claims
            if mine and not claims and t.skill.refused(text, held):  # it sets a value, one the work cannot take
                touches.append(CONSTRAINT)
                hint = hint or f"k{i + 1}"
            if claims and hint is None:
                hint = f"k{i + 1}"
            touches += [c.type for c in claims if c.type not in touches]
        state: Dict[str, Any] = {
            "in_progress": "\n".join(f"R{t.n}: {t.text} (claims: {_summary(self.repo.read_state(t.branch))})"
                                     for t in open_),
            "new": text, "touches": touches}
        questions: Dict[str, Any] = {"relation": {"type": "choice", "criteria": dict(RELATIONS),
            "instructions": "How does the new request relate to the request in progress?"}}
        hints: Dict[str, Any] = {   # what only the offline reader is told
            # what each open request is called, so "cancel the Busan trip" stops it and "cancel my hotel booking" does not
            "names": [f"{t.text} {t.title} R{t.n}" for t in open_],
            # whether the message names anything an open request's skill works on, so it is never taken for other work
            "near": any(t.skill.mentions(text) for t in open_),
            "other_work": self._other_work(text, open_, owned, pointed, bool(touches))}
        if owned:  # whose work the words say it is: evidence for the relation, whichever model judges it
            state["owned_by"] = [s.title(text) for s in owned]
            state["open_work"] = [f"R{t.n}: {t.title}" for t in open_]
        candidates = {str(t.n): [t.title, t.text] for t in open_}
        check_candidates = self._known_candidates(open_, text)
        raw_selected = target_id(text, check_candidates) if len(open_) > 1 else None
        selected = raw_selected if raw_selected in candidates else None
        if raw_selected is None and sole is not None and len(open_) > 1:
            same = [t for t in open_ if t.skill.name == sole.name]
            selected = str(same[0].n) if len(same) == 1 else None
        if raw_selected is None and selected is None and len(open_) > 1:
            takes = [t for t in open_ if probed.get(t.branch)]
            if len(takes) == 1:  # only one of them has a use for what is said ("budget 300,000 won")
                selected = str(takes[0].n)
        if len(open_) > 1:
            questions["target"] = {"type": "choice", "instructions": "Which request in progress is the new request about?",
                                   "criteria": {f"k{i + 1}": f"R{t.n}: {t.text}" for i, t in enumerate(open_)}}
            hints["target_hint"] = hint or f"k{len(open_)}"
            hints["correction_target"] = next((f"k{i}" for i, task in enumerate(open_, 1) if str(task.n) == selected), "")
        ans = self._decide(state, questions, hints)
        target = open_[-1]
        rel, conf = ans["relation"]["choice"], ans["relation"]["confidence"]
        vote = ans.get("target") or {}
        options = {f"k{i}": task for i, task in enumerate(open_, 1)}
        voted = options.get(vote.get("choice"))
        if len(open_) > 1 and rel in ("k1", "k2"):
            target = next((t for t in open_ if str(t.n) == selected), None)
            if voted is None or vote.get("confidence", 0) < self.policy["relation_confidence"]:
                target = None
        elif voted:
            target = voted
        return target, rel, conf, probed

    def _other_work(self, text: str, open_: List[Task], owned: List[Skill], pointed: bool, touches: bool) -> str:
        """"new" when the message is work of its own beside the open requests, "unsure" when more than one skill
        owns it, "" when its words do not say."""
        if pointed:
            return ""
        busy = {t.skill.name for t in open_}
        if len(owned) == 1 and not owned[0].settled:  # a lookup is asked for: "내일 회의도 챙겨야 해" may be a condition
            return ""
        if len(owned) == 1:
            return "new" if owned[0].name not in busy or settled.another(text, owned[0]) else ""
        if owned:
            return "unsure"
        if touches:
            return ""
        main = self.repo.read_state("main")
        return "new" if (settled.asked_values(text, self.skills, main)
                         or settled.corrections(text, self.skills, main)) else ""

    def _known_candidates(self, open_: List[Task], text: str) -> Dict[str, List[str]]:
        known: Dict[str, List[str]] = {str(t.n): [t.title, t.text] for t in open_}
        for t in self.tasks:
            if str(t.n) not in known:
                known[str(t.n)] = [t.title, t.text]
        main_state = self.repo.read_state("main")
        for rc in main_state.of(REQUEST):
            rn = _req_num(rc.id)
            if rn and str(rn) not in known:
                val = reading(str(rc.value or ""))
                known[str(rn)] = [rc.label or val, val]
        for cb in self.repo.branches("cancelled/req/"):
            tail = cb.rsplit("/", 1)[-1]
            if tail.isdigit() and tail not in known:
                cst = self.repo.read_state(cb)
                rc = cst.get(f"req.{tail}")
                if rc is not None:
                    val = reading(str(rc.value or ""))
                    known[tail] = [rc.label or val, val]
        if not re.search(_LEFT, text.lower()):
            open_cities = set()
            for t in open_:
                ck = _task_city_key(t.title, self.repo.read_state(t.branch))
                if ck:
                    open_cities.add(ck)
            if open_cities:
                for ck, cinfo in CITIES.items():
                    if ck not in open_cities:
                        known[f"__city_{ck}"] = list(cinfo["names"])
        return known

    def _has_single_target_conflict(self, text: str, sole: Task) -> bool:
        mentioned = set(re.findall(REQUEST_ID, text.casefold()))
        if not mentioned:
            return False
        if mentioned != {str(sole.n)}:
            return True
        known = self._known_candidates([sole], text)
        return target_id(text, known) != str(sole.n)

    def _ask_target(self, p, closed=False):
        open_ids = {str(t.n) for t in self.open_tasks()}
        open_choices = [f"R{n} {labels[0]}" for n, labels in p["candidates"].items() if n in open_ids]
        ko = i18n.template_lang(self.lang) == "ko"
        if not open_choices:
            notice_text = ("대기 중이던 후보 요청이 모두 종료되어 정정을 반영하지 않았습니다." if ko
                           else "All candidate requests have closed, so the correction was not applied.")
            self.pending = None
            self._incoming = None
            ans = self._record_answer("interim", notice_text, f"req.{p['n']}", p["rel"], p["confidence"],
                                      "main", self.repo.rev("main"), user_text=p["text"])
            return [ans]
        choices = ", ".join(open_choices)
        question = ("어느 요청에 반영할까요?" if ko else "Which request should I update?") + " " + choices
        if p["confidence"] < self.policy["relation_confidence"]:
            question = (("기존 요청을 정정하려는 건가요? 맞다면 요청 번호를 골라 주세요. " if ko else
                         "Is this a correction? If so, select the request ID. ") + choices)
        if p.get("scopes"):
            scope_set = set(p["scopes"])
            if {"일반 CSV", "관리자 CSV"} <= scope_set or {"regular CSV", "admin CSV"} <= scope_set:
                question = ("어디에서 이메일을 뺄까요? " if ko else "Remove email from which export? ") + ", ".join(p["scopes"])
            else:
                question = ("어느 범위에 반영할까요? " if ko else "Which scope should I update? ") + ", ".join(p["scopes"])
        if closed:
            question = ("선택한 요청은 종료됐습니다. " if ko else "That request has closed. ") + question
        ask = self._record_answer("interim", question, f"req.{p['n']}", p["rel"], p["confidence"],
                                  "main", self.repo.rev("main"), user_text=p["text"],
                                  extra={"Clarify": "target", "Candidates": json.dumps(p["candidates"]),
                                         "Scope-Request": p.get("scope_request", ""),
                                         "Confidence": str(p["confidence"]), "Scopes": json.dumps(p.get("scopes", [])), "Correction": p["rel"]})
        self.pending = {**p, "question": ask.text}
        self._incoming = None
        return [ask]

    def _awaits_selection(self, task):
        return bool(self.pending and str(task.n) in self.pending.get("candidates", {}))

    def _aside(self, text: str) -> Optional[List[Answer]]:
        """A message sent while a question waits that does not answer it: a progress check, or work of its own.
        It is handled as a request of its own and the question stays open. None when it is taken as the reply."""
        p, open_ = self.pending, self.open_tasks()
        if (match_scope_reply(text, p.get("scopes") or []) or settled.refers_to_open(text)
                or target_id(text, p.get("candidates") or {}, reply=True)):
            return None
        if self.offline and "candidates" not in p and "jobs" not in p and self._corrects_clearly(text):
            self._aside_of, self.pending = p["n"], None   # done now; the question stays open
            _log.info("a clear correction beside the open question of req.%d", p["n"])
            try:
                return self._read(text)
            finally:
                self._aside_of = 0
                self.pending = self.pending or p
        if self.offline:
            self._aside_of = p["n"]
            try:
                answered = self._inquire(text, self.n + 1)
            finally:
                self._aside_of = 0
            if answered is not None:
                self.n += 1
                return answered
        state = {"in_progress": "", "new": text}
        question = {"type": "choice", "instructions": "", "criteria": {k: RELATIONS[k] for k in ("k3", "k4", "k5")}}
        checks = LocalDecision().decide(state, {"relation": question})["relation"]["choice"] == "k5"
        if self.offline and settled.tangled(text, self.skills):
            self.n += 1
            self._aside_of = p["n"]
            try:
                return self._ask_apart(text, self.n)
            finally:
                self._aside_of = 0
        owned = settled.owners(self.skills, text)
        busy = {t.skill.name for t in open_} | set(p.get("jobs") or ())
        own_work = len(owned) == 1 and owned[0].name not in busy and not owned[0].owns(p["text"])
        fresh = not owned and not is_reply_word(text) and _fresh_task(text.lower(), {
            "in_progress": p["text"], "names": [f"{t.text} {t.title}" for t in open_],
            "near": any(t.skill.mentions(text) for t in open_)})
        if not (checks or own_work or fresh):
            return None
        self.n += 1
        req = f"req.{self.n}"
        self._incoming = (req, text)
        self._aside_of = p["n"]
        _log.info("submit %s beside the open question of req.%d: %s", req, p["n"], text)
        try:
            if checks:
                if not open_:
                    return [self._say("interim", {"kind": "idle", "asked": "progress"}, None, req, "k5", 1.0,
                                      source_ref="main")]
                named = _named_target(text, [f"{t.text} {t.title}" for t in open_])
                return self._apply("k5", 1.0, text, self.n, open_[-1 if named is None else named])
            if own_work:
                return self._begin(text, self.n, independent=bool(open_))
            return self._start(text, self.n, independent=bool(open_))[1]
        finally:
            self._aside_of = 0

    def _clarified_job(self, reply: str) -> List[Answer]:
        """The reply to which finished work on main a correction is about."""
        p = self.pending
        main = self.repo.read_state("main")
        among = [s for s in settled.jobs(self.skills, main) if s.name in p["jobs"]]
        picked = settled.named(reply, among, main)
        if reply.casefold() in WITHDRAW or not among or (
                not picked and LocalDecision().decide({"in_progress": "", "new": reply}, {"relation": {
                    "type": "choice", "instructions": "", "criteria": dict(RELATIONS)}})["relation"]["choice"] == "k4"):
            message = "정정을 철회했습니다." if i18n.template_lang(self.lang) == "ko" else "Correction withdrawn."
            self.pending = None
            return [self._record_answer("interim", message, f"req.{p['n']}", "", 1, "main", self.repo.rev("main"))]
        if len(picked) != 1:
            return self._ask_job({k: v for k, v in p.items() if k != "question"})
        skill = picked[0]
        found = settled.Reading(skill, skill.interpret(p["text"], "probe", main, 0), skill.refused(p["text"], main))
        self.pending = None
        return self._correct_main(found, p["text"], p["n"], independent=bool(self.open_tasks()))

    def _clarified(self, reply: str) -> List[Answer]:
        # the answer to the original request (same number, newer than the Clarify commit) is what clears it in git
        p = self.pending
        if "jobs" in p:
            return self._clarified_job(reply)
        if "candidates" in p:
            if reply.casefold() in WITHDRAW:
                message = "정정을 철회했습니다." if i18n.template_lang(self.lang) == "ko" else "Correction withdrawn."
                answer = self._record_answer("interim", message, f"req.{p['n']}", "", 1,
                                             "main", self.repo.rev("main"))
                self.pending = None
                return [answer]
            open_ids = {str(t.n) for t in self.open_tasks()}
            if not any(n in open_ids for n in p["candidates"]):
                return self._ask_target(p, closed=True)
            number = target_id(reply, p["candidates"], reply=True)
            scope = match_scope_reply(reply, p.get("scopes", []))
            if p.get("scopes"):
                number = p["scope_request"] if scope else None
            task = next((t for t in self.open_tasks() if str(t.n) == number), None)
            if task is None:
                if number and p.get("scopes"):
                    p = {**p, "scopes": [], "scope_request": ""}
                return self._ask_target(p, closed=number is not None)
            state = self.repo.read_state(task.branch)
            if not scope:
                scopes = csv_email_scopes(p["text"], state, self.lang)
                if scopes:
                    return self._ask_target({**p, "scopes": scopes, "scope_request": number})
            original = p["text"]
            cleaned = _strip_conflicting_target_city(original, task.title, state)
            interpreted = cleaned + " " + scope if scope else cleaned
            claims = task.skill.interpret(interpreted, "probe", state, 0)
            answers = self._apply(p["rel"], 1, original, p["n"], task, probed=claims)
            self.pending = None
            return answers
        target: Optional[Task] = p["target"]
        if target is None or target.status != "open":
            _log.info("clarification for req.%d: its target is closed, handling it separately", p["n"])
            self.pending = None
            try:
                return self._start(p["text"], p["n"], independent=True)[1]
            except BaseException:
                if not self.repo.rev(f"cancelled/req/{p['n']}"):
                    self.pending = p
                raise
        ans = self.decision.decide({"question": f"Apply '{p['text']}' to R{target.n} or handle separately?",
                                    "new": reply}, {"clarify": {"type": "choice",
                                    "instructions": "What did the user answer?",
                                    "criteria": {"k1": "Apply it to the request in progress",
                                                 "k2": "Handle it as a separate request"}}})
        conf = ans["clarify"]["confidence"]
        if conf < self.policy["relation_confidence"]:
            _log.info("clarification reply for req.%d unsure (confidence %.2f), asking again", p["n"], conf)
            ask = self._say("interim", {"kind": "clarify", "target": self._name(target)}, target, f"req.{p['n']}",
                            "", conf, user_text=p["text"], extra={"Clarify": target.branch})
            self.pending = {**p, "question": ask.text}
            return [ask]
        probed: Optional[List[Claim]] = None
        if ans["clarify"]["choice"] == "k1" and target.status == "open":
            probed = target.skill.interpret(p["text"], "probe", self.repo.read_state(target.branch), 0)
            touches = [c.type for c in probed]
            rel = "k2" if ASSUMPTION in touches else "k1"
        else:
            rel = "k3"
        self.pending = None
        try:
            if rel == "k3":  # the user said it is a request of its own
                return self._start(p["text"], p["n"], independent=True)[1]
            return self._apply(rel, conf, p["text"], p["n"], target, probed=probed)
        except BaseException:
            if not self.repo.rev(f"cancelled/req/{p['n']}"):
                self.pending = p
            raise

    def _apply(self, rel: str, conf: float, text: str, n: int, target: Task,
               probed: Optional[List[Claim]] = None) -> List[Answer]:
        req = f"req.{n}"
        relation = f"{rel} {NAMES[rel]} (confidence {conf:.2f})"
        if rel == "k3":
            return self._begin(text, n, independent=True)
        state = self.repo.read_state(target.branch)
        if rel == "k5":
            return [self._say("interim", {"kind": "progress", **self._status_facts(target, state)}, target, req, rel,
                              conf, user_text=text)]
        self.clock += 1
        state.put(Claim(req, REQUEST, whole(text), req, label=_short(text), at=self.clock))
        if _outcome_from_state(state).get("status") == "failed":   # taken up again
            state.claims.pop("progress.outcome", None)
        trailers = {"Request": req, "Relation": relation, "Branch": target.branch,
                    "Base": self.repo.short(target.base), "Decision-Model": self._decider}
        if rel == "k4":
            kept = [c.label or c.id for c in state if c.type in (FINDING, DECISION) and c.status == CONFIRMED]
            self.repo.commit_state(target.branch, state, f"{target.req}: cancel", trailers)
            self.repo.close(target.branch, f"cancelled/{target.branch}")
            target.status = "cancelled"
            target.outcome = "cancelled"
            target.check_blocked = None
            self._cancel_inflight(target.branch, f"{req} cancel")
            self._discard_worktree(target)
            return [self._say("interim", {"kind": "cancel", "stopped": self._name(target), "kept": _uniq(kept)},
                              target, req, rel, conf, source_ref=f"cancelled/{target.branch}")]
        if probed is not None:
            _log.debug("reusing %d probed claims for %s", len(probed), target.branch)
            claims = [Claim.from_dict({**c.to_dict(), "from": req, "at": self.clock}) for c in probed]
        else:
            claims = target.skill.interpret(text, req, state, self.clock)
        held = (unread.guard(self, target.skill, state, claims, text, n, target.branch) or limits.guard(self, target.skill, state, claims, text, n, target.branch)) if claims else None
        if held is not None:
            return held
        target.requests.append(req)
        refused = target.skill.refused(text, state)
        for c in claims:  # a value given at last for an input that had none is added, not corrected
            old = state.get(c.id)
            if old is not None and old.status == IN_PROGRESS and old.value is None:
                del state.claims[c.id]
        if claims:
            state.claims.pop("progress.held", None)
        if rel == "k2" and claims:
            return [self._say("interim", {**self._commit_correction(target, state, claims, text, trailers),
                                          "refused": refused}, target, req, rel, conf)]
        # k1 (and k2 that names no claim): add the claims, redo only what depends on them
        # a confirmed claim said again with the same value stays as it is: same `from`, nothing redone
        same = [state.get(c.id) for c in claims if state.restated(c)]
        kept = {o.id for o in same}
        added = [c for c in claims if c.id not in kept]
        for c in added:
            state.put(c)
        invalid = state.invalidate([c.id for c in added], keep=kept) if added else []
        if same:
            _log.info("supplement on %s restated with the same value, not added: %s", target.branch, sorted(kept))
        subject = "; ".join(f"{c.id}: add ({_short(c.value)})" for c in added) if added else f"{req}: note"
        # no claim read from the request: the state keeps it as noted, so the final answer can still say so
        missed = not added and not same
        if missed:
            state.get(req).noted = True
            _log.info("supplement on %s: no claim read from %s, kept as noted", target.branch, req)
        self.repo.commit_state(target.branch, state, subject, {**trailers, "Invalidates": ", ".join(invalid)})
        target.check_blocked = None
        if added:
            self._cancel_inflight(target.branch, f"{req} supplement")
        # its own words go under `noted`, and the reply only quotes them
        facts = self._supplement_facts(target, state, added, same, invalid, [_short(text)] if missed and not refused else [])
        facts["refused"] = refused
        return [self._say("interim", facts, target, req, rel, conf)]

    def _commit_correction(self, target: Task, state: State, claims: List[Claim], text: str,
                           trailers: Dict[str, str],
                           undo: Optional["inquiry.Correction"] = None) -> Dict[str, Any]:
        """Correct the claims of one request on `state`, commit it to the request's branch, and return the facts
        its interim answer is written from."""
        req = trailers["Request"]
        waiting.settle(self, state)
        # same commit and same answer whichever claim the request names first: state order, new claims by id
        pos = {c.id: i for i, c in enumerate(state)}
        claims = sorted(claims, key=lambda c: (pos.get(c.id, len(pos)), c.id))
        # one walk for the whole request: a corrected claim is never invalidated by its sibling
        held = {c.id: c.value for c in state}
        ruled = {cid for cid, rs in rules.live(state).items()}
        olds, invalid = state.correct_all(claims)
        if undo is None and not any(".rule" in c.id for c in claims):
            say, now = inquiry._Words(self.lang), rules.live(state)
            for c in claims:
                if c.id in ruled and not same_value(held.get(c.id), c.value):
                    self._notices.append(say(f"직접 말씀하신 {c.label or c.id} 값을 규칙보다 먼저 씁니다. 규칙은 이제 적용하지 않습니다.", f"The {c.label or c.id} you gave wins over the rule, which no longer applies.") if c.id not in now else
                                         say(f"{c.label or c.id} 규칙의 조건에 맞으면 규칙 값이 적용됩니다.", f"When a rule for the {c.label or c.id} applies, its value is used."))
        before = {c.id for c in state if c.status == INVALID}
        gone = [(cid, c) for cid, c in undo.before if c is None or c.value is None] if undo else []
        for cid in [i for i in state.claims if undo and "#" in i]:  # the values it left are history of git only
            if cid.split("#")[0] in dict(undo.before) and cid not in undo.past:
                del state.claims[cid]
        for cid, was in gone:  # taken back to what it was before it had a value
            state.claims.pop(cid, None)
            if was is not None:
                state.put(was.clone())
        invalid += [i for i in state.invalidate([cid for cid, _ in gone]) if i not in invalid] if gone else []
        if gone:
            dropped_own = ownformula.prune(state)
            invalid = [i for i in invalid if i not in dropped_own]
        if undo is None:
            for c, old in zip(claims, olds):
                link = state.get(link_id(c.id))
                if link is not None and link.from_ == req and not link.source_ref and link.prev:
                    label = c.label or c.id
                    self._notices.append(f"{i18n.josa(label, '은/는')} 이제 {i18n.josa(str(link.prev), '을/를')} 따라가지 않습니다." if i18n.template_lang(self.lang) == "ko"
                                         else f"The {label} no longer follows the {link.prev}.")
        links.settle(state, self.skills)
        if isinstance(target.skill, SpecSkill) and rules.live(state):
            self._notices += rules.turned(target.skill, state, held, inquiry._Words(self.lang))
        target.skill = target.skill.on(state)  # an item that came or went changes what the work is made of
        for cid in target.skill._items if undo is not None and isinstance(target.skill, lists.ListSkill) else ():
            if state.get(cid) is not None:
                state.get(cid).label = target.skill.label(cid)   # an item that has its old name again
        invalid += [c.id for c in state if c.status == INVALID and c.id not in before and c.id not in invalid]
        # a claim the state still holds as before was only said again, not corrected
        same = [old for old in olds if old is not None and state.get(old.id) is old]
        fixed = [(c, old) for c, old in zip(claims, olds) if old is not None and not same_value(old.value, c.value) and not links.beside(c.id)]
        named = getattr(target.skill, "shown", lambda _, v: v)   # an option is called what this language calls it
        changed = [(c.label or c.id, named(c.id, old.value), named(c.id, c.value)) for c, old in fixed]
        # the subject names every claim this commit changed, each with its own values
        parts = [f"{c.id}: add ({_short(c.value)})" if old is None else f"{c.id}: correct ({old.value} → {c.value})"
                 for c, old in zip(claims, olds) if old is None or not same_value(old.value, c.value)]
        parts += [f"{cid}: remove" for cid, _ in gone]
        self.repo.commit_state(target.branch, state, "; ".join(parts) or f"{req}: correct",
                               {**trailers, "Invalidates": ", ".join(invalid)})
        target.check_blocked = None
        if parts:
            self._cancel_inflight(target.branch, f"{req} correction")
        if target.skill.owns(text) and any(c.type == ASSUMPTION for c, _ in fixed):
            target.title = target.skill.title(text)
        # a condition the plan did not have yet is applied, not changed: the reply says it as a supplement does
        added = [c for c, old in zip(claims, olds) if old is None and not links.beside(c.id) and c.value is not None]
        if added and not fixed:
            _log.debug("correction on %s only adds %s", target.branch, [c.id for c in added])
            return self._supplement_facts(target, state, added, same, invalid)
        dropped = _uniq(state.get(i).label or i for i in invalid if state.get(i).type in (FINDING, DECISION))
        # what the dropped work was found for: the corrected claims it was built on, not the first one named
        built_on = set(state.bases(invalid, [c.id for c in claims if c.id not in {o.id for o in same}]))
        basis = [t for (c, _), t in zip(fixed, changed) if c.id in built_on] or changed
        _log.debug("correction on %s: %s, redo built on %s", target.branch, parts, sorted(built_on))
        facts = {"kind": "correction", "changed": changed, "basis": basis, "dropped": dropped,
                 "new": [(c.label or c.id, c.value) for c in added],
                 "unchanged": [(o.label or o.id, o.value) for o in same]}
        if trailers.get("Undoes"):
            lang = i18n.template_lang(self.lang)
            facts["undone"] = i18n.join([i18n.ordinal(_req_num(r.strip()), lang) for r in reversed(trailers["Undoes"].split(","))], lang)
        if any(c.id in ("csv.regular.email", "csv.admin.email") for c, _ in fixed):
            order = state.get("csv.sort.order")
            if order and order.status == CONFIRMED:
                facts["unchanged"].append((order.label or order.id, order.value))
        # with nothing changed or dropped, the open work is simply going on, not being redone
        facts["redoing" if changed or invalid else "working_on"] = target.skill.pending(state)
        return facts

    def _supplement_facts(self, target: Task, state: State, added: List[Claim], same: List[Claim],
                          invalid: List[str], noted: Sequence[str] = ()) -> Dict[str, Any]:
        """What the interim reply says when a request adds conditions to the open work."""
        facts = {"kind": "supplement", "decided": self._decided(state),
                 "new": [(c.label or c.id, c.value) for c in added], "noted": list(noted),
                 "unchanged": [(o.label or o.id, o.value) for o in same]}
        # only work this request invalidated is redone; the rest of the open work was not started yet
        lost = {state.get(i).label or i for i in invalid}
        pending = target.skill.pending(state)
        facts["redoing"] = [w for w in pending if w in lost]
        facts["working_on"] = [] if target.skill.waiting(state) else [w for w in pending if w not in lost]
        _log.debug("supplement on %s: redoing %s, working on %s", target.branch, facts["redoing"], facts["working_on"])
        return facts

    def _merge(self, task: Task, gen: Optional[int] = None, recheck: bool = False) -> List[Answer]:
        with self.lock, self.repo.reading():
            if gen is None:
                gen = self._gen
            if self._gen != gen or task.status != "open":
                return []
            if self._awaits_selection(task) or (self.pending and self.pending["target"] is task):
                _log.debug("holding merge of %s while clarification is pending", task.branch)
                return []
            if type(task.skill) is TripSkill:
                trips.number(self, task)
            main_head = self.repo.rev("main")
            branch_head = self.repo.rev(task.branch)
            if not recheck and task.check_blocked == (main_head, branch_head):
                _log.debug("holding merge of %s after failed check until branch changes or recheck", task.branch)
                return []
            base = self.repo.merge_base("main", task.branch)
            base_state = self.repo.read_state(base)
            main_state = self.repo.read_state("main")
            branch_state = self.repo.read_state(task.branch)
            began = branch_state.get(task.req)
            base_state, main_state, branch_state, moved = shelf.apart(
                began is not None and began.source_ref.startswith(shelf.STARTS), task.corrects, task.skill, base_state, main_state, branch_state, self.repo)
            if moved:  # the piece it corrects went to the shelf meanwhile
                task.skill = shelf.renumbered(task.skill, moved)
            threshold = self.policy["intent_change"]
            reqs = list(task.requests)
            wt_for_check = task.worktree
            check_cwd = wt_for_check.workdir if wt_for_check is not None else self._check_cwd
            target_fp = self._target_fingerprint(task, main_head or "", branch_head or "")
            token = self._start_inflight(task.branch, f"{task.branch} merge")
        skipped_checks = 0
        preview_dir: Optional[str] = None
        preview_conflict: Optional[Any] = None
        try:
            with cancel_scope(token):
                merged, conflicts = merge3(base_state, main_state, branch_state, self._intent_changed, threshold)
                stale = merged.invalidate_stale_results()
                drift = stale_after_merge(base_state, main_state, branch_state, merged)
                held_deps = set(merged.dependents(c.id for c in merged.held()))
                unresolved_stale = bool(stale and set(stale).difference(held_deps))
                drift_stale = [cid for cid in drift["all"] if cid not in held_deps]
                to_check = [] if (unresolved_stale or drift_stale) else _checks_for_merge(base_state, branch_state, merged, reqs)
                checks_disabled = (
                    self._checker is verify.run_check
                    and not (oauth.writes() and verify.checks_allowed())
                )
                check_results: List[Tuple[Claim, verify.CheckResult]] = []
                if to_check and checks_disabled:
                    skipped_checks = len(to_check)
                    _log.info(
                        "skipping %d claim check(s) on %s because checks are disabled (writes=%s, allow_checks=%s)",
                        skipped_checks, task.branch, oauth.writes(), verify.checks_allowed(),
                    )
                elif to_check:
                    run_cwd = check_cwd
                    if wt_for_check is not None:
                        preview_dir, preview_res = self.worktrees.preview_merge(wt_for_check)
                        if preview_res.status == "conflict":
                            preview_conflict = preview_res
                        elif preview_dir:
                            run_cwd = preview_dir
                    if preview_conflict is None:
                        seen_cmds: Dict[str, verify.CheckResult] = {}
                        for c in to_check:
                            cmd = c.check.strip()
                            if cmd in seen_cmds:
                                prev = seen_cmds[cmd]
                                res = verify.CheckResult(c.id, cmd, prev.ok, prev.returncode, prev.output, prev.timed_out)
                            else:
                                res = self._checker(cmd, run_cwd, verify.check_timeout(), c.id)
                                seen_cmds[cmd] = res
                            check_results.append((c, res))
        except Cancelled as e:
            with self.lock:
                if self._gen != gen or task.status != "open":
                    _log.info("interrupted merge for %s: task is now %s (%s)", task.branch, task.status, e)
                    return []
                if self.repo.rev("main") != main_head or self.repo.rev(task.branch) != branch_head:
                    _log.info("interrupted stale merge for %s: refs advanced (%s)", task.branch, e)
                    self._progressed = True
                    return []
                _log.info("interrupted merge for %s (%s)", task.branch, e)
                return []
        except Exception as e:
            with self.lock:
                if self._gen != gen or task.status != "open":
                    _log.info("discarding failed merge for %s (task is now %s): %s", task.branch, task.status, e)
                    return []
                if self.repo.rev("main") != main_head or self.repo.rev(task.branch) != branch_head:
                    _log.info("discarding failed stale merge for %s (refs advanced): %s", task.branch, e)
                    self._progressed = True
                    return []
            raise
        finally:
            if preview_dir is not None:
                self.worktrees.cleanup_preview(preview_dir, wt_for_check)
            with self.lock:
                self._finish_inflight(task.branch, token)
        pending_answers: List[Tuple[str, Dict[str, Any], str, str, float, str, str]] = []
        with self.lock, self.repo.reading():
            if self._gen != gen:
                return []
            if task.status != "open":
                _log.info("discarding merge for %s: task is now %s", task.branch, task.status)
                return []
            if self._awaits_selection(task) or (self.pending and self.pending["target"] is task):
                _log.debug("holding merge of %s while clarification is pending", task.branch)
                return []
            if self.repo.rev("main") != main_head or self.repo.rev(task.branch) != branch_head:
                _log.info("discarding stale merge for %s: refs advanced during merge", task.branch)
                self._progressed = True
                return []
            if to_check and not checks_disabled and preview_conflict is None:
                cur_fp = self._target_fingerprint(task, main_head or "", branch_head or "")
                if cur_fp != target_fp:
                    _log.info("discarding stale verification for %s: target changed %s -> %s",
                              task.branch, target_fp, cur_fp)
                    task.verification_status = "stale"
                    self._progressed = True
                    return []
            if stale and set(stale).difference(held_deps):
                return self._stop_incomplete(task, branch_state, _stale_outcome(stale), branch_head)
            if drift_stale:
                if task.synced_main_head != main_head:
                    synced_ids = _sync_drift_to_branch(branch_state, merged, drift_stale)
                    self.clock = max(self.clock, merged.clock(), branch_state.clock())
                    subject = f"{task.req}: sync main ({', '.join(synced_ids) or self.repo.short(main_head or '')})"
                    new_branch_head = self.repo.commit_state(task.branch, branch_state, subject, {
                        "Request": task.req,
                        "Branch": task.branch,
                        "Base": self.repo.short(task.base),
                        "Invalidates": ", ".join(drift_stale),
                        "Synced-Main": main_head or "",
                    })
                    task.synced_main_head = main_head or ""
                    task.check_blocked = None
                    self._step(task.branch, subject)
                    self._progressed = True
                    _log.info("synced main drift (%s) into %s@%s; invalidated %s",
                              synced_ids, task.branch, self.repo.short(new_branch_head), drift_stale)
                    return []
                return self._stop_incomplete(task, branch_state, _stale_outcome(drift_stale), branch_head)
            failed = [(c, r) for c, r in check_results if not r.ok]
            if failed:
                payload = [{"id": c.id, "command": r.command, "returncode": r.returncode,
                            "timed_out": r.timed_out, "output": r.output} for c, r in failed]
                passed = len(check_results) - len(failed)
                failed_ids = ", ".join(c.id for c, _ in failed)
                trailer = f"{passed}/{len(check_results)} passed ({failed_ids} failed)"
                self.clock += 1
                branch_state.put(Claim("progress.checks", PROGRESS, json.dumps(payload, ensure_ascii=False),
                                       task.req, label="checks", at=self.clock))
                subject = f"{task.req}: check failed ({failed_ids})"
                new_branch_head = self.repo.commit_state(task.branch, branch_state, subject, {
                    "Request": task.req, "Branch": task.branch, "Base": self.repo.short(task.base),
                    "Checks": trailer})
                task.check_blocked = (main_head, new_branch_head)
                task.verification_status = "failed"
                task.outcome = "paused_checks"
                self._step(task.branch, subject)
                _log.warning("holding merge of %s into main: %s", task.branch, trailer)
                facts = {
                    "kind": "check_failed",
                    "branch": task.branch,
                    "title": self._name(task),
                    "paused": True,
                    "failed": [(c.label or c.id, r.command, r.returncode, _short(r.output, 160)) for c, r in failed],
                }
                pending_answers.append(("interim", facts, task.req, "", 1.0, task.branch, new_branch_head))
            else:
                task.check_blocked = None
                held_files = False
                if task.worktree is not None:
                    wt = task.worktree
                    task.worktree = None
                    res = self.worktrees.merge(wt, title=task.title, look=filework.wants_look(
                        str(branch_state.get(r).value) for r in task.requests if branch_state.get(r) is not None))
                    task.code_applied = res.status
                    held_files = filework.record(self, task, merged, main_state, res)
                if check_results:
                    for c, _ in check_results:
                        mc = merged.get(c.id)
                        if mc is not None:
                            mc.verified_at = target_fp
                            if not mc.evidence:
                                mc.evidence = "verified"
                    task.verified_target = target_fp
                    task.verification_status = "passed"
                    checks_trailer = f"{len(check_results)}/{len(check_results)} passed"
                elif skipped_checks:
                    task.verification_status = "unverified_disabled"
                    checks_trailer = f"0/{skipped_checks} skipped (disabled)"
                else:
                    task.verification_status = "not_required"
                    checks_trailer = ""
                for c in merged:
                    before = (c.value, c.prev, list(c.alternatives))
                    redact_claim_secrets(c)
                    if (c.value, c.prev, c.alternatives) != before:
                        _log.warning("redacted secret material from claim %s before committing to main", c.id)
                sha = self.repo.merge_commit(task.branch, merged, f"Merge {task.branch}: {task.title}", {
                    "Request": ", ".join(task.requests), "Branch": task.branch, "Base": self.repo.short(base),
                    "Checks": checks_trailer,
                    "Verification": task.verification_status,
                    "Code-Applied": task.code_applied if task.code_applied != "none" else "",
                    "Conflicts": f"{len(conflicts)} ({sum(1 for c in conflicts if not c.resolved)} unresolved)" if conflicts else "",
                    "Decision-Model": self._decider if conflicts else ""})
                task.status = "merged"
                task.conversation_merged = True
                self.checkpoints.clear(task.n)
                unresolved_conflicts = sum(1 for c in conflicts if not c.resolved) + (1 if held_files else 0)
                task.outcome = "conflict_held" if unresolved_conflicts else "completed"
                self._progressed = True
                if task.independent:
                    own = self._own([task], merged)
                    ans = [(c.label or c.id, c.value) for c in merged
                           if c.id in own and c.type in (FINDING, DECISION) and c.status == CONFIRMED]
                    ind_conflicts = [(c.label or c.id, c.alternatives[0], c.alternatives[-1])
                                     for c in merged.held() if c.from_ in task.requests]
                    # an independent request gets no final answer of its own: this reply says what was only noted
                    facts = {"kind": "independent", "answer": ans, "noted": self._noted(merged, set(task.requests)),
                             "still_working": [self._name(t) for t in self.open_tasks()], "unhandled": _unhandled([task]),
                             "conflicts": ind_conflicts}
                    earlier = self.conversation(task.n)
                    if earlier:
                        facts["conversation"] = earlier
                    said_of_files = filework.note(self, merged, [task.n]) if task.code_applied != "none" else ""
                    if said_of_files:
                        facts["files"] = said_of_files
                    if isinstance(task.skill, LLMSkill):
                        self._notices += admit.told(branch_state, main_state, merged, set(task.requests), i18n.template_lang(self.lang) == "ko")
                    pending_answers.append(("interim", facts, task.req, "k3", 1.0, "main", sha))
                if not self.open_tasks():
                    roots = [t for t in self.tasks if t.status == "merged" and not t.independent and not t.finalized]
                    if roots:
                        facts, req_field = self._final_facts(roots, merged)
                        pending_answers.append(("final", facts, req_field, "", 1.0, "main", sha))
            if pending_answers:
                self._answering += 1
                ans_token = self._start_inflight("__answer__", "merge answer")
            else:
                ans_token = None
        out: List[Answer] = []
        if not pending_answers:
            return out
        try:
            for kind, facts, req, rel, conf, source_ref, ans_sha in pending_answers:
                if self.shares and isinstance(task.skill, SpecSkill):
                    facts = {**facts, "template": True}
                with cancel_scope(ans_token):
                    text = self.responder.write({**facts, "answer_type": kind})
                files = str(facts.get("files") or "")
                if files and files not in text:
                    text = f"{text.strip()} {files}".strip()
                with self.lock:
                    if self._gen != gen:
                        return out
                    out.append(self._record_answer(kind, text, req, rel, conf, source_ref, ans_sha))
            return out
        except Cancelled as e:
            _log.info("interrupted merge answer (%s)", e)
            return out
        finally:
            with self.lock:
                if ans_token is not None:
                    self._finish_inflight("__answer__", ans_token)
                self._answering -= 1

    def _target_fingerprint(self, task: Task, main_head: str, branch_head: str) -> str:
        """Fingerprint combining conversation refs and target workspace/worktree tree state."""
        wt_fp = self.worktrees.tree_fingerprint(task.worktree) if self.worktrees.available else ""
        return f"{main_head[:12]}:{branch_head[:12]}:{wt_fp}"

    def _check_completion_gate(self, task: Task, state: State) -> Optional[Dict[str, Any]]:
        """Return an incomplete outcome dict if `task` must not be reported as completed, else None."""
        outcome = _outcome_from_state(state)
        status = outcome.get("status", "")
        if status in ("stalled", "budget_exhausted", "failed", "cancelled"):
            return outcome
        if isinstance(task.skill, UnownedSkill):
            return None
        issues = state.unresolved_issues()
        if issues["invalid"] and state.held():
            # Unrelated requests may finish while a previous merge awaits a choice.
            base = self.repo.read_state(task.base)
            deferred = set(base.dependents(c.id for c in base.held()))
            issues["invalid"] = [cid for cid in issues["invalid"]
                                 if cid not in deferred or not state.get(cid).same(base.get(cid))]
        pending_items = task.skill.pending(state)
        if issues["invalid"] or issues["in_progress"] or pending_items:
            reasons: List[str] = []
            if pending_items:
                reasons.append(f"remaining work: {', '.join(pending_items[:4])}")
            if issues["invalid"]:
                reasons.append(f"invalid claims: {', '.join(issues['invalid'][:4])}")
            if issues["in_progress"]:
                reasons.append(f"in-progress claims: {', '.join(issues['in_progress'][:4])}")
            return {
                "status": "stalled",
                "reason": "; ".join(reasons),
                "remaining": pending_items or issues["invalid"] or issues["in_progress"],
            }
        return None

    def _stop_incomplete(self, task: Task, state: State, outcome_info: Dict[str, Any], sha: str) -> List[Answer]:
        """Stop an incomplete task without merging into main, preserving its branch and reporting exact outcome."""
        status = str(outcome_info.get("status") or "stalled")
        reason = str(outcome_info.get("reason") or "")
        remaining = list(outcome_info.get("remaining") or task.skill.pending(state))
        task.status = status
        task.outcome = status
        task.failure_reason = reason
        _log.warning("stopping %s without merging into main: status=%s reason=%s remaining=%s",
                     task.branch, status, reason, remaining)
        facts = {
            "kind": "stopped_incomplete",
            "title": self._name(task),
            "outcome": status,
            "reason": reason,
            "remaining": remaining,
            "template": status == "failed",
        }
        ans = self._say("interim", facts, task, task.req, "", 1.0, source_ref=task.branch, sha=sha)
        return [ans]

    def _final_facts(self, roots: List[Task], merged: State) -> Tuple[Dict[str, Any], str]:
        reqs = {r for t in roots for r in t.requests}
        first = {t.req for t in roots}
        fixing = {t.req for t in roots if t.corrects}  # what these changed on main is said, though they come first
        base = self.repo.read_state(roots[0].base)
        own = self._own(roots, merged)
        # a correction of finished work is answered with that whole work, the results it left alone included
        own |= {c.id for t in roots if t.corrects for c in merged if c.id in t.skill.produces}
        involved = own | {c.id for t in roots for c in self.repo.read_state(t.branch) if c.from_ in t.requests}
        # a decision left in conflict shows both values; only the conflicts the others are built on are asked
        mixed = any(t.skill.name != ownformula.NAME for t in roots)  # "이익" beside the results of a quote needs its name
        far = {c.id: f"{s.kind_title} {c.label}" for t in roots if isinstance(t.skill, SpecSkill) for s in links.followers(t.skill, merged)
               for c in merged if c.id in s.work and all(c.id not in r.skill.produces for r in roots)}   # other work that leans on it goes by its name
        plan = [(c.label or c.id, (f"{far.get(c.id, c.label)} {i18n.number(c.value)}" if (c.id in far or mixed and c.id.startswith("own.")) and type(c.value) in (int, float)
                                   else c.value) if c.status != CONFLICT else " / ".join(str(shown(v)) for v in c.alternatives))
                for c in merged if c.type == DECISION and (c.id in own and c.status == CONFIRMED
                                                           or c.id in involved and c.status == CONFLICT)]
        if far:   # what the request is about comes first
            at = [c.id in far for c in merged if c.type == DECISION and (c.id in own and c.status == CONFIRMED or c.id in involved and c.status == CONFLICT)]
            plan = [p for p, x in zip(plan, at) if not x] + [p for p, x in zip(plan, at) if x]
        lookup = not plan  # a lookup ends in findings, not decisions ("what time is the meeting?")
        if lookup:
            plan = [(c.label or c.id, c.value) for c in merged
                    if c.id in own and c.type == FINDING and c.status == CONFIRMED]
        if all(t.skill.name == ownformula.NAME for t in roots):  # results of the user's own formulas go by their names
            plan = [("", ", ".join(f"{label} {i18n.number(v) if type(v) in (int, float) else v}" for label, v in plan))] if plan else []
        prov = []
        for c in merged:
            if c.id.startswith("worktree.files."):  # said as `files`
                continue
            if _readable_alias(c.id):  # a second id added on read, the same claim as the one that is stored
                continue
            if c.id.startswith("own.") and not c.corrects:  # a formula is said back when it is made
                continue
            if links.beside(c.id) or links.computed(merged, c):  # a link is said when it is made, and what follows it was not said
                continue
            if c.status != INVALID and c.from_ in reqs and (
                    c.from_ not in first or c.from_ in fixing and c.type in (CONSTRAINT, ASSUMPTION)) and c.type in (CONSTRAINT, ASSUMPTION, DECISION, FINDING) \
                    and not c.same(base.get(c.id)):
                nth = i18n.ordinal(int(c.from_.split(".")[1]), i18n.template_lang(self.lang))
                prov.append((c.label or c.id, next((s.shown(c.id, c.value) for s in (t.skill for t in roots) if c.id in getattr(s, "_items", ())), c.value) if self.shares else next((s.shown(c.id, c.value) for s in self.skills if c.id in getattr(s, "_items", ())), c.value), nth, "changed" if c.corrects else "added"))
        conflicts = [(c.label or c.id, c.alternatives[0], c.alternatives[-1])
                     for c in merged.held() if c.id in involved or c.id.startswith("worktree.conflict.")]
        noted = self._noted(merged, reqs)
        by_default = [(c.label or c.id, t.skill.shown(c.id, c.value)) for t in roots if isinstance(t.skill, SpecSkill)
                      for c in merged if c.source_ref == DEFAULT and c.from_ in t.requests and t.skill.names(c.id)]
        facts = {"kind": "final", "defaults": by_default, "chosen": [p for t in roots for p in t.picked], "plan": plan, "lookup": lookup, "provenance": prov, "conflicts": conflicts,
                 "noted": noted, "is_plan": any(t.skill.name == "trip" for t in roots),
                 "requests": [t.text for t in roots], "unhandled": _unhandled(roots)}
        created_lists: List[List[Dict[str, Any]]] = [list(t.created_missions) for t in roots]
        cm_claim = merged.get("progress.created_missions")
        if cm_claim is not None:
            try:
                parsed_cm = json.loads(cm_claim.value)
                if isinstance(parsed_cm, list):
                    created_lists.append(parsed_cm)
            except (TypeError, ValueError):
                pass
        baseline = min((t.turn_missions_baseline for t in roots), default=0)
        created_lists.append(read_turn_missions(start_line=baseline))
        created_missions = _merge_created_missions(*created_lists)
        if created_missions:
            facts["created_missions"] = created_missions
        prev_interims = _uniq(text for t in roots for text in t.interims if text.strip())
        if prev_interims:
            facts["previous_interims"] = prev_interims
        earlier = self.conversation(min(t.n for t in roots))
        if earlier:
            facts["conversation"] = earlier
        said_of_files = filework.note(self, merged, [t.n for t in roots]) if any(isinstance(t.skill, LLMSkill) for t in roots) else ""
        if said_of_files:
            facts["files"] = said_of_files
        for t in roots:
            t.finalized = True
            self._notices += limits.broken(self, merged, t.skill, reqs) + limits.reached(self, merged, reqs) + truth.sample(self, [t], base, merged)
            if isinstance(t.skill, LLMSkill):
                self._notices += admit.told(self.repo.read_state(t.branch), base, merged, reqs, i18n.template_lang(self.lang) == "ko")
            if isinstance(t.skill, SpecSkill):
                self._notices += rules.ended(t.skill, base, merged, inquiry._Words(self.lang))
        return facts, ", ".join(sorted(reqs, key=_req_num))

    def _final(self, roots: List[Task], merged: State, sha: str) -> Answer:
        facts, req_field = self._final_facts(roots, merged)
        return self._say("final", facts, roots[0], req_field, "", 1.0, source_ref="main", sha=sha)

    # --- helpers ------------------------------------------------------------------
    def _own(self, tasks: List[Task], merged: State) -> set:
        """Ids of the claims on main that answer these tasks: the ones their requests made, and the ones their
        branches confirmed with the value main already held from another request that reached it too."""
        own = {c.id for c in merged if any(c.from_ in t.requests for t in tasks) and not c.id.startswith("worktree.files.")}
        agreed = set()
        for t in tasks:
            for c in self.repo.read_state(t.branch):
                m = merged.get(c.id)
                if c.id not in own and c.from_ in t.requests and c.status == CONFIRMED \
                        and m is not None and same_value(m.value, c.value):
                    agreed.add(c.id)
        if agreed:
            _log.info("answer for %s: main holds the same value from another request: %s",
                      ", ".join(t.req for t in tasks), sorted(agreed))
        return own | agreed

    def _noted(self, state: State, reqs: set) -> List[str]:
        """Requests the state holds as noted were never applied: the answer quotes them and says so."""
        noted = [_short(c.value) for c in state if c.type == REQUEST and c.id in reqs and c.noted]
        if noted:
            _log.info("answer for %s: noted but not applied: %s", ", ".join(sorted(reqs)), noted)
        return noted

    def _decided(self, state: State) -> List[Tuple[str, Any]]:
        return [(c.label or c.id, c.value) for c in state if c.type == DECISION and c.status == CONFIRMED]

    def _status_facts(self, task: Task, state: State) -> Dict[str, Any]:
        waits = task.skill.waiting(state)
        in_prog = [c.label or c.id for c in state if c.status == IN_PROGRESS and c.type not in (REQUEST, PROGRESS) and not c.id.startswith("worktree.")]
        return {"decided": self._decided(state),
                "found": [(c.label or c.id, c.value) for c in state if c.type == FINDING and c.status == CONFIRMED],
                "working_on": [] if waits else _uniq([*in_prog, *task.skill.pending(state)]), "refused": waits,
                "unhandled": _unhandled([task])}

    def _name(self, task: Task) -> str:
        """A task's title as a sentence names it; a request no skill owns is titled with its words, so quoted."""
        if not isinstance(task.skill, UnownedSkill):
            return task.title
        return f"‘{task.title}’ 요청" if i18n.template_lang(self.lang) == "ko" else f"“{task.title}”"

    def _intent_changed(self, earlier: Claim, later: Claim) -> float:
        return self._decide({"earlier": f"{earlier.from_}: {earlier.id} = {earlier.value}",
                             "later": f"{later.from_}: {later.id} = {later.value}"},
                            {"q": {"type": "noul", "instructions": "Does the later request change the intent of the earlier one?"}})["q"]["noul"]

    def _say(self, kind: str, facts: Dict[str, Any], task: Optional[Task], req: str, rel: str, conf: float,
             source_ref: str = "", sha: str = "", user_text: str = "",
             extra: Optional[Dict[str, str]] = None) -> Answer:
        ref = source_ref or task.branch
        sha = sha or self.repo.rev(ref) or ""
        if self._incoming and self._incoming[0] == req:
            user_text = user_text or self._incoming[1]
            self._incoming = None
        facts = {**facts, "answer_type": kind}
        ours = self.offline or task is not None and isinstance(task.skill, SpecSkill)
        if ours:   # GOA worked it out: its own words, no model
            facts["template"] = True
        text = self.responder.write(facts)
        if kind == "interim" and task is not None:
            stripped = text.strip()
            task.last_interim = stripped
            if stripped and _norm_text(stripped) not in {_norm_text(t) for t in task.interims}:
                task.interims.append(stripped)
        brief = self.responder.brief(facts) if kind == "interim" and ours else ""
        return self._record_answer(kind, text, req, rel, conf, ref, sha, user_text=user_text, extra=extra, brief=brief)

    def _sync_created_missions(self, task: Task, state: State, new_claims: Sequence[Claim] = ()) -> List[Dict[str, Any]]:
        """Sync missions created during `task` from the turn log, state progress claim, and newly committed claims."""
        from_state: List[Dict[str, Any]] = []
        cm = state.get("progress.created_missions")
        if cm is not None:
            try:
                parsed = json.loads(cm.value)
                if isinstance(parsed, list):
                    from_state = parsed
            except (TypeError, ValueError):
                pass
        merged_cm = _merge_created_missions(
            task.created_missions,
            from_state,
            read_turn_missions(start_line=task.turn_missions_baseline),
            extract_created_missions_from_claims(list(new_claims)),
        )
        task.created_missions = merged_cm
        return merged_cm

    def _record_answer(self, kind: str, text: str, req: str, rel: str, conf: float,
                       ref: str, sha: str, user_text: str = "",
                       extra: Optional[Dict[str, str]] = None, quick: bool = False, brief: str = "") -> Answer:
        waiting.stop(self)
        source = f"{ref}@{self.repo.short(sha)}"
        if extra and extra.get("Inquiry") and ("Worth" not in extra or extra.get("Of")) and any(t.skill.settled for t in self.open_tasks()):
            text = inquiry.so_far(text, self._jobs(), ref, self.lang)
        if self._notices:
            brief = " ".join([brief, *self._notices]) if brief else ""
            text, self._notices = " ".join([text, *self._notices]), []
        if self._aside_of:
            extra = {**(extra or {}), "Aside": f"req.{self._aside_of}"}
        offered = offers.take(sha, self.repo.rev) if extra and extra.get("Inquiry") else ""
        if (offered or extra and extra.get("Inquiry") == "what-if" and whatif.CLOSED not in extra) and not getattr(self._now, "weighed", False):   # the one gate behind every what-if
            refused = whatif.refused(self, user_text)
            if refused:
                text, offered, extra = refused, "", {**(extra or {}), whatif.CLOSED: "yes"}
        if offered:   # what it worked out and stored nowhere, for a later "그걸로 하자"
            extra = {**(extra or {}), "Offers": offered}
        if getattr(self._now, "asks", "") and extra and extra.get("Inquiry"):   # a follow-up, written out for the next one
            extra = {"Asks": self._now.asks, **extra}
        commit = self.repo.record_answer(kind, text, source, {
            "Request": req, "Relation": f"{rel} {NAMES[rel]} ({conf:.2f})" if rel else "", **(extra or {})},
            user_text=whole(user_text))
        ans = Answer(kind, text, req, rel, source, commit, quick, brief)
        self.answers.append(ans)
        _log.info("answer %s from %s: %s", kind, source, text)
        if self.on_answer:
            self.on_answer(ans)
        return ans

    def _step(self, branch: str, subject: str) -> None:
        _log.debug("step %s %s", branch, subject)
        if self.on_step:
            self.on_step(branch, subject)

    def _progress(self, branch: str, text: str) -> None:
        _log.debug("progress %s %s", branch or "-", text)
        if self.on_progress:
            self.on_progress(branch, text)

    def _read_policy(self) -> str:
        if self.repo.policy:
            return self.repo.policy
        try:
            return self.repo.show("main", "policy.yaml")
        except RuntimeError:
            return DEFAULT_POLICY

    def _restore(self, merged: Set[str]) -> None:
        """Rebuild in-progress tasks from unmerged `req/*` branches so work resumes after restart."""
        req_branches: List[Tuple[int, str]] = []
        for b in self.repo.branches("req/"):
            parts = b.split("/")
            if len(parts) == 2 and parts[1].isdigit():
                req_branches.append((int(parts[1]), b))
        req_branches.sort()
        open_branches: List[Tuple[int, str]] = []
        merged_branches: List[Tuple[int, str]] = []
        for n, branch in req_branches:
            if branch in merged:
                merged_branches.append((n, branch))
            else:
                open_branches.append((n, branch))
        # every commit made on req/<n> names it (Branch trailer): one that still points at a commit of main was made
        # by a start that stopped before its open commit, so it is never worked on, merged or cancelled
        self._unopened = [(n, b) for n, b in merged_branches if _trailers(self.repo.message(b)).get("Branch") != b]
        if self._unopened:
            _log.info("found %d request branch(es) never opened: %s", len(self._unopened),
                      [b for _, b in self._unopened])
            merged_branches = [nb for nb in merged_branches if nb not in self._unopened]
        if not open_branches:
            return
        finalized = self._finalized_requests()
        merged_from = {p2: p1 for _, p1, p2 in self.repo.merges("main")}  # an older merge of the same head wins
        for n, branch in merged_branches:
            if f"req.{n}" in finalized:
                continue
            sha = self.repo.rev(branch)
            if not sha or sha not in merged_from:
                continue
            base = self.repo.merge_base(merged_from[sha], sha)
            if not base:
                continue
            task = self._restore_task(n, branch, base, status="merged")
            if task and not task.independent:
                self.tasks.append(task)
        for n, branch in open_branches:
            task = self._restore_task(n, branch, self.repo.merge_base("main", branch), status="open")
            if task:
                self.tasks.append(task)
        self.tasks.sort(key=lambda t: t.n)
        open_ = self.open_tasks()
        if open_:
            _log.info("restored %d open task(s): %s", len(open_), [t.branch for t in open_])

    def _why(self, e: BaseException) -> str:
        return " ".join(excuse.why(e, self.llm, self.lang).split())

    def _tell_failed(self, e: BaseException, req: str = "") -> List[Answer]:
        """Say once that something failed, in the user's words; the work stays where it was."""
        if getattr(e, "told", False) or not isinstance(e, Exception):
            return []
        e.told = True  # type: ignore[attr-defined]
        self._notices = []
        said = self._why(e)
        ko = i18n.template_lang(self.lang) == "ko"
        text = f"작업을 이어가지 못했습니다. {said}. 지금까지 한 것은 그대로 있으니 다시 보내 주시면 이어서 합니다." if ko else \
            f"The work failed and stopped here. {said}. Nothing that was done is lost: send it again to carry on."
        try:
            return [self._record_answer("interim", text, req or f"req.{self.n}", "", 1.0, "main", self.repo.rev("main") or "",
                                        user_text=self._incoming[1] if self._incoming else "",
                                        extra={"Failed": http.masked(_short(" ".join(str(e).split()), 200)) or type(e).__name__})]
        except (OSError, RuntimeError) as again:
            _log.error("could not say that it failed: %s", again)
            return []
        finally:
            self._incoming = None

    def _fail(self, task: Task, e: BaseException) -> None:
        """A start that failed after req/<n> was made: close it and say it could not start."""
        try:
            self._close_unstarted(task.n, task.text, task.title, task.independent,
                                  http.masked(" ".join(str(e).split())) or type(e).__name__, shown=self._why(e))
            e.told = True  # type: ignore[attr-defined]
        except Exception as e:  # the original error is what the caller reports; the next start closes what is left
            _log.error("req.%d: could not close %s after its start failed: %s", task.n, task.branch, e)

    def _close_unopened(self, answered: List[Tuple[str, str]]) -> None:
        """Close the req/<n> branches a start left without its open commit (the process stopped first) the way a
        failed start closes them. Their answer is said only when "started" was: its user.txt holds the request."""
        for n, branch in self._unopened:
            req = f"req.{n}"
            said = [(sha, body) for sha, body in answered
                    if req in (r.strip() for r in _trailers(body).get("Request", "").split(","))]
            text = ""
            if said:  # newest first: the oldest answer to the request keeps its words
                try:
                    text = reading(self.repo.show(said[-1][0], "user.txt").rstrip("\n"))
                except RuntimeError:
                    _log.warning("%s: its first answer has no user.txt; closed without an answer", branch)
            independent = bool(said) and _trailers(said[-1][1]).get("Relation", "").startswith("k3")
            try:
                self._close_unstarted(n, text, self._route(text).title(text) if text else "", independent,
                                      f"stopped before {branch} was opened", shown="", say=bool(text))
            except Exception as e:  # opening the conversation goes on; the next start tries again
                _log.error("could not close %s, never opened: %s", branch, e)
        self._unopened = []

    def _close_unstarted(self, n: int, text: str, title: str, independent: bool, reason: str, shown: str,
                         say: bool = True) -> None:
        """req/<n> becomes cancelled/req/<n> with one commit that names the failure; main is never touched.
        The branch is moved first, so a failure past this point leaves nothing open for the next start."""
        branch, req = f"req/{n}", f"req.{n}"
        closed = f"cancelled/{branch}"
        base = self.repo.rev(branch)
        if not base:  # another goa that opened this repo closed it already
            _log.info("%s is closed already", branch)
            return
        self.repo.close(branch, closed)
        state = self.repo.read_state(closed)
        if text:
            self.clock += 1
            state.put(Claim(req, REQUEST, whole(text), req, label=title, at=self.clock))
        reason = _short(reason, 200)
        self.repo.commit_state(closed, state, f"{req}: failed to start ({_short(reason)})", {
            "Request": req, "Relation": "k3 independent" if independent else "", "Branch": branch,
            "Base": self.repo.short(base), "Failed": reason})
        _log.info("%s closed as %s, its start failed: %s", branch, closed, reason)
        if say:
            self._say("interim", {"kind": "failed", "started": title, "reason": _short(shown.rstrip("."), 160)},
                      None, req, "k3" if independent else "", 1.0, source_ref=closed, extra={"Failed": reason})

    def _restore_task(self, n: int, branch: str, base: str, status: str = "open") -> Optional[Task]:
        commits = self.repo.log(f"{base}..refs/heads/{branch}", n=200)
        if not commits:
            return None
        base_state = self.repo.read_state(base)
        state = self.repo.read_state(branch)
        req_id = f"req.{n}"
        req_claims = sorted((c for c in state.of(REQUEST) if base_state.get(c.id) is None),
                            key=lambda c: (_req_num(c.id), c.at))
        primary = state.get(req_id) or (req_claims[0] if req_claims else None)
        if primary is not None:
            text = reading(str(primary.value))
        else:
            subject = commits[-1][1].splitlines()[0] if commits[-1][1] else ""
            text = subject.partition(": open (")[2].rstrip(")") or subject
        if status == "open" and _outcome_from_state(state).get("status") == "failed":
            status = "failed"   # it stopped for good, until the user sends it again
        requests = [c.id for c in req_claims]
        if req_id not in requests:
            requests.insert(0, req_id)
        synced_main_head = next(
            (_trailers(body).get("Synced-Main", "") for _, body in commits if _trailers(body).get("Synced-Main")),
            "",
        )
        open_trailers = _trailers(commits[-1][1])
        independent = open_trailers.get("Relation", "").startswith("k3")
        wt_branch = open_trailers.get("Worktree-Branch", "")
        wt_base = open_trailers.get("Worktree-Base", "")
        chooses = [i.strip() for i in open_trailers.get("Chooses", "").split(",") if i.strip()]
        if chooses:  # a reply that settled a conflict: what it picked is redone by the skill producing it
            picked = [state.get(i) for i in chooses if state.get(i) is not None]
            skill = self._redoer(text, state, chooses)
            wt = self.worktrees.restore(n, branch=wt_branch, base=wt_base) \
                if status == "open" and self._should_use_worktree(skill) else None
            return Task(n=n, text=text, skill=skill, base=base, status=status, requests=requests,
                        title=self._chosen_title(skill, text, picked[0]) if picked else text,
                        picked=[(c.label or c.id, c.value) for c in picked], worktree=wt,
                        synced_main_head=synced_main_head)
        fixes = open_trailers.get("Corrects", "")
        if fixes:  # a correction of work on main: its words alone do not say whose work it is
            skill = self._skill_called(open_trailers.get("Skill", "")) \
                or self._redoer(text, state, [i.strip() for i in fixes.split(",")])
            return Task(n=n, text=text, skill=skill, base=base, independent=independent, status=status,
                        requests=requests, title=skill.title_on(text, state), corrects=True,
                        synced_main_head=synced_main_head)
        skill = self._skill_called(open_trailers.get("Skill", "")) or self._route(text)
        if type(skill) is TripSkill and state.get(f"trip.city@{n}") is not None:   # it was numbered, and not merged yet
            skill = skill.numbered(n)
        title = skill.title(text)
        for _, body in reversed(commits[:-1]):
            subj = body.splitlines()[0] if body else ""
            tr = _trailers(body)
            if tr.get("Relation", "").startswith("k2") and any(
                    c.type == ASSUMPTION and f"{c.id}: correct (" in subj for c in state):
                c = state.get(tr.get("Request", ""))
                if c is not None and skill.owns(reading(str(c.value))):
                    title = skill.title(reading(str(c.value)))
        wt = self.worktrees.restore(n, branch=wt_branch, base=wt_base) \
            if status == "open" and self._should_use_worktree(skill) else None
        return Task(n=n, text=text, skill=skill, base=base, independent=independent,
                    status=status, requests=requests, title=title, worktree=wt,
                    synced_main_head=synced_main_head)

    def _skill_called(self, name: str) -> Optional[Skill]:
        """The skill a `Skill` trailer names; with a model, one GOA computes with too."""
        if not name:
            return None
        if name == modelled.NAME and self.shares:
            return modelled.skill_on(self.repo.read_state("main"), self.goa_skills, self.lang)
        return shelf.called(name, self._every_skill())

    def _finalized_requests(self) -> set:
        done = set()
        if not self.repo.rev("answers"):
            return done
        for _, body in self.repo.log("answers", n=500):
            tr = _trailers(body)
            if tr.get("Answer") == "final":
                for r in tr.get("Request", "").split(","):
                    if r.strip():
                        done.add(r.strip())
        return done

    def _answers_log(self) -> List[Tuple[str, str]]:
        """Every `answers` commit, newest first; empty when nothing was answered yet."""
        if not self.repo.rev("answers"):
            return []
        try:
            return self.repo.log("answers", n=1 << 30)
        except RuntimeError:
            return []

    def _restore_pending(self, answered: List[Tuple[str, str]]) -> Optional[Dict[str, Any]]:
        """The clarifying question still waiting for a reply: the newest answer with a Clarify trailer, unless a
        later answer went to the same request or a newer one (the reply was handled)."""
        later = 0
        # requests taken beside a waiting question are no reply to it
        said = [(sha, _trailers(body)) for sha, body in answered]
        asides = {tr["Request"] for _, tr in said if tr.get("Aside")}
        for sha, tr in said:
            nums = [_req_num(r.strip()) for r in tr.get("Request", "").split(",") if r.strip() not in asides]
            n = max(nums, default=0)
            if tr.get("Clarify") and n:
                if later >= n:
                    return None
                branch = tr["Clarify"]
                try:
                    text = reading(self.repo.show(sha, "user.txt"))
                except RuntimeError:
                    _log.warning("clarification for req.%d has no user.txt; not restored", n)
                    return None
                try:
                    question = self.repo.show(sha, "answer.txt")
                except RuntimeError:
                    _log.warning("clarification for req.%d has no answer.txt; restored without its question", n)
                    question = ""
                if branch == "target":
                    return {"text": text, "n": n, "target": None, "question": question,
                            "candidates": json.loads(tr["Candidates"]), "confidence": float(tr["Confidence"]),
                            "scope_request": tr.get("Scope-Request"), "scopes": json.loads(tr["Scopes"]),
                            "rel": tr["Correction"]}
                if branch == "percent":
                    return {"text": text, "n": n, "target": None, "question": question, "percent": tr["Percent"]}
                if branch == "main":
                    return {"text": text, "n": n, "target": None, "question": question, "jobs": json.loads(tr["Jobs"])}
                target = next((t for t in self.open_tasks() if t.branch == branch), None)
                _log.info("restored pending clarification req.%d -> %s%s", n, branch, "" if target else " (closed)")
                return {"text": text, "n": n, "target": target, "question": question}
            later = max(later, n)
        return None

    def _max_answered(self, rev: str, newest: bool = False) -> int:
        """The highest request number answered up to `rev`, from the Request trailers of its commits. `newest`: the
        next call asks for the same commit or a later one, so only the commits since this one are read then."""
        try:
            sha = self.repo.resolve(rev) if newest else ""
            known, high = self._answered_to
            if sha and known:
                if sha == known:
                    return high
                since = self.repo.log(f"{known}..{sha}", n=1 << 30)
                if since and self.repo.resolve(f"{since[-1][0]}^") == known:
                    self._answered_to = (sha, max(high, _max_req(since)))
                    return self._answered_to[1]
            high = _max_req(self.repo.log(rev, n=1 << 30))
        except RuntimeError:  # no such commit: nothing answered
            return 0
        if sha:
            self._answered_to = (sha, high)
        return high

    def _legacy_request_text(self, rid: str, source: str, states: Dict[str, State]) -> str:
        """Text of a request whose answer has no user.txt (written before every request kept one).
        Reads only the branch the answer came from: req/<m>, or cancelled/req/<m> once it was cancelled, then main."""
        ref = source.rpartition("@")[0]
        refs = [ref, f"cancelled/{ref}"] if ref.startswith("req/") else [ref] if ref else []
        for r in [*refs, "main"]:
            if r not in states:
                if not self.repo.rev(r):
                    continue
                states[r] = self.repo.read_state(r)
            c = states[r].get(rid)
            if c is not None and c.type == REQUEST and c.value is not None:
                return str(c.value)
        return ""


def _answer_item(sha: str, tr: Dict[str, str], ans_text: str) -> Dict[str, Any]:
    rel_raw = tr.get("Relation", "")
    rel_code = rel_raw.split()[0] if rel_raw else ""
    rel = rel_code if rel_code in NAMES else ""
    return {
        **({"quick": True} if tr.get("Step") == "quick" else {}),
        "type": "answer",
        "kind": tr["Answer"],
        "text": ans_text,
        "request": tr.get("Request", ""),
        "relation": rel,
        "relation_name": NAMES.get(rel, ""),
        "source": tr.get("Source", ""),
        "commit": sha,
    }


def _trailers(body: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in body.splitlines()[1:]:
        if ": " in line:
            k, _, v = line.partition(": ")
            if k and not k[0].isspace():
                out[k.strip()] = v.strip()
    return out


def _max_req(commits: List[Tuple[str, str]]) -> int:
    return max((_req_num(r.strip()) for _, body in commits for r in _trailers(body).get("Request", "").split(",")),
               default=0)


def _req_num(cid: str) -> int:
    head, _, tail = cid.rpartition(".")
    return int(tail) if head == "req" and tail.isdigit() else 0


def _policy(text: str) -> Dict[str, float]:
    out = {"relation_confidence": 0.8, "intent_change": 0.7}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        if k.strip() in out:
            try:
                out[k.strip()] = float(v)
            except ValueError:
                pass
    return out


def _unhandled(tasks: List[Task]) -> List[str]:
    """Titles of the tasks no offline skill owns: nothing was done for them."""
    return [t.title for t in tasks if isinstance(t.skill, UnownedSkill)]


CONTEXT_COMMITS = 24   # answers commits read for a follow-up's context (interim ones included)
CONTEXT_TURNS = 8      # user messages and final answers kept from them
CONTEXT_CHARS = 1200   # each one clipped to this


def _clip(text: str, n: int = CONTEXT_CHARS) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _short(v: Any, n: int = 48) -> str:
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def _norm_text(text: str) -> str:
    return " ".join((text or "").split())


def _uniq(items) -> List[str]:
    out: List[str] = []
    for i in items:
        if i not in out:
            out.append(i)
    return out


def _outcome_from_state(state: State) -> Dict[str, Any]:
    """Read the latest progress.outcome JSON payload from `state`, or {}."""
    c = state.get("progress.outcome")
    if c is None or not c.value:
        return {}
    try:
        data = json.loads(str(c.value))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _stale_outcome(ids: List[str]) -> Dict[str, Any]:
    return {"status": "stalled", "reason": "unresolved dependencies for " + ", ".join(ids),
            "remaining": ids}


def _checks_for_merge(base: State, branch: State, merged: State, reqs: Sequence[str]) -> List[Claim]:
    """Confirmed claims with a `check` command introduced or changed by this request branch."""
    req_set = set(reqs)
    out: List[Claim] = []
    for c in merged:
        if c.status != CONFIRMED or c.type in (REQUEST, PROGRESS) or not c.check.strip():
            continue
        bc = branch.get(c.id)
        if bc is None:
            continue
        if bc.from_ in req_set or not bc.same(base.get(c.id)):
            out.append(c)
    return out


def _conflict_branch(claim: Claim) -> str:
    """Extract the preserved git branch name from a `worktree.conflict.*` claim's second alternative."""
    if not claim.alternatives:
        return ""
    alt = str(claim.alternatives[-1])
    prefix = "apply branch "
    return alt[len(prefix):].strip() if alt.startswith(prefix) else ""


def _summary(state: State) -> str:
    return ", ".join(f"{c.id}={_short(c.value, 24)} [{c.status}]" for c in state
                     if c.type not in (REQUEST, PROGRESS)) or "none yet"


def _task_city_key(title: str, state: State) -> Optional[str]:
    city_claim = state.get("trip.city")
    if city_claim is not None and city_claim.value is not None:
        val = str(city_claim.value).casefold()
        for ck, cinfo in CITIES.items():
            if val in {n.casefold() for n in (*cinfo["names"], cinfo["en"], cinfo["ko"])}:
                return ck
    low_title = (title or "").casefold()
    for ck, cinfo in CITIES.items():
        if any(n in low_title for n in cinfo["names"]):
            return ck
    return None


_CITY_CHANGE_FOLLOW = r"(?:으)?로(?![가-힣])|\s*(?:말고|아니라|아니고|대신|바꿔|바꾸|변경|고쳐|고치|instead\b|rather\b)"


def _strip_conflicting_target_city(text: str, title: str, state: State) -> str:
    if re.search(_LEFT, text.lower()):
        return text
    cur_city = _task_city_key(title, state)
    if not cur_city:
        return text
    other_names = [re.escape(n) for ck, cinfo in CITIES.items() if ck != cur_city for n in cinfo["names"]]
    if not other_names:
        return text
    cities = "|".join(other_names)
    trip_noun = r"(?:\s*(?:출장\s*일정|출장|여행|trip\s*plan|trip))?"
    target_particle = r"(?:(?:'s|’s)|\s*(?:쪽|건)(?![가-힣]))?(?:(?:에서만|에서|의|은|는)(?![가-힣]))?"
    paren_pat = re.compile(
        r"((?<![\w/])(?:req[./]|r)[1-9][0-9]*)\s*(?:\(\s*(?:" + cities + r")" + trip_noun
        + r"(?!" + _CITY_CHANGE_FOLLOW + r")" + target_particle + r"\s*\)"
        + r"|（\s*(?:" + cities + r")" + trip_noun
        + r"(?!" + _CITY_CHANGE_FOLLOW + r")" + target_particle + r"\s*）)",
        re.I,
    )
    cleaned = paren_pat.sub(r"\1", text)
    if cleaned != text:
        return cleaned
    pat = re.compile(
        r"((?<![\w/])(?:req[./]|r)[1-9][0-9]*)\s+(?:" + cities + r")" + trip_noun
        + r"(?!" + _CITY_CHANGE_FOLLOW + r")" + target_particle
        + r"(?!" + _CITY_CHANGE_FOLLOW + r")(?=[,:;)\]\}.!?\-–—/·，：；（）]|\s|$)",
        re.I,
    )
    return pat.sub(
        lambda m: m.group(1) + (" " if m.end() < len(text) and text[m.end()] in "-–—/·" else ""),
        text,
    )


def _sync_drift_to_branch(branch_state: State, merged: State, drift_stale: Sequence[str]) -> List[str]:
    """Copy confirmed upstream drift claims from `merged` into `branch_state` (preserving Progress & Request)
    and mark `drift_stale` claims INVALID."""
    stale_set = set(drift_stale)
    m_targets = merged.dependency_targets()
    b_targets = branch_state.dependency_targets()

    upstream_merged: set = set()
    frontier = list(drift_stale)
    visited = set(drift_stale)
    m_seen_patterns: set = set()
    b_seen_patterns: set = set()
    while frontier:
        cur_id = frontier.pop()
        for st, tgt, seen_patterns in (
            (merged, m_targets, m_seen_patterns),
            (branch_state, b_targets, b_seen_patterns),
        ):
            cur = st.get(cur_id)
            if cur is None:
                continue
            for pat in cur.depends_on:
                if pat.endswith(".*"):
                    if pat in seen_patterns:
                        continue
                    seen_patterns.add(pat)
                for dep_id in tgt(pat):
                    if dep_id not in visited:
                        visited.add(dep_id)
                        upstream_merged.add(dep_id)
                        frontier.append(dep_id)

    synced: List[str] = []
    for dep_id in list(branch_state.claims):
        if dep_id in upstream_merged and merged.get(dep_id) is None:
            bc = branch_state.get(dep_id)
            if bc is not None and bc.type not in (REQUEST, PROGRESS) and bc.status != SUPERSEDED:
                del branch_state.claims[dep_id]
                synced.append(dep_id)

    for c in merged:
        if c.type in (REQUEST, PROGRESS) or c.status == SUPERSEDED:
            continue
        if c.id in upstream_merged and c.id not in stale_set and c.status == CONFIRMED:
            bc = branch_state.get(c.id)
            if bc is None or not c.same(bc):
                branch_state.put(Claim.from_dict(c.to_dict()))
                synced.append(c.id)

    for cid in drift_stale:
        bc = branch_state.get(cid)
        mc = merged.get(cid)
        if bc is not None and (mc is None or _same_effective_claim(bc, mc)):
            bc.status = INVALID
        elif mc is not None:
            inv = Claim.from_dict(mc.to_dict())
            inv.status = INVALID
            branch_state.put(inv)
    return synced


def preview_branch_merge(
    repo: Repo,
    branch: str = "",
    *,
    open_branches: Optional[Sequence[str]] = None,
    pending_steps: bool = False,
) -> Dict[str, Any]:
    """Pure read-only 3-way merge preview against `main` without modifying Git refs or calling paid APIs."""
    main_sha = repo.rev("main")
    if not main_sha:
        raise ValueError("missing main branch")
    want = (branch or "").strip()
    if want.startswith("-") or any(ch in want for ch in "\r\n\0"):
        raise ValueError(f"invalid branch {want!r}")
    if not want:
        if open_branches is not None:
            open_list = list(open_branches)
        else:
            req_b = [b for b in repo.branches("req/") if len(b.split("/")) == 2 and b.split("/")[1].isdigit()]
            merged_b = repo.merged_into("main", req_b)
            open_list = [b for b in sorted(req_b, key=lambda b: int(b.split("/")[1])) if b not in merged_b]
        if not open_list:
            raise ValueError("no open request branch to preview")
        norm = open_list[-1]
    elif want.isdigit():
        norm = (f"req/{want}" if repo.rev(f"req/{want}")
                else (f"cancelled/req/{want}" if repo.rev(f"cancelled/req/{want}") else f"req/{want}"))
    else:
        norm = want
    if norm in ("main", "answers"):
        raise ValueError(f"cannot preview merge of {norm!r} into main")
    head_sha = repo.rev(norm)
    if not head_sha:
        raise ValueError(f"unknown branch {want!r}")

    base_sha = repo.merge_base("main", head_sha) or ""
    base_state = repo.read_state(base_sha) if base_sha else State()
    main_state = repo.read_state(main_sha)
    branch_state = repo.read_state(head_sha)

    merged, raw_conflicts = merge3(base_state, main_state, branch_state, judge=None)
    drift = stale_after_merge(base_state, main_state, branch_state, merged)
    unresolved_stale = merged.stale_results()
    stale = list(dict.fromkeys([*unresolved_stale, *drift["all"]]))
    semantic_conflicts = detect_semantic_conflicts(merged)

    added: List[Dict[str, Any]] = []
    changed: List[Dict[str, Any]] = []
    stacked_constraints: List[Dict[str, Any]] = []
    for c in merged:
        if c.type == PROGRESS:
            continue
        old = main_state.get(c.id)
        if old is None:
            added.append({
                "id": c.id, "type": c.type, "value": c.value,
                "label": c.label, "status": c.status, "from": c.from_,
            })
        elif not same_value(old.value, c.value) or old.status != c.status or old.check != c.check:
            changed.append({
                "id": c.id, "type": c.type, "label": c.label,
                "old_value": old.value, "new_value": c.value,
                "old_status": old.status, "new_status": c.status, "from": c.from_,
            })
        bc = branch_state.get(c.id)
        if c.type == CONSTRAINT and old is not None and bc is not None and old.type == CONSTRAINT and bc.type == CONSTRAINT:
            b_old = base_state.get(c.id)
            if not old.same(b_old) and not bc.same(b_old) and not same_value(old.value, bc.value):
                stacked_constraints.append({
                    "id": c.id, "label": c.label,
                    "ours": old.value, "theirs": bc.value, "value": c.value,
                })

    conflicts = [
        {
            "id": cf.id,
            "type": cf.theirs.type,
            "ours": cf.ours.value,
            "ours_from": cf.ours.from_,
            "theirs": cf.theirs.value,
            "theirs_from": cf.theirs.from_,
            "resolved": cf.resolved,
        }
        for cf in raw_conflicts
    ]
    branch_issues = branch_state.unresolved_issues()
    ready_to_merge = (
        not norm.startswith("cancelled/")
        and not conflicts
        and not merged.held()
        and not stale
        and not semantic_conflicts
        and not branch_issues["invalid"]
        and not branch_issues["in_progress"]
        and not branch_issues["conflicts"]
        and not pending_steps
    )
    return {
        "branch": norm,
        "base": repo.short(base_sha) if base_sha else "",
        "main": repo.short(main_sha),
        "head": repo.short(head_sha),
        "added": added,
        "changed": changed,
        "stacked_constraints": stacked_constraints,
        "conflicts": conflicts,
        "stale_branch": drift["branch"],
        "stale_main": drift["main"],
        "stale": stale,
        "semantic_conflicts": semantic_conflicts,
        "ready_to_merge": ready_to_merge,
    }


def _resolve_commit(repo: Repo, ref: str) -> Optional[str]:
    sha = repo.rev(ref) or repo.resolve(ref)
    if sha:
        return sha
    try:
        return repo.git("rev-parse", "-q", "--verify", f"{repo._ref(ref)}^{{commit}}")
    except RuntimeError:
        return None


def _resolve_repo_ref(repo: Repo, raw_ref: str) -> Tuple[str, str]:
    if not isinstance(raw_ref, str) or any(ch in raw_ref for ch in "\r\n\0"):
        raise ValueError(f"invalid ref {raw_ref!r}")
    ref = raw_ref.strip()
    if not ref or ref.startswith("-"):
        raise ValueError(f"invalid ref {raw_ref!r}")
    sha = _resolve_commit(repo, ref)
    if not sha:
        raise ValueError(f"unknown ref {ref!r}")
    return ref, sha


MAX_SIMULATION_ALTERNATIVES = 100
MAX_SIMULATION_CHANGES = 100


def _simulation_snapshots(repo: Repo, ref: str, merge_into: str):
    clean_ref, sha = _resolve_repo_ref(repo, ref)
    if not isinstance(merge_into, str) or any(ch in merge_into for ch in "\r\n\0"):
        raise ValueError(f"invalid merge_into ref {merge_into!r}")
    info = {"ref": clean_ref, "sha": sha, "short": repo.short(sha)}
    if not merge_into:
        return info, repo.read_state(sha), None

    if merge_into.strip() == clean_ref:
        into_clean, into_sha = clean_ref, sha
    else:
        into_clean, into_sha = _resolve_repo_ref(repo, merge_into)
    try:
        base_sha = repo.merge_base(into_sha, sha)
    except RuntimeError:
        base_sha = ""
    # Read by immutable SHA and reuse coincident source, base and target snapshots.
    snapshots = {key: repo.read_state(key) for key in dict.fromkeys((sha, into_sha, base_sha)) if key}
    base_state = snapshots[base_sha] if base_sha else State()
    return info, snapshots[sha], (into_clean, base_state, snapshots[into_sha])


def _simulate_snapshot(info, state, merge, changes, mode):
    sim_state, report = state._simulate_with_state(changes, mode=mode)
    result = {**info, **report}
    if merge is not None:
        result["merge_preview"] = _simulation_merge_preview(sim_state, *merge)
    return result


def simulate_state(
    repo: Repo,
    changes: Iterable[Dict[str, Any]],
    *,
    ref: str = "main",
    mode: str = "correct",
    merge_into: str = "",
) -> Dict[str, Any]:
    """Pure read-only counterfactual change simulation at a ref."""
    with repo.reading():
        info, state, merge = _simulation_snapshots(repo, ref, merge_into)
        return _simulate_snapshot(info, state, merge, changes, mode)


def validate_simulation_changes(changes: Any) -> None:
    """Validate a JSON change array at the public transport boundary."""
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list")
    for item in changes:
        if not isinstance(item, dict):
            raise ValueError("each change must be an object")
        for field, expected_type in (("type", str), ("depends_on", list), ("label", str)):
            if field in item and not isinstance(item[field], expected_type):
                raise ValueError(f"invalid {field} in change object")


def simulate_batch(repo: Repo, alternatives: List[Dict[str, Any]], *, ref: str = "main",
                   mode: str = "correct", merge_into: str = "") -> Dict[str, Any]:
    """Share committed inputs while evaluating each alternative in isolation."""
    if not isinstance(alternatives, list) or not 1 <= len(alternatives) <= MAX_SIMULATION_ALTERNATIVES:
        raise ValueError(f"alternatives must be a list of 1 to {MAX_SIMULATION_ALTERNATIVES} entries")
    if not isinstance(mode, str) or mode not in ("correct", "supplement"):
        raise ValueError(f"invalid simulation mode {mode!r}; expected 'correct' or 'supplement'")

    with repo.reading():
        info, state, merge = _simulation_snapshots(repo, ref, merge_into)
        rows = []
        seen = set()
        for alternative in alternatives:
            name = alternative.get("name") if isinstance(alternative, dict) else None
            try:
                if not isinstance(name, str) or not name.strip() or any(ch in name for ch in "\r\n\0"):
                    name = None
                    raise ValueError("each alternative requires a nonblank name")
                if name in seen:
                    raise ValueError(f"duplicate alternative name {name!r}")
                seen.add(name)
                if alternative.keys() != {"name", "changes"}:
                    raise ValueError("each alternative requires exactly name and changes")
                changes = alternative["changes"]
                if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_SIMULATION_CHANGES:
                    raise ValueError(f"changes must be a list of 1 to {MAX_SIMULATION_CHANGES} entries")
                validate_simulation_changes(changes)
                result = _simulate_snapshot(info, state, merge, changes, mode)
            except RecursionError:
                rows.append({"name": name, "error": "change values are nested too deeply"})
            except ValueError as exc:
                rows.append({"name": name, "error": str(exc)})
            else:
                rows.append({"name": name, "result": result})
        return {**info, "results": rows}


def _simulation_merge_preview(sim_state: State, into_clean: str, base_state: State,
                              target_state: State) -> Dict[str, Any]:
    merged, raw_conflicts = merge3(base_state, target_state, sim_state, judge=None)
    drift = stale_after_merge(base_state, target_state, sim_state, merged)
    unresolved_stale = merged.stale_results()
    stale = list(dict.fromkeys([*unresolved_stale, *drift["all"]]))
    sem_conflicts = detect_semantic_conflicts(merged)
    stacked_constraints: List[Dict[str, Any]] = []
    for c in merged:
        if c.type == PROGRESS:
            continue
        old = target_state.get(c.id)
        bc = sim_state.get(c.id)
        if (c.type == CONSTRAINT and old is not None and bc is not None
                and old.type == CONSTRAINT and bc.type == CONSTRAINT):
            b_old = base_state.get(c.id)
            if not old.same(b_old) and not bc.same(b_old) and not same_value(old.value, bc.value):
                stacked_constraints.append({
                    "id": c.id, "label": c.label,
                    "ours": old.value, "theirs": bc.value, "value": c.value,
                })
    conflicts = [
        {
            "id": cf.id,
            "type": cf.theirs.type,
            "ours": cf.ours.value,
            "ours_from": cf.ours.from_,
            "theirs": cf.theirs.value,
            "theirs_from": cf.theirs.from_,
            "resolved": cf.resolved,
        }
        for cf in raw_conflicts
    ]
    audit = merged.audit_dependencies(include_redundant=False)
    sim_issues = sim_state.unresolved_issues()
    ready_to_merge = (
        audit["ok"]
        and not conflicts
        and not merged.held()
        and not stale
        and not sem_conflicts
        and not sim_issues["invalid"]
        and not sim_issues["in_progress"]
        and not sim_issues["conflicts"]
    )
    preview = {
        "into": into_clean,
        "conflicts": conflicts,
        "stacked_constraints": stacked_constraints,
        "stale": stale,
        "stale_branch": drift["branch"],
        "stale_main": drift["main"],
        "semantic_conflicts": sem_conflicts,
        "ready_to_merge": ready_to_merge,
    }
    if not audit["ok"]:
        preview["dependencies"] = {
            "missing": [list(pair) for pair in audit["missing"]],
            "cycles": audit["cycles"],
            "ok": False,
        }
    # Merge rules can keep values from the shared target snapshot.
    return _copy_val(preview)


def trace_lineage(
    repo: Repo,
    ref: str = "main",
    claim_id: str = "",
    history: int = 50,
) -> Dict[str, Any]:
    """Build requirement-to-verification traceability graph or scan first-parent commit lineage of `claim_id`."""
    if not isinstance(claim_id, str) or any(ch in claim_id for ch in "\r\n\0"):
        raise ValueError(f"invalid claim_id {claim_id!r}")
    if claim_id and not claim_id.strip():
        raise ValueError("claim_id must not be blank")
    cid = claim_id.strip()
    if type(history) is not int or history < 1:
        raise ValueError("history must be a positive integer")

    with repo.reading():
        clean_ref, sha = _resolve_repo_ref(repo, ref)
        state = repo.read_state(sha)
        short = repo.short(sha)
        if not cid:
            graph = codegraph.TraceabilityGraph().build(state)
            edges = [list(edge) for edge in graph["edges"]]
            verified_cnt = sum(1 for node in graph["nodes"].values() if node["verified_at"])
            unverified = state.unresolved_issues()["unverified"]
            return {
                "ref": clean_ref,
                "sha": sha,
                "short": short,
                "nodes": graph["nodes"],
                "edges": edges,
                "requests": graph["requests"],
                "summary": {
                    "requests": len(graph["requests"]),
                    "nodes": len(graph["nodes"]),
                    "edges": len(edges),
                    "verified": verified_cnt,
                    "unverified": unverified,
                },
            }

        trace = state.trace_causes(cid)
        commit_pairs = repo.first_parents(sha, history)

        timeline: List[Dict[str, Any]] = []
        for c_sha, p_sha in commit_pairs:
            cur_st = repo.read_state(c_sha)
            prev_st = repo.read_state(p_sha) if p_sha else State()
            cur_c = cur_st.get(cid)
            prev_c = prev_st.get(cid)
            if cur_c is None and prev_c is None:
                continue
            if prev_c is None and cur_c is not None:
                action = "added"
                st_val, val, frm = cur_c.status, _copy_val(cur_c.value), cur_c.from_
            elif prev_c is not None and cur_c is None:
                action = "removed"
                st_val, val, frm = prev_c.status, _copy_val(prev_c.value), prev_c.from_
            else:
                assert cur_c is not None and prev_c is not None
                if cur_c.same(prev_c):
                    continue
                action = "changed"
                st_val, val, frm = cur_c.status, _copy_val(cur_c.value), cur_c.from_
            msg = repo.message(c_sha) or ""
            subj = msg.splitlines()[0] if msg else ""
            tr = _trailers(msg)
            timeline.append({
                "sha": c_sha,
                "short": repo.short(c_sha),
                "subject": subj,
                "request": tr.get("Request", ""),
                "relation": tr.get("Relation", ""),
                "action": action,
                "status": st_val,
                "value": val,
                "from": frm,
            })
        return {
            "ref": clean_ref,
            "sha": sha,
            "short": short,
            **trace,
            "timeline": timeline,
        }
