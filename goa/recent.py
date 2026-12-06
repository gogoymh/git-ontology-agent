"""Conversations this machine has opened, so `/resume` (and `goa resume`) can bring one back.

Each conversation stays where it always was, a git repository; this file only remembers where those are:
`conversations.json` beside the saved default (`connect.config_path()`), or GOA_CONVERSATIONS. What a row shows
(the first request, when it last answered, how many requests) is read from the repository itself when listed,
so nothing in the list can disagree with git. A folder that is gone or never answered is left out.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Any, Dict, List, Optional

from . import connect, log

_log = log.get("recent")
KEEP = 200   # paths remembered; the oldest fall off


def path() -> str:
    return os.environ.get("GOA_CONVERSATIONS") or os.path.join(os.path.dirname(connect.config_path()),
                                                                "conversations.json")


def _load() -> Dict[str, float]:
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def remember(repo: str) -> None:
    """Note that `repo` was opened now. Never fails the caller: a list that cannot be written only loses a row."""
    repo = os.path.abspath(repo)
    seen = _load()
    seen[repo] = time.time()
    keep = dict(sorted(seen.items(), key=lambda kv: kv[1], reverse=True)[:KEEP])
    target = path()
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".conversations-", dir=os.path.dirname(target) or ".")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(keep, f, ensure_ascii=False)
        os.replace(tmp, target)
        _log.debug("remembered conversation %s (%d known)", repo, len(keep))
    except OSError as e:
        _log.warning("could not remember conversation %s: %s", repo, e)


def _summary(repo_path: str) -> Optional[Dict[str, Any]]:
    """What the list shows for one conversation, or None when it has no answer to resume from."""
    from .gitstore import ANSWERS, Repo
    if not (os.path.isdir(os.path.join(repo_path, ".git")) or os.path.isfile(os.path.join(repo_path, "HEAD"))):
        return None
    try:
        repo = Repo(repo_path)
        if not repo.rev(ANSWERS):
            return None
        first = repo.git("rev-list", "--max-parents=0", ANSWERS).splitlines()[-1]
        try:
            title = repo.show(first, "user.txt").splitlines()[0].strip()
        except (RuntimeError, IndexError):
            title = ""
        updated = int(repo.git("log", "-1", "--format=%ct", ANSWERS) or 0)
        requests = len(repo.branches("req/")) + len(repo.branches("cancelled/req/"))
    except (RuntimeError, OSError, ValueError) as e:
        _log.warning("skipping conversation %s: %s", repo_path, e)
        return None
    return {"repo": repo_path, "title": title, "updated": updated, "requests": requests}


def conversations(limit: int = 20, exclude: str = "") -> List[Dict[str, Any]]:
    """The conversations that can be resumed, most recently answered first; `exclude` is the one already open."""
    skip = os.path.abspath(exclude) if exclude else ""
    seen = _load()
    rows = []
    for repo in seen:
        if repo == skip:
            continue
        row = _summary(repo)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: (r["updated"], seen[r["repo"]]), reverse=True)
    _log.info("listed %d resumable conversations", len(rows[:limit]))
    return rows[:limit]
