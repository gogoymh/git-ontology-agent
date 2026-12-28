"""Command line: `goa` (the React terminal UI), `goa ask`, `goa chat`, `goa serve`, `goa mcp`, `goa auth`, `goa login`,
`goa demo`, `goa log`, `goa state`, `goa resume`, `goa install`."""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional

from .patterns import later
from . import __version__, connect, env, i18n, log, mock, oauth, recent, screen, term, theme, tuning
from .agent import NAMES, Agent, Answer
from .decision import PROVIDERS as DECISIONS
from .llm import PROVIDERS as LLMS
from .llm import make_llm
from .proclock import ConversationBusy
from .serve import Events, Inbox, next_number, pending
from .serve import ready as emit_ready
from .serve import HISTORY_LIMIT, serve

excuse = later("excuse")
_log = log.get("cli")

SCENARIOS = {
    # (message, ticks to run after it); None ticks = run until idle
    "budget": {
        "en": [("Plan my Busan business trip next week", 2), ("Oh, keep the budget under 500,000 won", 0),
               ("By the way, what time is tomorrow's meeting?", None)],
        "ko": [("다음 주 부산 출장 일정 짜줘", 2), ("아 예산은 50만원 이하로", 0), ("근데 내일 회의 몇 시였지?", None)],
    },
    "correction": {
        "en": [("Plan my Busan business trip next week", 2), ("Actually, not Busan but Daegu", None)],
        "ko": [("다음 주 부산 출장 일정 짜줘", 2), ("아 부산 말고 대구야", None)],
    },
    "cancel": {
        "en": [("Plan my Busan business trip next week", 2), ("How far along are you?", 0),
               ("The trip got cancelled, you can stop", None)],
        "ko": [("다음 주 부산 출장 일정 짜줘", 2), ("어디까지 됐어?", 0), ("아 출장 취소됐대. 그만해도 돼", None)],
    },
}

_TTY: Optional[bool] = None


def _tty() -> bool:
    if _TTY is not None:
        return _TTY
    return bool(getattr(sys.stdout, "isatty", lambda: False)()) and not os.environ.get("NO_COLOR")


_CODE_TO_ROLE = {
    "2": ("muted", False),
    "31": ("error", False),
    "1;31": ("error", True),
    "32": ("final", False),
    "1;32": ("final", True),
    "33": ("interim", False),
    "1;33": ("interim", True),
    "35": ("accent", False),
    "1;35": ("accent", True),
    "36": ("code", False),
    "1;36": ("accent", True),
}


def _c(code: str, s: str) -> str:
    if not _tty():
        return s
    mapped = _CODE_TO_ROLE.get(code)
    if mapped is not None:
        role, bold = mapped
        return theme.style(s, role, color=True, bold=bold)
    return f"\033[{code}m{s}\033[0m"


def _cols() -> int:
    return max(20, shutil.get_terminal_size((100, 24)).columns)


class Live:
    """One transient status line under the conversation (terminal only), so long LLM calls never look frozen.
    It is cut to the terminal's width by display width: a line that wrapped would leave its first half behind."""

    def __init__(self):
        self.on = False
        self.tail = ""   # the engine, model and effort, shown after the step
        self._lock = threading.Lock()

    def show(self, text: str) -> None:
        with self._lock:
            if _tty():
                line = f"{text}  ·  {self.tail}" if self.tail else text
                sys.stdout.write("\r\033[K" + _c("2", "  ⋯ " + term.truncate(line, _cols() - 5)))
                sys.stdout.flush()
                self.on = True

    def clear(self) -> None:
        with self._lock:
            if self.on:
                sys.stdout.write("\r\033[K")
                self.on = False


_live = Live()


_LABEL = 15                       # width of "Agent (interim)"; text starts at column 2 + _LABEL + 2
_TEXT = " " * (2 + _LABEL + 2)
# On a terminal the labels are short and the text wraps under itself (PRE-2311): "  ● final    text".
_TAG = 9
_KIND = {"final": ("●", "1;32", "final"), "interim": ("◐", "1;33", "interim")}


def _block(tag: str, color: str, text: str, meta: str = "", markdown: bool = False) -> None:
    """A labelled block on a terminal: the text wrapped to the window by display width (a Korean letter is two
    columns), every line after the first under the first, and a dim meta line in the same column."""
    indent = 2 + _TAG + 2
    cols = _cols() - indent - 1
    lines = (term.render_markdown(text, cols, color=_tty()) if markdown else term.wrap(text, cols)) or [""]
    out = [f"  {_c(color, tag.ljust(_TAG))}  {lines[0]}".rstrip()]
    out += [(" " * indent + line).rstrip() for line in lines[1:]]
    if meta:
        out.append(" " * indent + _c("2", term.truncate(meta, _cols() - indent - 1)))
    print("\n".join(out), flush=True)


def _print_user(n: Optional[int], msg: str) -> None:
    """A reply to a clarifying question opens no request, so it has no number."""
    if _tty():
        print()
        _block(f"› R{n}" if n else "› reply", "1;36", msg)
        return
    who = f"User (R{n})" if n else "User (reply)"
    print("\n" + _c("1;36", f"{who:<{2 + _LABEL}}") + f"  {msg}", flush=True)


def _print_asked(n: int, text: str, hint: str = "") -> None:
    """The clarifying question a fresh process found waiting in git, under the `? R<n>` label the terminal UI pins."""
    _live.clear()
    if _tty():
        _block(f"? R{n}", "1;33", text, f"↳ {hint}" if hint else "")
        return
    label = f"? R{n}"
    print(f"  {_c('1;33', f'{label:<{_LABEL}}')}  {text}".rstrip())
    if hint:
        print(_c("2", f"{_TEXT}↳ {hint}"))
    sys.stdout.flush()


def _print_answers(answers: List[Answer]) -> None:
    _live.clear()
    for a in answers:
        rel = f" {a.relation} {NAMES[a.relation]}" if a.relation else ""
        if _tty():
            icon, color, word = _KIND.get(a.kind, ("◐", "1;33", a.kind))
            _block(f"{icon} {word}", color, a.text, f"↳ from {a.source}{rel}", markdown=True)
            continue
        label = f"{f'Agent ({a.kind})':<{_LABEL}}"
        tag = _c("1;32", label) if a.kind == "final" else _c("1;33", label)
        print(f"  {tag}  {a.text}")
        print(_c("2", f"{_TEXT}↳ from {a.source}{rel}"), flush=True)


def _engine(llm) -> str:
    """`claude-code · opus · effort high`: what the banner and the status line say the chat runs on."""
    parts = [getattr(llm, "name", "")]
    model = tuning.current_model(llm)
    if model and not getattr(llm, "offline", False):
        parts.append(model)
    if getattr(llm, "effort", ""):
        parts.append(f"effort {llm.effort}")
    return " · ".join(p for p in parts if p)


def _tuned(agent: Agent, args) -> Agent:
    """Restore saved model and effort (user-wide across sessions, falling back to repo settings) onto its LLM."""
    try:
        explicit = getattr(args, "_explicit_model", None)
        if explicit is None:
            explicit = ":" in (args.llm or "")
        tuning.restore(agent.repo, agent.llm, explicit_model=explicit)
    except Exception as e:  # a settings file must never stop a session
        _log.warning("could not restore chat settings: %s", e)
    _live.tail = _engine(agent.llm)
    return agent


def _streaming_agent(args, repo: str, lang: str, pause: float = 0.0, verbose: bool = False) -> Agent:
    """Answers print the moment they exist; every work commit updates the live line.
    pause > 0 (demo only): show 'Agent is typing…' for that long before each answer."""
    def on_answer(a: Answer) -> None:
        if pause:
            _live.show("Agent is typing…")
            time.sleep(pause)
        _print_answers([a])
    return Agent(repo, llm=args.llm, decision=args.decision, lang=lang,
                 on_answer=screen.Screen(on_answer, verbose or getattr(args, "verbose", False)), on_step=lambda b, s: _live.show(f"{b} · {s}"),
                 on_progress=lambda b, p: _live.show(f"{b} · {p}" if b else p))


def _delay(value: str) -> float:
    """argparse type for --delay / GOA_DEMO_DELAY: seconds, >= 0."""
    try:
        v = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}")
    if v < 0 or v != v:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return v


def _mock(args):
    """--mock: simulated provider APIs; defaults to Anthropic + Typesafe so the online path runs."""
    if not args.mock:
        return contextlib.nullcontext(None)
    if args.llm == "offline":
        args.llm = "anthropic"
    if args.decision == "local" and args.llm.partition(":")[0] != "opengateway":
        args.decision = "typesafe"
    return mock.session()


def cmd_demo(args) -> int:
    default_judge = args.decision is None
    _resolve(args)
    if default_judge and args.llm.partition(":")[0] != "opengateway":
        args.decision = "local"
    lang = i18n.template_lang(i18n.detect(args.lang))
    repo = args.repo or tempfile.mkdtemp(prefix="goa-demo-")
    delay = args.delay if args.delay is not None else (0.8 if sys.stdout.isatty() else 0.0)
    _log.debug("demo delay %.2fs between turns, %.2fs before answers (%s)", delay, delay / 2,
               "--delay/GOA_DEMO_DELAY" if args.delay is not None else "default for tty" if delay else "default, not a tty")
    with _mock(args) as sim:
        agent = _streaming_agent(args, repo, lang, pause=delay / 2, verbose=True)  # a demo is about the steps
        agent.says_sample = False
        sim_tag = " (simulated)" if sim else ""
        print(_c("1", f"Git Ontology Agent · scenario '{args.scenario}' · repo {repo}"))
        if sim:
            print(_c("2", f"llm {agent.llm.name}/{getattr(agent.llm, 'model', '')}{sim_tag} · "
                          f"decision {agent.decision.name}{sim_tag} · no key, no network"))
        for i, (msg, ticks) in enumerate(SCENARIOS[args.scenario][lang], 1):
            seen = len(sim.calls) if sim else 0
            if delay:
                time.sleep(delay)
            _print_user(i, msg)
            _live.show("reading your message…")
            agent.submit(msg)
            if ticks is None:
                agent.run()
            for _ in range(ticks or 0):
                agent.tick()
            _live.clear()
            if sim:
                print(_c("2", f"  {'api':<{_LABEL}}  {mock.summary(sim.calls[seen:])}"))
        print("\n" + _c("2", agent.repo.git("log", "--graph", "--all", "--format=%h %d %s", "-n", "40")))
        if sim:
            print(_c("2", f"\n{len(sim.calls)} simulated API calls ({mock.summary(sim.calls)}), 0 network requests"))
    return 0


def _resolve(args) -> None:
    """`auto` -> the specs it stands for (GOA_LLM, a ready sign-in, an API key, or offline)."""
    raw_llm = args.llm or ""
    env_llm = os.environ.get("GOA_LLM", "").strip()
    args._explicit_model = ":" in raw_llm or (raw_llm in ("", "auto") and ":" in env_llm)
    args.llm, args.decision = connect.resolve(args.llm, args.decision)
    _log.info("%s with llm %s, decision %s", args.cmd or "goa", args.llm, args.decision)


def cmd_chat(args) -> int:
    _resolve(args)
    with _mock(args):
        return _chat(args)


HELP = (("/stop", "cancel active request(s) into cancelled/ (/stop [branch|all], alias /cancel)"),
        ("/restore", "list cancelled requests · /restore [branch|n] reopens one"),
        ("/clear", "start a fresh conversation (archives the old one for /resume)"),
        ("/resume", "earlier conversations · /resume <number> carries on in one"),
        ("/tools", "show active built-in tools and connected MCP servers (alias /mcp)"),
        ("/model", "list models · /model <name> switches the next request"),
        ("/effort", "list effort levels · /effort <level> switches the next request"),
        ("/theme", "switch dark/light/auto color theme (/theme [auto|dark|light])"),
        ("/logout", "sign out of Claude Code or Codex (/logout [claude|codex])"),
        ("/help", "these commands"))


def _say(text: str, ok: bool = True) -> None:
    """One line of a command's reply, under the answers' column."""
    mark = _c("1;32", "✓") if ok else _c("1;33", "!")
    print(f"  {mark} {text}", flush=True)


def _choices(title: str, items: List[str], current: str) -> None:
    print(_c("1", f"  {title}"))
    for item in items:
        on = item == current
        dot = _c("1;32", "●") if on else _c("2", "○")
        print(f"    {dot} {_c('1', item) if on else item}" + (_c("2", "  current") if on else ""))


def _slash(agent: Agent, line: str) -> bool:
    """`/model`, `/effort`, `/theme`, `/logout` and `/help` typed into the chat; anything else is a message for the agent.
    A change lands on the LLM every skill shares, so the next call's argv carries it, and is saved for the next run."""
    word, _, arg = line.strip().partition(" ")
    cmd, arg = word.lower(), arg.strip()
    if cmd not in ("/model", "/effort", "/theme", "/logout", "/tools", "/mcp", "/stop", "/cancel", "/restore", "/help", "/?"):
        return False
    _live.clear()
    llm = agent.llm
    _log.info("chat command %s %s (engine %s)", cmd, arg or "-", _engine(llm))
    if cmd == "/theme":
        if not arg:
            info = theme.describe()
            _choices(f"Theme ({info['resolved']})", list(theme.MODES), str(info["mode"]))
            return True
        norm = theme.normalize_mode(arg)
        if norm is None:
            _say(f"unknown theme {arg!r}; pick one of {', '.join(theme.MODES)}", ok=False)
            return True
        theme.set_session_mode(norm)
        try:
            theme.save(norm)
        except OSError as e:
            _log.warning("could not save theme %s: %s", norm, e)
        resolved = theme.resolve(norm)
        suffix = f" ({resolved})" if norm == "auto" else ""
        _say(f"theme: {norm}{suffix}")
        return True
    if cmd in ("/stop", "/cancel"):
        try:
            stopped = agent.stop_tasks(arg)
        except ValueError as e:
            _say(str(e), ok=False)
            return True
        if not stopped:
            _say("no open request to stop", ok=False)
        elif len(stopped) == 1:
            one = stopped[0]
            _say(f"stopped {one['branch']} (preserved at {one['cancelled_ref']})")
        else:
            _say(f"stopped {len(stopped)} open requests (preserved under cancelled/)")
        return True
    if cmd == "/restore":
        if not arg:
            with agent.lock, agent.repo.reading():
                cancelled = sorted(
                    (b for b in agent.repo.branches("cancelled/req/") if b.rsplit("/", 1)[-1].isdigit()),
                    key=lambda b: int(b.rsplit("/", 1)[-1]),
                )
                if not cancelled:
                    _say("no cancelled request to restore", ok=False)
                    return True
                print(_c("1", "  Cancelled requests"))
                for b in cancelled:
                    n_str = b.rsplit("/", 1)[-1]
                    st = agent.repo.read_state(b)
                    rc = st.get(f"req.{n_str}")
                    title = (rc.label or str(rc.value or "")) if rc is not None else ""
                    sha = agent.repo.short(agent.repo.rev(b) or "")
                    detail = f"  {title}" if title else ""
                    print(f"    {_c('2', '○')} {b} ({sha}){detail}")
                print(_c("2", "  /restore <branch|n> reopens a cancelled request"), flush=True)
            return True
        try:
            restored = agent.restore_task(arg)
        except ValueError as e:
            _say(str(e), ok=False)
            return True
        _say(f"restored {restored.branch}: {restored.title} (base {agent.repo.short(restored.base)})")
        return True
    if cmd in ("/tools", "/mcp"):
        info = agent.tools_info()
        mode = "read-write (guarded)" if info["writes"] and info["guarded"] else ("read-write" if info["writes"] else "read-only")
        print(_c("1", f"  Tools ({mode})"))
        print(f"    built-in  {', '.join(info['tools'])}")
        if info["mcp"]:
            for m in info["mcp"]:
                print(f"    mcp       {m['name']} ({m['transport']})  {_c('2', m['summary'])}")
        else:
            print(_c("2", "    mcp       none (pass --mcp-config or GOA_MCP_CONFIG)"))
        sys.stdout.flush()
        return True
    if cmd in ("/help", "/?"):
        for name, what in HELP:
            print(f"  {_c('1', name.ljust(8))}  {_c('2', what)}")
        print(_c("2", "  Ctrl-D quits."), flush=True)
        return True
    if cmd == "/logout":
        if arg:
            try:
                tool = oauth.normalize_tool(arg)
            except ValueError:
                _say("usage: /logout [claude|codex]", ok=False)
                return True
        else:
            tool = oauth.TOOL_FOR_PROVIDER.get(llm.name, "")
            if not tool:
                _say(f"{llm.name} is not a sign-in provider; use /logout claude or /logout codex", ok=False)
                return True
        code, detail = oauth.logout(tool)
        if code == 0:
            connect.clear_default(oauth.PROVIDER_FOR_TOOL[tool])
            _say(f"signed out of {tool}. Run `goa login {tool}` to sign in again.")
        else:
            _say(f"logout {tool} failed: {detail}", ok=False)
        return True
    if cmd == "/model":
        if not arg:
            names = tuning.models(llm)
            if not names:
                _say(f"{llm.name} has no model to pick", ok=False)
            else:
                _choices(f"Models · {llm.name}", names, tuning.current_model(llm))
            return True
        err = tuning.change(agent.repo, llm, "model", arg)
    else:
        levels = tuning.efforts(llm)
        if levels is None:
            _say(f"{llm.name} has no effort setting; /effort works with claude-code and codex", ok=False)
            return True
        if not arg:
            _choices(f"Effort · {llm.name}", levels, getattr(llm, "effort", ""))
            return True
        err = tuning.change(agent.repo, llm, "effort", arg)
    if err:
        _log.info("chat command %s refused: %s", cmd, err)
        _say(err, ok=False)
        return True
    _live.tail = _engine(llm)
    _say(f"{_engine(llm)}  " + _c("2", "from the next request"))
    return True


def _banner(agent: Agent) -> None:
    if not _tty():
        print(f"Git Ontology Agent {__version__} · llm {_engine(agent.llm)} · decision {agent.decision.name}")
        print("Talk any time, even while it works. /clear, /resume, /model, /effort, /help. Ctrl-D to quit.")
        return
    print(_c("1", f"  ◆ Git Ontology Agent") + _c("2", f" {__version__}"))
    print(f"    {_engine(agent.llm)}" + _c("2", f"  ·  decision {agent.decision.name}"))
    print(_c("2", "    Talk any time, even while it works.  /clear  /resume  /model  /effort  /help  ·  Ctrl-D quits"), flush=True)


REPLAY = 10   # answers a resumed chat shows again


def _chat_resume(args, agent: Agent, arg: str) -> Agent:
    """`/resume` in the chat: the earlier conversations, numbered; `/resume N` carries on in the Nth one, with its
    last turns shown again. The conversation left keeps its open work in git and finishes it when it is reopened."""
    rows = recent.conversations(exclude=agent.repo.path)
    if not arg:
        if not rows:
            _say("no earlier conversation to resume yet", ok=False)
            return agent
        now = time.time()
        for i, r in enumerate(rows, 1):
            print(f"  {_c('1;35', f'{i:>3}')}  {r['title'] or '(untitled)'}" + _c("2", f"  {_ago(now - r['updated'])}"))
        print(_c("2", "  /resume <number> carries on in that conversation"), flush=True)
        return agent
    if not arg.isdigit() or not 1 <= int(arg) <= len(rows):
        _say(f"no conversation {arg}: /resume lists {len(rows)}", ok=False)
        return agent
    row = rows[int(arg) - 1]
    _log.info("chat resumes %s (leaving %s)", row["repo"], agent.repo.path)
    nxt = _tuned(_streaming_agent(args, row["repo"], args.lang), args)
    recent.remember(row["repo"])
    _say(f"resumed: {row['title'] or row['repo']}")
    for item in nxt.history(limit=REPLAY):
        if item.get("quick") and not screen.wanted(args.verbose):
            continue
        if item["type"] == "user":
            _print_user(item["n"], item["text"])
        else:
            _print_answers([Answer(item["kind"], item["text"], item["request"], item["relation"], item["source"],
                                   item["commit"])])
    asked = pending(nxt)
    if asked:
        _print_asked(asked["n"], asked["question"], i18n.notice("reply_next", nxt.lang))
    return nxt


def _chat(args) -> int:
    agent = _tuned(_streaming_agent(args, args.repo, args.lang), args)
    recent.remember(args.repo)
    cur = {"agent": agent}   # /resume swaps the conversation the worker ticks and the lines go to
    stop, inbox = threading.Event(), Inbox()

    def worker():
        while not stop.is_set():
            inbox.let_in()
            agent = cur["agent"]
            if agent.busy():
                try:
                    agent.tick()
                except Exception as e:  # a provider error must not kill the loop
                    _log.error("tick failed: %s", e)
                    if not getattr(e, "told", False):
                        print(_c("31", f"  error: {excuse.why(e, agent.llm, agent.lang)}"))
                    time.sleep(2)
                if not getattr(agent, "_progressed", True):
                    time.sleep(0.05)
            else:
                time.sleep(0.1)

    threading.Thread(target=worker, daemon=True).start()
    _banner(agent)
    asked = pending(agent)
    if asked:  # asked before this process started: the first line typed is its reply, so say it up front
        _log.info("chat starts with a pending clarification for req.%d", asked["n"])
        print()
        _print_asked(asked["n"], asked["question"], i18n.notice("reply_next", agent.lang))
    try:
        for line in sys.stdin:
            agent = cur["agent"]
            if _slash(agent, line):
                continue
            head_cmd = line.strip().split(" ")[0].lower()
            if head_cmd == "/clear":
                extra = line.strip()[len("/clear"):].strip()
                if extra:
                    _live.clear()
                    _log.info("chat command /clear refused: unexpected argument %r", extra)
                    _say("usage: /clear (takes no arguments)", ok=False)
                else:
                    with inbox.message(), agent.lock:
                        _live.clear()
                        archived = agent.clear()
                        if _tty():
                            sys.stdout.write("\033[2J\033[H")
                            sys.stdout.flush()
                        _say("conversation cleared (use /resume to bring the previous one back)" if archived
                             else "conversation cleared")
                continue
            if head_cmd == "/resume":
                with inbox.message(), agent.lock:   # the worker waits: nothing of the old conversation prints after
                    cur["agent"] = _chat_resume(args, agent, line.strip()[len("/resume"):].strip())
                continue
            with inbox.message():
                with agent.lock:  # the worker waits, so nothing prints between the question and the notice
                    try:
                        said = agent.submit(line)
                    except Exception as e:  # a provider error must not kill the chat session
                        _live.clear()
                        _log.error("submit failed: %s", e)
                        if not getattr(e, "told", False):
                            print(_c("31", f"  error: {excuse.why(e, agent.llm, agent.lang)}"), flush=True)
                        continue
                    asked = pending(agent) if said else None
                    if asked:
                        _log.info("chat asked back for req.%d: the next line is its reply", asked["n"])
                        _print_asked(asked["n"], i18n.notice("reply_above", agent.lang))
    except KeyboardInterrupt:
        pass
    stop.set()
    return 0


def cmd_ask(args) -> int:
    """One shot: send the message(s), run until every request is merged, print the answers."""
    msgs = [m for m in args.message if m.strip()]
    if not msgs and not sys.stdin.isatty():
        msgs = [l for l in sys.stdin.read().splitlines() if l.strip()]
    if not msgs:
        print("goa ask: give a message, e.g. goa ask \"Plan my Busan business trip next week\"", file=sys.stderr)
        return 2
    _resolve(args)
    with _mock(args):
        ev = Events(sys.stdout) if args.json else None
        show = screen.Screen(ev.answer if ev else lambda a: _print_answers([a]), args.verbose)
        agent = Agent(args.repo, llm=args.llm, decision=args.decision, lang=args.lang,
                      on_answer=show,
                      on_step=(lambda b, s: ev.emit("step", branch=b, subject=s)) if ev
                      else lambda b, s: _live.show(f"{b} · {s}"),
                      on_progress=(lambda b, p: ev.emit("progress", branch=b, text=p)) if ev
                      else lambda b, p: _live.show(f"{b} · {p}" if b else p))
        _tuned(agent, args)
        recent.remember(args.repo)
        if ev:
            emit_ready(ev, agent)
        # asked before this process started: the first message is its reply (--json says so in `ready`)
        asked = None if ev else pending(agent)
        try:
            for m in msgs:
                n = next_number(agent, m)
                if ev:
                    ev.emit("user", n=n, text=m.strip())
                elif len(msgs) > 1:
                    _print_user(n, m.strip())
                if asked:
                    _log.info("ask takes the first message as the reply to req.%d", asked["n"])
                    _print_asked(asked["n"], i18n.notice("reply_taken", agent.lang, question=asked["question"]))
                    asked = None
                agent.submit(m)
            agent.run()
        except Exception as e:
            _live.clear()
            _log.error("ask failed: %s", e)
            if ev:
                ev.emit("error", message=excuse.why(e, agent.llm, agent.lang))
            else:
                print(_c("31", f"error: {excuse.why(e, agent.llm, agent.lang)}"), file=sys.stderr)
            return 1
        finally:
            show.close()
        _live.clear()
        left = pending(agent)
        if left:  # the run ends on a question: the next `goa ask` message is its reply, so say it last
            _log.info("ask ends with a pending clarification for req.%d", left["n"])
        if ev:  # the last line: a front end knows whether its next message answers a question
            ev.emit("done", pending=left)
        elif left:
            _print_asked(left["n"], i18n.notice("reply_above", agent.lang))
    return 0


def cmd_serve(args) -> int:
    _resolve(args)
    recent.remember(args.repo)
    with _mock(args):
        return serve(lambda on_answer, on_step: _tuned(Agent(args.repo, llm=args.llm, decision=args.decision,
                                                             lang=args.lang, on_answer=on_answer, on_step=on_step),
                                                       args),
                     history_limit=args.history, verbose=args.verbose)


def cmd_mcp(args) -> int:
    from .mcp import serve_mcp

    os.environ.setdefault("GOA_RUNNING_AS_MCP", "1")
    _resolve(args)
    _log.info("goa mcp server starting (mcp=%d)", len(oauth.mcp_servers()))
    repo_dir = contextlib.nullcontext(args.repo) if args.repo else tempfile.TemporaryDirectory(prefix="goa-mcp-")
    with repo_dir as repo, _mock(args):
        return serve_mcp(lambda: _tuned(Agent(repo, llm=args.llm, decision=args.decision, lang=args.lang), args),
                         sys.stdin.buffer, sys.stdout.buffer)


def cmd_auth(args) -> int:
    """Every way to connect (sign-ins and API keys), and the default `auto` would pick."""
    if args.use:
        try:
            make_llm(args.use)
        except ValueError as e:
            print(f"goa auth: {e}", file=sys.stderr)
            return 2
        connect.save_default(args.use)
    conns = connect.connections()
    llm, decision = connect.resolve("auto", "auto", conns)
    default = {"llm": llm, "decision": decision, "source": connect.source()}
    if args.json:
        print(json.dumps({"connections": conns, "default": default, "config": connect.config_path()},
                         ensure_ascii=False))
        return 0
    if args.use:
        print(_c("1;32", "✓") + f" default saved: {args.use}  " + _c("2", connect.config_path()))
    print(_c("1", "Connections"))
    for kind, title in (("sign-in", "Sign in"), ("api-key", "API key"), ("offline", "Offline")):
        print(_c("2", f"  {title}"))
        for c in (c for c in conns if c["kind"] == kind):
            dot = _c("32", "●") if c["ready"] else _c("2", "○")
            line = f"    {dot} {c['label']:<11} {c['detail']:<44}"
            print(line + _c("2", f"--llm {c['id']}") if c["ready"] else _c("2", line.rstrip()))
    how = {"env": "GOA_LLM", "saved": "saved", "auto": "auto"}[default["source"]]
    print(f"\nDefault  {_c('1', llm)} ({how}) · decision {decision}")
    print(_c("2", "Sign in: goa login claude · goa login codex   Save a default: goa auth --use <provider>"))
    return 0


def cmd_login(args) -> int:
    code = oauth.login(args.tool)
    if code == 0:
        spec = {"claude": "claude-code", "codex": "codex"}[args.tool]
        print(_c("1;32", "✓") + f" signed in. goa uses it when nothing else is set, or: goa --llm {spec}")
    return code


def cmd_logout(args) -> int:
    tool = oauth.normalize_tool(args.tool)
    provider = oauth.PROVIDER_FOR_TOOL[tool]
    code, detail = oauth.logout(tool)
    cleared = connect.clear_default(provider) if code == 0 else False
    if args.json:
        print(json.dumps({"ok": code == 0, "tool": tool, "provider": provider, "detail": detail,
                          "cleared_default": cleared}, ensure_ascii=False))
        if code != 0:
            print(detail, file=sys.stderr)
        return 0 if code == 0 else 1
    if code == 0:
        extra = " (cleared saved default)" if cleared else ""
        print(_c("1;32", "✓") + f" signed out of {tool}{extra}. Sign in again with: goa login {tool}")
        return 0
    print(_c("31", f"goa logout {tool}: {detail}"), file=sys.stderr)
    return 1


UI_DIR = Path(__file__).resolve().parent.parent / "ui"
NODE_MAJOR = 22   # Ink 8


def _ui_entry() -> Optional[str]:
    p = os.environ.get("GOA_UI") or str(UI_DIR / "dist" / "cli.js")
    return p if os.path.isfile(p) else None


def _node_major(node: str) -> int:
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


def _build_ui(npm: str) -> Optional[str]:
    """Build the terminal UI the first time it is needed, on one quiet line: npm's own output only shows when it fails,
    so the screen the UI opens on starts clean (PRE-2301)."""
    print(_c("2", "Preparing the terminal UI (first run only) …"), end="", flush=True)
    _log.info("building UI in %s", UI_DIR)
    started = time.monotonic()
    try:
        done = subprocess.run([npm, "--prefix", str(UI_DIR), "install", "--no-audit", "--no-fund", "--loglevel=error"],
                              capture_output=True, text=True)
        code, output = done.returncode, (done.stdout or "") + (done.stderr or "")
    except OSError as e:
        code, output = 1, str(e)
    entry = _ui_entry()
    _log.info("UI build exited %s in %.1fs, entry %s", code, time.monotonic() - started, entry or "missing")
    print("\r\033[2K", end="", flush=True)   # the UI draws from a clean line
    if not entry:
        tail = "\n".join(output.strip().splitlines()[-20:])
        print(_c("31", "Building the terminal UI failed:") + ("\n" + tail if tail else ""), file=sys.stderr, flush=True)
    return entry


def cmd_ui(args, bare: bool = False) -> int:
    """The React (Ink) terminal UI. It runs `goa serve` with this Python and draws what it says.
    Bare `goa` falls back to `goa chat` when the UI cannot start."""
    node, entry, why = shutil.which("node"), _ui_entry(), ""
    if not node:
        why = f"Node.js {NODE_MAJOR}+ is not installed"
    elif _node_major(node) < NODE_MAJOR:
        why = f"Node.js {NODE_MAJOR}+ is needed (found {_node_major(node) or 'unknown'})"
    elif not entry and (UI_DIR / "package.json").is_file() and shutil.which("npm"):
        entry = _build_ui(shutil.which("npm"))
        why = "" if entry else "the UI build failed (npm output above)"
    elif not entry:
        why = "the terminal UI is not built: npm --prefix ui install" if (UI_DIR / "package.json").is_file() \
            else "the terminal UI ships in the repository's ui/ folder"
    if why:
        _log.info("UI unavailable: %s", why)
        if not bare:
            print(f"goa ui: {why}", file=sys.stderr)
            return 1
        print(_c("2", f"({why}; using the plain chat)"))
        return cmd_chat(args)
    argv = [node, entry]
    for flag in ("llm", "decision"):
        if getattr(args, flag) not in ("", "auto"):
            argv += [f"--{flag}", getattr(args, flag)]
    for flag in ("lang", "repo", "theme"):
        if getattr(args, flag, ""):
            argv += [f"--{flag}", getattr(args, flag)]
    if args.mock:
        argv.append("--mock")
    root = str(Path(__file__).resolve().parent.parent)
    child_env = {**os.environ, "GOA_PYTHON": sys.executable,
                 "PYTHONPATH": os.pathsep.join(p for p in (root, os.environ.get("PYTHONPATH", "")) if p)}
    _log.info("starting UI %s", " ".join(argv[1:]))
    proc = subprocess.Popen(argv, env=child_env)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:   # the UI handles Ctrl-C itself; wait for it to close
            continue


def _existing_repo(path: str):
    """Open an existing conversation repo without creating an empty git directory on disk."""
    from .gitstore import Repo
    abspath = os.path.abspath(path)
    if not (os.path.isdir(os.path.join(abspath, ".git")) or os.path.isfile(os.path.join(abspath, "HEAD"))):
        return None
    return Repo(abspath)


def cmd_bench(args) -> int:
    """OpenAI-compatible server for tool-use benchmarks (MultiVerse): `goa bench`, then
    `multiverse eval --agent_model goa`."""
    from . import bench

    if args.print_config:
        print(json.dumps(bench.registry_config(args.alias), indent=2))
        return 0
    try:
        upstream = bench.make_upstream(args.llm, args.upstream, args.model)
    except (ValueError, RuntimeError) as e:
        print(_c("31", f"goa bench: {e}"), file=sys.stderr)
        return 2
    root = args.repo or tempfile.mkdtemp(prefix="goa-bench-")
    decision = args.decision or "local"
    if upstream.name == "opengateway":
        _, decision = connect.resolve(args.llm, args.decision or "auto")
    b = bench.Bench(upstream, root, decision=decision, lang=args.lang or "en")

    def ready(server):
        host, port = server.server_address[:2]
        print(f"goa bench: serving `{bench.SERVED}` on http://{host}:{port}/v1 "
              f"(upstream {upstream.name}/{upstream.model}, conversations in {root}, bearer auth required)", flush=True)

    bench.run(b, args.host, args.port, ready, token=args.token or None)
    return 0


def cmd_log(args) -> int:
    repo = _existing_repo(args.repo)
    if repo is None or not repo.rev("main"):
        print(f"goa log: no conversation repository at {args.repo}", file=sys.stderr)
        return 1
    print(repo.git("log", "--graph", "--all", "--format=%h %d %s%n%b", "-n", str(args.n)))
    return 0


def _parse_simulate_spec(spec: str) -> dict:
    from .ontology import _STRICT_JSON

    if "=" not in spec:
        raise ValueError(f"invalid --simulate spec {spec!r}; expected [Type:]claim.id=value")
    lhs, _, rhs = spec.partition("=")
    lhs = lhs.strip()
    if not lhs:
        raise ValueError(f"invalid --simulate spec {spec!r}; missing claim ID")
    ctype = None
    if ":" in lhs:
        raw_type, _, raw_id = lhs.partition(":")
        ctype = raw_type.strip()
        cid = raw_id.strip()
        if not ctype or not cid:
            raise ValueError(f"invalid --simulate spec {spec!r}; expected Type:claim.id=value")
    else:
        cid = lhs
    rhs_stripped = rhs.strip()
    if rhs_stripped:
        try:
            val = _STRICT_JSON.decode(rhs_stripped)
        except ValueError:
            val = rhs
    else:
        val = ""
    out = {"id": cid, "value": val}
    if ctype is not None:
        out["type"] = ctype
    return out


def _reject_json_constant(value: str):
    raise ValueError(f"{value} is not a JSON value")


def cmd_state(args) -> int:
    from .agent import (DEFAULT_POLICY, _policy, _resolve_commit, preview_branch_merge, simulate_batch,
                        simulate_state, trace_lineage)
    repo = _existing_repo(args.repo)
    safety = bool(getattr(args, "safety", False))
    if repo is None or (not (args.audit or safety) and not repo.rev("main")):
        print(f"goa state: no conversation repository at {args.repo}", file=sys.stderr)
        return 1
    redundant = bool(getattr(args, "redundant", False))
    merge_preview = getattr(args, "merge_preview", None)
    impact = getattr(args, "impact", None)
    simulate_specs = getattr(args, "simulate", None)
    batch_json = getattr(args, "simulate_batch", None)
    sim_mode_raw = getattr(args, "mode", None)
    merge_into = getattr(args, "merge_into", None)
    trace = getattr(args, "trace", None)
    min_confidence = getattr(args, "min_confidence", None)
    required_raw = getattr(args, "required", None)
    if redundant and not args.audit:
        print("goa state: --redundant requires --audit", file=sys.stderr)
        return 1
    if sum([
        bool(args.audit),
        merge_preview is not None,
        bool(impact),
        safety,
        bool(simulate_specs),
        batch_json is not None,
        trace is not None,
    ]) > 1:
        print("goa state: --audit, --safety, --merge-preview, --impact, --simulate, --simulate-batch, and --trace are mutually exclusive",
              file=sys.stderr)
        return 1
    if sim_mode_raw is not None and not simulate_specs and batch_json is None:
        print("goa state: --mode requires --simulate or --simulate-batch", file=sys.stderr)
        return 1
    if merge_into is not None and not simulate_specs and batch_json is None:
        print("goa state: --merge-into requires --simulate or --simulate-batch", file=sys.stderr)
        return 1
    if min_confidence is not None and not safety:
        print("goa state: --min-confidence requires --safety", file=sys.stderr)
        return 1
    if required_raw and not safety:
        print("goa state: --required requires --safety", file=sys.stderr)
        return 1
    refs = args.ref or ["main"]
    if args.history is not None and (not (args.audit or safety or trace is not None) or args.history < 1):
        print("goa state: --history requires --audit, --safety, or --trace and a positive count", file=sys.stderr)
        return 1
    if args.audit:
        from .snapshot_audit import audit_snapshots
        rows = audit_snapshots(repo, refs, args.history, include_redundant=redundant)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False))
        else:
            for row in rows:
                if row.get("error"):
                    detail = row["error"]
                elif redundant:
                    detail = (f"missing={row['missing']} cycles={row['cycles']} "
                              f"redundant={row['redundant']} held={row['held']} stale={row['stale']}")
                else:
                    detail = f"missing={row['missing']} cycles={row['cycles']} held={row['held']} stale={row['stale']}"
                print(f"{row['ref']} {row['sha'] or '-'} {detail}")
        return int(any(not row["ok"] for row in rows))
    if safety:
        from .snapshot_audit import safety_snapshots

        conf_val = 0.7 if min_confidence is None else float(min_confidence)
        if not math.isfinite(conf_val) or not (0.0 <= conf_val <= 1.0):
            print("goa state: --min-confidence must be between 0.0 and 1.0", file=sys.stderr)
            return 1
        req_ids: List[str] = []
        for rid in required_raw or ():
            if not isinstance(rid, str) or not rid.strip() or any(ch in rid for ch in "\r\n\0"):
                print(f"goa state: invalid --required claim ID {rid!r}", file=sys.stderr)
                return 1
            req_ids.append(rid.strip())

        batch = len(refs) > 1 or args.history is not None
        rows = safety_snapshots(
            repo,
            refs if batch else [refs[0] or "main"],
            args.history,
            required_ids=req_ids,
            min_confidence=conf_val,
        )
        if args.json:
            print(json.dumps(rows if batch else rows[0], ensure_ascii=False))
        else:
            for row in rows:
                ref = row["ref"]
                if row.get("error"):
                    detail = f"Safety audit {ref}@{row['sha'] or '-'}: {row['error']}"
                    print(detail, file=sys.stdout if batch else sys.stderr)
                    continue
                sha = row["sha"] if batch else row["short"]
                verdict = "ok" if row["ok"] else "issues found"
                print(_c("1", f"Safety audit {ref}@{sha}") + _c("2", f"  ({verdict})"))
                print(f"  semantic_conflicts: {row['semantic_conflicts']}")
                print(f"  unresolved: {row['unresolved']}")
                for field in ("missing", "cycles", "stale"):
                    print(f"  {field}: {json.dumps(row[field], ensure_ascii=False)}")
                assump = row["assumptions"]
                print(f"  low_confidence: {assump['low_confidence']}")
                print(f"  missing_required: {assump['missing_required']}")
                print(f"  counterfactual_impact: {assump['counterfactual_impact']}")
        return int(any(not row["ok"] for row in rows))
    with repo.reading():
        if merge_preview is not None:
            if args.ref:
                print("goa state: --merge-preview does not take --ref", file=sys.stderr)
                return 1
            try:
                info = preview_branch_merge(repo, merge_preview)
            except ValueError as e:
                print(f"goa state: {e}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(info, ensure_ascii=False))
                return 0
            ready_lbl = "ready" if info["ready_to_merge"] else "blocked"
            print(_c("1", f"Merge preview {info['branch']}@{info['head']} -> main@{info['main']}")
                  + _c("2", f"  (base {info['base'] or '-'}, {ready_lbl})"))
            print(f"  added: {[c['id'] for c in info['added']]}")
            print(f"  changed: {[c['id'] for c in info['changed']]}")
            if info["stacked_constraints"]:
                print(f"  stacked_constraints: {[c['id'] for c in info['stacked_constraints']]}")
            if info["conflicts"]:
                print(f"  conflicts: {[c['id'] for c in info['conflicts']]}")
            if info["stale"]:
                print(f"  stale: {info['stale']} (branch={info['stale_branch']}, main={info['stale_main']})")
            if info["semantic_conflicts"]:
                print(f"  semantic_conflicts: {info['semantic_conflicts']}")
            return 0
        if len(refs) > 1:
            print("goa state: repeated --ref requires --audit or --safety", file=sys.stderr)
            return 1
        raw_ref = refs[0] if refs[0] is not None else "main"
        if not isinstance(raw_ref, str) or any(ch in raw_ref for ch in "\r\n\0"):
            print(f"goa state: invalid ref {raw_ref!r}", file=sys.stderr)
            return 1
        ref = raw_ref.strip() if args.ref else (raw_ref.strip() or "main")
        if not ref or ref.startswith("-"):
            print(f"goa state: invalid ref {raw_ref!r}", file=sys.stderr)
            return 1
        if batch_json is not None:
            try:
                alternatives = json.loads(batch_json, parse_constant=_reject_json_constant)
            except (ValueError, RecursionError) as exc:
                print(f"goa state: invalid --simulate-batch JSON: {exc}", file=sys.stderr)
                return 1
            try:
                batch_result = simulate_batch(repo, alternatives, ref=ref,
                                              mode=sim_mode_raw if sim_mode_raw is not None else "correct",
                                              merge_into=merge_into or "")
            except ValueError as exc:
                print(f"goa state: {exc}", file=sys.stderr)
                return 1
            print(json.dumps(batch_result, ensure_ascii=False))
            return 0
        if simulate_specs:
            sim_mode = sim_mode_raw if sim_mode_raw is not None else "correct"
            try:
                parsed_changes = [_parse_simulate_spec(s) for s in simulate_specs]
                sim_res = simulate_state(
                    repo,
                    parsed_changes,
                    ref=ref,
                    mode=sim_mode,
                    merge_into=merge_into or "",
                )
            except ValueError as e:
                print(f"goa state: {e}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(sim_res, ensure_ascii=False))
                return 0
            print(_c("1", f"Simulate ({sim_res['mode']}) {sim_res['ref']}@{sim_res['short']}"))
            for item in sim_res["applied"]:
                print(f"  {item['action']:<10} {item['type']:<11} {item['id']}: "
                      f"{item['old_value']!r} -> {item['new_value']!r}")
            print(f"  invalidated: {', '.join(sim_res['invalidated']) or 'none'}")
            print(f"  kept: {', '.join(sim_res['kept']) or 'none'}")
            if sim_res["semantic_conflicts"]:
                print(f"  semantic_conflicts: {sim_res['semantic_conflicts']}")
            if not sim_res["dependencies"]["ok"]:
                print(f"  dependencies: {sim_res['dependencies']}")
            if "merge_preview" in sim_res:
                mp = sim_res["merge_preview"]
                verdict = "ready" if mp["ready_to_merge"] else "blocked"
                print(f"  merge_preview -> {mp['into']} ({verdict}): "
                      f"conflicts={[c['id'] for c in mp['conflicts']]}, stale={mp['stale']}")
                if "dependencies" in mp:
                    print(f"  merge dependencies: {mp['dependencies']}")
            return 0
        if trace is not None:
            hist_n = 50 if args.history is None else args.history
            try:
                trace_res = trace_lineage(repo, ref=ref, claim_id=trace, history=hist_n)
            except ValueError as e:
                print(f"goa state: {e}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(trace_res, ensure_ascii=False))
                if trace and not trace_res.get("found") and not trace_res.get("timeline"):
                    return 1
                return 0
            if not trace:
                summ = trace_res["summary"]
                print(_c("1", f"Traceability {trace_res['ref']}@{trace_res['short']}")
                      + _c("2", f"  requests={summ['requests']} nodes={summ['nodes']} "
                                f"edges={summ['edges']} verified={summ['verified']}"))
                if summ["unverified"]:
                    print(f"  unverified: {', '.join(summ['unverified'])}")
                for rid, links in trace_res["requests"].items():
                    print(f"  {rid}: decisions={links['decisions']} findings={links['findings']} "
                          f"verified={links['verified']}")
                return 0
            if not trace_res.get("found") and not trace_res.get("timeline"):
                print(f"goa state: claim {trace!r} not found at {ref}@{trace_res['short']}", file=sys.stderr)
                return 1
            status_lbl = trace_res.get("status", "removed")
            print(_c("1", f"Trace {trace_res['id']}@{trace_res['ref']} ({trace_res['short']})")
                  + f"  [{status_lbl}]")
            print(f"  upstream: {', '.join(trace_res['upstream']) or 'none'}")
            print(f"  downstream: {', '.join(trace_res['downstream']) or 'none'}")
            for entry in trace_res["timeline"]:
                print(f"  {entry['short']} {entry['action']:<8} [{entry['status']}] "
                      f"value={entry['value']!r} ({entry['subject']})")
            return 0
        sha = _resolve_commit(repo, ref)
        if not sha:
            print(f"goa state: unknown ref {ref!r} in {args.repo}", file=sys.stderr)
            return 1
        state = repo.read_state(sha)
        if impact:
            trace = state.trace_causes(impact)
            payload = {"ref": ref, "sha": sha, "short": repo.short(sha), **trace}
            if args.json:
                print(json.dumps(payload, ensure_ascii=False))
                return 0 if trace["found"] else 1
            if not trace["found"]:
                print(f"goa state: claim {impact!r} not found at {ref}@{repo.short(sha)}", file=sys.stderr)
                return 1
            print(_c("1", f"Impact {trace['id']}@{ref} ({repo.short(sha)})")
                  + f"  [{trace['status']}] {trace['type']} = {trace['value']!r}")
            if trace.get("from"):
                prov = f"from {trace['from']}"
                if trace.get("corrects"):
                    prov += f" (corrects {trace['corrects']}, prev={trace.get('prev')!r})"
                print(f"  provenance: {prov}")
            print(f"  upstream: {', '.join(trace['upstream']) or 'none'}")
            print(f"  downstream: {', '.join(trace['downstream']) or 'none'}")
            if trace["history"]:
                print(f"  history: {[h['id'] for h in trace['history']]}")
            return 0
        try:
            pol_text = repo.show(sha, "policy.yaml")
        except RuntimeError:
            pol_text = DEFAULT_POLICY
        policy = _policy(pol_text)
        req_branches = sorted(repo.branches("req/"))
        merged_set = repo.merged_into("main", req_branches)
        open_b = [b for b in req_branches if b not in merged_set]
        merged_b = [b for b in req_branches if b in merged_set]
        cancelled_b = sorted(repo.branches("cancelled/"))
        if args.json:
            print(json.dumps({
                "ref": ref,
                "sha": sha,
                "short": repo.short(sha),
                "policy": policy,
                "branches": {"open": open_b, "merged": merged_b, "cancelled": cancelled_b},
                "claims": [c.to_dict() for c in state],
            }, ensure_ascii=False))
            return 0
        print(_c("1", f"State {ref}@{repo.short(sha)}") + _c("2", f"  policy: relation_confidence={policy['relation_confidence']}, intent_change={policy['intent_change']}"))
        print(_c("2", f"Branches  open: {', '.join(open_b) or 'none'} · cancelled: {', '.join(cancelled_b) or 'none'}"))
        claims = list(state)
        print(_c("1", f"Claims ({len(claims)})"))
        colors = {"confirmed": "32", "in_progress": "33", "invalid": "31", "superseded": "2", "conflict": "1;31"}
        for c in claims:
            st = _c(colors.get(c.status, "0"), f"[{c.status}]".ljust(13))
            meta = [f"from {c.from_}"] if c.from_ else []
            if c.depends_on:
                meta.append(f"depends_on: {', '.join(c.depends_on)}")
            if c.corrects:
                meta.append(f"corrects {c.corrects} (was {c.prev!r})")
            if c.alternatives:
                meta.append(f"alternatives: {c.alternatives!r}")
            tail = _c("2", f"  ({'; '.join(meta)})") if meta else ""
            print(f"  {st} {c.type:<11} {c.id} = {c.value!r}{tail}")
        return 0


def _ago(seconds: float) -> str:
    s = max(0, int(seconds))
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= size:
            return f"{s // size}{unit} ago"
    return "just now"


def cmd_resume(args) -> int:
    """The conversations that can be resumed; with a number (or a folder), open the terminal UI on that one."""
    rows = recent.conversations(limit=args.n, exclude=args.exclude)
    if args.json:
        print(json.dumps({"conversations": rows}, ensure_ascii=False))
        return 0
    if args.which:
        if args.which.isdigit():
            i = int(args.which)
            if not 1 <= i <= len(rows):
                print(f"goa resume: no conversation {i} (there {'is' if len(rows) == 1 else 'are'} {len(rows)})",
                      file=sys.stderr)
                return 1
            repo = rows[i - 1]["repo"]
        else:
            repo = os.path.abspath(args.which)
            if _existing_repo(repo) is None:
                print(f"goa resume: no conversation repository at {args.which}", file=sys.stderr)
                return 1
        _log.info("resuming conversation %s", repo)
        return cmd_ui(argparse.Namespace(cmd="resume", llm=args.llm, decision=args.decision, lang=args.lang,
                                         repo=repo, theme=getattr(args, "theme", ""), mock=args.mock), bare=True)
    if not rows:
        print("No conversation to resume yet.")
        return 0
    now = time.time()
    for i, r in enumerate(rows, 1):
        meta = f"{_ago(now - r['updated'])} · {r['requests']} request{'' if r['requests'] == 1 else 's'} · {r['repo']}"
        print(f"{_c('1;35', f'{i:>3}')}  {r['title'] or '(untitled)'}")
        print(_c("2", f"     {meta}"))
    print(_c("2", "\nOpen one: goa resume <number>   (in the terminal UI: /resume)"))
    return 0


def cmd_install(args) -> int:
    from .install import install
    return install(args.bin, args.remove)


def cmd_tools(args) -> int:
    """Show active built-in tools, write/guard mode, and connected MCP servers (never prints secrets)."""
    from .specskill import check_spec_files, describe
    if args.check_specs is not None:
        passed, fails = check_spec_files(args.check_specs)
        for line in passed:
            print(f"  ✓ {line}")
        for line in fails:
            print(f"  ✗ {_c('31', line)}")
        print(f"{len(passed)} spec(s) passed, {len(fails)} failure(s)")
        return 1 if fails or not passed else 0
    info = oauth.tools_info()
    info["skills"] = describe()
    if args.json:
        print(json.dumps(info, ensure_ascii=False))
        return 0
    mode = "read-write (guarded)" if info["writes"] and info["guarded"] else ("read-write" if info["writes"] else "read-only")
    print(_c("1", f"Tools  {mode}") + _c("2", f"  ·  checks {'on' if info['checks'] else 'off'}"))
    print(f"  built-in  {', '.join(info['tools'])}")
    if info["mcp"]:
        print(_c("1", f"MCP servers ({len(info['mcp'])})"))
        for m in info["mcp"]:
            print(f"  ● {m['name']:<20} {m['transport']:<6} {_c('2', m['summary'])}")
    else:
        print(_c("2", "MCP servers  none (set GOA_MCP_CONFIG or pass --mcp-config <path>)"))
    print(_c("1", f"Offline skills ({len(info['skills'])} from JSON specs)") + _c("2", "  ·  add your own with GOA_SPECS"))
    for sk in info["skills"]:
        if "error" in sk:
            print(f"  ✗ {_c('31', sk['error'])}")
        else:
            print(f"  ● {sk['name']:<20} {sk['title']:<22} {_c('2', sk['file'])}")
    return 0


def _any_text() -> None:
    """What the terminal cannot show is shown as another character, and a byte that is no text is read as one: neither
    stops the work half way."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            if getattr(stream, "errors", "") != "replace":
                stream.reconfigure(errors="replace")
        except (AttributeError, OSError, ValueError):   # a stream of a test or another program, or one that is closed
            pass


def main(argv=None) -> int:
    _any_text()
    env.auto_load()
    p = argparse.ArgumentParser(prog="goa", description="Git Ontology Agent: talk to an agent mid-task; "
                                "git branches and an ontology merge every request into one answer. "
                                "Run `goa` alone for the terminal UI.")
    p.add_argument("--version", action="version", version=f"goa {__version__}")
    p.add_argument("--theme", default="", help="color theme: auto, dark, or light (default: auto)")
    sub = p.add_subparsers(dest="cmd")

    def common(sp, repo_default=None, llm_default="auto", decision_default="auto"):
        sp.add_argument("--llm", default=llm_default,
                        help=f"provider[:model] or auto, one of {', '.join(LLMS)} (default {llm_default})")
        sp.add_argument("--decision", default=decision_default,
                        help=f"provider[:model] or auto, one of {', '.join(DECISIONS)} (default {decision_default or 'local, opengateway for OpenGateway'})")
        sp.add_argument("--lang", default="", help="answer language (default: system locale)")
        sp.add_argument("--repo", default=repo_default, help="git repo that stores the conversation")
        sp.add_argument("--theme", default=argparse.SUPPRESS, help="color theme: auto, dark, or light (env GOA_THEME)")
        sp.add_argument("--mcp-config", default="", metavar="PATH",
                        help="MCP servers JSON file (same format as Claude/Preconquer mcp.json; env GOA_MCP_CONFIG)")
        sp.add_argument("--mock", action="store_true",
                        help="simulate the provider APIs (no key, no network); defaults to anthropic + typesafe")
        sp.add_argument("--verbose", action="store_true",
                        help="show the report of every step; without it, steps that take under a second are only in `goa log` (env GOA_VERBOSE)")

    u = sub.add_parser("ui", help="the React terminal UI (what bare `goa` opens)")
    common(u, ".goa")
    u.set_defaults(fn=cmd_ui)
    a = sub.add_parser("ask", help="one shot: send messages, print the answers when the work is merged")
    a.add_argument("message", nargs="*", help="message(s); read from stdin when none are given")
    a.add_argument("--json", action="store_true", help="print JSON lines (same events as goa serve), ending on a done event")
    common(a, ".goa")
    a.set_defaults(fn=cmd_ask)
    c = sub.add_parser("chat", help="interactive session, plain text")
    common(c, ".goa")
    c.set_defaults(fn=cmd_chat)
    sv = sub.add_parser("serve", help="JSON lines over stdin/stdout, for the UI and other front ends",
                        description="The agent over JSON lines on stdin/stdout. End of input finishes the work in "
                                    "progress first and a quit command stops now; both end on a done event that "
                                    "carries the clarifying question still waiting for a reply. If three steps "
                                    "fail in a row at end of input, it gives up: the last line is an error event "
                                    "and the exit code is 1. So does a message that failed and was not sent again "
                                    "and applied before end of input, once the rest of the work is done.")
    common(sv, ".goa")
    sv.add_argument("--history", type=int, default=HISTORY_LIMIT, metavar="N",
                    help=f"answers replayed at start (default {HISTORY_LIMIT}; 0 = none)")
    sv.set_defaults(fn=cmd_serve)
    m = sub.add_parser("mcp", help="serve GOA tools to local MCP clients over stdio")
    common(m)
    m.set_defaults(fn=cmd_mcp)
    au = sub.add_parser("auth", help="list sign-ins and API keys; --use saves the default")
    au.add_argument("--use", metavar="PROVIDER", help="save the default --llm (e.g. claude-code, codex, openrouter)")
    au.add_argument("--json", action="store_true", help="machine-readable")
    au.set_defaults(fn=cmd_auth)
    li = sub.add_parser("login", help="sign in with Claude Code or Codex (opens the browser)")
    li.add_argument("tool", choices=("claude", "codex"))
    li.set_defaults(fn=cmd_login)
    lo = sub.add_parser("logout", help="sign out of Claude Code or Codex")
    lo.add_argument("tool", choices=("claude", "codex", "claude-code"))
    lo.add_argument("--json", action="store_true", help="machine-readable")
    lo.set_defaults(fn=cmd_logout)
    d = sub.add_parser("demo", help="replay a spec scenario (offline by default)")
    d.add_argument("--scenario", choices=sorted(SCENARIOS), default="budget")
    d.add_argument("--delay", type=_delay, default=os.environ.get("GOA_DEMO_DELAY") or None, metavar="SECONDS",
                   help="pause between turns, half of it before each answer "
                        "(env GOA_DEMO_DELAY; default 0.8 on a terminal, 0 otherwise)")
    common(d, llm_default=os.environ.get("GOA_LLM", "offline"), decision_default=os.environ.get("GOA_DECISION"))
    d.set_defaults(fn=cmd_demo)
    be = sub.add_parser("bench", help="OpenAI-compatible server so tool-use benchmarks (MultiVerse) can run GOA")
    be.add_argument("--llm", default=os.environ.get("GOA_LLM", "openrouter"),
                    help="OpenAI-compatible upstream that calls the tools: openai, xai, meta, openrouter or opengateway[:model]")
    be.add_argument("--upstream", default="", metavar="URL",
                    help="any Chat Completions base URL instead (e.g. http://127.0.0.1:8000/v1); key in GOA_UPSTREAM_API_KEY")
    be.add_argument("--model", default="", help="model name for --upstream")
    be.add_argument("--decision", help="route turns with this judge (default local, or OpenGateway with --llm opengateway)")
    be.add_argument("--lang", default="en", help="language of the GOA ledger (default en)")
    be.add_argument("--repo", default="", help="folder for the per-conversation git repos (default: a temp folder)")
    be.add_argument("--host", default="127.0.0.1")
    be.add_argument("--port", type=int, default=8777, help="MultiVerse looks for a self-served model here (default 8777)")
    be.add_argument("--token", default="", help="Bearer token required on requests (default: GOA_BENCH_TOKEN or random)")
    be.add_argument("--print-config", action="store_true",
                    help="print the MultiVerse model file (multiverse/model_registry/configs/goa.json) and exit")
    be.add_argument("--alias", default="goa", help="alias in the printed model file, for --agent_model")
    be.set_defaults(fn=cmd_bench)
    lg = sub.add_parser("log", help="show the conversation as a git graph")
    lg.add_argument("--repo", default=".goa")
    lg.add_argument("-n", type=int, default=60)
    lg.set_defaults(fn=cmd_log)
    st = sub.add_parser("state", help="inspect ontology claims, branches, and policy at a ref or commit")
    st.add_argument("--repo", default=".goa")
    st.add_argument("--history", type=int, help="audit up to N first-parent commits, newest first")
    st.add_argument("--audit", action="store_true", help="audit dependencies at each requested ref")
    st.add_argument("--redundant", action="store_true", help="include redundant transitive edges in --audit")
    st.add_argument("--merge-preview", nargs="?", const="", default=None, metavar="BRANCH",
                    help="preview 3-way merge of a request branch into main without changing Git refs")
    st.add_argument("--impact", metavar="CLAIM_ID",
                    help="trace upstream causes, provenance, and downstream impact of a claim")
    st.add_argument("--simulate", action="append", metavar="SPEC",
                    help="simulate counterfactual claim changes ([Type:]claim.id=value, repeatable) without editing Git")
    st.add_argument("--simulate-batch", metavar="JSON",
                    help="compare a JSON array of named change sets against one ref (returns JSON)")
    st.add_argument("--mode", default=None, metavar="MODE",
                    help="simulation mode for --simulate or --simulate-batch: correct or supplement (default: correct)")
    st.add_argument("--merge-into", default=None, metavar="REF",
                    help="preview 3-way merge of simulated results into REF (e.g. main)")
    st.add_argument("--trace", nargs="?", const="", default=None, metavar="CLAIM_ID",
                    help="trace requirement-to-verification graph, or first-parent Git commit lineage of CLAIM_ID")
    st.add_argument("--safety", action="store_true",
                    help="audit dependencies, semantic conflicts, counterfactual assumption impact, and unresolved issues")
    st.add_argument("--min-confidence", type=float, default=None, metavar="FLOAT",
                    help="minimum confidence threshold in [0.0, 1.0] for --safety (default: 0.7)")
    st.add_argument("--required", action="append", metavar="CLAIM_ID",
                    help="required claim ID that must exist for --safety (repeatable)")
    st.add_argument("--ref", action="append", help="branch or commit sha to inspect (default: main)")
    st.add_argument("--json", action="store_true", help="machine-readable JSON")
    st.set_defaults(fn=cmd_state)
    rs = sub.add_parser("resume", help="list earlier conversations; goa resume <number> opens one in the terminal UI")
    rs.add_argument("which", nargs="?", default="", help="the number from the list, or a conversation folder")
    rs.add_argument("-n", type=int, default=20, help="how many to list (default 20)")
    rs.add_argument("--exclude", default="", metavar="REPO", help="leave this conversation out (the one already open)")
    rs.add_argument("--json", action="store_true", help="machine-readable")
    common(rs)
    rs.set_defaults(fn=cmd_resume)
    ins = sub.add_parser("install", help="put the `goa` command on PATH (no pip needed)")
    ins.add_argument("--bin", metavar="DIR", help="folder for the command (default: ~/.local/bin or ~/bin on PATH)")
    ins.add_argument("--remove", action="store_true", help="remove the command goa install wrote")
    ins.set_defaults(fn=cmd_install)
    tl = sub.add_parser("tools", help="show active built-in tools and connected MCP servers")
    tl.add_argument("--mcp-config", default="", metavar="PATH", help="MCP servers JSON file (env GOA_MCP_CONFIG)")
    tl.add_argument("--json", action="store_true", help="machine-readable JSON")
    tl.add_argument("--check-specs", nargs="*", default=None, metavar="PATH",
                    help="check that each JSON spec reads its own `examples` as expected (default: built-in and GOA_SPECS)")
    tl.set_defaults(fn=cmd_tools)
    args = p.parse_args(argv)
    raw_theme = getattr(args, "theme", "") or ""
    if raw_theme:
        norm_theme = theme.normalize_mode(raw_theme)
        if norm_theme is None:
            print(f"goa: unknown theme {raw_theme!r}; pick one of {', '.join(theme.MODES)}", file=sys.stderr)
            return 2
        args.theme = norm_theme
        theme.set_session_mode(norm_theme)
    else:
        theme.set_session_mode(None)
    if getattr(args, "mcp_config", ""):
        os.environ["GOA_MCP_CONFIG"] = os.path.abspath(args.mcp_config)
    if args.cmd is None:   # bare `goa`: the terminal UI on a terminal, help otherwise
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            p.print_help()
            return 2
        return cmd_ui(argparse.Namespace(cmd=None, llm="auto", decision="auto", lang="", repo=".goa",
                                         theme=raw_theme and args.theme or "", mock=False),
                      bare=True)
    try:
        return args.fn(args)
    except ConversationBusy as e:  # another process kept the conversation locked: one line, never a traceback
        _log.error("%s", e)
        print(f"goa: {e}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError) as e:
        if isinstance(e, BrokenPipeError) or not excuse.unwritable(e):
            raise
        _log.error("cannot write: %s", e)
        print(f"goa: {excuse.why(e, None, i18n.detect(getattr(args, 'lang', '') or ''))}.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
