"""Tiny JSON-over-HTTP client on the standard library. Tests swap `transport`."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Dict, Mapping, Optional

from . import intake, log

_log = log.get("http")

DROPPED_WAIT = 0.3   # before a dropped connection is tried again, doubled each time
MAX_WAIT = 60.0  # longest pause for a rate limit (OpenRouter free tiers reset per minute)


# What a provider quotes of a key it was sent ("Incorrect API key provided: sk-ab***wxyz").
_QUOTED_KEY = re.compile(r"(?i)(?<![a-z0-9])(?:sk|pk|rk|key|xai|gsk|aiza)[-_][a-z0-9_*.…-]{4,}")


def masked(text: str) -> str:
    """`text` without the keys of this process or anything that looks like one."""
    text = intake.redact(text)
    for name, value in os.environ.items():
        if len(value) >= 8 and name.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET", "_SECRET_KEY")):
            text = text.replace(value, intake.MASK)
    return _QUOTED_KEY.sub(intake.MASK, text)


def said(body: str) -> str:
    """The message inside an error body, in one line; its first words when it is no JSON."""
    try:
        data = json.loads(body or "{}")
    except (ValueError, RecursionError):
        data = body
    for _ in range(4):
        if isinstance(data, list) and data:
            data = data[0]
        elif isinstance(data, dict):
            data = next((data[k] for k in ("error", "message", "detail", "errors", "msg", "type") if data.get(k)), "")
        else:
            break
    return masked(" ".join(str(data).split()) if isinstance(data, (str, int, float)) else "")[:300]


class HTTPError(RuntimeError):
    """An error reply. Its text is the message in the body with every key masked; `headers` are the response headers
    (lowercase names), which never hold our API key."""

    def __init__(self, status: int, body: str, headers: Optional[Mapping[str, str]] = None):
        super().__init__(f"HTTP {status}: {said(body)}".rstrip(": "))
        self.status = status
        self.body = body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}


def _urllib(url: str, headers: Dict[str, str], body: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    data = json.dumps(body).encode()
    import urllib.error
    import urllib.request   # only what calls a provider pays for loading it

    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode(errors="replace")
            try:
                return json.loads(raw or "{}")
            except ValueError as e:
                raise RuntimeError(f"non-JSON response from {url.split('?')[0]}: {raw[:200]!r}") from e
    except urllib.error.HTTPError as e:
        raise HTTPError(e.code, e.read().decode(errors="replace"), dict(e.headers.items())) from None


transport: Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]] = _urllib


def _seconds_until(value: Any, now: float) -> Optional[float]:
    """A reset hint as seconds from now: delta seconds, epoch seconds, epoch ms, or an HTTP date."""
    import email.utils
    if value is None or value == "":
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        try:
            return email.utils.parsedate_to_datetime(str(value)).timestamp() - now
        except (TypeError, ValueError):
            return None
    if v > 1e12:
        return v / 1000 - now
    if v > 1e9:
        return v - now
    return v


def retry_after(e: HTTPError, now: Optional[float] = None) -> Optional[float]:
    """How long a 429 asks us to wait: Retry-After, X-RateLimit-Reset, or the error body's metadata
    (OpenRouter puts upstream headers in `error.metadata.headers`). Capped at MAX_WAIT."""
    now = time.time() if now is None else now
    hints = [e.headers.get("retry-after"), e.headers.get("x-ratelimit-reset")]
    try:
        meta = (json.loads(e.body or "{}").get("error") or {}).get("metadata") or {}
    except (ValueError, AttributeError):
        meta = {}
    if isinstance(meta, dict):
        mh = {str(k).lower(): v for k, v in (meta.get("headers") or {}).items()} if isinstance(meta.get("headers"), dict) else {}
        hints += [meta.get("retry_after"), mh.get("retry-after"), mh.get("x-ratelimit-reset")]
    for h in hints:
        s = _seconds_until(h, now)
        if s is not None:
            return max(1.0, min(MAX_WAIT, s))  # a reset already passed still gets a beat
    return None


def dropped(exc: BaseException) -> bool:
    """Whether the connection was lost, refused or cut before a whole reply came."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):  # URLError and socket.timeout are both OSErrors
        return True
    from http.client import HTTPException   # loaded already by whatever raised one

    return isinstance(exc, HTTPException)


def _pause(seconds: float, token: Any) -> None:
    from . import oauth

    if token is None:
        time.sleep(seconds)
    elif token.wait(seconds):
        raise oauth.Cancelled(token.reason or "cancelled") from None


def post_json(url: str, headers: Dict[str, str], body: Dict[str, Any], timeout: float = 60.0,
              retries: int = 2) -> Dict[str, Any]:
    """POST JSON with retry on 429/5xx and on a connection that drops (a timeout is tried once more only: it was long
    already). A 429 waits until the advertised reset (at most MAX_WAIT). What is raised in the end is marked `spent`, so
    nothing above tries it all again. Never logs request headers (they hold keys)."""
    from . import oauth

    where = url.split("?")[0]
    token = oauth.current_cancel()
    for attempt in range(retries + 1):
        if token is not None and token.is_cancelled():
            raise oauth.Cancelled(token.reason or "cancelled")
        started = time.monotonic()
        try:
            out = transport(url, headers, body, timeout)
            _log.debug("POST %s ok in %.0f ms", where, (time.monotonic() - started) * 1000)
            return out
        except HTTPError as e:
            retriable = e.status == 429 or e.status >= 500
            _log.warning("POST %s failed (%s), attempt %d", where, e.status, attempt + 1)
            if not retriable or attempt == retries:
                e.spent = True  # type: ignore[attr-defined]
                raise
            hint = retry_after(e) if e.status == 429 else None
            wait = 0.5 * 2 ** attempt if hint is None else hint
            if e.status == 429:
                _log.warning("POST %s rate limited, waiting %.1f s (%s)", where, wait,
                             "until the advertised reset" if hint is not None else "no reset hint, backoff")
            _pause(wait, token)
        except Exception as e:
            if not dropped(e):
                raise
            slow = isinstance(e, TimeoutError) or "timed out" in str(e)   # socket.timeout is no TimeoutError before 3.10
            _log.warning("POST %s dropped (%s: %s), attempt %d", where, type(e).__name__, masked(str(e))[:120], attempt + 1)
            if attempt >= (min(1, retries) if slow else retries):
                e.spent = True  # type: ignore[attr-defined]
                raise
            _pause(DROPPED_WAIT * 2 ** attempt, token)
    raise AssertionError("unreachable")
