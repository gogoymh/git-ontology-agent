"""Sign-in providers: your Claude or ChatGPT subscription, through the official CLIs.

    --llm claude-code   runs `claude -p` (Claude Code), signed in with `claude auth login`
    --llm codex         runs `codex exec` (Codex CLI), signed in with `codex login`

goa never reads, copies or stores an OAuth token. The official CLI signs in, keeps its own
credentials and refreshes them; goa only hands it a prompt on stdin and reads the reply.
Tests and `--mock` swap `runner`, so this path runs with no binary and no network.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import log
from .llm import LLM, parse_json

_log = log.get("oauth")

TIMEOUT = 300.0
WORK_TIMEOUT = 900.0   # a work step that edits files and runs commands takes longer than a reply
KILL_GRACE = 0.5       # seconds after SIGTERM before escalating to SIGKILL on a cancelled CLI
READ_TOOLS = ("Read", "Glob", "Grep")   # what a work step may use in the user's folder when writing is off
WORK_TOOLS = READ_TOOLS + ("Edit", "Write", "Bash")   # reading and changing the folder, and running its commands
MAX_TURNS = 32
# A sign-in provider must bill the subscription, never an API key that happens to sit in .env.
_DROP = {"claude": ("ANTHROPIC_API_KEY",), "codex": ("OPENAI_API_KEY",)}
INSTALL = {"claude": "curl -fsSL https://claude.ai/install.sh | bash   (or: npm i -g @anthropic-ai/claude-code)",
           "codex": "npm i -g @openai/codex   (or: brew install codex)"}

Run = Callable[[List[str], str, float, str, Dict[str, str]], Tuple[int, str, str]]


class Cancelled(Exception):
    """Raised when an in-flight CLI or model call is aborted because its task was cancelled or changed."""


_current_cancel: contextvars.ContextVar[Optional["CancelToken"]] = contextvars.ContextVar("goa_cancel", default=None)


def current_cancel() -> Optional["CancelToken"]:
    """The CancelToken active in the current execution context, or None."""
    return _current_cancel.get()


@contextlib.contextmanager
def cancel_scope(token: Optional["CancelToken"]) -> Iterator[Optional["CancelToken"]]:
    """Bind `token` as the active cancellation scope for CLI/model calls in this context."""
    tok = _current_cancel.set(token)
    try:
        yield token
    finally:
        _current_cancel.reset(tok)


def _terminate_proc(p: subprocess.Popen, force: bool = False) -> None:
    """Send SIGTERM (or SIGKILL when `force=True`) to `p` and its process group if still running."""
    if p.poll() is not None:
        return
    sig = signal.SIGKILL if force else signal.SIGTERM
    if os.name != "nt":
        try:
            os.killpg(p.pid, sig)
            return
        except ProcessLookupError:
            return
        except PermissionError:
            pass
    try:
        p.kill() if force else p.terminate()
    except OSError:
        pass


class CancelToken:
    """Thread-safe cancellation handle for an in-flight work step.

    CLI subprocesses started while this token is active via `cancel_scope()` register here.
    Calling `cancel()` immediately terminates all registered process groups and escalates to
    SIGKILL after `KILL_GRACE` seconds if any ignore SIGTERM."""

    def __init__(self, label: str = ""):
        self.label = label
        self.reason = ""
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._procs: List[subprocess.Popen] = []
        self._timers: Dict[int, threading.Timer] = {}

    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: float) -> bool:
        return self._event.wait(timeout)

    def register(self, p: subprocess.Popen) -> None:
        with self._lock:
            if not self._event.is_set():
                self._procs.append(p)
                return
            reason = self.reason or "cancelled"
        _log.info("killing newly started CLI pid=%s for %s (%s)", p.pid, self.label or "step", reason)
        _terminate_proc(p, force=False)
        try:
            p.wait(timeout=KILL_GRACE)
        except subprocess.TimeoutExpired:
            _terminate_proc(p, force=True)
            try:
                p.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
        raise Cancelled(reason)

    def unregister(self, p: subprocess.Popen) -> None:
        with self._lock:
            if p in self._procs:
                self._procs.remove(p)
            timer = self._timers.pop(id(p), None)
        if timer is not None:
            timer.cancel()

    def cancel(self, reason: str = "") -> bool:
        """Mark cancelled and immediately terminate registered CLI processes. Returns True on first cancel."""
        with self._lock:
            if self._event.is_set():
                return False
            self.reason = reason or "cancelled"
            self._event.set()
            procs = list(self._procs)
            for p in procs:
                if p.poll() is None:
                    timer = threading.Timer(KILL_GRACE, _terminate_proc, args=(p, True))
                    timer.daemon = True
                    self._timers[id(p)] = timer
                    timer.start()
        if procs:
            _log.info("cancelling %d running CLI process(es) for %s (%s)", len(procs),
                      self.label or "step", self.reason)
        for p in procs:
            _terminate_proc(p, force=False)
        return True


def binary(tool: str) -> str:
    """`claude` or `codex`, overridable with GOA_CLAUDE_BIN / GOA_CODEX_BIN."""
    return os.environ.get(f"GOA_{tool.upper()}_BIN") or tool


def _subprocess(argv: List[str], stdin: str, timeout: float, cwd: str, env: Dict[str, str]) -> Tuple[int, str, str]:
    token = current_cancel()
    if token is not None and token.is_cancelled():
        raise Cancelled(token.reason or "cancelled")
    exe = shutil.which(argv[0])
    if not exe:
        tool = "codex" if "codex" in os.path.basename(argv[0]) else "claude"
        raise RuntimeError(f"{argv[0]} is not installed. Install it: {INSTALL[tool]}")
    popen_kw: Dict[str, Any] = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "cwd": cwd,
        "env": env,
    }
    if os.name != "nt":
        popen_kw["start_new_session"] = True
    with subprocess.Popen([exe, *argv[1:]], **popen_kw) as p:
        if token is not None:
            token.register(p)
        try:
            try:
                out, err = p.communicate(input=stdin, timeout=timeout)
            except subprocess.TimeoutExpired:
                _terminate_proc(p, force=True)
                p.communicate()
                if token is not None and token.is_cancelled():
                    raise Cancelled(token.reason or "cancelled") from None
                raise
            except OSError:
                if token is not None and token.is_cancelled():
                    _terminate_proc(p, force=True)
                    try:
                        p.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
                    raise Cancelled(token.reason or "cancelled") from None
                raise
        finally:
            if token is not None:
                token.unregister(p)
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        return p.returncode, out, err


runner: Run = _subprocess


def writes() -> bool:
    """Whether a work step may change the user's folder (on unless GOA_WRITE=0, then it only reads)."""
    return os.environ.get("GOA_WRITE", "1").strip().lower() not in ("0", "false", "no", "off")


def work_tools() -> Tuple[str, ...]:
    return WORK_TOOLS if writes() else READ_TOOLS

_quiet_dir: Optional[str] = None
_lock = threading.Lock()


def _cwd() -> str:
    """An empty folder to run in, so no project CLAUDE.md / AGENTS.md leaks into the prompt."""
    global _quiet_dir
    with _lock:
        if not _quiet_dir or not os.path.isdir(_quiet_dir):
            _quiet_dir = tempfile.mkdtemp(prefix="goa-signin-")
    return _quiet_dir


def _env(tool: str) -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _DROP[tool]}
    dropped = [k for k in _DROP[tool] if k in os.environ]
    if dropped:
        _log.debug("%s runs without %s so it uses the sign-in", tool, ", ".join(dropped))
    return env


def _tail(text: str, n: int = 300) -> str:
    text = (text or "").strip()
    return text[-n:] if len(text) > n else text


class ClaudeCode(LLM):
    """Claude through Claude Code's print mode. Structured output uses `--json-schema`.

    Routing and replies run with no tools in an empty folder. A work step runs in the user's working folder
    with WORK_TOOLS: it reads, changes files and runs commands there (READ_TOOLS only when GOA_WRITE=0)."""
    name, offline, reads = "claude-code", False, True

    def __init__(self, model: str = "sonnet"):
        self.model = model
        self.effort = os.environ.get("GOA_CLAUDE_CODE_EFFORT", "")   # "" = Claude Code's own default; `/effort` sets it

    def command(self, system: str, schema: Optional[Dict[str, Any]] = None, folder: str = "") -> List[str]:
        tools = ",".join(work_tools()) if folder else ""
        argv = [binary("claude"), "-p", "--output-format", "json", "--model", self.model,
                "--system-prompt", system, "--tools", tools, "--no-session-persistence",
                "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
        if self.effort:
            argv += ["--effort", self.effort]
        if folder:
            argv += ["--allowedTools", tools, "--max-turns", str(MAX_TURNS)]
        if schema:
            argv += ["--json-schema", json.dumps(schema)]
        return argv

    def complete(self, system, prompt, schema=None, max_tokens=1024, folder=""):
        token = current_cancel()
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        argv = self.command(system, schema, folder)
        code, out, err = runner(argv, prompt, WORK_TIMEOUT if folder else TIMEOUT, folder or _cwd(), _env("claude"))
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        try:
            data = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        except ValueError:
            data = {}
        if not data or data.get("is_error") or code != 0:
            why = data.get("result") or _tail(err) or _tail(out) or f"exit {code}"
            _log.warning("claude-code failed (exit %s): %s", code, why)
            raise RuntimeError(f"Claude Code: {why}. Sign in with `goa login claude`.")
        _log.debug("claude-code/%s ok turns=%s cost_usd=%s folder=%s", self.model, data.get("num_turns"),
                   data.get("total_cost_usd"), bool(folder))
        if schema and data.get("structured_output") is not None:
            return json.dumps(data["structured_output"], ensure_ascii=False)
        return str(data.get("result") or "")

    def work(self, system, prompt, schema, max_tokens=1024, folder=""):
        if not folder or not os.path.isdir(folder):
            return self.json(system, prompt, schema, max_tokens)
        _log.info("claude-code work step %s %s", "reads and writes" if writes() else "reads", folder)
        return parse_json(self.complete(system, prompt, schema, max_tokens, folder))


def strict(schema: Dict[str, Any]) -> Dict[str, Any]:
    """OpenAI strict schemas: every object closed, every property required."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if out.get("type") == "object":
        props = {k: strict(v) for k, v in (out.get("properties") or {}).items()}
        out.update(properties=props, required=list(props), additionalProperties=False)
    if "items" in out:
        out["items"] = strict(out["items"])
    return out


class Codex(LLM):
    """GPT through `codex exec`: no session files, reply read from `-o`. Read-only sandbox, except a work step
    in the user's folder, which may write there (workspace-write) unless GOA_WRITE=0."""
    name, offline, reads = "codex", False, True

    def __init__(self, model: str = ""):
        self.model = model or "default"
        self._model = model
        self.effort = os.environ.get("GOA_CODEX_EFFORT", "low")   # model_reasoning_effort; `/effort` sets it

    def command(self, out_file: str, schema_file: str = "", write: bool = False) -> List[str]:
        sandbox = "workspace-write" if write else "read-only"
        argv = [binary("codex"), "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", sandbox,
                "--ignore-rules", "--color", "never", "-o", out_file]
        if self._model:
            argv += ["-m", self._model]
        if self.effort:
            argv += ["-c", f'model_reasoning_effort="{self.effort}"']
        if schema_file:
            argv += ["--output-schema", schema_file]
        return argv + ["-"]

    @staticmethod
    def stdin(system: str, prompt: str) -> str:
        return f"<instructions>\n{system}\n</instructions>\n\n{prompt}"

    def complete(self, system, prompt, schema=None, max_tokens=1024, folder=""):
        token = current_cancel()
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        with tempfile.TemporaryDirectory(prefix="goa-codex-") as d:
            out_file, schema_file = os.path.join(d, "reply.txt"), ""
            if schema:
                schema_file = os.path.join(d, "schema.json")
                with open(schema_file, "w", encoding="utf-8") as f:
                    json.dump(strict(schema), f)
            argv = self.command(out_file, schema_file, bool(folder) and writes())
            code, out, err = runner(argv, self.stdin(system, prompt), WORK_TIMEOUT if folder else TIMEOUT,
                                    folder or _cwd(), _env("codex"))
            if token is not None and token.is_cancelled():
                raise Cancelled(token.reason or "cancelled")
            text = ""
            if os.path.isfile(out_file):
                with open(out_file, encoding="utf-8") as f:
                    text = f.read().strip()
        if code != 0 or not text:
            why = _tail(err) or _tail(out) or f"exit {code}"
            _log.warning("codex failed (exit %s): %s", code, why)
            raise RuntimeError(f"Codex: {why}. Sign in with `goa login codex`.")
        _log.debug("codex/%s ok chars=%d folder=%s", self.model, len(text), bool(folder))
        return text

    def work(self, system, prompt, schema, max_tokens=1024, folder=""):
        """A work step moves codex into the user's folder, where its sandbox lets it write (GOA_WRITE=0: read)."""
        if not folder or not os.path.isdir(folder):
            return self.json(system, prompt, schema, max_tokens)
        _log.info("codex work step %s %s", "reads and writes" if writes() else "reads", folder)
        return parse_json(self.complete(system, prompt, schema, max_tokens, folder))


# --- sign-in status ---------------------------------------------------------------
def _probe(argv: List[str]) -> Tuple[int, str]:
    try:
        code, out, err = _subprocess(argv, "", 20.0, _cwd(), dict(os.environ))
        return code, (out or "") + (err or "")
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def claude_status() -> Dict[str, Any]:
    """{installed, ready, detail}; never returns the account e-mail or org."""
    if not shutil.which(binary("claude")):
        return {"installed": False, "ready": False, "detail": "not installed"}
    code, text = _probe([binary("claude"), "auth", "status", "--json"])
    try:
        data = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        data = {}
    if not data.get("loggedIn"):
        return {"installed": True, "ready": False, "detail": "signed out"}
    plan = data.get("subscriptionType") or ""
    if data.get("authMethod") == "claude.ai":
        detail = f"Claude {plan.capitalize()} subscription".replace("  ", " ") if plan else "Claude subscription"
    else:
        detail = "Anthropic Console account"
    return {"installed": True, "ready": True, "detail": detail}


def codex_status() -> Dict[str, Any]:
    if not shutil.which(binary("codex")):
        return {"installed": False, "ready": False, "detail": "not installed"}
    code, text = _probe([binary("codex"), "login", "status"])
    low = text.lower()
    if code != 0 or "not logged in" in low or "logged in" not in low:
        return {"installed": True, "ready": False, "detail": "signed out"}
    return {"installed": True, "ready": True, "detail": "ChatGPT sign-in" if "chatgpt" in low else "OpenAI API key"}


def status() -> Dict[str, Dict[str, Any]]:
    """Both probes at once (each starts a CLI, which takes about a second)."""
    out: Dict[str, Dict[str, Any]] = {}
    threads = [threading.Thread(target=lambda k=k, f=f: out.__setitem__(k, f()))
               for k, f in (("claude-code", claude_status), ("codex", codex_status))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _log.info("sign-in status %s", {k: (v["ready"], v["detail"]) for k, v in out.items()})
    return out


def login(tool: str) -> int:
    """Hand the terminal to the official sign-in flow (browser OAuth)."""
    argv = {"claude": [binary("claude"), "auth", "login"], "codex": [binary("codex"), "login"]}[tool]
    exe = shutil.which(argv[0])
    if not exe:
        print(f"{argv[0]} is not installed. Install it first:\n  {INSTALL[tool]}")
        return 1
    _log.info("starting %s sign-in", tool)
    return subprocess.call([exe, *argv[1:]])
