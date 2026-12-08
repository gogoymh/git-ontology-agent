"""Verification checks attached to claims before a request branch merges into `main`.

A claim may carry a shell command in `Claim.check` (for example a test command).
Before `req/<n>` merges into `main`, every confirmed claim introduced or updated
on the branch that has a `check` must exit with status 0. Running checks honor
the active `CancelToken` so cancel/correction aborts them promptly.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from . import log
from .oauth import Cancelled, KILL_GRACE, _terminate_proc, current_cancel, writes

_log = log.get("verify")

DEFAULT_TIMEOUT = 120.0
MAX_OUTPUT_CHARS = 2000


@dataclass
class CheckResult:
    claim_id: str
    command: str
    ok: bool
    returncode: int
    output: str = ""
    timed_out: bool = False


Checker = Callable[[str, str, float, str], CheckResult]
ConfirmFn = Callable[[str, str, str], bool]


def checks_allowed() -> bool:
    """Whether unprompted Claim.check execution is opted in via GOA_ALLOW_CHECKS=1."""
    return os.environ.get("GOA_ALLOW_CHECKS", "").strip().lower() in ("1", "true", "yes", "on")


def _parse_command(command: str) -> List[str]:
    """Split a check command into argv without invoking a shell."""
    raw = (command or "").strip()
    if not raw:
        raise ValueError("empty check command")
    if any(ch in raw for ch in ("\x00", "\n", "\r")):
        raise ValueError("check command contains control characters")
    posix = os.name != "nt"
    argv = shlex.split(raw, posix=posix)
    if not posix:
        argv = [arg[1:-1] if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in "\"'" else arg for arg in argv]
    if not argv:
        raise ValueError("empty check command")
    return argv


def check_timeout() -> float:
    raw = os.environ.get("GOA_CHECK_TIMEOUT", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return DEFAULT_TIMEOUT


def _trim(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def run_check(command: str, cwd: str = "", timeout: Optional[float] = None, claim_id: str = "",
              confirm: Optional[ConfirmFn] = None) -> CheckResult:
    """Run a claim's verification command without shell=True and return its CheckResult.

    Requires write permission (`oauth.writes()`, i.e. GOA_WRITE != 0) AND explicit confirmation
    via either `confirm(command, cwd, claim_id) -> True` or `GOA_ALLOW_CHECKS=1`.
    Honors `oauth.current_cancel()` so cancelling or correcting a task kills the
    check's process group immediately and raises `Cancelled`.
    """
    if not writes():
        _log.warning("blocked check for %s: writes are disabled (GOA_WRITE=0): %s", claim_id or "-", command)
        return CheckResult(claim_id, command, False, -1,
                           "check execution blocked: writes are disabled (GOA_WRITE=0)")
    if confirm is not None:
        if not confirm(command, cwd, claim_id):
            _log.warning("denied check for %s by confirmation: %s", claim_id or "-", command)
            return CheckResult(claim_id, command, False, -1, "check execution denied by confirmation")
    elif not checks_allowed():
        _log.warning("blocked unconfirmed check for %s (set GOA_ALLOW_CHECKS=1 or pass confirm): %s",
                     claim_id or "-", command)
        return CheckResult(claim_id, command, False, -1,
                           "check execution blocked: confirmation required (set GOA_ALLOW_CHECKS=1)")
    try:
        argv = _parse_command(command)
    except ValueError as e:
        _log.warning("rejected invalid check command for %s: %s", claim_id or "-", e)
        return CheckResult(claim_id, command, False, -1, f"invalid check command: {e}")

    limit = check_timeout() if timeout is None else timeout
    token = current_cancel()
    if token is not None and token.is_cancelled():
        raise Cancelled(token.reason or "cancelled")
    workdir = cwd if cwd and os.path.isdir(cwd) else None
    t0 = time.monotonic()
    _log.info("running check for %s: %s (cwd=%s, timeout=%.1fs)", claim_id or "-", command, workdir or ".", limit)
    try:
        proc = subprocess.Popen(
            argv,
            shell=False,
            cwd=workdir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=(os.name != "nt"),
        )
    except OSError as e:
        _log.warning("check failed to start for %s (%s): %s", claim_id or "-", e, command)
        return CheckResult(claim_id, command, False, 127, str(e))
    if token is not None:
        token.register(proc)
    try:
        try:
            out, _ = proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            _terminate_proc(proc, force=False)
            try:
                out, _ = proc.communicate(timeout=KILL_GRACE)
            except subprocess.TimeoutExpired:
                _terminate_proc(proc, force=True)
                out, _ = proc.communicate()
            if token is not None and token.is_cancelled():
                raise Cancelled(token.reason or "cancelled")
            elapsed = time.monotonic() - t0
            _log.warning("check timed out for %s after %.2fs: %s", claim_id or "-", elapsed, command)
            return CheckResult(claim_id, command, False, -1, _trim(out or f"timed out after {limit:.1f}s"), timed_out=True)
    finally:
        if token is not None:
            token.unregister(proc)
    if token is not None and token.is_cancelled():
        raise Cancelled(token.reason or "cancelled")
    rc = proc.returncode
    elapsed = time.monotonic() - t0
    ok = rc == 0
    _log.info("check %s for %s in %.2fs (exit %d): %s", "passed" if ok else "failed", claim_id or "-", elapsed, rc, command)
    return CheckResult(claim_id, command, ok, rc, _trim(out))
