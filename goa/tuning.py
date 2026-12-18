"""The model and the effort a chat runs its LLM with, changed by `/model` and `/effort` (PRE-2311, PRE-3120).

A change goes on the LLM object every skill and the responder share, so the next call's argv carries it, and is saved
globally (`goa-settings.json` beside `connect.config_path()`, overridable via `GOA_SETTINGS`) as well as in the
conversation repository's git folder (`.goa/.git/goa-settings.json`), so every new session — even one opening a fresh
conversation repository — starts with the model and effort the user configured. The repo copy lives in the git folder,
not the worktree: it is never committed."""
from __future__ import annotations

import json
import os
import tempfile
from typing import Dict, List, Optional

from . import connect, log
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
    if not isinstance(models, list):
        return []
    return [m for m in models if isinstance(m, dict) and isinstance(m.get("slug"), str)
            and m["slug"] and m.get("visibility", "list") == "list"]


def codex_planning_model() -> str:
    from .oauth import _MODEL_RE
    candidates = []
    for model in _codex_cache():
        levels = model.get("supported_reasoning_levels") or []
        if not isinstance(levels, list) or not _MODEL_RE.fullmatch(model["slug"]):
            continue
        if any((level.get("effort") if isinstance(level, dict) else level) == "high" for level in levels):
            priority = model.get("priority")
            candidates.append((priority if isinstance(priority, int) else float("inf"), model["slug"]))
    return min(candidates, key=lambda item: item[0])[1] if candidates else ""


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
        save(repo, llm, changed=what)
    except OSError as e:
        _log.warning("could not save chat settings: %s", e)
    return ""


def path(repo) -> str:
    """Where a repository keeps the chat's settings: its git folder, so nothing there is ever committed."""
    gitdir = os.path.join(repo.path, ".git")
    return os.path.join(gitdir if os.path.isdir(gitdir) else repo.path, FILE)


def global_path() -> str:
    """User-wide settings shared across sessions: GOA_SETTINGS, else `goa-settings.json` beside `connect.config_path()`."""
    explicit = os.environ.get("GOA_SETTINGS", "").strip()
    if explicit:
        return explicit
    return os.path.join(os.path.dirname(connect.config_path()) or ".", FILE)


def _env_model(name: str) -> str:
    if not name:
        return ""
    specific = f"GOA_{name.upper().replace('-', '_')}_MODEL"
    return (os.environ.get(specific) or os.environ.get("GOA_MODEL") or "").strip()


def _env_effort(name: str) -> str:
    if not name:
        return ""
    specific = f"GOA_{name.upper().replace('-', '_')}_EFFORT"
    return (os.environ.get(specific) or os.environ.get("GOA_EFFORT") or "").strip()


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


def _write(file: str, name: str, entry: Dict[str, str], *, changed: str = "") -> None:
    parent = os.path.dirname(file) or "."
    os.makedirs(parent, exist_ok=True)
    data = _read(file)
    prev = data.get(name) if isinstance(data.get(name), dict) else {}
    if changed == "model":
        merged = {**prev, "model": entry["model"]}
        if "effort" in entry and "effort" not in merged:
            merged["effort"] = entry["effort"]
    elif changed == "effort":
        merged = {**prev}
        if "model" not in merged and entry.get("model"):
            merged["model"] = entry["model"]
        if "effort" in entry:
            merged["effort"] = entry["effort"]
    else:
        merged = entry
    data[name] = merged
    fd, tmp = tempfile.mkstemp(prefix=".goa-settings-", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, file)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(repo, llm, *, changed: str = "") -> None:
    """Keep this engine's model and effort across sessions (user-wide and per-repo); other engines' entries stay."""
    name = getattr(llm, "name", "")
    entry: Dict[str, str] = {"model": current_model(llm)}
    if getattr(llm, "effort", ""):
        entry["effort"] = llm.effort
    targets = [global_path()]
    if repo is not None:
        repo_file = path(repo)
        if os.path.abspath(repo_file) != os.path.abspath(targets[0]):
            targets.append(repo_file)
    saved_to: List[str] = []
    last_err: Optional[OSError] = None
    for target in targets:
        try:
            _write(target, name, entry, changed=changed)
            saved_to.append(target)
        except OSError as e:
            last_err = e
            _log.warning("could not save %s settings to %s: %s", name, target, e)
    if not saved_to and last_err is not None:
        raise last_err
    _log.info("saved %s settings %s to %s", name, entry, ", ".join(saved_to))


def restore(repo, llm, explicit_model: bool = False) -> Dict[str, str]:
    """Put saved model and effort back on the engine (global user settings, falling back to a repo's legacy
    `goa-settings.json`). Explicit CLI `--llm provider:model` and environment overrides (`GOA_*_MODEL`, `GOA_MODEL`,
    `GOA_*_EFFORT`, `GOA_EFFORT`) win over saved settings. Returns what was applied."""
    name = getattr(llm, "name", "")
    gfile = global_path()
    global_entry = _read(gfile).get(name) or {}
    rfile = path(repo) if repo is not None else ""
    repo_entry = (_read(rfile).get(name) or {}) if rfile else {}
    entry = {**repo_entry, **global_entry}
    applied: Dict[str, str] = {}
    if entry.get("model") and not explicit_model and not _env_model(name) and not set_model(llm, str(entry["model"])):
        applied["model"] = str(entry["model"])
    if entry.get("effort") and not _env_effort(name) and efforts(llm) is not None and not set_effort(llm, str(entry["effort"])):
        applied["effort"] = str(entry["effort"])
    if applied:
        src = gfile if global_entry else rfile
        _log.info("restored %s settings %s from %s", name, applied, src)
    return applied
