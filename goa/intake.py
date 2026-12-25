"""What happens to a message before anything reads it: keys and personal numbers are taken out, and a very long one is read in part.

Every message passes `take` once, in `Agent.submit`, so nothing after it (a branch, an answer, a log line, a prompt)
ever holds the key; `Repo` runs `redact` again on everything it is about to write. A long message is kept whole in
git, but only its first READ_CHARS characters are interpreted: `Message` is that part, and carries the whole text."""
from __future__ import annotations

import re
import unicodedata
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
    ("jwt", re.compile(_L + r"eyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,8000}(?:\.[A-Za-z0-9_-]{0,4000})?")),
    ("stripe_key", re.compile(_L + r"(?:(?:sk|rk|pk)_(?:live|test)_|whsec_)[A-Za-z0-9]{16,}")),
    ("gitlab_token", re.compile(_L + r"gl(?:pat|dt|rt|ptt|cbt|ft|soat)-[A-Za-z0-9_-]{16,}")),
    ("npm_token", re.compile(_L + r"npm_[A-Za-z0-9]{30,}")),
    ("huggingface_token", re.compile(_L + r"hf_[A-Za-z0-9]{30,}")),
    ("authorization", re.compile(r"(?i)(?<![A-Za-z0-9])(?:bearer|authorization\s{0,3}:\s{0,3}(?:basic|token))\s{1,3}"
                                 r"(?P<secret>(?=[A-Za-z_.~+/-]{0,200}\d)[A-Za-z0-9_.~+/-]{16,}={0,2})")),
    ("url_password", re.compile(r"(?i)(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{1,20}://[^\s:/@\"'\\]{0,64}:"
                                r"(?!\[REDACTED)(?P<secret>[^\s/\"'\\]{1,200})@")),
)
_VALUE = (r"(?!\[REDACTED)(?P<secret>\"[^\"\n]{1,128}\"|'[^'\n]{1,128}'|"
          r"(?:(?=[^\s가-힣]{0,64}\d)|(?=[^\s가-힣]{6}))[^\s\"',;가-힣](?:[^\s,;가-힣]|[,;](?=[^\s가-힣])){3,127})")
# These read words around them, so they are looked for in what a person wrote and in each value of a claim, never in
# the JSON of state.yaml, where one could run past the end of a string or mask a plain number.
TEXT_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("password", re.compile(r"(?i)(?:비밀번호|패스워드|(?<![가-힣])(?:비번|암호)|(?<![A-Za-z0-9])(?:[a-z0-9]{1,20}_){0,4}(?:password|passwd|pwd|passcode))"
                            r"\s{0,3}[:=：]\s{0,3}" + _VALUE)),
    ("password_said", re.compile(r"(?i)(?:(?:비밀번호|패스워드|(?<![가-힣])비번)\s?(?:은|는|이|가)?|(?<![A-Za-z0-9])password(?:\s+is)?)\s{1,3}"
                                 r"(?!\[REDACTED)(?P<secret>(?=[A-Za-z!-/:-@]{0,63}\d)(?=[^A-Za-z\s가-힣]{0,63}[A-Za-z])"
                                 r"[A-Za-z0-9!-+\--/:-@\[-`{-~]{6,64})")),
)
_RRN = re.compile(r"(?<![0-9A-Za-z_.,-])(\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(\s?[-–]\s?|)([1-8]\d{6})"
                  r"(?![0-9A-Za-z_-]|\s?(?:개|원|명|건|won\b|units?\b))")
_CARD = re.compile(r"(?<![0-9A-Za-z_.,-])(?:\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}([ -])\d{6}\2\d{4,5}|\d{14,16})"
                   r"(?![0-9A-Za-z_-]|[.,]\d|\s?(?:개|원|명|건|won\b|units?\b))")
_CARD_PREFIX = re.compile(r"4|5[0-8]|6(?:011|[2-9])|2(?:2[2-9]|[3-6]|7[0-2])|3[0-9]|9[0-9]{3}")
# One quick look before the patterns run: nearly every text holds none of these.
_HINT = re.compile(r"sk-|gh[pousr]_|github_pat_|AKIA|ASIA|AIza|xox[abprs]-|PRIVATE KEY|(?i:_KEY|_TOKEN|PASSWORD)\s*="
                   r"|eyJ|[srp]k_(?:live|test)_|whsec_|gl[a-z]{2,4}-|npm_|hf_|(?i:bearer|authorization)|://[^\s/]{0,264}@")
_TEXT_HINT = re.compile(r"(?i)비밀번호|패스워드|비번|암호|passw|pwd|passcode|\d{6}\s?[-–]?\s?\d{7}|\d{4}[ -]?\d{4}")


def _resident(m: "re.Match[str]") -> str:
    """A resident registration number, by its check digit. One given out since October 2020 has none, so it is known by the
    word for it right before."""
    d = [int(c) for c in m.group(1) + m.group(3)]
    odd = sum(a * b for a, b in zip(d, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5))) % 11
    good = d[12] in ((11 - odd) % 10, (13 - odd) % 10 if d[6] in (5, 6, 7, 8) else -1)
    called = re.search(r"(?:주민|외국인)\s?(?:등록)?\s?번호\S{0,3}\s{0,3}$", m.string[max(0, m.start() - 24):m.start()])
    return MASK if good or called and m.group(2) else m.group()


def _card(m: "re.Match[str]") -> str:
    """A payment card number: the first digits of a card network, and the Luhn check digit."""
    digits = re.sub(r"\D", "", m.group())
    if not 14 <= len(digits) <= 19 or not _CARD_PREFIX.match(digits):
        return m.group()
    total = sum(sum(divmod(int(c) * (2 if i % 2 else 1), 10)) for i, c in enumerate(reversed(digits)))
    return MASK if total % 10 == 0 else m.group()


def _hide(m: "re.Match[str]") -> str:
    a, b = m.span("secret")
    return m.group()[:a - m.start()] + MASK + m.group()[b - m.start():]


def redact(text: str, json: bool = False) -> str:
    """`text` with every key, password, resident registration number and card number in it masked. With `json`, `text`
    is written JSON whose strings were masked one by one before: only what cannot break it is looked for."""
    if not text:
        return text or ""
    if not json and _TEXT_HINT.search(text):  # first: a password goes as a whole, not only the part that looks like a key
        for _, pat in TEXT_PATTERNS:
            text = pat.sub(_hide, text)
        text = _CARD.sub(_card, _RRN.sub(_resident, text))
    if _HINT.search(text):
        for kind, pat in SECRET_PATTERNS:
            if kind == "generic_secret_assign":
                text = pat.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED]"), text)
            else:
                text = pat.sub(_hide if "secret" in pat.groupindex else MASK, text)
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


# Half a character (a surrogate alone), control characters but tab and line ends, and the marks that turn the direction of
# text around: none can be written to git as UTF-8 or read in an answer as it was meant.
_ODD = re.compile("[\ud800-\udfff\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ufeff]")


def written(text: str) -> str:
    """`text` with every character that cannot be kept or shown replaced by U+FFFD."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _ODD.sub("\ufffd", text) if _ODD.search(text) else text


_JAMO = re.compile("[\u1100-\u11ff\ua960-\ua97f\ud7b0-\ud7ff]")


def composed(text: str) -> str:
    """`text` with Hangul written letter by letter (NFD, as macOS file names and some keyboards send it) as syllables."""
    return unicodedata.normalize("NFC", text) if _JAMO.search(text) else text


_FENCED = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_BLANKS = re.compile(r"\s{40,}")


def squeezed(text: str) -> str:
    """`text` with every run of 40 blanks or more as one blank, or as an empty line with the indentation after it when the
    run has line ends. Fenced code and ordinary indentation stay as they were sent."""
    if not _BLANKS.search(text):
        return text

    def short(m: "re.Match[str]") -> str:
        head, end, tail = m.group().rpartition("\n")
        return " " if not end else ("\n\n" if "\n" in head else "\n") + (tail if len(tail) < 40 else " ")

    out, at = [], 0
    for m in _FENCED.finditer(text):
        out += [_BLANKS.sub(short, text[at:m.start()]), m.group()]
        at = m.end()
    return "".join([*out, _BLANKS.sub(short, text[at:])])


class Taken(NamedTuple):
    text: str        # what is interpreted (a Message when it was cut)
    redacted: bool   # a key was masked
    cut: bool        # only the first READ_CHARS characters are read


def take(raw: str) -> Taken:
    """The message as it is worked on. The whole of it is masked before it is cut, so no key is cut in two."""
    full = written(whole(raw)).strip()
    clean = redact(full)
    redacted = clean != full or getattr(raw, "redacted", False)
    if isinstance(raw, Message):  # taken before, by `Agent.split_intents`
        return Taken(Message(squeezed(composed(redact(written(str(raw))))).strip(), clean, redacted), redacted, len(squeezed(clean)) > READ_CHARS)
    read = squeezed(composed(clean))
    if len(read) <= READ_CHARS:
        return Taken(clean if read == clean else Message(read, clean, redacted), redacted, False)
    return Taken(Message(read[:READ_CHARS].strip(), clean, redacted), redacted, True)
