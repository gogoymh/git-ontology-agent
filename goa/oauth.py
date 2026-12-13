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
import re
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
ProgressCallback = Callable[[str], None]

_progress_local = threading.local()


def _current_progress() -> Optional[ProgressCallback]:
    stack = getattr(_progress_local, "stack", None)
    return stack[-1] if stack else None


@contextlib.contextmanager
def on_progress(fn: Optional[ProgressCallback]) -> Iterator[None]:
    """Bind a per-thread progress callback for sign-in CLI calls inside this block."""
    if fn is None:
        yield
        return
    stack = getattr(_progress_local, "stack", None)
    if stack is None:
        stack = []
        _progress_local.stack = stack
    stack.append(fn)
    try:
        yield
    finally:
        stack.pop()


def _short_path(path: str) -> str:
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    return "/".join(parts[-2:]) if len(parts) > 2 else "/".join(parts)


def _brief(text: str, limit: int = 72) -> str:
    for line in str(text or "").splitlines():
        clean = " ".join(line.split())
        if clean:
            return clean if len(clean) <= limit else clean[:limit - 1].rstrip() + "…"
    return ""


def _describe_tool(name: str, inp: Any) -> str:
    args = inp if isinstance(inp, dict) else {}
    if name in ("Read", "Edit", "Write"):
        p = _short_path(args.get("file_path") or args.get("path") or "")
        return f"{name} {p}" if p else name
    if name in ("Glob", "Grep"):
        pat = _brief(args.get("pattern") or "", 56)
        return f"{name} {pat}" if pat else name
    if name == "Bash":
        desc = _brief(args.get("description") or args.get("command") or "", 64)
        return f"Bash: {desc}" if desc else "Bash"
    for key in ("file_path", "path", "pattern", "command", "query", "url"):
        if args.get(key):
            return f"{name}: {_brief(args[key], 56)}"
    return name or "working…"


def parse_progress(line: str) -> Optional[str]:
    """Turn one JSONL line from `claude --output-format stream-json` or `codex exec --json` into a short status."""
    raw = (line or "").strip()
    if not raw or not raw.startswith("{"):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("type")
    if kind == "assistant":
        content = (data.get("message") or {}).get("content")
        if isinstance(content, list):
            tool_note = None
            text_note = None
            has_thinking = False
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "tool_use":
                    tool_note = _describe_tool(str(block.get("name") or ""), block.get("input"))
                elif btype == "text":
                    t = str(block.get("text") or "").strip()
                    if t and not t.startswith(("{", "[")):
                        text_note = _brief(t)
                elif btype == "thinking":
                    has_thinking = True
            return tool_note or text_note or ("thinking…" if has_thinking else None)
    elif kind == "content_block_start":
        cb = data.get("content_block") or {}
        if isinstance(cb, dict):
            if cb.get("type") == "tool_use" and cb.get("name"):
                return _describe_tool(str(cb["name"]), cb.get("input"))
            if cb.get("type") == "thinking":
                return "thinking…"
    elif kind in ("item.started", "item.completed"):
        item = data.get("item") or {}
        if not isinstance(item, dict):
            return None
        itype = item.get("type")
        if itype == "command_execution" and kind == "item.started":
            cmd = _brief(item.get("command") or "", 64)
            return f"Bash: {cmd}" if cmd else "running command…"
        if itype == "file_change":
            changes = item.get("changes") or []
            p = _short_path(changes[0].get("path", "")) if changes and isinstance(changes[0], dict) else ""
            return f"Edit {p}" if p else "editing files…"
        if itype == "mcp_tool_call" and kind == "item.started":
            return _describe_tool(str(item.get("tool") or "tool"), item.get("arguments"))
        if itype == "web_search" and kind == "item.started":
            q = _brief(item.get("query") or "", 60)
            return f"Search: {q}" if q else "searching…"
        if itype == "reasoning":
            return _brief(str(item.get("text") or "")) or "thinking…"
        if itype == "agent_message":
            t = str(item.get("text") or "").strip()
            if t and not t.startswith(("{", "[")):
                return _brief(t)
    elif kind == "turn.started":
        return "thinking…"
    return None


def _line_handler(sink: Optional[ProgressCallback]) -> Optional[Callable[[str], None]]:
    if sink is None:
        return None
    last = [""]

    def handle(line: str) -> None:
        note = parse_progress(line)
        if note and note != last[0]:
            last[0] = note
            _log.debug("progress: %s", note)
            try:
                sink(note)
            except Exception as exc:
                _log.debug("progress callback ignored error: %s", exc)

    return handle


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


_TOOLS = ("claude", "codex")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}$")
_EFFORT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")


def _validate_tool(tool: str) -> str:
    if tool not in _TOOLS:
        raise ValueError(f"unsupported sign-in tool: {tool!r}")
    return tool


def _validate_binary(value: str, tool: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"empty binary for {tool}")
    if value.startswith("-") or any(ord(ch) < 32 or ch == "\x7f" for ch in value):
        raise ValueError(f"invalid binary for {tool}: {value!r}")
    return value


def _validate_model(model: str, allow_empty: bool = False) -> str:
    if not model and allow_empty:
        return ""
    if not isinstance(model, str) or not _MODEL_RE.match(model):
        raise ValueError(f"invalid model name: {model!r}")
    return model


def _validate_effort(effort: str) -> str:
    if not effort:
        return ""
    if not isinstance(effort, str) or not _EFFORT_RE.match(effort):
        raise ValueError(f"invalid effort value: {effort!r}")
    return effort


def binary(tool: str) -> str:
    """`claude` or `codex`, overridable with GOA_CLAUDE_BIN / GOA_CODEX_BIN."""
    _validate_tool(tool)
    raw = os.environ.get(f"GOA_{tool.upper()}_BIN") or tool
    return _validate_binary(raw, tool)


def _subprocess(argv: List[str], stdin: str, timeout: float, cwd: str, env: Dict[str, str],
                on_line: Optional[Callable[[str], None]] = None) -> Tuple[int, str, str]:
    if not argv or not isinstance(argv[0], str) or not argv[0]:
        raise ValueError("empty subprocess argv")
    if any("\x00" in str(a) for a in argv):
        raise ValueError("subprocess argv contains NUL byte")
    if cwd and ("\x00" in cwd or not os.path.isdir(cwd)):
        raise ValueError(f"invalid subprocess cwd: {cwd!r}")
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
        "bufsize": 1,
        "cwd": cwd,
        "env": env,
    }
    if os.name != "nt":
        popen_kw["start_new_session"] = True
    proc = subprocess.Popen([exe, *argv[1:]], **popen_kw)
    if token is not None:
        token.register(proc)
    out_lines: List[str] = []
    err_lines: List[str] = []
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        _terminate_proc(proc, force=True)

    def _feed_stdin() -> None:
        assert proc.stdin is not None
        try:
            if stdin:
                proc.stdin.write(stdin)
        except OSError:
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        try:
            for line in proc.stderr:
                err_lines.append(line)
        except OSError:
            pass

    timer = threading.Timer(timeout, _kill) if timeout and timeout > 0 else None
    if timer:
        timer.daemon = True
        timer.start()
    writer = threading.Thread(target=_feed_stdin, daemon=True)
    err_reader = threading.Thread(target=_drain_stderr, daemon=True)
    writer.start()
    err_reader.start()
    try:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                out_lines.append(line)
                if on_line is not None:
                    try:
                        on_line(line)
                    except Exception as exc:
                        _log.debug("on_line callback ignored error: %s", exc)
            proc.wait()
        except OSError:
            if token is not None and token.is_cancelled():
                _terminate_proc(proc, force=True)
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
                raise Cancelled(token.reason or "cancelled") from None
            raise
    finally:
        if timer:
            timer.cancel()
        if token is not None:
            token.unregister(proc)
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        writer.join(timeout=2.0)
        err_reader.join(timeout=2.0)
    out_text, err_text = "".join(out_lines), "".join(err_lines)
    if token is not None and token.is_cancelled():
        raise Cancelled(token.reason or "cancelled")
    if timed_out.is_set():
        _log.warning("sign-in CLI timed out after %.1fs: %s", timeout, argv[0])
        raise subprocess.TimeoutExpired([exe, *argv[1:]], timeout, output=out_text, stderr=err_text)
    return proc.returncode, out_text, err_text


runner: Run = _subprocess


def _run(argv: List[str], stdin: str, timeout: float, cwd: str, env: Dict[str, str],
         on_line: Optional[Callable[[str], None]] = None) -> Tuple[int, str, str]:
    if runner is _subprocess:
        return _subprocess(argv, stdin, timeout, cwd, env, on_line=on_line)
    code, out, err = runner(argv, stdin, timeout, cwd, env)
    if on_line is not None and out:
        for line in out.splitlines():
            on_line(line)
    return code, out, err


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
        self.model = _validate_model(model)
        raw_effort = os.environ.get("GOA_CLAUDE_CODE_EFFORT") or os.environ.get("GOA_EFFORT") or ""
        self.effort = _validate_effort(raw_effort.strip().lower() if raw_effort else "")   # "" = Claude Code's own default; `/effort` sets it

    def command(self, system: str, schema: Optional[Dict[str, Any]] = None, folder: str = "") -> List[str]:
        model = _validate_model(self.model)
        effort = _validate_effort(self.effort)
        tools = ",".join(work_tools()) if folder else ""
        argv = [binary("claude"), "-p", "--output-format", "stream-json", "--verbose", "--model", model,
                "--system-prompt", system, "--tools", tools, "--no-session-persistence",
                "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
        if effort:
            argv += ["--effort", effort]
        if folder:
            argv += ["--allowedTools", tools, "--max-turns", str(MAX_TURNS)]
        if schema:
            argv += ["--json-schema", json.dumps(schema)]
        return argv

    @staticmethod
    def _result(out: str) -> Dict[str, Any]:
        last_obj: Dict[str, Any] = {}
        result_obj: Dict[str, Any] = {}
        for line in (out or "").splitlines():
            raw = line.strip()
            if not raw or not raw.startswith("{"):
                continue
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if isinstance(obj, dict):
                last_obj = obj
                if obj.get("type") == "result":
                    result_obj = obj
        return result_obj or last_obj

    def complete(self, system, prompt, schema=None, max_tokens=1024, folder="",
                 on_progress: Optional[ProgressCallback] = None):
        token = current_cancel()
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        argv = self.command(system, schema, folder)
        sink = on_progress or _current_progress()
        code, out, err = _run(argv, prompt, WORK_TIMEOUT if folder else TIMEOUT, folder or _cwd(),
                              _env("claude"), on_line=_line_handler(sink))
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        data = self._result(out)
        if not data or data.get("is_error") or code != 0:
            why = data.get("result") or _tail(err) or _tail(out) or f"exit {code}"
            _log.warning("claude-code failed (exit %s): %s", code, why)
            raise RuntimeError(f"Claude Code: {why}. Sign in with `goa login claude`.")
        _log.debug("claude-code/%s ok turns=%s cost_usd=%s folder=%s", self.model, data.get("num_turns"),
                   data.get("total_cost_usd"), bool(folder))
        if schema and data.get("structured_output") is not None:
            return json.dumps(data["structured_output"], ensure_ascii=False)
        return str(data.get("result") or "")

    def work(self, system, prompt, schema, max_tokens=1024, folder="",
             on_progress: Optional[ProgressCallback] = None):
        if not folder or not os.path.isdir(folder):
            return parse_json(self.complete(system, prompt, schema, max_tokens, on_progress=on_progress))
        _log.info("claude-code work step %s %s", "reads and writes" if writes() else "reads", folder)
        return parse_json(self.complete(system, prompt, schema, max_tokens, folder, on_progress=on_progress))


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
        self._model = _validate_model(model, allow_empty=True)
        self.model = self._model or "default"
        raw_effort = os.environ.get("GOA_CODEX_EFFORT")
        if not raw_effort:
            generic = (os.environ.get("GOA_EFFORT") or "").strip().lower()
            raw_effort = "xhigh" if generic == "max" else (generic or "low")
        self.effort = _validate_effort(raw_effort)   # model_reasoning_effort; `/effort` sets it

    def command(self, out_file: str, schema_file: str = "", write: bool = False) -> List[str]:
        model = _validate_model(self._model, allow_empty=True)
        effort = _validate_effort(self.effort)
        sandbox = "workspace-write" if write else "read-only"
        argv = [binary("codex"), "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", sandbox,
                "--ignore-rules", "--color", "never", "-o", out_file]
        if model:
            argv += ["-m", model]
        if effort:
            argv += ["-c", f'model_reasoning_effort="{effort}"']
        if schema_file:
            argv += ["--output-schema", schema_file]
        return argv + ["-"]

    @staticmethod
    def stdin(system: str, prompt: str) -> str:
        return f"<instructions>\n{system}\n</instructions>\n\n{prompt}"

    def complete(self, system, prompt, schema=None, max_tokens=1024, folder="",
                 on_progress: Optional[ProgressCallback] = None):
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
            sink = on_progress or _current_progress()
            code, out, err = _run(argv, self.stdin(system, prompt), WORK_TIMEOUT if folder else TIMEOUT,
                                  folder or _cwd(), _env("codex"), on_line=_line_handler(sink))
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

    def work(self, system, prompt, schema, max_tokens=1024, folder="",
             on_progress: Optional[ProgressCallback] = None):
        """A work step moves codex into the user's folder, where its sandbox lets it write (GOA_WRITE=0: read)."""
        if not folder or not os.path.isdir(folder):
            return parse_json(self.complete(system, prompt, schema, max_tokens, on_progress=on_progress))
        _log.info("codex work step %s %s", "reads and writes" if writes() else "reads", folder)
        return parse_json(self.complete(system, prompt, schema, max_tokens, folder, on_progress=on_progress))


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


PROVIDER_FOR_TOOL = {"claude": "claude-code", "codex": "codex"}
TOOL_FOR_PROVIDER = {"claude-code": "claude", "codex": "codex"}


def normalize_tool(tool: str) -> str:
    """Accept 'claude', 'claude-code', or 'codex'; return 'claude' or 'codex'."""
    t = (tool or "").strip().lower()
    if t in ("claude", "claude-code"):
        return "claude"
    if t == "codex":
        return "codex"
    raise ValueError(f"unknown sign-in tool {tool!r} (expected 'claude' or 'codex')")


def login(tool: str) -> int:
    """Hand the terminal to the official sign-in flow (browser OAuth)."""
    _validate_tool(tool)
    argv = {"claude": [binary("claude"), "auth", "login"], "codex": [binary("codex"), "login"]}[tool]
    exe = shutil.which(argv[0])
    if not exe:
        print(f"{argv[0]} is not installed. Install it first:\n  {INSTALL[tool]}")
        return 1
    _log.info("starting %s sign-in", tool)
    return subprocess.call([exe, *argv[1:]])


def logout(tool: str) -> Tuple[int, str]:
    """Sign out of Claude Code or Codex through the official CLI. Returns (exit_code, detail)."""
    tool = normalize_tool(tool)
    argv = {"claude": [binary("claude"), "auth", "logout"], "codex": [binary("codex"), "logout"]}[tool]
    exe = shutil.which(argv[0])
    if not exe:
        msg = f"{argv[0]} is not installed."
        _log.info("logout %s skipped: %s", tool, msg)
        return 1, msg
    _log.info("signing out of %s", tool)
    code, text = _probe([exe, *argv[1:]])
    detail = _tail(text) or ("signed out" if code == 0 else f"exit {code}")
    if code == 0:
        _log.info("signed out of %s", tool)
    else:
        _log.warning("logout %s failed (exit %s): %s", tool, code, detail)
    return code, detail
