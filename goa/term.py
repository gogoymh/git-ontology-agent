"""Terminal text by display width: a Korean, Chinese or Japanese character (or an emoji) takes two columns, a combining
mark none. `goa chat` wraps answers with it so a line breaks between words, never inside one, and every following
line keeps the indent of the answer block (PRE-2311)."""
from __future__ import annotations

import re
import unicodedata
from typing import List, Optional

from . import theme as _theme

_ZERO = {"​", "‌", "‍", "⁠", "﻿"}
_TOKEN = re.compile(r"\s+|\S+")


def char_width(ch: str) -> int:
    """Columns one character takes on a terminal: 0, 1 or 2."""
    if ch in _ZERO or unicodedata.combining(ch) or "︀" <= ch <= "️":
        return 0
    if unicodedata.category(ch) in ("Cc", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def width(text: str) -> int:
    """Columns the text takes: the sum of its characters' widths."""
    return sum(char_width(c) for c in text)


def truncate(text: str, cols: int) -> str:
    """The longest start of `text` that fits in `cols` columns, with an ellipsis when something was cut."""
    if width(text) <= cols:
        return text
    out, used = [], 0
    for c in text:
        w = char_width(c)
        if used + w > cols - 1:
            break
        out.append(c)
        used += w
    return "".join(out) + "…"


def _split(word: str, cols: int) -> List[str]:
    """A word wider than a whole line, cut where the next character would not fit."""
    pieces, cur, used = [], [], 0
    for c in word:
        w = char_width(c)
        if cur and used + w > cols:
            pieces.append("".join(cur))
            cur, used = [], 0
        cur.append(c)
        used += w
    if cur:
        pieces.append("".join(cur))
    return pieces


def wrap(text: str, cols: int) -> List[str]:
    """Lines of at most `cols` columns: breaks fall on spaces, and a word only breaks when it is wider than a line
    (a long URL, or Chinese/Japanese written without spaces). Line breaks in the text are kept; blank lines stay."""
    cols = max(1, cols)
    lines: List[str] = []
    for para in text.split("\n"):
        cur, used = "", 0
        for i, tok in enumerate(_TOKEN.findall(para.rstrip())):
            w = width(tok)
            if tok.isspace():
                if cur or (i == 0 and w < cols // 2):   # a list's own indent stays; spaces at a break go
                    tok = tok.replace("\t", "    ")
                    w = width(tok)
                    cur, used = cur + tok, used + w
                continue
            if used + w <= cols:
                cur, used = cur + tok, used + w
                continue
            if cur.strip():
                lines.append(cur.rstrip())
            cur, used = "", 0
            if w > cols:
                *full, tok = _split(tok, cols)
                lines.extend(full)
                w = width(tok)
            cur, used = tok, w
        lines.append(cur.rstrip())
    return lines


_HEADING_RE = re.compile(r"^(#{1,4})\s+(.*)$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^(\s*)(\d+)\.\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s*>\s?(.*)$")
_RULE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_INLINE_RE = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*|~~[^~\n]+~~|\[[^\]\n]+\]\([^)\n]+\))")


def _style_inline(line: str, color: bool, resolved: str = "dark") -> str:
    """Apply dark/light-aware ANSI styles to inline Markdown spans (`code`, **bold**, ~~strike~~, [label](url))."""
    def repl(m: re.Match) -> str:
        tok = m.group(0)
        if tok.startswith("`") and tok.endswith("`"):
            inner = tok[1:-1]
            return _theme.style(inner, "code", resolved=resolved, color=color)
        if tok.startswith("**") and tok.endswith("**"):
            inner = tok[2:-2]
            return f"\033[1m{inner}\033[0m" if color else inner
        if tok.startswith("~~") and tok.endswith("~~"):
            inner = tok[2:-2]
            return _theme.style(inner, "muted", resolved=resolved, color=color, strike=True)
        if tok.startswith("[") and "](" in tok and tok.endswith(")"):
            label, _, url = tok[1:-1].partition("](")
            if not color:
                return f"{label} ({url})"
            return (
                _theme.style(label, "link", resolved=resolved, color=True, underline=True)
                + " "
                + _theme.style(f"({url})", "muted", resolved=resolved, color=True)
            )
        return tok

    return _INLINE_RE.sub(repl, line)


def _has_markdown(text: str) -> bool:
    for line in text.split("\n"):
        if (_HEADING_RE.match(line) or _BULLET_RE.match(line) or _ORDERED_RE.match(line)
                or _QUOTE_RE.match(line) or _RULE_RE.match(line) or line.strip().startswith("```")):
            return True
    return bool(_INLINE_RE.search(text))


def render_markdown(text: str, cols: int, color: bool = True, theme_name: Optional[str] = None) -> List[str]:
    """Render Markdown for a terminal column width. Plain text without Markdown syntax delegates to `wrap`."""
    cols = max(1, cols)
    if not _has_markdown(text):
        return wrap(text, cols)
    resolved = _theme.resolve(theme_name) if color else "dark"
    out: List[str] = []
    in_code = False
    for raw in text.split("\n"):
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            lang = stripped[3:].strip()
            if in_code:
                label = f"─── {lang} " if lang else "───"
                bar = label + "─" * max(0, min(cols, 36) - width(label))
                out.append(_theme.style(bar, "muted", resolved=resolved, color=color))
            else:
                bar = "─" * min(cols, 36)
                out.append(_theme.style(bar, "muted", resolved=resolved, color=color))
            continue
        if in_code:
            for chunk in wrap(raw.rstrip(), max(1, cols - 2)):
                out.append(
                    f"{_theme.style('│', 'muted', resolved=resolved, color=True)} "
                    f"{_theme.style(chunk, 'code', resolved=resolved, color=True)}"
                    if color else f"│ {chunk}"
                )
            continue
        if _RULE_RE.match(raw):
            rule = "─" * min(cols, 36)
            out.append(_theme.style(rule, "muted", resolved=resolved, color=color))
            continue
        hm = _HEADING_RE.match(raw)
        if hm:
            title = hm.group(2).strip()
            role = "accent" if len(hm.group(1)) <= 2 else "subHeading"
            for line in wrap(title, cols):
                out.append(_theme.style(line, role, resolved=resolved, color=color, bold=True))
            continue
        bm = _BULLET_RE.match(raw)
        if bm:
            indent = " " * min(len(bm.group(1)), max(0, cols // 3))
            prefix = f"{indent}• "
            body_cols = max(1, cols - width(prefix))
            wrapped = wrap(bm.group(2).strip(), body_cols) or [""]
            out.append(
                f"{indent}{_theme.style('•', 'accent', resolved=resolved, color=True)} {_style_inline(wrapped[0], color, resolved)}"
                if color else f"{prefix}{_style_inline(wrapped[0], False)}"
            )
            cont = " " * width(prefix)
            for wline in wrapped[1:]:
                out.append(f"{cont}{_style_inline(wline, color, resolved)}")
            continue
        om = _ORDERED_RE.match(raw)
        if om:
            indent = " " * min(len(om.group(1)), max(0, cols // 3))
            num = f"{om.group(2)}."
            prefix = f"{indent}{num} "
            body_cols = max(1, cols - width(prefix))
            wrapped = wrap(om.group(3).strip(), body_cols) or [""]
            out.append(
                f"{indent}{_theme.style(num, 'accent', resolved=resolved, color=True, bold=True)} {_style_inline(wrapped[0], color, resolved)}"
                if color else f"{prefix}{_style_inline(wrapped[0], False)}"
            )
            cont = " " * width(prefix)
            for wline in wrapped[1:]:
                out.append(f"{cont}{_style_inline(wline, color, resolved)}")
            continue
        qm = _QUOTE_RE.match(raw)
        if qm:
            body_cols = max(1, cols - 2)
            for line in wrap(qm.group(1).strip(), body_cols) or [""]:
                out.append(
                    f"{_theme.style('┃', 'accent', resolved=resolved, color=True)} "
                    f"{_theme.style(_style_inline(line, False), 'quote', resolved=resolved, color=True)}"
                    if color else f"┃ {_style_inline(line, False)}"
                )
            continue
        if not stripped:
            out.append("")
            continue
        for line in wrap(raw.rstrip(), cols):
            out.append(_style_inline(line, color, resolved))
    return out
