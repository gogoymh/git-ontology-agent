"""What happens to a message before anything reads it: keys are taken out, and a very long one is read in part.

Every message passes `take` once, in `Agent.submit`, so nothing after it (a branch, an answer, a log line, a prompt)
ever holds the key; `Repo` runs `redact` again on everything it is about to write. A long message is kept whole in
git, but only its first READ_CHARS characters are interpreted: `Message` is that part, and carries the whole text."""
from __future__ import annotations

import re
from typing import NamedTuple, Optional, Tuple

READ_CHARS = 8000  # characters of a message that are interpreted
MASK = "[REDACTED_SECRET]"

# Letters of any script may stand right next to a key ("토큰은ghp_...를"), so the edges are ASCII ones, not \b.
_L, _R = r"(?<![A-Za-z0-9_-])", r"(?![A-Za-z0-9])"
SECRET_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("anthropic_key", re.compile(_L + r"sk-ant-[A-Za-z0-9_-]{20,}")),
    # a bare "sk-" may start a plain name ("sk-learn-pipeline-..."): a key has a digit and a long unbroken run
    ("openai_key", re.compile(_L + r"sk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}"
                              r"|(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z0-9]{16})[A-Za-z0-9_-]{20,})")),
    ("github_token", re.compile(_L + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("aws_access_key", re.compile(_L + r"(?:AKIA|ASIA)[0-9A-Z]{16}" + _R)),
    ("google_api_key", re.compile(_L + r"AIza[0-9A-Za-z_-]{35}" + _R)),
    ("slack_token", re.compile(_L + r"xox[abprs]-[A-Za-z0-9-]{20,}")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z]{2,10} )?PRIVATE KEY-----"
                               r"(?:[\s\S]*?-----END (?:[A-Z]{2,10} )?PRIVATE KEY-----|[A-Za-z0-9+/=\s\\]*)")),
    ("generic_secret_assign", re.compile(
        r"(?i)(?<![A-Za-z0-9_])(?:(?:[A-Z0-9]+_)*(?:API_KEY|SECRET_KEY|SECRET_ACCESS_KEY|ACCESS_TOKEN|PASSWORD))"
        r"\s*=\s*['\"]?([A-Za-z0-9_./+=-]{12,})['\"]?")),
)
# One quick look before the patterns run: nearly every text holds none of these.
_HINT = re.compile(r"sk-|gh[pousr]_|github_pat_|AKIA|ASIA|AIza|xox[abprs]-|PRIVATE KEY|(?i:_KEY|_TOKEN|PASSWORD)\s*=")


def redact(text: str) -> str:
    """`text` with every key in it masked."""
    if not text or not _HINT.search(text):
        return text or ""
    for kind, pat in SECRET_PATTERNS:
        if kind == "generic_secret_assign":
            text = pat.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED]"), text)
        else:
            text = pat.sub(MASK, text)
    return text


class Message(str):
    """The part of a message that is interpreted; `whole` is what the user sent, kept in git."""
    whole: str
    redacted: bool   # a key was masked in it

    def __new__(cls, text: str, whole: str = "", redacted: bool = False) -> "Message":
        self = super().__new__(cls, text)
        self.whole = whole or str(text)
        self.redacted = redacted
        return self

    def strip(self, chars: Optional[str] = None) -> "Message":  # type: ignore[override]
        """Still a Message: `str.strip` would drop the rest of the text."""
        return Message(str.strip(self, chars), self.whole.strip(chars), self.redacted)


def reading(text: str) -> str:
    """`text` as it is interpreted: a Message once it is longer than READ_CHARS, else unchanged."""
    if isinstance(text, Message) or len(text) <= READ_CHARS:
        return text
    return Message(text[:READ_CHARS], text)


def whole(text: str) -> str:
    """Everything the user sent, as plain text."""
    return text.whole if isinstance(text, Message) else text


class Taken(NamedTuple):
    text: str        # what is interpreted (a Message when it was cut)
    redacted: bool   # a key was masked
    cut: bool        # only the first READ_CHARS characters are read


def take(raw: str) -> Taken:
    """The message as it is worked on. The whole of it is masked before it is cut, so no key is cut in two."""
    full = whole(raw).strip()
    clean = redact(full)
    redacted = clean != full or getattr(raw, "redacted", False)
    if isinstance(raw, Message):  # taken before, by `Agent.split_intents`
        return Taken(Message(redact(str(raw)).strip(), clean, redacted), redacted, True)
    if len(clean) <= READ_CHARS:
        return Taken(clean, redacted, False)
    return Taken(Message(clean[:READ_CHARS].strip(), clean, redacted), redacted, True)
