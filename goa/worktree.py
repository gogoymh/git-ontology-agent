"""A folder of its own for each request's file edits, and the way back into the user's folder.

When the user's working folder is inside a git repository with at least one commit, each open request `req/<n>` works in a
git worktree on branch `goa/req/<n>` under `<goa-repo>/worktrees/req-<n>`, which starts from the folder as the user sees it:
what is not committed yet is in it, as a snapshot commit that never enters the user's branch.
- Independent requests run at the same time without stepping on each other.
- Completing a request puts its edits into the user's folder (see goa.landing): no merge, reset or checkout is ever run there.
- What could not be applied, and what was cancelled, is kept under `refs/goa/<conversation>/req/<n>`, a name used once. Only
  edits that were applied or thrown away are cleaned up, after landing.DONE_DAYS.

A folder without git is worked on the same way, with the versions in a repository of GOA's own (`<goa-repo>/files.git`); one
that is too large for that is edited directly. Set `GOA_WORKTREE=0` to always edit directly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import log
from .gitstore import clean_env, user_env
from .patterns import later

_log = log.get("worktree")
landing = later("landing")   # only work that edits files needs it

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
NOTES = "goa-files.json"   # the name of the conversation in the user's repository, in the conversation's git folder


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
    base: str       # commit the worktree started from: the user's last commit, or a snapshot on top of it
    on: Optional[str] = None   # full name of the branch the user was on ("" for none), None when it is not known
    lost: bool = False         # its folder was gone, so it began again from the user's files


@dataclass
class MergeResult:
    status: str     # "clean" | "noop" | "conflict" | "held" | "lost" | "error"
    files: List[str] = field(default_factory=list)
    branch: str = ""
    detail: str = ""
    why: str = ""                                          # what a held edit waits for (see landing.Landing)
    changes: List[Tuple[str, str, bool]] = field(default_factory=list)   # (A|M|D, path, on disk only)
    clashes: List[Any] = field(default_factory=list)       # landing.Clash
    commit: str = ""                                       # the commit on the user's branch
    ref: str = ""                                          # where the edit is kept, or what it changed is noted
    on: str = ""                                           # the branch it was made for
    leaks: List[Tuple[str, int]] = field(default_factory=list)   # (path, line) of what looks like a secret key
    ignored: List[str] = field(default_factory=list)       # files git ignores that were changed and not put in the folder


def _git(cwd: str, *args: str, env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, env=user_env() if env is None else env)
    return p.returncode, p.stdout, p.stderr


class WorktreeManager:
    """The work folders of one conversation, for one folder of the user's."""

    def __init__(self, repo_dir: str, workspace_dir: str):
        self._swept = False
        self.repo_dir = os.path.abspath(repo_dir)
        self.workspace_dir = os.path.abspath(workspace_dir) if workspace_dir else ""
        self._lock = threading.RLock()
        self.toplevel = ""
        self.relpath = ""
        self.available = False   # the folder is in a git repository of the user's
        self.plain = False       # it is in none: the versions are kept in GOA's own repository
        self.refused = False  # set once `git worktree add` was refused: later requests skip straight to the folder
        self._gitdir = ""
        self._place: Any = None
        self._identity_args: Optional[List[str]] = None
        self._detect()
        if self.usable and os.path.exists(os.path.join(self.repo_dir, "goa-landing.json")):
            self.place.recover()

    @property
    def usable(self) -> bool:
        """Whether a request can get a folder of its own."""
        return (self.available or self.plain) and not self.refused

    def _detect(self) -> None:
        if not enabled() or not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            return
        # One call answers it all: the top level (printed even when HEAD has no commit yet), the git folders and HEAD.
        code, out, _ = _git(self.workspace_dir, "rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-common-dir", "--verify", "HEAD")
        lines = out.splitlines()
        real, home = os.path.realpath(self.workspace_dir), os.path.realpath(self.repo_dir)
        if len(lines) < 3 or not lines[0].strip():
            if real != home and not real.startswith(home + os.sep):
                self.plain, self.toplevel = True, real
            _log.debug("workspace %s is not a git repository", self.workspace_dir)
            return
        toplevel = os.path.realpath(lines[0].strip())
        if toplevel == home:
            _log.debug("workspace %s is the conversation repo itself; worktrees disabled", self.workspace_dir)
            return
        self._hide(toplevel, os.path.join(self.workspace_dir, lines[2]))
        head = lines[3] if code == 0 and len(lines) > 3 else ""
        if not head.strip():
            self.plain, self.toplevel = True, real
            _log.debug("workspace git repo %s has no commits yet; worktrees disabled", toplevel)
            return
        rel = os.path.relpath(real, toplevel)
        self.toplevel, self._gitdir = toplevel, lines[1]
        self.relpath = "" if rel == "." else rel
        self.available = True
        _log.info("worktree manager ready repo=%s relpath=%s head=%s", self.toplevel, self.relpath or ".",
                  head.strip()[:7])

    def _hide(self, toplevel: str, common: str) -> None:
        """Keep GOA's folder out of the user's `git status` and commits. A repository inside another cannot ignore itself, so it goes
        in `info/exclude`, which is never committed, unless the user's rules leave it out already."""
        rel = os.path.relpath(os.path.realpath(self.repo_dir), toplevel).replace(os.sep, "/")
        if rel == "." or rel.startswith("../"):
            return
        rule, path = "/" + re.sub(r"([\\*?\[ ])", r"\\\1", rel) + "/", os.path.join(common, "info", "exclude")
        try:
            with open(path, encoding="utf-8", errors="surrogateescape") as f:
                text = f.read()
        except OSError:
            text = ""
        if rule in text.split("\n") or _git(toplevel, "check-ignore", "-q", "--", rel + "/")[0] == 0:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8", errors="surrogateescape") as f:
                f.write(("" if not text or text.endswith("\n") else "\n") + rule + "\n")
        except OSError as e:
            _log.warning("%s could not be hidden from git status: %s", rel, e)

    @property
    def place(self) -> Any:
        """The user's folder and the repository its versions are in."""
        if self._place is None:
            if self.plain:
                store = os.path.join(self.repo_dir, "files.git")
                if not os.path.isdir(store):
                    _git(self.workspace_dir, "init", "-q", "--bare", "--", store, env=clean_env())
                    os.makedirs(os.path.join(store, "info"), exist_ok=True)
                    for name, text in (("attributes", "* -text -filter -ident -working-tree-encoding\n"), ("exclude", "\n".join(landing.HEAVY) + "\n")):
                        with open(os.path.join(store, "info", name), "w", encoding="utf-8") as f:
                            f.write(text)   # every file is kept byte for byte
                self._place = landing.Place(self.toplevel, self.repo_dir, store, store, self._repo_relpath())
            else:
                self._place = landing.Place(self.toplevel, self.repo_dir, self._gitdir, "", self._repo_relpath())
            self._place.identity = tuple(self._git_identity(self.workspace_dir))
        return self._place

    def _git_identity(self, cwd: str) -> List[str]:
        """Fallback author/committer config only when the repository has none configured."""
        if self._identity_args is not None:
            return list(self._identity_args)
        args: List[str] = []
        _, out, _ = _git(cwd, "config", "--get-regexp", r"^user\.(name|email)$")
        found = {k for k, _, v in (line.partition(" ") for line in out.splitlines()) if v.strip()}
        if "user.name" not in found:
            args += ["-c", "user.name=GOA"]
        if "user.email" not in found:
            args += ["-c", "user.email=goa@local"]
        self._identity_args = args
        return list(args)

    # --- names ------------------------------------------------------------------------------------------------------------------
    def _notes(self) -> str:
        inner = os.path.join(self.repo_dir, ".git")
        return os.path.join(inner if os.path.isdir(inner) else self.repo_dir, NOTES)

    def _remembered(self) -> Dict[str, Any]:
        try:
            with open(self._notes(), encoding="utf-8") as f:
                got = json.load(f)
            return got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember(self, **what: Any) -> Dict[str, Any]:
        got = {**self._remembered(), **what}
        os.makedirs(os.path.dirname(self._notes()), exist_ok=True)
        with open(self._notes(), "w", encoding="utf-8") as f:
            json.dump(got, f)
        return got

    @property
    def conversation(self) -> str:
        """The name of this conversation in the user's repository, made once and never used by another."""
        got = str(self._remembered().get("id", ""))
        return got if re.fullmatch(r"[0-9a-f]{12}", got) else str(self._remember(id=secrets.token_hex(6))["id"])

    def kept_ref(self, n: int) -> str:
        return f"refs/goa/{self.conversation}/req/{_validate_req_n(n)}"

    def done_ref(self, n: int) -> str:
        return f"refs/goa/{self.conversation}/done/{_validate_req_n(n)}"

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

    def _repo_relpath(self) -> str:
        if not self.toplevel:
            return ""
        repo_real = os.path.realpath(self.repo_dir)
        try:
            common = os.path.commonpath([self.toplevel, repo_real])
        except ValueError:
            return ""
        if common != self.toplevel or repo_real == self.toplevel:
            return ""
        return os.path.relpath(repo_real, self.toplevel).replace(os.sep, "/").strip("/")

    def _pick_branch(self, n: int) -> str:
        """`goa/req/<n>`, or a name beside it when another conversation left that one: it may be the only place its work is in."""
        name, taken = f"goa/req/{_validate_req_n(n)}", 1
        while self.place.rev(f"refs/heads/{name}"):
            taken += 1
            name = f"goa/req/{n}-{taken}"
        return name

    # --- opening -----------------------------------------------------------------------------------------------------------------
    def too_large(self) -> bool:
        """Whether a folder without git holds too much to keep a version of; asked before the first request says it starts."""
        if not self.plain or self.refused:
            return False
        try:
            self.place.survey()
            return False
        except landing.Trouble as e:
            self.refused = True
            _log.warning("%s is edited directly and nothing can be undone: %s", self.toplevel, e)
            return True

    def say_once(self, what: str) -> bool:
        """True the first time `what` is asked in this conversation."""
        if self._remembered().get(what):
            return False
        self._remember(**{what: True})
        return True

    def create(self, n: int) -> Optional[Worktree]:
        """A work folder for request `n`, with the user's files as they are now, uncommitted ones included."""
        _validate_req_n(n)
        if not self.usable or not enabled():
            return None
        with self._lock:
            try:
                base, aside = self.place.snapshot(f"goa: the folder as req/{n} found it")
            except (landing.Trouble, OSError) as e:
                if self.plain:
                    self.refused = True
                    _log.warning("no work folder for req/%d (%s); working in %s directly", n, e, self.workspace_dir)
                    return None
                _log.warning("the uncommitted files are not in the work folder of req/%d: %s", n, e)
                base, aside = self.place.rev("HEAD"), []
            if not self._swept:
                self._swept = True
                self._sweep()
            return self._open(n, base, base, self.place.branch(), aside)

    def _open(self, n: int, base: str, start: str, on: Optional[str], aside: List[str]) -> Optional[Worktree]:
        """A work folder checked out at `start`, whose edits count from `base`."""
        root = self._validate_root(self._worktree_root(n))
        os.makedirs(os.path.dirname(root), exist_ok=True)
        if os.path.exists(root):
            self._rescue(root)
        branch = _validate_branch(self._pick_branch(n))
        code, _, err = self.place.raw("worktree", "add", "-b", branch, "--", root, start)
        if code != 0:
            self._abandon_unlocked(n, branch, root, err)
            return None
        os.makedirs(self._workdir(root), exist_ok=True)   # a folder nothing is committed in yet
        put = landing.furnish(self.toplevel, root, aside) if aside else {}
        wt = Worktree(n=n, branch=branch, root=root, workdir=self._workdir(root), base=base, on=on)
        with open(self._sidecar(root), "w", encoding="utf-8") as f:
            json.dump({"base": base, "on": on, **put}, f)
        _log.info("created worktree %s (branch %s at %s, %d ignored path(s) in it)", wt.root, wt.branch, start[:7], len(aside))
        return wt

    def _sidecar(self, root: str) -> str:
        """What GOA notes about a work folder, in git's own folder for it: gone when the work folder is removed."""
        with open(os.path.join(root, ".git"), encoding="utf-8", errors="surrogateescape") as f:
            return os.path.join(f.read().partition("gitdir:")[2].strip(), "goa.json")

    def _about(self, root: str) -> Dict[str, Any]:
        try:
            with open(self._sidecar(root), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _abandon_unlocked(self, n: int, branch: str, root: str, err: str) -> None:
        """`git worktree add` was refused (a hook that rejects branch names, permissions, a locked repository):
        take back what it may have left (the folder, its registration, the branch) and stop trying for this
        workspace, so the request goes on in the workspace folder itself with one warning instead of an error."""
        if os.path.exists(root):
            shutil.rmtree(root, ignore_errors=True)
        self.place.raw("worktree", "prune")
        if self.place.rev(f"refs/heads/{branch}"):
            self.place.raw("branch", "-D", "--", branch)
        self._tidy()
        self.refused = True  # worktrees made before stay as they are: they still merge and clean up
        reason = next((line.strip() for line in reversed(err.strip().splitlines()) if line.strip()), "unknown error")
        _log.warning("git worktree add refused for req/%d (%s); working in %s directly", n, reason,
                     self.workspace_dir)

    def restore(self, n: int, branch: str = "", root: str = "", base: str = "") -> Optional[Worktree]:
        """The work folder of an open task after a restart, or of a cancelled one taken up again: the folder itself, else a new one
        with the edits that were kept, else an empty start."""
        _validate_req_n(n)
        if branch:
            _validate_branch(branch)
        if root:
            self._validate_root(root)
        if base:
            _validate_sha(base)
        if not self.usable or not enabled():
            return None
        with self._lock:
            root = self._validate_root(root or self._worktree_root(n))
            branch = _validate_branch(branch or f"goa/req/{n}")
            if self._is_work_folder(root):
                code, cur, _ = self.place.raw("rev-parse", "--abbrev-ref", "HEAD", cwd=root)
                if code == 0 and os.fsdecode(cur).strip() == branch:
                    about = self._about(root)
                    base = base or str(about.get("base", "")) or self.place.git("rev-parse", "HEAD", cwd=root).strip()
                    wt = Worktree(n=n, branch=branch, root=root, workdir=self._workdir(root), base=_validate_sha(base), on=about.get("on"))
                    _log.info("restored worktree %s (branch %s)", wt.root, wt.branch)
                    return wt
            kept = self.place.rev(self.kept_ref(n))
            if kept:
                try:
                    aside = self.place.survey()[1]
                except landing.Trouble:
                    aside = []
                return self._open(n, self.place.rev(f"{kept}^1"), kept, self._kept_on(kept), aside)
        wt = self.create(n)
        if wt is not None:
            wt.lost = bool(base)
        return wt

    # --- keeping ------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _is_work_folder(root: str) -> bool:
        return os.path.isfile(os.path.join(root, ".git"))

    def _kept_on(self, kept: str) -> Optional[str]:
        """The branch a kept edit was made for, from its commit message."""
        body = self.place.git("log", "-1", "--format=%B", kept)
        found = re.search(r"^Worktree-On: (.*)$", body, re.M)
        return found.group(1) if found else None

    def keep(self, wt: Worktree) -> Tuple[str, List[str]]:
        """Commit what `wt` holds under `kept_ref`. (that commit, or "" when no file changed; ignored files that were changed)."""
        with self._lock:
            place, about = self.place, self._about(wt.root)
            put = about.get("put") or []   # the user's own files that no commit holds
            hidden = set(os.fsdecode(place.raw("check-ignore", "-z", "--stdin", cwd=wt.root, stdin=b"\0".join(map(os.fsencode, put)))[1]).split("\0")) if put else set()
            place.git("add", "-A", "--ignore-errors", "--", ".", *(f":(exclude,top,literal){p}" for p in put if p not in hidden), cwd=wt.root)
            if put:
                place.git("--literal-pathspecs", "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *put, cwd=wt.root)
            tree = place.git("write-tree", cwd=wt.root).strip()
            ignored = self._ignored_changes(wt.root, about)
            if tree == place.rev(f"{wt.base}^{{tree}}"):
                return "", ignored
            ref = self.kept_ref(wt.n)
            before = place.rev(ref)
            if before and place.rev(f"{before}^{{tree}}") == tree:
                return before, ignored
            on = "" if wt.on is None else f"\n\nWorktree-On: {wt.on}"
            kept = place.commit(tree, [wt.base, before], f"goa: files of req/{wt.n}{on}")
            place.git("update-ref", ref, kept)
            _log.info("kept the files of req/%d as %s", wt.n, ref)
            return kept, ignored

    def _ignored_changes(self, root: str, about: Dict[str, Any]) -> List[str]:
        """Files git ignores that differ from the copies put in, and new ones: they stay out of the user's folder."""
        copies: Dict[str, List[int]] = about.get("copies") or {}
        out = []
        for path, was in copies.items():
            try:
                st = os.lstat(os.path.join(root, path))
                same = [st.st_size, st.st_mtime_ns] == was
            except OSError:
                same = False
            if not same:
                out.append(path)
        for row in self.place.git("ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory", cwd=root).split("\0"):
            if row and not row.endswith("/") and row not in copies and row not in (about.get("links") or []) \
                    and not re.search(r"\.(?:pyc|log|tmp|swp|o|class)$|(?:^|/)\.DS_Store$|(?:^|/)__pycache__/", row):
                out.append(row)
        return out

    def _rescue(self, root: str) -> None:
        """A work folder another run left: what it holds is kept before the folder goes."""
        n = re.fullmatch(r"req-(\d+)", os.path.basename(root))
        if n and self._is_work_folder(root):
            try:
                about = self._about(root)
                base = str(about.get("base", "")) or self.place.git("rev-parse", "HEAD", cwd=root).strip()
                self.keep(Worktree(int(n.group(1)), "", root, self._workdir(root), base, about.get("on")))
            except (landing.Trouble, OSError) as e:
                _log.error("what %s holds could not be kept: %s", root, e)
        self._remove_path_unlocked(root)

    def _sweep(self) -> None:
        """Forget edits that were applied or thrown away long ago. Kept ones (`req/`) are never touched."""
        limit = time.time() - landing.DONE_DAYS * 86400
        for row in self.place.git("for-each-ref", "--format=%(committerdate:unix) %(refname)", "refs/goa").splitlines():
            when, _, ref = row.partition(" ")
            if re.fullmatch(r"refs/goa/[0-9a-f]{12}/(?:done|dropped)/\d+", ref) and when.isdigit() and int(when) < limit \
                    and f"/{self.conversation}/" not in ref:
                self.place.raw("update-ref", "-d", ref)

    def drop(self, n: int) -> None:
        """The user threw a kept edit away: it stays for a while under another name."""
        with self._lock:
            kept = self.place.rev(self.kept_ref(n))
            if kept:
                self.place.git("update-ref", f"refs/goa/{self.conversation}/dropped/{n}", kept)
                self.place.git("update-ref", "-d", self.kept_ref(n), kept)

    # --- applying -----------------------------------------------------------------------------------------------------------------
    def merge(self, wt: Worktree, title: str = "", look: bool = False) -> MergeResult:
        """Put the edits of `wt` into the user's folder and remove `wt`. With `look`, or when something is in the way, they are only
        kept."""
        self._check(wt)
        if not self.usable:
            return MergeResult("noop")
        if not self._is_work_folder(wt.root):
            if self.place.rev(self.kept_ref(wt.n)):
                return self.apply(wt.n, title, look=look)
            self._remove_unlocked(wt)
            _log.error("the work folder of req/%d is gone", wt.n)
            return MergeResult("lost", branch=wt.branch)
        with self._lock:
            try:
                kept, ignored = self.keep(wt)
            except (landing.Trouble, OSError) as e:   # the folder stays: it is the only place the work is in
                _log.error("the files of req/%d could not be kept, %s stays: %s", wt.n, wt.root, e)
                return MergeResult("error", branch=wt.branch, detail=str(e), why="error")
            before = self.place.rev(self.done_ref(wt.n))   # there already: the process ended before the conversation could note it
            if not kept:
                self._remove_unlocked(wt)
                return self._landed(wt, before, ignored) if before else MergeResult("lost" if wt.lost else "noop", branch=wt.branch, ignored=ignored)
            res = self.apply(wt.n, title, look=look, root=wt.root)
            if before and res.status in ("clean", "noop") and not res.changes:
                res = self._landed(wt, before, ignored)
            res.branch, res.ignored = wt.branch, ignored
            self._remove_unlocked(wt)
            return res

    def _landed(self, wt: Worktree, made: str, ignored: List[str]) -> MergeResult:
        """What an earlier run put into the user's folder for this request, read from its own note `made`."""
        place, ref = self.place, self.done_ref(wt.n)
        place.git("update-ref", ref, made)
        changes = [("A" if a is None else "D" if b is None else "M", p, not self.plain and place.rev(f"HEAD:{p}") != (b[1] if b else ""))
                   for p, (a, b) in self.changed(wt.n).items()]
        _log.info("the files of req/%d were applied by a run that ended before noting it", wt.n)
        return MergeResult("clean", [p for _, p, _ in changes], branch=wt.branch, ref=ref, changes=changes, on=_plain_name(wt.on), ignored=ignored)

    def apply(self, n: int, title: str = "", look: bool = False, root: str = "", force: bool = False, leaks_ok: bool = False) -> MergeResult:
        """Put a kept edit into the user's folder. `force` settles clashes with it, `leaks_ok` writes a file with a key to disk only."""
        with self._lock:
            place, ref, left = self.place, self.kept_ref(n), self._worktree_root(n)
            if not root and not place.rev(ref) and self._is_work_folder(left):
                self._rescue(left)   # it could not be kept when the request ended
            kept = place.rev(ref)
            if not kept:
                return MergeResult("error", detail="nothing is kept for it")
            edit, on = place.changes(f"{kept}^1", kept), self._kept_on(kept)
            changes = [("A" if a is None else "D" if b is None else "M", p, False) for p, (a, b) in edit.items()]
            held = MergeResult("held", [p for _, p, _ in changes], ref=ref, changes=changes, on=_plain_name(on))
            if look:
                held.why = "look"
                return held
            leaks = self._leaks(edit)
            if leaks and not leaks_ok:
                held.why, held.leaks = "secret", leaks
                _log.warning("the files of req/%d hold what looks like a key: they are kept and not committed", n)
                return held
            got = place.land(edit, f"goa: apply req/{n}" + (f" ({title})" if title else ""), self.done_ref(n), on, root, force, {p for p, _ in leaks})
            if got.status == "clean":
                place.raw("update-ref", "-d", ref)
                return MergeResult("clean", [p for _, p, _ in got.files], changes=got.files, commit=got.commit, ref=self.done_ref(n), leaks=leaks, on=held.on)
            held.status, held.why, held.detail, held.clashes = got.status, got.why, _plain_name(got.detail), got.clashes
            _log.warning("the files of req/%d are not applied (%s %s); kept as %s", n, got.why, got.detail, ref)
            return held

    def _leaks(self, edit: Dict[str, Any]) -> List[Tuple[str, int]]:
        """(path, line) of each key GOA wrote: one that was in the file already is the user's own."""
        out: List[Tuple[str, int]] = []
        for path, (old, new) in edit.items():
            if new is None or new[0] == "120000":
                continue
            data = self.place.blob(new)
            if len(data) > 4 << 20 or b"\0" in data[:8000]:
                continue
            text, was = data.decode("utf-8", "replace"), set(self.place.blob(old).decode("utf-8", "replace").splitlines())
            fresh = "\n".join("" if line in was else line for line in text.splitlines())   # line numbers stay
            found = _secret_line(fresh)
            if found:
                out.append((path, found))
        return out

    def changed(self, n: int) -> Dict[str, Any]:
        """path -> (before, after) of what request `n` last did to the user's files."""
        made = self.place.rev(self.done_ref(n))
        return self.place.changes(f"{made}^1", made) if made else {}

    def kept_changes(self, n: int) -> Dict[str, Any]:
        kept = self.place.rev(self.kept_ref(n))
        return self.place.changes(f"{kept}^1", kept) if kept else {}

    def turn(self, n: int, paths: Iterable[str], back: bool, title: str) -> MergeResult:
        """Take the edit of request `n` to `paths` back (`back`), or put it in again, as one more commit."""
        with self._lock:
            want = set(paths)
            edit = {p: (b, a) if back else (a, b) for p, (a, b) in self.changed(n).items() if p in want}
            # the note of the edit itself stays as it is: it is what can be put in again
            got = self.place.land(edit, title, f"refs/goa/{self.conversation}/{'undone' if back else 'redone'}/{n}")
            return MergeResult(got.status, [p for _, p, _ in got.files] or sorted(edit), detail=_plain_name(got.detail), why=got.why,
                               changes=got.files, clashes=got.clashes, commit=got.commit)

    def resolve_conflict(self, branch: str, apply: bool) -> MergeResult:
        """Settle a clash a conversation of an earlier version left on `branch`: throw the branch away, or put its edits in."""
        _validate_branch(branch)
        if not self.available:
            return MergeResult("error", branch=branch, detail="workspace git repository unavailable")
        with self._lock:
            tip = self.place.rev(f"refs/heads/{branch}")
            if not tip:
                return MergeResult("error" if apply else "noop", branch=branch, detail=f"branch {branch} not found" if apply else "")
            number = re.match(r"goa/req/(\d+)", branch)
            n = int(number.group(1)) if number else 1
            if not apply:
                self.place.git("update-ref", f"refs/goa/{self.conversation}/dropped/{n}", tip)
                self.place.raw("branch", "-D", "--", branch)
                return MergeResult("clean", branch=branch)
            try:
                edit = self.place.changes(self.place.git("merge-base", "HEAD", tip).strip(), tip)
            except landing.Trouble as e:
                return MergeResult("error", branch=branch, detail=str(e))
            got = self.place.land(edit, f"goa: apply {branch}", self.done_ref(n), force=True)
            if got.status not in ("clean", "noop"):
                return MergeResult("error", sorted(edit), branch, got.detail or got.why)
            self.place.raw("branch", "-D", "--", branch)
            return MergeResult("clean", [p for _, p, _ in got.files], branch, changes=got.files, commit=got.commit)

    # --- checks before a merge ----------------------------------------------------------------------------------------------------
    def tree_fingerprint(self, wt: Optional[Worktree] = None) -> str:
        """Fingerprint of the code that will be there once `wt` is applied: the user's last commit and what `wt` holds."""
        if not self.usable:
            return ""
        h = hashlib.sha256()
        with self._lock:
            h.update(b"main:" + ("" if self.plain else self.place.rev("HEAD")).encode())
            if wt is not None and self._is_work_folder(wt.root):
                for args in (("rev-parse", "HEAD"), ("status", "--porcelain", "-z", "-uall"), ("diff", "--no-ext-diff", "HEAD")):
                    h.update(b"\nwt:" + self.place.raw(*args, cwd=wt.root)[1])
                for rel in os.fsdecode(self.place.raw("ls-files", "-z", "-o", "--exclude-standard", cwd=wt.root)[1]).split("\0"):
                    p = os.path.join(wt.root, rel)
                    if rel and os.path.isfile(p):
                        with open(p, "rb") as f:
                            h.update(b"\nuntracked:" + os.fsencode(rel) + f.read(65536))
        return h.hexdigest()[:16]

    def preview_merge(self, wt: Worktree) -> Tuple[Optional[str], MergeResult]:
        """A folder that holds the user's files as they are now with the edits of `wt` in them, to run checks on what will really be
        there. The caller removes it with `cleanup_preview`."""
        self._check(wt)
        if not self.usable or not self._is_work_folder(wt.root):
            return None, MergeResult("noop")
        with self._lock:
            place = self.place
            folder = place._temp()
            try:
                kept, _ = self.keep(wt)
                now, aside = place.snapshot(f"goa: the folder before req/{wt.n}")
                if not kept or place.rev(f"{now}^{{tree}}") == place.rev(f"{wt.base}^{{tree}}"):
                    return wt.workdir, MergeResult("clean", branch=wt.branch)   # nothing moved since: `wt` is that folder already
                plan = place.plan(place.changes(f"{kept}^1", kept), folder)
                if plan.clashes:
                    return None, MergeResult("conflict", [c.path for c in plan.clashes], wt.branch, clashes=plan.clashes)
                both = place.commit(place._tree(now, {p: e for p, (_, e) in plan.files.items()}, folder), [now], f"goa: preview of req/{wt.n}")
                root = os.path.join(self.repo_dir, "worktrees", f"preview-{wt.n}-{secrets.token_hex(4)}")
                place.git("worktree", "add", "--detach", "--", root, both)
                os.makedirs(self._workdir(root), exist_ok=True)
                landing.furnish(self.toplevel, root, aside)
                return self._workdir(root), MergeResult("clean", branch=wt.branch)
            except (landing.Trouble, OSError) as e:
                return None, MergeResult("error", branch=wt.branch, detail=str(e))
            finally:
                place._done_with(folder)

    def cleanup_preview(self, preview_dir: Optional[str], wt: Optional[Worktree] = None) -> None:
        """Remove a folder made by `preview_merge`."""
        if not preview_dir or not self.usable:
            return
        if wt is not None and os.path.realpath(preview_dir) == os.path.realpath(wt.workdir):
            return
        # Find the preview root under repo_dir/worktrees/preview-*
        base = self._worktrees_dir()
        cur = os.path.realpath(preview_dir)
        while cur and os.path.dirname(cur) != base and cur != os.path.dirname(cur):
            cur = os.path.dirname(cur)
        if os.path.dirname(cur) == base and os.path.basename(cur).startswith("preview-"):
            with self._lock:
                self._remove_path_unlocked(cur)
                self._tidy()

    # --- closing --------------------------------------------------------------------------------------------------------------------
    def _check(self, wt: Worktree) -> None:
        _validate_req_n(wt.n)
        _validate_branch(wt.branch)
        self._validate_root(wt.root)
        if wt.base:
            _validate_sha(wt.base)

    def discard(self, wt: Worktree) -> None:
        """Close the work folder of a request that was stopped. What it holds is kept, and the user's folder is not touched."""
        if not (self.available or self.plain):
            return
        with self._lock:
            if self._is_work_folder(wt.root):
                try:
                    self.keep(wt)
                except (landing.Trouble, OSError) as e:
                    _log.error("the files of req/%d could not be kept, %s stays: %s", wt.n, wt.root, e)
                    return
            self._remove_unlocked(wt)
            _log.info("closed worktree %s", wt.root)

    def cleanup_all(self, worktrees: List[Worktree]) -> None:
        """Close every work folder of this conversation, keeping what they hold."""
        if not (self.available or self.plain):
            return
        with self._lock:
            for wt in worktrees:
                self.discard(wt)
            wt_dir = os.path.join(self.repo_dir, "worktrees")
            if os.path.isdir(wt_dir):
                for entry in os.listdir(wt_dir):
                    self._rescue(os.path.join(wt_dir, entry))
                self._tidy()
                self.place.raw("worktree", "prune")

    def _tidy(self) -> None:
        try:
            os.rmdir(os.path.join(self.repo_dir, "worktrees"))
        except OSError:
            pass

    def _remove_path_unlocked(self, root: str) -> None:
        self._validate_root(root)
        code, _, _ = self.place.raw("worktree", "remove", "--force", "--", root)
        if code != 0 and os.path.lexists(root):
            shutil.rmtree(root, ignore_errors=True)   # a link in it is removed, not followed
            self.place.raw("worktree", "prune")

    def _remove_unlocked(self, wt: Worktree) -> None:
        self._validate_root(wt.root)
        if os.path.exists(wt.root):
            self._remove_path_unlocked(wt.root)
        else:
            self.place.raw("worktree", "prune")
        if wt.branch:
            self.place.raw("branch", "-D", "--", _validate_branch(wt.branch))  # fails harmlessly when already gone
        self._tidy()


def _plain_name(ref: Optional[str]) -> str:
    return (ref or "").replace("refs/heads/", "", 1)


_PLACEHOLDER = re.compile(r"(?i)example|changeme|change[-_]me|placeholder|dummy|your[-_]|xxxx|<|environ|getenv|process\.env")


def _secret_line(text: str) -> int:
    """The line of the first key in `text`, 0 when there is none. A name or a call where a value would be is no key."""
    from .intake import SECRET_PATTERNS

    first = 0
    for kind, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(text):
            value = m.group(1) if kind == "generic_secret_assign" else m.group("secret") if "secret" in m.groupdict() else m.group()
            if kind in ("generic_secret_assign", "url_password", "authorization") and (
                    _PLACEHOLDER.search(value) or not (re.search(r"\d", value) and re.search(r"[A-Za-z]", value)) or text[m.end():m.end() + 1] == "("):
                continue
            at = text.count("\n", 0, m.start()) + 1
            first = min(first or at, at)
            break
    return first
