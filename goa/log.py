"""One English logger for every module. GOA_LOG=debug|info|warning|error prints it on stderr; without it the screen stays clean."""
from __future__ import annotations

import logging
import os

from .intake import redact

_configured = False


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: (redact(v) if isinstance(v, str) else v)
                               for k, v in record.args.items()}
        return True


def get(name: str) -> logging.Logger:
    global _configured
    if not _configured:
        level = os.environ.get("GOA_LOG", "warning").upper()
        handler = logging.StreamHandler() if os.environ.get("GOA_LOG") else logging.NullHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(_RedactFilter())
        root = logging.getLogger("goa")
        root.addHandler(handler)
        root.setLevel(getattr(logging, level, logging.WARNING))
        root.propagate = False
        _configured = True
    return logging.getLogger("goa." + name)
