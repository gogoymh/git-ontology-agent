"""Terminal text by display width: a Korean, Chinese or Japanese character (or an emoji) takes two columns, a combining
mark none. `goa chat` wraps answers with it so a line breaks between words, never inside one, and every following
line keeps the indent of the answer block (PRE-2311)."""
from __future__ import annotations

import re
import unicodedata
from typing import List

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
