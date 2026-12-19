"""Minimal `.env` loader (no dependency). Existing environment variables always win.

Automatic loading of `./.env` from the current working directory is disabled by default so
untrusted repositories cannot inject executables, proxies, or API base URLs. Only an explicit
`GOA_ENV_FILE` or opt-in `GOA_LOAD_DOTENV=1` loads a `.env` file, and only allowlisted GOA/API
configuration keys are accepted.
"""
from __future__ import annotations

import os
import re
from typing import Collection, Dict, FrozenSet, List, Optional

from . import log

_log = log.get("env")
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")

# Strict allowlist of keys that `.env` files may populate. Execution overrides (GOA_*_BIN,
# GOA_ALLOW_CHECKS, GOA_WRITE, PATH, LD_PRELOAD, PYTHONPATH) and proxy/base-URL overrides
# are intentionally excluded.
ALLOWED_KEYS: FrozenSet[str] = frozenset({
    "GOA_LLM",
    "GOA_DECISION",
    "GOA_LOG",
    "GOA_MODEL",
    "GOA_EFFORT",
    "GOA_CLAUDE_CODE_MODEL",
    "GOA_CLAUDE_CODE_EFFORT",
    "GOA_CODEX_MODEL",
    "GOA_CODEX_EFFORT",
    "GOA_OPENROUTER_MODEL",
    "GOA_OPENROUTER_DECISION_MODEL",
    "GOA_DEMO_DELAY",
    "OPENROUTER_API_KEY",
    "OPENGATEWAY_API_KEY",
    "GOA_OPENGATEWAY_MODEL",
    "GOA_OPENGATEWAY_DECISION_MODEL",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "XAI_API_KEY",
    "LLAMA_API_KEY",
    "TYPESAFE_API_KEY",
    "AIMLAPI_API_KEY",
    "CLOUDFLARE_ACCOUNT_ID",
    "CLOUDFLARE_API_TOKEN",
    "GOA_UPSTREAM_API_KEY",
})


def dotenv_enabled() -> bool:
    """Whether automatic loading of `./.env` in the working directory is opted in."""
    return os.environ.get("GOA_LOAD_DOTENV", "").strip().lower() in ("1", "true", "yes", "on")


def parse(path: str) -> Dict[str, str]:
    """KEY=value pairs of an env file ({} when it is missing). Quotes and trailing ` # comments` are stripped."""
    out: Dict[str, str] = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = _LINE.match(line)
            if not m:
                continue
            key, val = m.groups()
            if val[:1] in "\"'" and val.endswith(val[:1]) and len(val) > 1:
                val = val[1:-1]
            else:
                val = val.split(" #", 1)[0].rstrip()
            if val:
                out[key] = val
    return out


def load(path: str = ".env", *, allowed: Optional[Collection[str]] = ALLOWED_KEYS) -> List[str]:
    """Set each allowlisted KEY=value from `path` that is not already set; returns the keys it set."""
    if not path or not os.path.isfile(path):
        return []
    if os.path.islink(path):
        _log.warning("refused to load symlinked env file %s", os.path.abspath(path))
        return []
    added: List[str] = []
    skipped: List[str] = []
    for key, val in parse(path).items():
        if allowed is not None and key not in allowed:
            skipped.append(key)
            continue
        if not os.environ.get(key):
            os.environ[key] = val
            added.append(key)
    if skipped:
        _log.warning("ignored %d disallowed variable(s) from %s: %s", len(skipped), os.path.abspath(path),
                     ", ".join(sorted(skipped)))
    _log.info("loaded %d variables from %s", len(added), os.path.abspath(path))
    return added


def auto_load() -> List[str]:
    """Load `GOA_ENV_FILE` if set; otherwise only load `./.env` when `GOA_LOAD_DOTENV=1`."""
    explicit = os.environ.get("GOA_ENV_FILE", "").strip()
    if explicit:
        return load(explicit, allowed=ALLOWED_KEYS)
    if not dotenv_enabled():
        if os.path.isfile(".env"):
            _log.info("skipped automatic loading of %s (set GOA_LOAD_DOTENV=1 or GOA_ENV_FILE to opt in)",
                      os.path.abspath(".env"))
        return []
    return load(".env", allowed=ALLOWED_KEYS)
