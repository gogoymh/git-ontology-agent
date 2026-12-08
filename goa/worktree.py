"""Per-request git worktrees for isolated, parallel file edits and clean rollback.

When the user's working folder is inside a git repository with at least one commit, each open
request `req/<n>` gets its own git worktree on branch `goa/req/<n>` under `<goa-repo>/worktrees/req-<n>`.
- File edits stay isolated per request, so independent requests run concurrently without stepping on each other.
- Cancelling a request (`k4`) or failing to start discards its worktree and branch, leaving the main folder untouched.
- Completing a request commits its worktree edits and merges `goa/req/<n>` into the user's working folder,
  then removes the temporary worktree and branch. If a merge conflicts, the merge is aborted so the main
  folder stays clean and `goa/req/<n>` is preserved for inspection.

Set `GOA_WORKTREE=0` to disable worktree isolation. Non-git folders fall back transparently to direct workspace use.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import log

_log = log.get("worktree")

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")


def _validate_req_n(n: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
        raise ValueError(f"invalid request number: {n!r}")
    return n


def _validate_branch(branch: str) -> str:
    if (not isinstance(branch, str) or not _BRANCH_RE.match(branch)
            or ".." in branch or "//" in branch or "/." in branch
            or branch.endswith("/") or branch.endswith(".lock")):
        raise ValueError(f"invalid worktree branch: {branch!r}")
    return branch


def _validate_sha(sha: str) -> str:
    if not isinstance(sha, str) or not _SHA_RE.match(sha):
        raise ValueError(f"invalid commit sha: {sha!r}")
    return sha


def enabled() -> bool:
    """Whether per-request git worktrees are enabled (on unless GOA_WORKTREE=0)."""
    return os.environ.get("GOA_WORKTREE", "1").strip().lower() not in ("0", "false", "no", "off")


@dataclass
class Worktree:
    n: int
    branch: str     # e.g. "goa/req/1"
    root: str       # worktree checkout root, e.g. "<goa-repo>/worktrees/req-1"
    workdir: str    # working directory inside the worktree (root + relative subdir)
    base: str       # commit sha the worktree was branched from


@dataclass
class MergeResult:
    status: str     # "clean" | "noop" | "conflict" | "error"
    files: List[str] = field(default_factory=list)
    branch: str = ""
    detail: str = ""


def _git(cwd: str, *args: str, env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, env=env)
    return p.returncode, p.stdout, p.stderr


class WorktreeManager:
    """Manages per-request git worktrees for a user's workspace repository."""

    def __init__(self, repo_dir: str, workspace_dir: str):
        self.repo_dir = os.path.abspath(repo_dir)
        self.workspace_dir = os.path.abspath(workspace_dir) if workspace_dir else ""
        self._lock = threading.Lock()
        self.toplevel = ""
        self.relpath = ""
        self.available = False
        self._identity_args: Optional[List[str]] = None
        self._detect()

    def _detect(self) -> None:
        if not enabled() or not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            return
        code, out, _ = _git(self.workspace_dir, "rev-parse", "--show-toplevel")
        if code != 0 or not out.strip():
            _log.debug("workspace %s is not a git repository; worktrees disabled", self.workspace_dir)
            return
        toplevel = os.path.realpath(out.strip())
        if toplevel == os.path.realpath(self.repo_dir):
            _log.debug("workspace %s is the conversation repo itself; worktrees disabled", self.workspace_dir)
            return
        code, head, _ = _git(toplevel, "rev-parse", "--verify", "HEAD")
        if code != 0 or not head.strip():
            _log.debug("workspace git repo %s has no commits yet; worktrees disabled", toplevel)
            return
        ws_real = os.path.realpath(self.workspace_dir)
        rel = os.path.relpath(ws_real, toplevel)
        self.toplevel = toplevel
        self.relpath = "" if rel == "." else rel
        self.available = True
        _log.info("worktree manager ready repo=%s relpath=%s head=%s", self.toplevel, self.relpath or ".",
                  head.strip()[:7])

    def _git_identity(self, cwd: str) -> List[str]:
        """Fallback author/committer config only when the repository has none configured."""
        if self._identity_args is not None:
            return list(self._identity_args)
        args: List[str] = []
        c_name, out_name, _ = _git(cwd, "config", "user.name")
        if c_name != 0 or not out_name.strip():
            args += ["-c", "user.name=GOA"]
        c_mail, out_mail, _ = _git(cwd, "config", "user.email")
        if c_mail != 0 or not out_mail.strip():
            args += ["-c", "user.email=goa@local"]
        self._identity_args = args
        return list(args)

    def _worktrees_dir(self) -> str:
        return os.path.realpath(os.path.join(self.repo_dir, "worktrees"))

    def _validate_root(self, root: str) -> str:
        if not isinstance(root, str) or not root.strip():
            raise ValueError("empty worktree root")
        if root.startswith("-") or any(ord(ch) < 32 or ch == "\x7f" for ch in root):
            raise ValueError(f"invalid worktree root: {root!r}")
        base = self._worktrees_dir()
        target = os.path.realpath(root)
        try:
            common = os.path.commonpath([base, target])
        except ValueError as exc:
            raise ValueError(f"worktree root outside {base}: {root!r}") from exc
        if common != base or target == base:
            raise ValueError(f"worktree root escapes {base}: {root!r}")
        return root

    def _worktree_root(self, n: int) -> str:
        _validate_req_n(n)
        return os.path.join(self.repo_dir, "worktrees", f"req-{n}")

    def _workdir(self, root: str) -> str:
        return os.path.join(root, self.relpath) if self.relpath else root

    def _branch_exists(self, branch: str) -> bool:
        _validate_branch(branch)
        code, _, _ = _git(self.toplevel, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
        return code == 0

    def _pick_branch(self, n: int) -> str:
        _validate_req_n(n)
        base_name = f"goa/req/{n}"
        if not self._branch_exists(base_name):
            return base_name
        # Stale branch from a previous conversation: delete it if not checked out anywhere
        code, _, _ = _git(self.toplevel, "branch", "-D", "--", base_name)
        if code == 0:
            _log.debug("deleted stale worktree branch %s before reuse", base_name)
            return base_name
        return f"goa/req/{n}-{int(time.time() * 1000) % 100000}"

    def create(self, n: int) -> Optional[Worktree]:
        """Create an isolated git worktree branched from current HEAD for request `n`."""
        _validate_req_n(n)
        if not self.available or not enabled():
            return None
        with self._lock:
            code, head, err = _git(self.toplevel, "rev-parse", "--verify", "HEAD")
            if code != 0 or not head.strip():
                _log.warning("cannot create worktree for req/%d: %s", n, err.strip())
                return None
            base = _validate_sha(head.strip())
            root = self._validate_root(self._worktree_root(n))
            os.makedirs(os.path.dirname(root), exist_ok=True)
            if os.path.exists(root):
                self._remove_path_unlocked(root)
            branch = _validate_branch(self._pick_branch(n))
            code, _, err = _git(self.toplevel, "worktree", "add", "-b", branch, "--", root, base)
            if code != 0:
                _log.error("git worktree add failed for req/%d: %s", n, err.strip())
                return None
            wt = Worktree(n=n, branch=branch, root=root, workdir=self._workdir(root), base=base)
            _log.info("created worktree %s (branch %s at %s)", wt.root, wt.branch, wt.base[:7])
            return wt

    def restore(self, n: int, branch: str = "", root: str = "", base: str = "") -> Optional[Worktree]:
        """Reconnect an existing worktree for an open task after restart, or create one if missing."""
        _validate_req_n(n)
        if branch:
            _validate_branch(branch)
        if root:
            self._validate_root(root)
        if base:
            _validate_sha(base)
        if not self.available or not enabled():
            return None
        with self._lock:
            root = self._validate_root(root or self._worktree_root(n))
            branch = _validate_branch(branch or f"goa/req/{n}")
            if os.path.isdir(root):
                code, cur, _ = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
                if code == 0 and cur.strip() == branch:
                    if not base:
                        c2, mb, _ = _git(self.toplevel, "merge-base", "HEAD", branch)
                        base = mb.strip() if c2 == 0 and mb.strip() else ""
                    if not base:
                        c3, h, _ = _git(root, "rev-parse", "--verify", "HEAD")
                        base = h.strip() if c3 == 0 else ""
                    if base:
                        _validate_sha(base)
                    wt = Worktree(n=n, branch=branch, root=root, workdir=self._workdir(root), base=base)
                    _log.info("restored worktree %s (branch %s)", wt.root, wt.branch)
                    return wt
        return self.create(n)

    def merge(self, wt: Worktree, title: str = "") -> MergeResult:
        """Commit any uncommitted edits in `wt`, merge its branch into the main workspace, and clean up.

        On merge conflict, aborts the merge in the main workspace so it stays clean and preserves `wt.branch`.
        """
        _validate_req_n(wt.n)
        _validate_branch(wt.branch)
        self._validate_root(wt.root)
        if wt.base:
            _validate_sha(wt.base)
        if not self.available or not os.path.isdir(wt.root):
            return MergeResult("noop")
        with self._lock:
            # 1. Commit any uncommitted modifications or untracked files in the worktree
            code, status, err = _git(wt.root, "status", "--porcelain")
            if code != 0:
                _log.error("worktree status failed for %s: %s", wt.branch, err.strip())
                return MergeResult("error", branch=wt.branch, detail=err.strip())
            if status.strip():
                c_add, _, e_add = _git(wt.root, "add", "-A")
                if c_add != 0:
                    _log.error("worktree git add failed for %s: %s", wt.branch, e_add.strip())
                    return MergeResult("error", branch=wt.branch, detail=e_add.strip())
                msg = f"goa: apply req/{wt.n}" + (f" ({title})" if title else "")
                id_args = self._git_identity(wt.root)
                c_com, _, e_com = _git(wt.root, *id_args, "commit", "-m", msg)
                if c_com != 0:
                    _log.error("worktree git commit failed for %s: %s", wt.branch, e_com.strip())
                    return MergeResult("error", branch=wt.branch, detail=e_com.strip())
                _log.debug("committed worktree changes on %s", wt.branch)

            # 2. Check if the worktree branch has any commits ahead of its base
            c_cnt, cnt_out, _ = _git(self.toplevel, "rev-list", "--count", f"{wt.base}..{wt.branch}")
            ahead = int(cnt_out.strip()) if c_cnt == 0 and cnt_out.strip().isdigit() else 0
            if ahead == 0:
                self._remove_unlocked(wt, delete_branch=True)
                _log.debug("worktree %s had no file changes; cleaned up", wt.branch)
                return MergeResult("noop")

            # 3. Record changed files and merge into main workspace HEAD
            _, diff_out, _ = _git(self.toplevel, "diff", "--name-only", f"{wt.base}..{wt.branch}")
            files = [line.strip() for line in diff_out.splitlines() if line.strip()]
            id_args = self._git_identity(self.toplevel)
            c_m, out_m, err_m = _git(self.toplevel, *id_args, "merge", "--no-edit", wt.branch)
            if c_m == 0:
                self._remove_unlocked(wt, delete_branch=True)
                _log.info("merged worktree branch %s (%d file(s)) into %s", wt.branch, len(files), self.toplevel)
                return MergeResult("clean", files=files, branch=wt.branch)

            # 4. Conflict or dirty-tree refusal: abort merge if in progress and preserve branch
            _, conf_out, _ = _git(self.toplevel, "diff", "--name-only", "--diff-filter=U")
            conflicted = [line.strip() for line in conf_out.splitlines() if line.strip()]
            c_mh, _, _ = _git(self.toplevel, "rev-parse", "-q", "--verify", "MERGE_HEAD")
            if c_mh == 0:
                _git(self.toplevel, "merge", "--abort")
            self._remove_unlocked(wt, delete_branch=False)
            detail = (err_m or out_m).strip()
            _log.warning("worktree merge conflict for %s (files=%s); aborted merge and kept branch %s",
                         wt.branch, conflicted or files, wt.branch)
            return MergeResult("conflict", files=conflicted or files, branch=wt.branch, detail=detail)

    def discard(self, wt: Worktree) -> None:
        """Remove the worktree and delete its branch without touching the main workspace."""
        if not self.available:
            return
        with self._lock:
            self._remove_unlocked(wt, delete_branch=True)
            _log.info("discarded worktree %s and branch %s", wt.root, wt.branch)

    def cleanup_all(self, worktrees: List[Worktree]) -> None:
        """Discard all active worktrees and prune any stale registrations."""
        if not self.available:
            return
        with self._lock:
            for wt in worktrees:
                self._remove_unlocked(wt, delete_branch=True)
            wt_dir = os.path.join(self.repo_dir, "worktrees")
            if os.path.isdir(wt_dir):
                for entry in os.listdir(wt_dir):
                    self._remove_path_unlocked(os.path.join(wt_dir, entry))
                try:
                    os.rmdir(wt_dir)
                except OSError:
                    pass
            _git(self.toplevel, "worktree", "prune")

    def _remove_path_unlocked(self, root: str) -> None:
        self._validate_root(root)
        code, _, _ = _git(self.toplevel, "worktree", "remove", "--force", "--", root)
        if code != 0 and os.path.exists(root):
            shutil.rmtree(root, ignore_errors=True)
            _git(self.toplevel, "worktree", "prune")

    def _remove_unlocked(self, wt: Worktree, delete_branch: bool) -> None:
        self._validate_root(wt.root)
        if os.path.exists(wt.root):
            self._remove_path_unlocked(wt.root)
        else:
            _git(self.toplevel, "worktree", "prune")
        if delete_branch and wt.branch:
            _validate_branch(wt.branch)
            if self._branch_exists(wt.branch):
                _git(self.toplevel, "branch", "-D", "--", wt.branch)
        wt_dir = os.path.join(self.repo_dir, "worktrees")
        if os.path.isdir(wt_dir):
            try:
                if not os.listdir(wt_dir):
                    os.rmdir(wt_dir)
            except OSError:
                pass
