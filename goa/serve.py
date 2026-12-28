"""`goa serve`: the agent over JSON lines on stdin/stdout, for the React terminal UI and any other front end.

In (one object per line; a line that is not JSON is taken as a message):
    {"type": "submit", "text": "..."}     a user message, any time, even while it works
    {"type": "log"}                        the conversation as a git graph
    {"type": "state", "ref": "main"}       ontology claims, branches, and policy at a ref or commit
    {"type": "status"}                     session diagnostics: provider, workspace, tools, mcp, claims, policy
    {"type": "tools"}                      active built-in tools, MCP servers, write mode, and guard state
    {"type": "branches"}                   main, open req/*, and cancelled/* branches with head subjects
    {"type": "diff", "ref": ""}            structured claim diff for a branch against base (or latest main commit)
    {"type": "preview_merge", "branch": "..."}  read-only 3-way merge preview against main (emits merge_preview)
    {"type": "impact", "claim_id": "...", "ref": "main"}  upstream causes, provenance, and downstream impact (emits impact)
    {"type": "simulate", "changes": [...], "ref": "main", "mode": "correct", "merge_into": ...}  read-only counterfactual change simulation (emits simulate)
    {"type": "simulate", "alternatives": [{"name": ..., "changes": [...]}], ...}  compare independent simulations
    {"type": "trace", "ref": "main", "claim_id": ..., "history": 50}  requirement traceability graph or claim commit lineage (emits trace)
    {"type": "audit", "refs": [...], "history": N, "redundant": false}  read-only snapshot audit (emits audit)
    {"type": "safety_audit", "ref": "main", "min_confidence": 0.7, "required_ids": [...]}  safety audit (also accepts refs or history)
    {"type": "stop", "branch": ""}         cancel latest open request, a named branch, or "all"
    {"type": "restore", "branch": "cancelled/req/1"}  reopen a cancelled request branch (emits restored + tasks)
    {"type": "recheck"}                    re-run claim verification checks on held open tasks (emits rechecked)
    {"type": "policy", "key": ..., "value": ...}  read or update policy.yaml decision thresholds (git-versioned)
    {"type": "history", "limit": N}        N older turns than the ones sent so far (`before`: an answers sha)
    {"type": "timeline", "id": ..., "limit": N, "before": N}  list requests newest first (limit and before optional)
    {"type": "search", "id": ..., "query": "..."}  same paging as timeline, with matching excerpts
    {"type": "request_detail", "id": ..., "n": N}  original message and the answers naming this request
    {"type": "tune", "model"|"effort": v}  switch the model or effort of the next LLM call and keep it for the next
                                           run (goa-settings.json); without a value it only reports them
    {"type": "theme", "mode": "auto"|"dark"|"light"|""}  read or persist the UI color theme (goa-settings.json)
    {"type": "clear"}                      start a fresh conversation (archives the old one for /resume)
    {"type": "quit"}                       stop now (end of input instead waits until the work is done)
Out:
    ready     {version, llm, model, effort, decision, lang, repo, pending}
              pending: {n, question} while a clarifying question waits for a reply (the next message
              answers it and gets no new number), also after a restart; null otherwise
    history   {items: [user|answer, ...], more}  recent turns read from git when the repo is not empty;
              older: true when it answers a history command (items may be [], more says if any remain)
    conversation_lookup  {id, rows, next_before} or {id, n, text, answers} or {id, error}
              lookup result or error; id echoes the caller's id, next_before is a request number or null
    user      {n, text}                    n is the request number (null for a reply to a question)
    answer    {kind, text, request, relation, relation_name, source, commit}
    step      {branch, subject}            after every work commit
    progress  {branch, text}               live activity streamed while a sign-in CLI runs (branch "" during submit)
    tasks     {open: [{n, title, branch}], pending}  whenever the open requests or the pending question
              change; open [] means idle, pending as in ready
    submitted {}                           the message is handled: judged and applied, or an error came first
    log       {text}
    tune      {llm, model, models, effort, efforts, ask, changed, error}  the answer to a tune command: ask is
              "model", "effort" or "", changed is the setting that took, error says why one did not
    cleared   {archived}                   the conversation was reset; archived is the folder saved for /resume (or "")
    state     {ref, sha, claims, open, cancelled, policy}
    error     {message}                    a command or a step failed and serve goes on. As the last line it means
              serve gave up: at end of input three steps failed in a row, so the work is not finished, no
              `done` follows and the exit code is 1, as when `goa ask --json` fails. A message that failed
              and was not sent again and applied before end of input ends serve the same way, once the
              rest of the work is finished. A message whose start failed after its "started" answer was
              closed first: req/<n> became cancelled/req/<n>, main is untouched and an interim answer says
              it could not start, so the same message sent again starts over as req/<n+1>
    done      {pending}                    the last line: when `goa serve` stops, at end of input and on quit alike,
              and when `goa ask --json` ends without an error; pending as in ready, so the next message is
              known to answer it without remembering the last tasks event. The exit code is 0
Logs go to stderr, so stdout stays pure JSON.
"""
from __future__ import annotations

import contextlib
import json
import sys
import threading
from typing import IO, Any, Dict, Iterator, Optional, Set

from .intake import redact, whole
from .patterns import later
from . import __version__, log, screen, theme, tuning
from .agent import NAMES, Agent, Answer, validate_simulation_changes
from .skills import workspace

excuse = later("excuse")
_log = log.get("serve")
GIVE_UP = 3   # at end of input, stop waiting after this many failed ticks in a row
RETRY_WAIT = 2.0   # seconds the worker waits after a failed tick before it tries again; a stop cuts it short
STOP_WAIT = 5.0   # seconds a stopping serve waits for the step in progress before it writes `done`
IDLE_WAIT = 0.5   # safety fallback timeout on the condition wait; normal wakeups are immediate via notify_all()
HISTORY_LIMIT = 50
HISTORY_MAX = 1000   # one history command never replays more answers than this


class Inbox:
    """Lets a user message in between two work steps. The agent's lock alone is not fair: a worker that
    ticks in a loop takes it back at once, so a message sent mid-task would wait for the whole task."""

    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.waiting = 0

    @contextlib.contextmanager
    def message(self) -> Iterator[None]:
        with self.cv:
            self.waiting += 1
        try:
            yield
        finally:
            with self.cv:
                self.waiting -= 1
                self.cv.notify_all()

    def let_in(self) -> None:
        """Called by the worker before each step: wait while a message is being handled."""
        with self.cv:
            while self.waiting:
                self.cv.wait(0.1)


class Events:
    """Thread-safe JSON-lines writer. `done` closes it, and so does the `error` of a serve that gave up
    (`last=True`), so nothing follows the last line."""

    def __init__(self, out: IO[str]):
        self.out, self.lock = out, threading.Lock()
        self.escaped = not (getattr(out, "encoding", "") or "utf-8").lower().startswith("utf")   # an output that cannot hold every letter
        self.closed = False

    def emit(self, type_: str, *, last: bool = False, **data: Any) -> None:
        line = json.dumps({"type": type_, **data}, ensure_ascii=self.escaped)
        with self.lock:
            if self.closed:  # a step that outlived quit: its commits are in git, the next start replays them
                _log.debug("dropped %s event after the last line", type_)
                return
            self.closed = last or type_ == "done"
            self.out.write(line + "\n")
            self.out.flush()

    def answer(self, a: Answer) -> None:
        self.emit("answer", kind=a.kind, text=a.text, request=a.request, relation=a.relation,
                  relation_name=NAMES.get(a.relation, ""), source=a.source, commit=a.commit)


def pending(agent: Agent) -> Optional[Dict[str, Any]]:
    """The clarifying question still waiting for a reply, so a front end can say the next message answers it."""
    p = agent.pending
    return {"n": p["n"], "question": p.get("question", "")} if p else None


def ready(ev: Events, agent: Agent) -> None:
    waiting = pending(agent)
    if waiting:
        _log.info("ready with a pending clarification for req.%d", waiting["n"])
    ev.emit("ready", version=__version__, llm=agent.llm.name, model=getattr(agent.llm, "model", ""),
            effort=getattr(agent.llm, "effort", "") or "",
            decision=agent.decision.name, lang=agent.lang, repo=agent.repo.path,
            workspace=workspace(agent.repo.path), theme=theme.configured_mode(), pending=waiting)


def next_number(agent: Agent, text: str) -> Optional[int]:
    """The request number a message will get: none for an empty line or a reply to a clarifying question."""
    return None if agent.pending or not text.strip() else agent.n + 1


class Server:
    def __init__(self, make_agent, inp: IO[str], out: IO[str], history_limit: int = HISTORY_LIMIT, verbose: bool = False):
        self.ev = Events(out)
        self.inp = inp
        self.screen = screen.Screen(self.ev.answer, verbose)
        self.agent: Agent = make_agent(self.screen, lambda b, s: self.ev.emit("step", branch=b, subject=s))
        if hasattr(self.agent, "on_progress") and self.agent.on_progress is None:
            self.agent.on_progress = lambda b, text: self.ev.emit("progress", branch=b, text=text)
        self.stop = threading.Event()
        self._state_cv = threading.Condition()
        self._work_gen = 0
        self._worker_done = False
        self.inbox = Inbox()
        self.last: Dict[str, Any] = {"open": [], "pending": None}
        self.tasks_lock = threading.Lock()
        self.errors = 0   # consecutive failed ticks
        self.unapplied: Set[str] = set()   # messages whose submit failed, until the same text is applied
        self.history_limit = history_limit
        self.oldest = ""   # the oldest answers commit sent so far; a history command pages back from it

    def history(self, limit: Optional[int] = None, before: Optional[str] = None) -> None:
        """At start (limit None): the latest turns, if any. On a history command: the page older than the last."""
        older = limit is not None
        limit = min(self.history_limit if limit is None else limit, HISTORY_MAX)
        if not hasattr(self.agent, "history") or (limit <= 0 and not older):
            return
        before = self.oldest if before is None else before
        items = self.agent.history(limit=limit, before=before) if limit > 0 else []
        if not self.screen.verbose:
            items = [i for i in items if not i.pop("quick", False)] or items
        shas = [i["commit"] for i in items if i["type"] == "answer"]
        if shas:
            self.oldest = shas[0]
        more = self.agent.has_older(self.oldest) if (self.oldest and (shas or before)) else False
        _log.info("history %s: %d items before=%s more=%s", "page" if older else "start", len(items),
                  (before or "head")[:7], more)
        if older:
            self.ev.emit("history", items=items, more=more, older=True)
        elif items:
            self.ev.emit("history", items=items, more=more)

    def tasks(self) -> None:
        with self.tasks_lock:
            open_items = []
            for t in self.agent.open_tasks():
                item: Dict[str, Any] = {"n": t.n, "title": t.title, "branch": t.branch}
                if t.check_blocked is not None:
                    item["check_blocked"] = True
                open_items.append(item)
            now = {
                "open": open_items,
                "pending": pending(self.agent),
            }
            if now != self.last:
                if now["pending"] != self.last["pending"]:
                    _log.info("pending clarification: %s", f"req.{now['pending']['n']}" if now["pending"] else "none")
                self.last = now
                self.ev.emit("tasks", **now)

    def tune(self, cmd: Dict[str, Any]) -> None:
        """`/model` and `/effort` from the UI. The LLM object is the one every skill shares, so the next call's argv
        carries the change; a step already running finishes on the old values."""
        ask = "model" if "model" in cmd else "effort" if "effort" in cmd else ""
        value = cmd.get(ask) if ask else None
        changed, error = "", ""
        if ask and value is not None and str(value).strip():
            error = tuning.change(self.agent.repo, self.agent.llm, ask, str(value))
            changed = "" if error else ask
        _log.info("tune %s=%s: %s", ask or "-", value if value is not None else "-",
                  f"refused ({error})" if error else "changed" if changed else "reported")
        self.ev.emit("tune", ask=ask, changed=changed, error=error, **tuning.describe(self.agent.llm))

    def theme_cmd(self, cmd: Dict[str, Any]) -> None:
        """`/theme [auto|dark|light]` from the UI: report or persist the chosen theme mode."""
        raw = str(cmd.get("mode") or "").strip()
        changed, error = False, ""
        if raw:
            norm = theme.normalize_mode(raw)
            if norm is None:
                error = f"unknown theme {raw!r}; pick one of {', '.join(theme.MODES)}"
            else:
                try:
                    theme.set_session_mode(norm)
                    theme.save(norm)
                    changed = True
                except OSError as e:
                    _log.warning("could not save theme %s: %s", norm, e)
                    changed = True
        info = theme.describe()
        _log.info("theme mode=%s: %s", raw or "-", f"refused ({error})" if error else "changed" if changed else "reported")
        self.ev.emit("theme", changed=changed, error=error, **info)

    def _notify(self, bump: bool = True) -> None:
        """Wake the worker and/or main wait loop after a state transition."""
        with self._state_cv:
            if bump:
                self._work_gen += 1
            self._state_cv.notify_all()

    def clear(self) -> None:
        """Reset the conversation to a fresh empty repository while keeping model, effort, and workspace."""
        with self.inbox.message(), self.agent.lock:
            archived = self.agent.clear()
            self.oldest = ""
            self.unapplied.clear()
            self.errors = 0
        _log.info("serve cleared conversation (archived=%s)", archived or "none")
        self.ev.emit("cleared", archived=archived)
        self.tasks()
        self._notify()

    def work(self) -> None:
        try:
            while not self.stop.is_set():
                self.inbox.let_in()
                if self.stop.is_set():
                    break
                with self._state_cv:
                    gen = self._work_gen
                held = getattr(self.agent, "held_on_checks", lambda: False)
                if self.agent.busy() and not held():
                    try:
                        self.agent.tick()
                        self.errors = 0
                    except Exception as e:  # a provider error must not kill the loop
                        self.errors += 1
                        _log.error("tick failed (%d in a row): %s", self.errors, e)
                        self.ev.emit("error", message=excuse.why(e, getattr(self.agent, "llm", None), getattr(self.agent, "lang", "")))
                        self._notify(bump=False)
                        self.stop.wait(RETRY_WAIT)
                        continue
                    self.tasks()
                    progressed = getattr(self.agent, "_progressed", True)
                    with self._state_cv:
                        self._state_cv.notify_all()
                        if not progressed and not self.stop.is_set() and self._work_gen == gen:
                            self._state_cv.wait(IDLE_WAIT)
                else:
                    with self._state_cv:
                        self._state_cv.notify_all()
                        if not self.stop.is_set() and self._work_gen == gen:
                            self._state_cv.wait(IDLE_WAIT)
        finally:
            with self._state_cv:
                self._worker_done = True
                self._state_cv.notify_all()

    def handle(self, line: str) -> bool:
        """One input line; False means quit."""
        line = line.strip()
        if not line:
            return True
        try:
            cmd = json.loads(line) if line.startswith("{") else {"type": "submit", "text": line}
        except ValueError as e:
            self.ev.emit("error", message=f"bad JSON: {e}")
            return True
        kind = cmd.get("type")
        _log.debug("command %s", kind)
        if kind == "quit":
            return False
        if kind == "log":
            self.ev.emit("log", text=self.agent.repo.git("log", "--graph", "--all", "--format=%h %d %s", "-n", "40"))
        elif kind == "state":
            if "ref" not in cmd:
                ref = "main"
            else:
                raw_ref = cmd["ref"]
                if (not isinstance(raw_ref, str) or not raw_ref.strip()
                        or raw_ref.strip().startswith("-") or any(ch in raw_ref for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"invalid ref {raw_ref!r}")
                    return True
                ref = raw_ref.strip()
            try:
                sha = self.agent.repo.git("rev-parse", "-q", "--verify", f"{self.agent.repo._ref(ref)}^{{commit}}")
            except RuntimeError:
                self.ev.emit("error", message=f"unknown ref {ref!r}")
                return True
            state = self.agent.repo.read_state(sha)
            self.ev.emit("state", ref=ref, sha=sha, claims=[c.to_dict() for c in state],
                         open=[t.branch for t in self.agent.open_tasks()],
                         cancelled=sorted(self.agent.repo.branches("cancelled/")),
                         policy=dict(self.agent.policy))
        elif kind == "history":
            if "limit" not in cmd:
                limit = max(1, int(self.history_limit or HISTORY_LIMIT))
            else:
                raw_limit = cmd["limit"]
                if type(raw_limit) is not int or raw_limit < 1:
                    self.ev.emit("error", message=f"bad history limit {raw_limit!r}")
                    return True
                limit = raw_limit
            if "before" not in cmd:
                before = None
            else:
                raw_before = cmd["before"]
                if (not isinstance(raw_before, str) or not raw_before.strip()
                        or raw_before.strip().startswith("-") or any(ch in raw_before for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"bad history cursor {raw_before!r}")
                    return True
                before = raw_before.strip()
            self.history(limit=limit, before=before)
        elif kind in ("timeline", "search", "request_detail"):
            from .conversation_lookup import lookup

            try:
                result = lookup(self.agent, cmd)
            except (OSError, RuntimeError, ValueError) as e:
                _log.error("conversation lookup failed: %s", e)
                result = {"error": "read"}
            self.ev.emit("conversation_lookup", id=cmd.get("id"), **result)
        elif kind == "tune":
            self.tune(cmd)
        elif kind == "theme":
            self.theme_cmd(cmd)
        elif kind == "status":
            self.ev.emit("status", version=__version__, theme=theme.configured_mode(), **self.agent.status_info())
        elif kind == "tools":
            self.ev.emit("tools", **self.agent.tools_info())
        elif kind == "branches":
            self.ev.emit("branches", **self.agent.branches_info())
        elif kind == "diff":
            if "ref" not in cmd:
                ref = ""
            else:
                raw_ref = cmd["ref"]
                if (not isinstance(raw_ref, str) or raw_ref.strip().startswith("-")
                        or any(ch in raw_ref for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"invalid ref {raw_ref!r}")
                    return True
                ref = raw_ref.strip()
            try:
                info = self.agent.diff_ref(ref)
            except ValueError as e:
                self.ev.emit("error", message=str(e))
                return True
            self.ev.emit("diff", **info)
        elif kind == "preview_merge":
            if "branch" not in cmd:
                branch = ""
            else:
                raw_branch = cmd["branch"]
                if (not isinstance(raw_branch, str) or raw_branch.strip().startswith("-")
                        or any(ch in raw_branch for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"invalid branch {raw_branch!r}")
                    return True
                branch = raw_branch.strip()
            try:
                info = self.agent.preview_merge(branch)
            except ValueError as e:
                self.ev.emit("error", message=str(e))
                return True
            self.ev.emit("merge_preview", **info)
        elif kind == "impact":
            raw_cid = cmd.get("claim_id")
            if not isinstance(raw_cid, str) or not raw_cid.strip() or any(ch in raw_cid for ch in "\r\n\0"):
                self.ev.emit("error", message="missing claim_id")
                return True
            claim_id = raw_cid.strip()
            if "ref" not in cmd:
                ref = "main"
            else:
                raw_ref = cmd["ref"]
                if (not isinstance(raw_ref, str) or not raw_ref.strip()
                        or raw_ref.strip().startswith("-") or any(ch in raw_ref for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"invalid ref {raw_ref!r}")
                    return True
                ref = raw_ref.strip()
            with self.agent.lock, self.agent.repo.reading():
                sha = self.agent.repo.rev(ref)
                if not sha:
                    try:
                        sha = self.agent.repo.git("rev-parse", "-q", "--verify",
                                                  f"{self.agent.repo._ref(ref)}^{{commit}}")
                    except RuntimeError:
                        self.ev.emit("error", message=f"unknown ref {ref!r}")
                        return True
                trace = dict(self.agent.repo.read_state(sha).trace_causes(claim_id))
                short = self.agent.repo.short(sha)
            if "type" in trace:
                trace["claim_type"] = trace.pop("type")
            self.ev.emit("impact", ref=ref, sha=sha, short=short, **trace)
        elif kind == "simulate":
            from .snapshot_audit import clean_ref

            batch = "alternatives" in cmd
            if batch and "changes" in cmd:
                self.ev.emit("error", message="provide either changes or alternatives")
                return True
            if not batch:
                raw_changes = cmd.get("changes")
                try:
                    validate_simulation_changes(raw_changes)
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            ref = "main"
            if "ref" in cmd:
                try:
                    ref = clean_ref(cmd["ref"])
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            mode = "correct"
            if "mode" in cmd:
                raw_mode = cmd["mode"]
                if not isinstance(raw_mode, str) or raw_mode not in ("correct", "supplement"):
                    self.ev.emit("error", message=f"invalid simulation mode {raw_mode!r}")
                    return True
                mode = raw_mode
            merge_into = ""
            if "merge_into" in cmd:
                try:
                    merge_into = clean_ref(cmd["merge_into"])
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            try:
                if batch:
                    info = self.agent.simulate_batch(cmd["alternatives"], ref=ref, mode=mode, merge_into=merge_into)
                else:
                    info = self.agent.simulate(raw_changes, ref=ref, mode=mode, merge_into=merge_into)
            except ValueError as e:
                self.ev.emit("error", message=str(e))
                return True
            self.ev.emit("simulate", **info)
        elif kind == "trace":
            from .snapshot_audit import clean_ref

            ref = "main"
            if "ref" in cmd:
                try:
                    ref = clean_ref(cmd["ref"])
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            claim_id = ""
            if "claim_id" in cmd:
                raw_cid = cmd["claim_id"]
                if not isinstance(raw_cid, str) or not raw_cid.strip() or any(ch in raw_cid for ch in "\r\n\0"):
                    self.ev.emit("error", message="invalid claim_id")
                    return True
                claim_id = raw_cid.strip()
            history = 50
            if "history" in cmd:
                raw_hist = cmd["history"]
                if type(raw_hist) is not int or raw_hist < 1:
                    self.ev.emit("error", message=f"bad trace history {raw_hist!r}")
                    return True
                history = raw_hist
            try:
                info = dict(self.agent.trace(claim_id, ref=ref, history=history))
            except ValueError as e:
                self.ev.emit("error", message=str(e))
                return True
            if "type" in info:
                info["claim_type"] = info.pop("type")
            self.ev.emit("trace", **info)
        elif kind == "audit":
            from .snapshot_audit import audit_snapshots, clean_ref

            if "refs" not in cmd:
                refs = ["main"]
            else:
                raw_refs = cmd["refs"]
                if not isinstance(raw_refs, list) or not raw_refs:
                    self.ev.emit("error", message="refs must be a non-empty list of strings")
                    return True
                try:
                    refs = [clean_ref(r) for r in raw_refs]
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            if "history" not in cmd:
                history = None
            else:
                raw_history = cmd["history"]
                if type(raw_history) is int and raw_history >= 1:
                    history = raw_history
                else:
                    self.ev.emit("error", message=f"bad audit history {raw_history!r}")
                    return True
            if "redundant" not in cmd:
                raw_redundant = False
            else:
                raw_redundant = cmd["redundant"]
                if type(raw_redundant) is not bool:
                    self.ev.emit("error", message=f"bad redundant flag {raw_redundant!r}")
                    return True
            with self.agent.lock:
                raw_rows = audit_snapshots(self.agent.repo, refs, history, include_redundant=raw_redundant)
            rows = []
            for r in raw_rows:
                item = dict(r)
                if item.get("missing") is not None:
                    item["missing"] = [list(pair) for pair in item["missing"]]
                if item.get("redundant") is not None:
                    item["redundant"] = [list(pair) for pair in item["redundant"]]
                rows.append(item)
            self.ev.emit("audit", rows=rows, ok=all(r["ok"] for r in rows), redundant=raw_redundant)
        elif kind == "safety_audit":
            from .snapshot_audit import safety_request, safety_snapshots

            try:
                refs, history, options, batch = safety_request(cmd)
            except ValueError as exc:
                self.ev.emit("error", message=str(exc))
                return True
            with self.agent.lock:
                rows = safety_snapshots(self.agent.repo, refs, history, **options)
            if batch:
                self.ev.emit("safety_audit", rows=rows, ok=all(row["ok"] for row in rows))
            elif rows[0]["sha"] is None:
                self.ev.emit("error", message=f"unknown ref {refs[0]!r}")
            else:
                self.ev.emit("safety_audit", **rows[0])
        elif kind in ("stop", "cancel"):
            if "branch" not in cmd:
                branch = ""
            else:
                raw_branch = cmd["branch"]
                if (not isinstance(raw_branch, str) or raw_branch.strip().startswith("-")
                        or any(ch in raw_branch for ch in "\r\n\0")):
                    self.ev.emit("error", message=f"invalid branch {raw_branch!r}")
                    return True
                branch = raw_branch.strip()
            with self.inbox.message():
                try:
                    stopped = self.agent.stop_tasks(branch)
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
            self.ev.emit("stopped", tasks=stopped, target=branch)
            self.tasks()
            self._notify()
        elif kind == "restore":
            if "branch" not in cmd:
                self.ev.emit("error", message="missing branch")
                return True
            raw_branch = cmd["branch"]
            if (not isinstance(raw_branch, str) or not raw_branch.strip()
                    or raw_branch.strip().startswith("-") or any(ch in raw_branch for ch in "\r\n\0")):
                self.ev.emit("error", message=f"invalid branch {raw_branch!r}")
                return True
            branch = raw_branch.strip()
            with self.inbox.message():
                try:
                    restored = self.agent.restore_task(branch)
                except ValueError as e:
                    self.ev.emit("error", message=str(e))
                    return True
                base_short = self.agent.repo.short(restored.base) if restored.base else ""
            self.ev.emit("restored", n=restored.n, branch=restored.branch, title=restored.title, base=base_short)
            self.tasks()
            self._notify()
        elif kind == "recheck":
            if set(cmd.keys()) - {"type"}:
                self.ev.emit("error", message="recheck takes no arguments")
                return True
            try:
                with self.inbox.message():
                    self.agent.recheck()
            except Exception as e:
                self.ev.emit("error", message=str(e))
                return True
            self.ev.emit("rechecked", in_progress=self.agent.busy(), held_on_checks=self.agent.held_on_checks())
            self.tasks()
            self._notify()
        elif kind == "policy":
            if "key" not in cmd and "value" not in cmd:
                self.ev.emit("policy", policy=dict(self.agent.policy), changed="")
                return True
            raw_key = cmd.get("key")
            if not isinstance(raw_key, str):
                self.ev.emit("error", message=f"invalid policy key {raw_key!r}")
                return True
            key = raw_key.strip()
            if not key:
                if "value" not in cmd:
                    self.ev.emit("policy", policy=dict(self.agent.policy), changed="")
                    return True
                self.ev.emit("error", message="missing policy key")
                return True
            if "value" not in cmd:
                self.ev.emit("error", message="missing policy value")
                return True
            raw_val = cmd["value"]
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                self.ev.emit("error", message=f"invalid policy value {raw_val!r}")
                return True
            try:
                val = float(raw_val)
                updated = self.agent.set_policy(key, val)
            except (TypeError, ValueError) as e:
                self.ev.emit("error", message=str(e))
                return True
            self.ev.emit("policy", policy=updated, changed=key)
        elif kind == "clear":
            self.clear()
        elif kind == "submit":
            text = str(cmd.get("text", ""))
            clean = text.strip()
            if clean:
                with self.inbox.message():
                    splitter = getattr(self.agent, "split_intents", None)
                    clauses = splitter(clean) if callable(splitter) else [clean]
                    if not clauses:
                        clauses = [clean]
                    try:
                        for clause in clauses:
                            self.ev.emit("user", n=next_number(self.agent, clause), text=redact(whole(clause)))
                            self.agent.submit(clause)
                            if self.agent.pending:
                                break
                    except Exception as e:
                        self.unapplied.add(clean)
                        _log.error("submit failed (%d not applied): %s", len(self.unapplied), e)
                        self.ev.emit("error", message=excuse.why(e, getattr(self.agent, "llm", None), getattr(self.agent, "lang", "")))
                    else:
                        if clean in self.unapplied:
                            self.unapplied.discard(clean)
                            _log.info("a failed message was sent again and applied (%d not applied)",
                                      len(self.unapplied))
                self.ev.emit("submitted")
                self.tasks()
                self._notify()
        else:
            self.ev.emit("error", message=f"unknown command type {kind!r}")
        return True

    def run(self) -> int:
        ready(self.ev, self.agent)
        self.tasks()
        self.history()
        worker = threading.Thread(target=self.work, daemon=True)
        worker.start()
        quit_now = False
        try:
            for line in self.inp:
                if not self.handle(line):
                    quit_now = True
                    break
        except KeyboardInterrupt:
            quit_now = True
        gave_up = ""
        if not quit_now:  # end of input: finish the work in progress, like a pipe expects
            held = lambda: bool(getattr(self.agent, "held_on_checks", lambda: False)())  # noqa: E731
            with self._state_cv:
                while (self.agent.busy() and not self.agent.pending and not held()
                       and not self._worker_done and worker.is_alive() and self.errors < GIVE_UP):
                    self._state_cv.wait(IDLE_WAIT)
            reasons = []
            if self.agent.busy() and not self.agent.pending and not held():  # not finished, and no question to wait on
                reasons.append(f"{GIVE_UP} steps failed in a row" if self.errors >= GIVE_UP else "the worker stopped")
            if self.unapplied:  # like `goa ask --json` whose message failed: the input was not all taken
                n = len(self.unapplied)
                reasons.append(f"{n} message{'' if n == 1 else 's'} {'was' if n == 1 else 'were'} not applied")
            gave_up = "; ".join(reasons)
        self.stop.set()
        self._notify()
        if (quit_now or gave_up) and hasattr(self.agent, "cancel_inflight"):
            self.agent.cancel_inflight("serve quit" if quit_now else "serve stopped")
        worker.join(timeout=STOP_WAIT)
        self.tasks()
        if gave_up:  # like a failed `goa ask --json`: the last line is an error, no `done`, exit code 1
            # quit skips this: it asks to stop now, so a message left unapplied ends on `done` like unfinished work
            left_open = ", ".join(t.branch for t in self.agent.open_tasks())
            _log.error("serve gave up at end of input: %s, left open: %s", gave_up, left_open or "none")
            self.ev.emit("error", last=True, message=f"gave up at end of input: {gave_up}"
                                                     + (f"; left open: {left_open}" if left_open else ""))
            return 1
        left = pending(self.agent)
        _log.info("serve stopped (%s), pending clarification: %s", "quit" if quit_now else "end of input",
                  f"req.{left['n']}" if left else "none")
        self.ev.emit("done", pending=left)  # the last line, on quit too: is the next message a reply to a question?
        return 0


def serve(make_agent, inp: IO[str] = None, out: IO[str] = None, history_limit: int = HISTORY_LIMIT, verbose: bool = False) -> int:
    return Server(make_agent, inp or sys.stdin, out or sys.stdout, history_limit=history_limit, verbose=verbose).run()
