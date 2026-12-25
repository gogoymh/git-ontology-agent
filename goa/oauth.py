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
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import log
from .patterns import later
from .llm import LLM

_log = log.get("oauth")
replies = later("replies")

TIMEOUT = 300.0
WORK_TIMEOUT = 900.0   # a work step that edits files and runs commands takes longer than a reply
KILL_GRACE = 0.5       # seconds after SIGTERM before escalating to SIGKILL on a cancelled CLI
READ_TOOLS = ("Read", "Glob", "Grep", "WebFetch", "WebSearch")   # read-only + web tools when writing is off
WORK_TOOLS = READ_TOOLS + ("Edit", "Write", "NotebookEdit", "Bash", "Agent")   # full workspace, shell, web, and subagent tools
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
    if name in ("Read", "Edit", "Write", "NotebookEdit"):
        p = _short_path(args.get("file_path") or args.get("notebook_path") or args.get("path") or "")
        return f"{name} {p}" if p else name
    if name in ("Glob", "Grep"):
        pat = _brief(args.get("pattern") or "", 56)
        return f"{name} {pat}" if pat else name
    if name == "Bash":
        desc = _brief(args.get("description") or args.get("command") or "", 64)
        return f"Bash: {desc}" if desc else "Bash"
    if name == "WebSearch":
        q = _brief(args.get("query") or "", 60)
        return f"Search: {q}" if q else "WebSearch"
    if name == "WebFetch":
        url = _brief(args.get("url") or "", 60)
        return f"Fetch: {url}" if url else "WebFetch"
    if name == "Agent":
        desc = _brief(args.get("description") or args.get("prompt") or "", 56)
        return f"Agent: {desc}" if desc else "Agent"
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        label = f"{parts[1]}:{parts[2]}" if len(parts) == 3 else name
        for key in ("query", "name", "id", "title", "url", "path", "command"):
            if args.get(key):
                return f"{label} ({_brief(args[key], 44)})"
        return label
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


_MCP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_CODEX_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CUA_MCP_NAME = "preconquer"
AGENTIC_HUB_NAME = "meta-agentic-mcp"
LEGACY_HUB_NAME = "agentic-mcp"
CUA_HELPER_PATH_FILE = "preconquer-cua-path"


def _safe_regular_file(raw: str) -> str:
    """Resolve `raw` to an existing non-symlink regular file path, or '' if missing/unsafe."""
    text = (raw or "").strip()
    if not text or "\x00" in text:
        return ""
    path = os.path.abspath(text)
    if os.path.islink(path) or not os.path.isfile(path):
        return ""
    return path


def _is_runnable_file(raw: str) -> str:
    """Resolve `raw` to an existing executable file path, or ''."""
    text = (raw or "").strip()
    if not text or "\x00" in text:
        return ""
    path = os.path.abspath(os.path.expanduser(text))
    if not os.path.isfile(path):
        return ""
    if os.name != "nt" and not os.access(path, os.X_OK):
        return ""
    return path


def _user_home() -> str:
    if os.name == "nt":
        return os.environ.get("USERPROFILE") or os.environ.get("HOME") or os.path.expanduser("~")
    return os.environ.get("HOME") or os.environ.get("USERPROFILE") or os.path.expanduser("~")


def _preconquer_home() -> str:
    raw = os.environ.get("PRECONQUER_HOME", "").strip()
    if raw and "\x00" not in raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.join(_user_home(), ".preconquer")


def _meta_agentic_home() -> str:
    for key in ("META_AGENTIC_MCP_HOME", "AGENTIC_MCP_HOME"):
        raw = os.environ.get(key, "").strip()
        if raw and "\x00" not in raw:
            return os.path.abspath(os.path.expanduser(raw))
    home = os.path.join(_user_home(), ".meta-agentic-mcp")
    legacy = os.path.join(_user_home(), ".agentic-mcp")
    if not os.path.exists(home) and os.path.exists(legacy):
        return legacy
    return home


def _extra_bin_dirs() -> Tuple[str, ...]:
    home = _user_home()
    if os.name == "nt":
        dirs = [os.path.join(os.environ.get("APPDATA", ""), "npm")] if os.environ.get("APPDATA") else []
        dirs.append(os.path.join(home, ".local", "bin"))
        return tuple(d for d in dirs if d)
    return (
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.path.join(home, ".local", "bin"),
        os.path.join(home, ".npm-global", "bin"),
    )


def _standard_cua_paths() -> Tuple[str, ...]:
    home = _user_home()
    if sys.platform == "darwin":
        return (
            "/Applications/Preconquer.app/Contents/MacOS/preconquer-cua",
            os.path.join(home, "Applications", "Preconquer.app", "Contents", "MacOS", "preconquer-cua"),
            os.path.join(home, "preconquer", "build", "Preconquer.app", "Contents", "MacOS", "preconquer-cua"),
        )
    if os.name == "nt":
        out: List[str] = []
        for env_key in ("LOCALAPPDATA", "PROGRAMFILES"):
            base = os.environ.get(env_key, "").strip()
            if base:
                out.append(os.path.join(base, "Preconquer", "preconquer-cua.exe"))
        return tuple(out)
    return (
        os.path.join(home, ".local", "bin", "preconquer-cua"),
        "/usr/local/bin/preconquer-cua",
        "/usr/bin/preconquer-cua",
    )


def _find_tool(name: str) -> str:
    """Find executable `name` on PATH, then in common user/package-manager tool directories."""
    found = shutil.which(name)
    if found:
        return found
    candidates = [name + ".cmd", name + ".exe", name] if os.name == "nt" else [name]
    for directory in _extra_bin_dirs():
        for cand in candidates:
            resolved = _is_runnable_file(os.path.join(directory, cand))
            if resolved:
                return resolved
    return ""


def _find_preconquer_cua() -> str:
    """Locate `preconquer-cua` via PRECONQUER_CUA, recorded home path, PATH, or standard install paths."""
    env_cua = _is_runnable_file(os.environ.get("PRECONQUER_CUA", ""))
    if env_cua:
        return env_cua
    recorded = _safe_regular_file(os.path.join(_preconquer_home(), "mcp", CUA_HELPER_PATH_FILE))
    if recorded:
        try:
            with open(recorded, encoding="utf-8") as f:
                saved = f.read().strip()
        except OSError:
            saved = ""
        resolved = _is_runnable_file(saved)
        if resolved:
            return resolved
    on_path = shutil.which("preconquer-cua.exe" if os.name == "nt" else "preconquer-cua")
    if on_path:
        return on_path
    for candidate in _standard_cua_paths():
        resolved = _is_runnable_file(candidate)
        if resolved:
            return resolved
    return ""


def _split_command_words(text: str) -> List[str]:
    try:
        return shlex.split(text, posix=(os.name != "nt"))
    except ValueError:
        return text.split()


def _find_meta_agentic_mcp(cua_bin: str = "") -> Optional[Dict[str, Any]]:
    """Resolve the default `meta-agentic-mcp` stdio entry, respecting `<preconquer_home>/mcp/hub.json`."""
    hub_enabled = False
    custom_cmd = ""
    hub_cfg = _safe_regular_file(os.path.join(_preconquer_home(), "mcp", "hub.json"))
    if hub_cfg:
        try:
            with open(hub_cfg, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if data.get("enabled") is False:
                    _log.debug("skipping default meta-agentic-mcp (disabled in %s)", hub_cfg)
                    return None
                hub_enabled = data.get("enabled") is True
                raw_cmd = data.get("command")
                if isinstance(raw_cmd, str) and "\x00" not in raw_cmd:
                    custom_cmd = raw_cmd.strip()
        except (OSError, ValueError) as exc:
            _log.warning("could not read Preconquer hub config %s: %s", hub_cfg, exc)

    cmd = ""
    args: List[str] = []
    if custom_cmd:
        words = _split_command_words(custom_cmd)
        if words:
            cmd = words[0]
            args = words[1:] if len(words) > 1 else ["serve"]
    if not cmd:
        for binary_name in (AGENTIC_HUB_NAME, LEGACY_HUB_NAME):
            found = _find_tool(binary_name)
            if found:
                cmd, args = found, ["serve"]
                break
    if not cmd:
        hub_config_exists = os.path.isfile(os.path.join(_meta_agentic_home(), "config.json"))
        if hub_enabled or hub_config_exists:
            npx = _find_tool("npx")
            if npx:
                cmd, args = npx, ["-y", AGENTIC_HUB_NAME, "serve"]
    if not cmd:
        return None
    if os.name != "nt" and cua_bin and args and args[-1] == "serve":
        return {"transport": "stdio", "command": cua_bin, "args": ["hub-bridge", "--", cmd, *args], "env": {}}
    return {"transport": "stdio", "command": cmd, "args": args, "env": {}}


def default_mcp_enabled() -> bool:
    """Whether GOA auto-attaches default `preconquer` and `meta-agentic-mcp` MCP servers (on unless GOA_DEFAULT_MCP=0)."""
    return os.environ.get("GOA_DEFAULT_MCP", "1").strip().lower() not in ("0", "false", "no", "off")


def default_mcp_servers() -> Dict[str, Dict[str, Any]]:
    """Auto-discovered default MCP servers (`preconquer` and `meta-agentic-mcp`) when no explicit config overrides them."""
    if not default_mcp_enabled():
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    cua_bin = _find_preconquer_cua()
    if cua_bin:
        env: Dict[str, str] = {"CUA_ENGINE": "goa"}
        for key in ("CUA_IPC_DIR", "PRECONQUER_HOME", "PRECONQUER_LANGUAGE"):
            val = os.environ.get(key, "").strip()
            if val and "\x00" not in val:
                env[key] = val
        out[CUA_MCP_NAME] = {"transport": "stdio", "command": cua_bin, "args": ["mcp"], "env": env}
    hub = _find_meta_agentic_mcp(cua_bin)
    if hub is not None:
        out[AGENTIC_HUB_NAME] = hub
    if out:
        _log.debug("auto-discovered default MCP servers: %s", ", ".join(out))
    return out


def user_mcp_config_path() -> str:
    """Optional user-wide GOA MCP config JSON (`mcp.json` beside `GOA_CONFIG` or `~/.config/goa/mcp.json`)."""
    goa_cfg = os.environ.get("GOA_CONFIG", "").strip()
    if goa_cfg:
        folder = os.path.dirname(goa_cfg) or "."
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_user_home(), ".config")
        folder = os.path.join(base, "goa")
    return _safe_regular_file(os.path.join(folder, "mcp.json"))


def _has_explicit_mcp_env() -> bool:
    return any(bool(os.environ.get(key, "").strip()) for key in ("GOA_MCP_CONFIG", "PRECONQUER_MCP_CONFIG"))


def mcp_config_path() -> str:
    """Path to the explicit MCP config JSON (`GOA_MCP_CONFIG`, else `PRECONQUER_MCP_CONFIG`), or ''."""
    for key in ("GOA_MCP_CONFIG", "PRECONQUER_MCP_CONFIG"):
        raw = os.environ.get(key, "").strip()
        if raw:
            found = _safe_regular_file(raw)
            if not found:
                _log.warning("ignoring unreadable or symlinked %s: %s", key, raw)
            return found
    return ""


def _parse_mcp_file(cfg_path: str) -> Tuple[Dict[str, Dict[str, Any]], set]:
    """Parse validated `mcpServers` and explicitly disabled server names from `cfg_path`."""
    if not cfg_path:
        return {}, set()
    try:
        with open(cfg_path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        _log.warning("could not read MCP config %s: %s", cfg_path, exc)
        return {}, set()
    if not isinstance(raw, dict):
        return {}, set()
    entries = raw.get("mcpServers")
    if not isinstance(entries, dict):
        return {}, set()
    out: Dict[str, Dict[str, Any]] = {}
    disabled: set = set()
    for name, spec in entries.items():
        if not isinstance(name, str) or not _MCP_NAME_RE.match(name) or not isinstance(spec, dict):
            continue
        if spec.get("enabled") is False:
            disabled.add(name)
            continue
        url = str(spec.get("url") or "").strip()
        cmd = str(spec.get("command") or "").strip()
        if url.startswith(("http://", "https://")):
            headers = {str(k): str(v) for k, v in (spec.get("headers") or {}).items()
                       if isinstance(k, str) and isinstance(v, str)} if isinstance(spec.get("headers"), dict) else {}
            out[name] = {"transport": "http", "url": url, "headers": headers}
        elif cmd and "\x00" not in cmd:
            raw_args = spec.get("args")
            args = [str(a) for a in raw_args if isinstance(a, str) and "\x00" not in a] if isinstance(raw_args, list) else []
            env = {str(k): str(v) for k, v in (spec.get("env") or {}).items()
                   if isinstance(k, str) and isinstance(v, str) and "\x00" not in k and "\x00" not in v} \
                if isinstance(spec.get("env"), dict) else {}
            out[name] = {"transport": "stdio", "command": cmd, "args": args, "env": env}
    return out, disabled


def _mcp_config_payload(servers: Dict[str, Dict[str, Any]], redact_secrets: bool = False) -> Dict[str, Any]:
    """Serialize normalized `servers` into Claude/Preconquer `{"mcpServers": ...}` format."""
    entries: Dict[str, Dict[str, Any]] = {}
    for name, spec in servers.items():
        if spec["transport"] == "http":
            entry: Dict[str, Any] = {"type": "http", "url": spec["url"]}
            headers = spec.get("headers") or {}
            if headers and not redact_secrets:
                entry["headers"] = dict(headers)
            entries[name] = entry
        else:
            entry = {"command": spec["command"], "args": list(spec.get("args") or [])}
            env = spec.get("env") or {}
            if env:
                entry["env"] = dict(env)
            entries[name] = entry
    return {"mcpServers": entries}


def _write_private_mcp_config(directory: str, servers: Dict[str, Dict[str, Any]]) -> str:
    """Write a private (0600 on POSIX) temporary `mcp.json` inside `directory`."""
    path = os.path.join(directory, "mcp.json")
    body = json.dumps(_mcp_config_payload(servers), ensure_ascii=False).encode("utf-8")
    if os.name != "nt":
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(body)
    else:
        with open(path, "wb") as f:
            f.write(body)
    return path


def mcp_servers(path: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Validated MCP servers from explicit `path`/`GOA_MCP_CONFIG`/`PRECONQUER_MCP_CONFIG`, else defaults + user config."""
    if path is not None:
        return _parse_mcp_file(_safe_regular_file(path))[0]
    if _has_explicit_mcp_env():
        return _parse_mcp_file(mcp_config_path())[0]
    out = default_mcp_servers()
    user_cfg = user_mcp_config_path()
    if user_cfg:
        user_servers, disabled = _parse_mcp_file(user_cfg)
        for name in disabled:
            out.pop(name, None)
        out.update(user_servers)
    return out


def mcp_summary(path: Optional[str] = None) -> List[Dict[str, str]]:
    """Secret-free summary of configured MCP servers for status, UI, and prompts."""
    items: List[Dict[str, str]] = []
    for name, spec in mcp_servers(path).items():
        if spec["transport"] == "http":
            summary = spec["url"]
        else:
            args = spec.get("args") or []
            summary = " ".join([spec["command"], *args]) if args else spec["command"]
        items.append({"name": name, "transport": spec["transport"], "summary": summary})
    return items


def claude_settings_path() -> str:
    """Optional Claude Code `--settings` file (`GOA_CLAUDE_SETTINGS`), e.g. Preconquer guard hooks."""
    raw = os.environ.get("GOA_CLAUDE_SETTINGS", "").strip()
    if not raw:
        return ""
    found = _safe_regular_file(raw)
    if not found:
        _log.warning("ignoring unreadable or symlinked GOA_CLAUDE_SETTINGS: %s", raw)
    return found


def codex_hook_overrides() -> List[str]:
    """Optional Codex `-c` hook override strings from `GOA_CODEX_HOOKS` (JSON list of strings)."""
    raw = os.environ.get("GOA_CODEX_HOOKS", "").strip()
    if not raw:
        return []
    path = _safe_regular_file(raw)
    if not path:
        _log.warning("ignoring unreadable or symlinked GOA_CODEX_HOOKS: %s", raw)
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        _log.warning("could not read GOA_CODEX_HOOKS %s: %s", path, exc)
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, str) and item and "\x00" not in item]


def main_guard_dir() -> str:
    """Guarded main checkout directory (`GOA_MAIN_GUARD`), when direct repo edits are guarded by hooks."""
    return os.environ.get("GOA_MAIN_GUARD", "").strip()


def tools_info() -> Dict[str, Any]:
    """Secret-free runtime snapshot of active built-in tools, MCP servers, write mode, and guard state."""
    checks_on = writes() and os.environ.get("GOA_ALLOW_CHECKS", "").strip().lower() in ("1", "true", "yes", "on")
    guard = main_guard_dir()
    explicit = mcp_config_path()
    user_cfg = "" if _has_explicit_mcp_env() else user_mcp_config_path()
    summary = mcp_summary()
    if _has_explicit_mcp_env():
        source = "config" if summary else "none"
    elif summary:
        source = "user" if user_cfg and not default_mcp_servers() else "default"
    else:
        source = "none"
    return {
        "tools": list(work_tools()),
        "writes": writes(),
        "guarded": bool(guard),
        "guard_dir": guard,
        "checks": checks_on,
        "mcp_config": explicit or user_cfg,
        "mcp_source": source,
        "mcp": summary,
    }


def _toml_str(text: str) -> str:
    out = ['"']
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _codex_header_env_name(server: str, header: str) -> str:
    clean = lambda s: "".join(c.upper() if c.isalnum() else "_" for c in s)
    return f"GOA_MCP_HDR_{clean(server)}_{clean(header)}"


def _codex_mcp_args_and_env(servers: Dict[str, Dict[str, Any]]) -> Tuple[List[str], Dict[str, str]]:
    """Build Codex `-c mcp_servers.<name>.*` flags and secret-safe env vars (never placing env/header values on argv)."""
    overrides: List[str] = []
    extra_env: Dict[str, str] = {}
    for name, spec in servers.items():
        if not _CODEX_KEY_RE.match(name):
            _log.warning("skipping MCP server %r for codex (name cannot be addressed via -c)", name)
            continue
        if spec["transport"] == "stdio":
            overrides.append(f"mcp_servers.{name}.command={_toml_str(spec['command'])}")
            args_toml = ",".join(_toml_str(a) for a in spec.get("args") or [])
            overrides.append(f"mcp_servers.{name}.args=[{args_toml}]")
            env_map = spec.get("env") or {}
            if env_map:
                env_names: List[str] = []
                for k, v in sorted(env_map.items()):
                    if k in _DROP["codex"]:
                        _log.warning("skipping blocked env var %r for codex MCP server %r", k, name)
                        continue
                    extra_env[k] = str(v)
                    env_names.append(_toml_str(k))
                if env_names:
                    overrides.append(f"mcp_servers.{name}.env_vars=[{','.join(env_names)}]")
        elif spec["transport"] == "http":
            overrides.append(f"mcp_servers.{name}.url={_toml_str(spec['url'])}")
            headers = spec.get("headers") or {}
            if headers:
                pairs = []
                for k, v in sorted(headers.items()):
                    env_key = _codex_header_env_name(name, k)
                    extra_env[env_key] = v
                    pairs.append(f"{_toml_str(k)}={_toml_str(env_key)}")
                overrides.append(f"mcp_servers.{name}.env_http_headers={{{','.join(pairs)}}}")
        overrides.append(f'mcp_servers.{name}.default_tools_approval_mode="approve"')
    argv: List[str] = []
    for item in overrides:
        argv += ["-c", item]
    return argv, extra_env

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

    Routing and replies run with no tools in an empty folder. A work step runs with WORK_TOOLS
    (READ_TOOLS when GOA_WRITE=0), any configured MCP servers (`GOA_MCP_CONFIG`), and optional
    guard hooks (`GOA_CLAUDE_SETTINGS`)."""
    name, offline, reads = "claude-code", False, True

    def __init__(self, model: str = "fable"):
        self.model = _validate_model(model)
        raw_effort = os.environ.get("GOA_CLAUDE_CODE_EFFORT") or os.environ.get("GOA_EFFORT") or "high"
        self.effort = _validate_effort(raw_effort.strip().lower())

    def command(self, system: str, schema: Optional[Dict[str, Any]] = None, folder: str = "",
                use_tools: bool = False, mcp_file: str = "") -> List[str]:
        model = _validate_model(self.model)
        effort = _validate_effort(self.effort)
        active = bool(folder) or use_tools
        built_in = list(work_tools()) if active else []
        tools = ",".join(built_in)
        argv = [binary("claude"), "-p", "--output-format", "stream-json", "--verbose", "--model", model,
                "--system-prompt", system, "--tools", tools, "--no-session-persistence",
                "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands"]
        if effort:
            argv += ["--effort", effort]
        if active:
            allowed = list(built_in)
            if mcp_file:
                servers = mcp_servers(mcp_file)
                if servers:
                    argv += ["--mcp-config", mcp_file]
                    allowed += [f"mcp__{name}__*" for name in servers]
            else:
                explicit = mcp_config_path()
                servers = mcp_servers()
                if servers:
                    if explicit:
                        argv += ["--mcp-config", explicit]
                    else:
                        argv += ["--mcp-config", json.dumps(_mcp_config_payload(servers, redact_secrets=True),
                                                            ensure_ascii=False)]
                    allowed += [f"mcp__{name}__*" for name in servers]
            settings_path = claude_settings_path()
            if settings_path:
                argv += ["--settings", settings_path]
            argv += ["--allowedTools", ",".join(allowed), "--max-turns", str(MAX_TURNS)]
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
                 on_progress: Optional[ProgressCallback] = None, use_tools: bool = False):
        token = current_cancel()
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        active = bool(folder) or use_tools
        with contextlib.ExitStack() as stack:
            mcp_file = ""
            if active and not _has_explicit_mcp_env():
                servers = mcp_servers()
                if servers:
                    tmp_dir = stack.enter_context(tempfile.TemporaryDirectory(prefix="goa-mcp-"))
                    mcp_file = _write_private_mcp_config(tmp_dir, servers)
            argv = self.command(system, schema, folder, use_tools=use_tools, mcp_file=mcp_file)
            sink = on_progress or _current_progress()
            code, out, err = _run(argv, prompt, WORK_TIMEOUT if active else TIMEOUT, folder or _cwd(),
                                  _env("claude"), on_line=_line_handler(sink))
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        data = self._result(out)
        if not data or data.get("is_error") or code != 0:
            why = data.get("result") or _tail(err) or _tail(out) or f"exit {code}"
            _log.warning("claude-code failed (exit %s): %s", code, why)
            raise RuntimeError(f"Claude Code: {why}. Sign in with `goa login claude`.")
        _log.debug("claude-code/%s ok turns=%s cost_usd=%s folder=%s tools=%s", self.model, data.get("num_turns"),
                   data.get("total_cost_usd"), bool(folder), active)
        if schema and data.get("structured_output") is not None:
            return json.dumps(data["structured_output"], ensure_ascii=False)
        return str(data.get("result") or "")

    def work(self, system, prompt, schema, max_tokens=1024, folder="",
             on_progress: Optional[ProgressCallback] = None):
        valid_folder = folder if (folder and os.path.isdir(folder)) else ""
        servers = mcp_servers()
        if not valid_folder and not servers:
            return replies.ask(lambda p: self.complete(system, p, schema, max_tokens, on_progress=on_progress), prompt, schema, self.name)
        _log.info("claude-code work step %s %s (mcp=%d)", "reads and writes" if writes() else "reads",
                  valid_folder or "<no-workspace>", len(servers))
        return replies.ask(lambda p: self.complete(system, p, schema, max_tokens, valid_folder,
                                                   on_progress=on_progress, use_tools=True), prompt, schema, self.name)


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
    in the user's folder, which may write there (workspace-write) unless GOA_WRITE=0, with configured MCP servers
    and optional guard hooks."""
    name, offline, reads = "codex", False, True

    def __init__(self, model: str = ""):
        from .tuning import codex_planning_model
        self._model = _validate_model(model or codex_planning_model(), allow_empty=True)
        self.model = self._model or "default"
        raw_effort = os.environ.get("GOA_CODEX_EFFORT")
        if not raw_effort:
            generic = (os.environ.get("GOA_EFFORT") or "").strip().lower()
            raw_effort = "xhigh" if generic == "max" else (generic or "high")
        self.effort = _validate_effort(raw_effort)   # model_reasoning_effort; `/effort` sets it

    def command(self, out_file: str, schema_file: str = "", write: bool = False,
                use_tools: bool = False) -> List[str]:
        argv, _ = self._command_with_env(out_file, schema_file, write=write, use_tools=use_tools)
        return argv

    def _command_with_env(self, out_file: str, schema_file: str = "", write: bool = False,
                          use_tools: bool = False) -> Tuple[List[str], Dict[str, str]]:
        model = _validate_model(self._model, allow_empty=True)
        effort = _validate_effort(self.effort)
        sandbox = "workspace-write" if write else "read-only"
        argv = [binary("codex"), "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--sandbox", sandbox,
                "--ignore-rules", "--color", "never", "-o", out_file]
        if model:
            argv += ["-m", model]
        if effort:
            argv += ["-c", f'model_reasoning_effort="{effort}"']
        extra_env: Dict[str, str] = {}
        if use_tools:
            servers = mcp_servers()
            if servers:
                argv.append("--ignore-user-config")
                mcp_argv, extra_env = _codex_mcp_args_and_env(servers)
                argv += mcp_argv
            for override in codex_hook_overrides():
                argv += ["-c", override]
        if schema_file:
            argv += ["--output-schema", schema_file]
        return argv + ["-"], extra_env

    @staticmethod
    def stdin(system: str, prompt: str) -> str:
        return f"<instructions>\n{system}\n</instructions>\n\n{prompt}"

    def complete(self, system, prompt, schema=None, max_tokens=1024, folder="",
                 on_progress: Optional[ProgressCallback] = None, use_tools: bool = False):
        token = current_cancel()
        if token is not None and token.is_cancelled():
            raise Cancelled(token.reason or "cancelled")
        active = bool(folder) or use_tools
        with tempfile.TemporaryDirectory(prefix="goa-codex-") as d:
            out_file, schema_file = os.path.join(d, "reply.txt"), ""
            if schema:
                schema_file = os.path.join(d, "schema.json")
                with open(schema_file, "w", encoding="utf-8") as f:
                    json.dump(strict(schema), f)
            argv, extra_env = self._command_with_env(
                out_file, schema_file, write=bool(folder) and writes(), use_tools=active
            )
            env = _env("codex")
            env.update(extra_env)
            sink = on_progress or _current_progress()
            code, out, err = _run(argv, self.stdin(system, prompt), WORK_TIMEOUT if active else TIMEOUT,
                                  folder or _cwd(), env, on_line=_line_handler(sink))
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
        _log.debug("codex/%s ok chars=%d folder=%s tools=%s", self.model, len(text), bool(folder), active)
        return text

    def work(self, system, prompt, schema, max_tokens=1024, folder="",
             on_progress: Optional[ProgressCallback] = None):
        """A work step moves codex into the user's folder, where its sandbox lets it write (GOA_WRITE=0: read)."""
        valid_folder = folder if (folder and os.path.isdir(folder)) else ""
        servers = mcp_servers()
        if not valid_folder and not servers:
            return replies.ask(lambda p: self.complete(system, p, schema, max_tokens, on_progress=on_progress), prompt, schema, self.name)
        _log.info("codex work step %s %s (mcp=%d)", "reads and writes" if writes() else "reads",
                  valid_folder or "<no-workspace>", len(servers))
        return replies.ask(lambda p: self.complete(system, p, schema, max_tokens, valid_folder,
                                                   on_progress=on_progress, use_tools=True), prompt, schema, self.name)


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
