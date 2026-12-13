"""Dark and light (white) theme palettes, detection, and persistence for GOA (PRE-3135).

Modes:
  - `auto` (default): follows the terminal look (`COLORFGBG`, OS appearance, or live DEC 2031 / OSC 11 in `goa-ui`).
  - `dark`: dark-background palette tuned for `#151619` / `#000000` (WCAG AA >= 4.5:1 for every token).
  - `light`: light/white-background palette tuned for `#FFFFFF` / `#F5F6F8` (WCAG AA >= 4.5:1 for every token).

Saved globally in `goa-settings.json` (beside `connect.config_path()`, overridable via `GOA_SETTINGS`) under `"_ui"`,
so every new session remembers the user's `/theme` choice without colliding with per-engine model/effort settings.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Dict, Mapping, Optional, Tuple

from . import log, tuning

_log = log.get("theme")

MODES: Tuple[str, ...] = ("auto", "dark", "light")
UI_KEY = "_ui"

# Every token is verified >= 4.5:1 WCAG AA contrast on its surface (#151619/#000000 for dark, #FFFFFF/#F5F6F8 for light).
# Kept in sync with ui/src/theme.ts.
PALETTES: Dict[str, Dict[str, str]] = {
    "dark": {
        "accent": "#9b82ff",
        "subHeading": "#c4b5fd",
        "interim": "#fbbf24",
        "final": "#4ade80",
        "error": "#f87171",
        "code": "#38bdf8",
        "link": "#60a5fa",
        "quote": "#9ca3af",
        "muted": "#9ca3af",
        "border": "#8b74f7",
    },
    "light": {
        "accent": "#5b3ce6",
        "subHeading": "#6d28d9",
        "interim": "#9a5400",
        "final": "#157a3a",
        "error": "#c41e2a",
        "code": "#0369a1",
        "link": "#0b6bc4",
        "quote": "#52525b",
        "muted": "#5b5f66",
        "border": "#6d52e8",
    },
}

# Fallback 256-color indices for terminals that do not advertise 24-bit truecolor.
_ANSI_256: Dict[str, Dict[str, int]] = {
    "dark": {
        "accent": 141,
        "subHeading": 183,
        "interim": 220,
        "final": 78,
        "error": 210,
        "code": 81,
        "link": 75,
        "quote": 248,
        "muted": 248,
        "border": 141,
    },
    "light": {
        "accent": 56,
        "subHeading": 55,
        "interim": 130,
        "final": 28,
        "error": 160,
        "code": 25,
        "link": 26,
        "quote": 240,
        "muted": 241,
        "border": 62,
    },
}

_ALIASES: Dict[str, str] = {
    "auto": "auto",
    "system": "auto",
    "dark": "dark",
    "light": "light",
    "white": "light",
}

_SESSION_MODE: Optional[str] = None


def normalize_mode(raw: Optional[str]) -> Optional[str]:
    """Normalize a theme mode name (`auto`/`system`, `dark`, `light`/`white`); returns None if invalid."""
    if not raw or not isinstance(raw, str):
        return None
    return _ALIASES.get(raw.strip().lower())


def set_session_mode(mode: Optional[str]) -> Optional[str]:
    """Override the current process's theme mode (e.g. from `--theme` or `/theme` in `goa chat`)."""
    global _SESSION_MODE
    if mode is None or mode == "":
        _SESSION_MODE = None
        return None
    norm = normalize_mode(mode)
    if norm is None:
        raise ValueError(f"unknown theme {mode!r}; pick one of {', '.join(MODES)}")
    _SESSION_MODE = norm
    return norm


def session_mode() -> Optional[str]:
    return _SESSION_MODE


def detect_from_colorfgbg(value: Optional[str]) -> Optional[str]:
    """Infer 'dark' or 'light' from rxvt/iTerm2/Preconquer `COLORFGBG` (e.g. `15;0` dark, `0;15` light)."""
    if not value:
        return None
    parts = [p.strip() for p in value.split(";") if p.strip()]
    for tok in reversed(parts):
        if tok.isdigit():
            bg = int(tok)
            if bg in (7, 9, 10, 11, 12, 13, 14, 15):
                return "light"
            if 0 <= bg <= 8:
                return "dark"
            return None
    return None


def detect_from_env(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Infer terminal appearance from environment hints (`COLORFGBG`, `TERM_BACKGROUND`, `BAT_THEME`)."""
    env = os.environ if environ is None else environ
    fgbg = detect_from_colorfgbg(env.get("COLORFGBG"))
    if fgbg:
        return fgbg
    tb = (env.get("TERM_BACKGROUND") or "").strip().lower()
    if tb in ("dark", "light"):
        return tb
    bat = (env.get("BAT_THEME") or "").strip().lower()
    if "light" in bat:
        return "light"
    if "dark" in bat:
        return "dark"
    return None


def detect_os_theme() -> Optional[str]:
    """Fallback OS appearance check when the terminal provides no `COLORFGBG` hint."""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True, text=True, timeout=0.5,
            )
            return "dark" if out.returncode == 0 and out.stdout.strip().lower() == "dark" else "light"
        except (OSError, subprocess.SubprocessError):
            return None
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) != 0 else "dark"
        except OSError:
            return None
    gtk = (os.environ.get("GTK_THEME") or "").lower()
    if ":dark" in gtk:
        return "dark"
    return None


def load_saved(settings_path: Optional[str] = None) -> Optional[str]:
    """Read the persisted theme mode from `goa-settings.json` (`_ui.theme`), or None if unset."""
    file = settings_path or tuning.global_path()
    try:
        with open(file, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        _log.warning("ignoring unreadable theme settings %s: %s", file, e)
        return None
    if not isinstance(data, dict):
        return None
    ui = data.get(UI_KEY)
    if isinstance(ui, dict):
        return normalize_mode(ui.get("theme"))
    return None


def save(mode: str, settings_path: Optional[str] = None) -> str:
    """Persist `mode` (`auto` | `dark` | `light`) atomically into `goa-settings.json`."""
    norm = normalize_mode(mode)
    if norm is None:
        raise ValueError(f"unknown theme {mode!r}; pick one of {', '.join(MODES)}")
    file = settings_path or tuning.global_path()
    parent = os.path.dirname(file) or "."
    os.makedirs(parent, exist_ok=True)
    data: Dict[str, object] = {}
    try:
        with open(file, encoding="utf-8") as f:
            loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
    except (FileNotFoundError, OSError, ValueError):
        data = {}
    prev_ui = data.get(UI_KEY) if isinstance(data.get(UI_KEY), dict) else {}
    data[UI_KEY] = {**prev_ui, "theme": norm}
    fd, tmp = tempfile.mkstemp(prefix=".goa-theme-", dir=parent)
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
    _log.info("saved theme %s to %s", norm, file)
    return norm


def configured_mode(
    explicit: Optional[str] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    settings_path: Optional[str] = None,
) -> str:
    """Active theme mode: explicit arg > session override > `GOA_THEME` env > saved setting > `auto`."""
    env = os.environ if environ is None else environ
    for candidate in (explicit, _SESSION_MODE, env.get("GOA_THEME")):
        norm = normalize_mode(candidate)
        if norm:
            return norm
    saved = load_saved(settings_path=settings_path)
    return saved or "auto"


def resolve(
    mode: Optional[str] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    terminal: Optional[str] = None,
    detect_os: bool = True,
    settings_path: Optional[str] = None,
) -> str:
    """Resolve theme mode (`auto`/`dark`/`light`) to concrete `'dark'` or `'light'`."""
    eff = normalize_mode(mode) if mode else configured_mode(environ=environ, settings_path=settings_path)
    if eff in ("dark", "light"):
        return eff
    if terminal in ("dark", "light"):
        return terminal
    from_env = detect_from_env(environ)
    if from_env:
        return from_env
    if detect_os:
        os_theme = detect_os_theme()
        if os_theme:
            return os_theme
    return "dark"


def palette(resolved: Optional[str] = None, *, environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Return the hex color dictionary for `'dark'` or `'light'`."""
    name = resolved if resolved in PALETTES else resolve(environ=environ)
    return PALETTES[name]


def supports_truecolor(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether the terminal advertises 24-bit RGB SGR support."""
    env = os.environ if environ is None else environ
    ct = (env.get("COLORTERM") or "").lower()
    if "truecolor" in ct or "24bit" in ct:
        return True
    prog = env.get("TERM_PROGRAM") or ""
    return prog in ("iTerm.app", "WezTerm", "ghostty", "vscode", "Hyper", "WarpTerminal")


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def sgr_fg(
    role: str,
    resolved: Optional[str] = None,
    *,
    bold: bool = False,
    underline: bool = False,
    strike: bool = False,
    truecolor: Optional[bool] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    """Build the ANSI SGR prefix for a semantic role in the resolved dark/light palette."""
    name = resolved if resolved in PALETTES else resolve(environ=environ)
    use_rgb = supports_truecolor(environ) if truecolor is None else truecolor
    parts = []
    if bold:
        parts.append("1")
    if underline:
        parts.append("4")
    if strike:
        parts.append("9")
    if use_rgb:
        r, g, b = _hex_to_rgb(PALETTES[name][role])
        parts.append(f"38;2;{r};{g};{b}")
    else:
        idx = _ANSI_256[name][role]
        parts.append(f"38;5;{idx}")
    return f"\033[{';'.join(parts)}m"


def style(
    text: str,
    role: str,
    *,
    resolved: Optional[str] = None,
    color: bool = True,
    bold: bool = False,
    underline: bool = False,
    strike: bool = False,
    truecolor: Optional[bool] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    """Wrap `text` with dark/light-aware ANSI color codes when `color` is True."""
    if not color:
        return text
    return f"{sgr_fg(role, resolved, bold=bold, underline=underline, strike=strike, truecolor=truecolor, environ=environ)}{text}\033[0m"


def describe(
    explicit: Optional[str] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
    settings_path: Optional[str] = None,
) -> Dict[str, object]:
    """JSON-friendly summary of the active theme configuration."""
    mode = configured_mode(explicit=explicit, environ=environ, settings_path=settings_path)
    return {
        "mode": mode,
        "resolved": resolve(mode, environ=environ, settings_path=settings_path),
        "modes": list(MODES),
    }
