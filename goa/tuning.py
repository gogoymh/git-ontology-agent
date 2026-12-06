"""The model and the effort a chat runs its LLM with, changed by `/model` and `/effort` (PRE-2311).

A change goes on the LLM object every skill and the responder share, so the next call's argv carries it, and into
`goa-settings.json` in the conversation repository's git folder (`.goa/.git`), so the next `goa chat` on that
repository starts with it. The file lives in the git folder, not the worktree: it is never committed."""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from . import log
from .llm import DEFAULT_MODELS

_log = log.get("tuning")

FILE = "goa-settings.json"
CLAUDE_MODELS = ("sonnet", "opus", "haiku", "fable")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CODEX_EFFORTS = ("minimal", "low", "medium", "high", "xhigh")


def _codex_cache() -> List[dict]:
    """The models Codex itself lists (`~/.codex/models_cache.json`), or none when Codex has not fetched them."""
    home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
    try:
        with open(os.path.join(home, "models_cache.json"), encoding="utf-8") as f:
            models = json.load(f).get("models") or []
    except (OSError, ValueError, AttributeError):
        return []
    return [m for m in models if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"]


def models(llm) -> List[str]:
    """Model names to offer for this engine; the current one first when it is not among them."""
    name = getattr(llm, "name", "")
    if name == "claude-code":
        out = list(CLAUDE_MODELS)
    elif name == "codex":
        out = [m["slug"] for m in _codex_cache()]
    elif name in DEFAULT_MODELS:
        out = [DEFAULT_MODELS[name]]
    else:
        return []
    cur = current_model(llm)
    if cur and cur != "default" and cur not in out:
        out.insert(0, cur)
    return out


def current_model(llm) -> str:
    return getattr(llm, "model", "") or ""


def efforts(llm) -> Optional[List[str]]:
    """Effort levels this engine takes, or None when it has no effort setting."""
    name = getattr(llm, "name", "")
    if name == "claude-code":
        return list(CLAUDE_EFFORTS)
    if name == "codex":
        levels: List[str] = []
        for m in _codex_cache():
            if m["slug"] == getattr(llm, "_model", "") or not getattr(llm, "_model", ""):
                levels += [lv.get("effort") for lv in m.get("supported_reasoning_levels") or [] if isinstance(lv, dict)]
        seen = [lv for i, lv in enumerate(levels) if lv and lv not in levels[:i]]
        return seen or list(CODEX_EFFORTS)
    return None


def set_model(llm, model: str) -> str:
    """Put `model` on the engine; returns an error to show, or "" when it took."""
    name = getattr(llm, "name", "")
    model = model.strip()
    if getattr(llm, "offline", False) or name not in ("claude-code", "codex", *DEFAULT_MODELS):
        return f"{name or 'this engine'} has no model to pick"
    if not model or any(c.isspace() for c in model):
        return f"not a model name: {model!r}"
    if name == "claude-code" and model not in CLAUDE_MODELS and not model.startswith("claude-"):
        return f"unknown Claude model {model!r}; pick one of {', '.join(CLAUDE_MODELS)} or a claude-… id"
    before = current_model(llm)
    llm.model = model
    if name == "codex":
        llm._model = "" if model == "default" else model
    _log.info("model of %s changed from %s to %s", name, before or "default", model)
    return ""


def set_effort(llm, level: str) -> str:
    """Put the effort level on the engine; returns an error to show, or "" when it took."""
    name = getattr(llm, "name", "")
    levels = efforts(llm)
    if levels is None:
        _log.info("effort %r asked of %s, which has no effort setting", level, name)
        return f"{name or 'this engine'} has no effort setting"
    level = level.strip().lower()
    if level not in levels:
        return f"unknown effort {level!r}; pick one of {', '.join(levels)}"
    before = getattr(llm, "effort", "")
    llm.effort = level
    _log.info("effort of %s changed from %s to %s", name, before or "default", level)
    return ""


def describe(llm) -> Dict[str, object]:
    """What a front end shows for `/model` and `/effort`: the engine, the current values and the choices.
    `efforts` is None when the engine has no effort setting."""
    return {"llm": getattr(llm, "name", ""), "model": current_model(llm), "models": models(llm),
            "effort": getattr(llm, "effort", "") or "", "efforts": efforts(llm)}


def change(repo, llm, what: str, value: str) -> str:
    """`/model <name>` or `/effort <level>` from any front end: put it on the engine and keep it for the next
    run, like `goa chat` does. Returns an error to show, or "" when it took (a save that fails only logs)."""
    if what == "model":
        err = set_model(llm, value)
    elif what == "effort":
        err = "" if efforts(llm) is not None else f"{getattr(llm, 'name', '') or 'this engine'} has no effort setting"
        err = err or set_effort(llm, value)
    else:
        err = f"unknown setting {what!r}"
    if err:
        _log.info("%s %r refused: %s", what, value, err)
        return err
    try:
        save(repo, llm)
    except OSError as e:
        _log.warning("could not save chat settings: %s", e)
    return ""


def path(repo) -> str:
    """Where a repository keeps the chat's settings: its git folder, so nothing there is ever committed."""
    gitdir = os.path.join(repo.path, ".git")
    return os.path.join(gitdir if os.path.isdir(gitdir) else repo.path, FILE)


def _read(file: str) -> Dict[str, Dict[str, str]]:
    try:
        with open(file, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        _log.warning("ignoring unreadable %s: %s", file, e)
        return {}


def save(repo, llm) -> None:
    """Keep this engine's model and effort for the next run; other engines' entries stay."""
    file, name = path(repo), getattr(llm, "name", "")
    data = _read(file)
    entry = {"model": current_model(llm)}
    if getattr(llm, "effort", ""):
        entry["effort"] = llm.effort
    data[name] = entry
    tmp = file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, file)
    _log.info("saved %s settings %s to %s", name, entry, file)


def restore(repo, llm, explicit_model: bool = False) -> Dict[str, str]:
    """Put what the last chat on this repository picked back on the engine. A model named on the command line
    (`--llm claude-code:opus`) wins over the saved one. Returns what was applied."""
    name = getattr(llm, "name", "")
    entry = _read(path(repo)).get(name) or {}
    applied: Dict[str, str] = {}
    if entry.get("model") and not explicit_model and not set_model(llm, str(entry["model"])):
        applied["model"] = str(entry["model"])
    if entry.get("effort") and efforts(llm) is not None and not set_effort(llm, str(entry["effort"])):
        applied["effort"] = str(entry["effort"])
    if applied:
        _log.info("restored %s settings %s from %s", name, applied, path(repo))
    return applied
