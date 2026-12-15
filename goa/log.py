"""One English logger for every module. GOA_LOG=debug|info|warning (default warning)."""
from __future__ import annotations

import logging
import os
import re

_configured = False

_LOG_SECRET_RE = re.compile(
    r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b"
    r"|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _LOG_SECRET_RE.sub("[REDACTED_SECRET]", record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(_LOG_SECRET_RE.sub("[REDACTED_SECRET]", a) if isinstance(a, str) else a
                                    for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: (_LOG_SECRET_RE.sub("[REDACTED_SECRET]", v) if isinstance(v, str) else v)
                               for k, v in record.args.items()}
        return True


def get(name: str) -> logging.Logger:
    global _configured
    if not _configured:
        level = os.environ.get("GOA_LOG", "warning").upper()
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(_RedactFilter())
        root = logging.getLogger("goa")
        root.addHandler(handler)
        root.setLevel(getattr(logging, level, logging.WARNING))
        root.propagate = False
        _configured = True
    return logging.getLogger("goa." + name)
