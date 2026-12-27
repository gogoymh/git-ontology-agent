"""Putting file edits into the user's folder without ever running a merge, a reset or a checkout there.

An edit is a set of files with the version it started from and the version it leads to. `Place.land` works the result out
beside the folder: each file is merged with what the folder holds now, the commit is made in a temporary index (or in a
folder of GOA's own, when the repository has commit hooks), and only then the changed files are written, the branch is moved
from the commit it was seen at, and the index entries of those files are set. Anything in the way (a merge the user is in, another
branch, a line both changed, a hook that refuses) leaves the folder as it is, and says which.

What the user has not committed stays uncommitted: a file being edited gets the edit on disk only. A journal written before
the first file lets the next start finish or take back a landing that was cut off.

A folder without git works the same way, with a repository of GOA's own (`files.git` beside the conversation) for the versions."""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from . import log
from .gitstore import clean_env

_log = log.get("landing")

# settings of the user that would change what these commands print or do
PINS = ("-c", "color.ui=false", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false", "-c", "core.safecrlf=false",
        "-c", "commit.gpgSign=false", "-c", "merge.conflictStyle=merge", "-c", "advice.addEmbeddedRepo=false", "-c", "submodule.recurse=false")
HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit")
HOOK_SECONDS = 900
MAX_NEW_FILES = 2000        # untracked files a snapshot takes; more are not part of it
MAX_NEW_BYTES = 8 << 20     # the largest untracked file a snapshot takes
PLAIN_FILES = 3000          # a folder without git: past these there is no snapshot, and no undo
PLAIN_BYTES = 64 << 20
HEAVY = ("node_modules", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache", ".pytest_cache", ".gradle", ".DS_Store")
DONE_DAYS = 30              # how long an applied or dropped edit can still be looked up after its conversation is gone
_PRIVATE = re.compile(r"\.env(?:\..+)?|.+\.(?:pem|key|p12|pfx)|id_(?:rsa|dsa|ecdsa|ed25519)|\.netrc|\.npmrc|\.pypirc")
_OPS = (("MERGE_HEAD", "merge"), ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"), ("rebase-merge", "rebase"),
        ("rebase-apply", "rebase"), ("sequencer", "cherry-pick"))

Entry = Optional[Tuple[str, str]]   # (mode, blob) of one version of a file; None: there is no such file


class Clash(NamedTuple):
    path: str
    how: str                 # "lines" | "exists" | "deleted" | "binary"
    ours: str = ""           # what the folder has
    theirs: str = ""         # what the edit wanted


class Plan(NamedTuple):
    files: Dict[str, Tuple[Entry, Entry]]     # path -> (now, result), for every file of the edit
    clashes: List[Clash]
    seen: Dict[str, Any]                      # path -> what the file looked like when it was read


@dataclass
class Landing:
    status: str                                   # "clean" | "noop" | "conflict" | "held"
    why: str = ""                                 # for "held": merge, rebase, cherry-pick, revert, branch, hook, secret, busy, error
    detail: str = ""
    files: List[Tuple[str, str, bool]] = field(default_factory=list)   # (A|M|D, path, written to disk only)
    clashes: List[Clash] = field(default_factory=list)
    commit: str = ""
    record: str = ""                              # commit whose parent holds the files before, and itself the files after


class Trouble(RuntimeError):
    """Git refused something GOA needs; the text is what it said."""


def _brief(text: str) -> str:
    lines = [l.strip() for l in text.strip().splitlines() if l.strip() and not l.startswith("hint:")]
    return " ".join(lines[-3:])[:300]


def _look(path: str) -> Any:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode


class Place:
    """The folder whose files are edited (`top`) and the repository that holds their versions: its own, or `store`."""

    def __init__(self, top: str, home: str, gitdir: str = "", store: str = "", skip: str = ""):
        self.top, self.home, self.gitdir, self.store = top, home, gitdir, store
        self.skip = skip.strip("/")     # GOA's own folder, relative to `top`
        self.identity: Sequence[str] = ()

    @property
    def plain(self) -> bool:
        return bool(self.store)

    # --- git ------------------------------------------------------------------------------------------------------------------
    def raw(self, *args: str, cwd: str = "", index: str = "", stdin: Optional[bytes] = None, timeout: Optional[float] = None) -> Tuple[int, bytes, str]:
        env = clean_env(hooks=True, extra={"GIT_OPTIONAL_LOCKS": "0"})
        if index:
            env["GIT_INDEX_FILE"] = index
        where = ["-C", cwd] if cwd else ["-C", self.top, "--git-dir", self.store, "--work-tree", self.top] if self.store else ["-C", self.top]
        if self.store and not cwd and not index:
            env["GIT_INDEX_FILE"] = os.path.join(self.store, "index")
        try:
            p = subprocess.run(["git", *where, *PINS, *self.identity, *args], input=stdin, stdin=subprocess.DEVNULL if stdin is None else None,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, b"", f"git {args[0]} took more than {timeout:.0f} s"
        return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")

    def git(self, *args: str, **how: Any) -> str:
        code, out, err = self.raw(*args, **how)
        if code != 0:
            raise Trouble(_brief(err) or f"git {args[0]} failed")
        return os.fsdecode(out)

    def rev(self, name: str) -> str:
        code, out, _ = self.raw("rev-parse", "-q", "--verify", name)
        return out.decode().strip() if code == 0 else ""

    def branch(self) -> str:
        """The full name of the branch the folder is on; "" when it is on none."""
        if self.plain:
            return ""
        code, out, _ = self.raw("symbolic-ref", "-q", "HEAD")
        return os.fsdecode(out).strip() if code == 0 else ""

    def busy(self) -> str:
        """The operation of the user that is under way in the folder, or ""."""
        if self.plain:
            return ""
        return next((op for name, op in _OPS if os.path.exists(os.path.join(self.gitdir, name))), "")

    def _temp(self, prefix: str = "tmp-") -> str:
        folder = os.path.join(self.home, "goa-landing")
        os.makedirs(folder, exist_ok=True)
        return tempfile.mkdtemp(prefix=prefix, dir=folder)

    def _done_with(self, folder: str) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        try:
            os.rmdir(os.path.dirname(folder))
        except OSError:
            pass

    def _index_copy(self, folder: str) -> str:
        """A copy of the folder's index: git reads only the files that changed since it was written. The copy keeps the time of the
        original, which is how git tells that an entry written in the same second may be out of date."""
        to = os.path.join(folder, "index")
        src = os.path.join(self.store or self.gitdir, "index")
        if os.path.exists(src):
            shutil.copy2(src, to)
        elif not self.plain:
            self.git("read-tree", "HEAD", index=to)
        return to

    def _add(self, index: str, paths: Iterable[str]) -> None:
        listed = b"\0".join(os.fsencode(p) for p in paths)
        if listed:
            code, _, err = self.raw("--literal-pathspecs", "add", "-A", "-f", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul", index=index, stdin=listed)
            if code not in (0, 1):
                raise Trouble(_brief(err))

    def _entries(self, index: str, paths: Set[str]) -> Dict[str, Tuple[str, str]]:
        """The mode and blob of `paths` in `index`. Only those paths are read: a folder of thousands of files is not listed whole for one edit."""
        if not paths:
            return {}
        out = {}
        for row in self.git("--literal-pathspecs", "ls-files", "-s", "-z", "--", *paths, index=index).split("\0"):
            head, _, path = row.partition("\t")
            if path in paths:
                mode, sha, stage = head.split()
                out[path] = (mode, sha if stage == "0" else "unmerged")
        return out

    def _set(self, index: str, entries: Dict[str, Entry]) -> None:
        rows = b"".join((b"0 %s\t" % (b"0" * 40) if e is None else f"{e[0]} {e[1]}\t".encode()) + os.fsencode(p) + b"\0" for p, e in entries.items())
        if rows:
            self.git("update-index", "-z", "--index-info", index=index, stdin=rows)

    def _tree(self, base: str, entries: Dict[str, Entry], folder: str) -> str:
        """The tree of `base` ("" is an empty one) with `entries` in it."""
        index = os.path.join(folder, "tree-index")
        if os.path.exists(index):
            os.unlink(index)
        self.git("read-tree", *([base] if base else ["--empty"]), index=index)
        self._set(index, entries)
        return self.git("write-tree", index=index).strip()

    def commit(self, tree: str, parents: Sequence[str], message: str) -> str:
        return self.git("commit-tree", tree, *(x for p in parents if p for x in ("-p", p)), "-m", message).strip()

    def changes(self, old: str, new: str) -> Dict[str, Tuple[Entry, Entry]]:
        """path -> (version in `old`, version in `new`) of each file that differs."""
        rows = self.git("diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", old, new).split("\0")
        out: Dict[str, Tuple[Entry, Entry]] = {}
        for head, path in zip(rows[::2], rows[1::2]):
            m0, m1, s0, s1, _ = head.lstrip(":").split()
            if "160000" in (m0, m1):
                continue
            out[path] = (None if m0 == "000000" else (m0, s0), None if m1 == "000000" else (m1, s1))
        return out

    def blob(self, entry: Entry) -> bytes:
        if entry is None:
            return b""
        code, out, err = self.raw("cat-file", "blob", entry[1])
        if code != 0:
            raise Trouble(_brief(err))
        return out

    # --- what the folder holds now ---------------------------------------------------------------------------------------------
    def survey(self) -> Tuple[List[str], List[str], bool]:
        """(files to read again, what is left aside, whether anything is uncommitted) in the folder; a directory ends with a slash."""
        if self.plain:
            return (*self._walk(), True)
        rows = self.git("status", "--porcelain=v2", "-z", "-uall", "--ignored=matching", "--no-renames").split("\0")
        changed, new, aside, any_ = [], [], [], False
        for row in rows:
            kind, rest = row[:1], row[2:]
            if kind in ("1", "u"):
                path, any_ = row.split(" ", 8 if kind == "1" else 10)[-1], True
                if kind == "u" or row[2] != "D" or os.path.lexists(os.path.join(self.top, path)):   # else it is out of the index already
                    changed.append(path)
            elif kind == "?" and not self._mine(rest):
                big = rest.endswith("/") or _PRIVATE.fullmatch(os.path.basename(rest)) or self._size(rest) > MAX_NEW_BYTES or len(new) >= MAX_NEW_FILES
                (aside if big else new).append(rest)
            elif kind == "!" and not self._mine(rest):
                aside.append(rest)
        return changed + new, aside, any_ or bool(new)

    def _mine(self, path: str) -> bool:
        path = path.rstrip("/")
        return bool(self.skip) and (path == self.skip or path.startswith(self.skip + "/"))

    def _size(self, path: str) -> int:
        try:
            return os.lstat(os.path.join(self.top, path)).st_size
        except OSError:
            return 0

    def _walk(self) -> Tuple[List[str], List[str]]:
        """Every file of a folder without git, or Trouble when there is too much to keep."""
        files, aside, size, stack = [], [], 0, [""]
        while stack:
            at = stack.pop()
            try:
                with os.scandir(os.path.join(self.top, at)) as rows:
                    entries = list(rows)
            except OSError:
                continue
            for e in entries:
                path = f"{at}{e.name}"
                if self._mine(path):
                    continue
                if e.name == ".git" and not at:
                    continue   # one with no commit yet
                if e.name == ".git":
                    raise Trouble("it holds another git repository")
                if e.is_dir(follow_symlinks=False):
                    (aside if e.name in HEAVY else stack).append(path + "/")
                elif e.is_symlink() or e.is_file():
                    if e.name in HEAVY:
                        continue
                    files.append(path)
                    size += e.stat(follow_symlinks=False).st_size
                if len(files) + len(stack) > PLAIN_FILES or size > PLAIN_BYTES:
                    raise Trouble("it holds too many files, or files that are too large")
        return files, aside

    def snapshot(self, message: str) -> Tuple[str, List[str]]:
        """(a commit of the folder as it is, what it leaves aside): HEAD itself when nothing is uncommitted. The user's index, branch and
        files are not touched."""
        head = "" if self.plain else self.rev("HEAD")
        changed, aside, any_ = self.survey()
        if not any_:
            return head, aside
        folder = self._temp()
        try:
            index = self._index_copy(folder)
            if self.plain:
                changed = [*changed, *(p for p in self.git("ls-files", "-z", index=index).split("\0") if p and p not in set(changed))]
            self._add(index, changed)
            tree = self.git("write-tree", index=index).strip()
            if self.plain:
                os.replace(index, os.path.join(self.store, "index"))
            elif tree == self.rev("HEAD^{tree}"):
                return head, aside
            return self.commit(tree, [head], message), aside
        finally:
            self._done_with(folder)

    # --- working a landing out -------------------------------------------------------------------------------------------------
    def plan(self, edit: Dict[str, Tuple[Entry, Entry]], folder: str, force: bool = False) -> Plan:
        """What each file of `edit` becomes in the folder as it is now. `force` settles a clash with the edit's own version."""
        seen = {p: _look(os.path.join(self.top, p)) for p in edit}
        index = self._index_copy(folder)
        known = self._entries(index, set(edit))
        odd = {p for p in edit if self._blocked(p)}
        self._add(index, [p for p in edit if p not in odd and (seen[p] is not None or p in known)])
        now = self._entries(index, set(edit))
        files: Dict[str, Tuple[Entry, Entry]] = {}
        clashes: List[Clash] = []
        for path, (old, new) in edit.items():
            cur: Entry = now.get(path)
            if path in odd or cur is None and seen[path] is not None:
                clashes.append(Clash(path, "exists"))
            elif cur == old or cur == new:
                files[path] = (cur, new)
            elif cur is not None and old is not None and new is not None and all(e[0].startswith("100") for e in (cur, old, new)):
                got, clash = self._merge(path, cur, old, new, folder, force)
                if clash is not None:
                    clashes.append(clash)
                else:
                    files[path] = (cur, (new[0] if new[0] != old[0] else cur[0], got))
            elif force:
                files[path] = (cur, new)
            else:
                clashes.append(Clash(path, "deleted" if cur is None or new is None else "exists"))
        return Plan(files, clashes, seen)

    def _blocked(self, path: str) -> bool:
        """Whether something that is no file is where `path` goes: a folder, or a file or a link in place of one of its folders."""
        full = os.path.join(self.top, path)
        if os.path.isdir(full) and not os.path.islink(full):
            return True
        at = os.path.dirname(path)
        while at:
            full = os.path.join(self.top, at)
            if os.path.islink(full) or os.path.lexists(full) and not os.path.isdir(full):
                return True
            at = os.path.dirname(at)
        return False

    def _merge(self, path: str, cur: Tuple[str, str], old: Tuple[str, str], new: Tuple[str, str], folder: str, force: bool) -> Tuple[str, Optional[Clash]]:
        names = []
        for name, e in (("ours", cur), ("base", old), ("theirs", new)):
            names.append(os.path.join(folder, name))
            with open(names[-1], "wb") as f:
                f.write(self.blob(e))
        code, out, _ = self.raw("merge-file", "-p", *(["--theirs"] if force else []), *names)
        if code == 0:
            return self.git("hash-object", "-w", "--stdin", stdin=out).strip(), None
        if code >= 128 or code < 0:   # not text
            return (new[1], None) if force else ("", Clash(path, "binary"))
        ours, theirs, side = [], [], None   # type: ignore[var-annotated]
        for line in out.decode("utf-8", "replace").splitlines():
            if re.match(r"<{7}(?: |$)", line):
                side = ours
            elif side is ours and re.match(r"={7}$", line):
                side = theirs
            elif side is theirs and re.match(r">{7}(?: |$)", line):
                side = None
            elif side is not None:
                side.append(line)
        return "", Clash(path, "lines", *(next((l.strip()[:80] for l in s if l.strip() and l not in o), "") for s, o in ((ours, theirs), (theirs, ours))))

    def _hooked(self) -> bool:
        if self.plain:
            return False
        at = os.path.join(self.top, self.git("rev-parse", "--git-path", "hooks").strip())
        return any(os.path.isfile(os.path.join(at, h)) and os.access(os.path.join(at, h), os.X_OK) for h in HOOKS)

    def _commit_hooked(self, tree: str, head: str, message: str, root: str) -> str:
        """The commit made by git itself in a folder of GOA's own, so the repository's hooks see it. Raises Trouble with their words."""
        made = ""
        if not root:
            made = root = os.path.join(self.home, "worktrees", f"apply-{os.getpid()}-{time.time_ns() % 10 ** 9}")
            os.makedirs(os.path.dirname(root), exist_ok=True)
            self.git("worktree", "add", "--detach", "--", root, head)
        try:
            self.git("read-tree", "--reset", "-u", tree, cwd=root)
            self.git("update-ref", "--no-deref", "HEAD", head, cwd=root)
            code, out, err = self.raw("commit", "-q", "--allow-empty", "-F", "-", cwd=root, stdin=message.encode(), timeout=HOOK_SECONDS)
            if code != 0:
                raise Trouble(_brief(err) or _brief(os.fsdecode(out)) or "the commit was refused")
            return self.git("rev-parse", "HEAD", cwd=root).strip()
        finally:
            if made:
                self.raw("worktree", "remove", "--force", "--", made)
                shutil.rmtree(made, ignore_errors=True)

    # --- the landing ---------------------------------------------------------------------------------------------------------------
    def land(self, edit: Dict[str, Tuple[Entry, Entry]], message: str, record: str, on: Optional[str] = None, root: str = "", force: bool = False,
             disk_only: Iterable[str] = ()) -> Landing:
        """Put `edit` into the folder and note before and after under the ref `record`. `on` is the branch it was made for, `root` a
        folder of GOA's own a commit can be made in, `disk_only` files that are never committed."""
        if not edit:
            return Landing("noop")
        for _ in range(3):
            got = self._land(edit, message, record, on, root, force, set(disk_only))
            if got.why != "moved":
                return got
        return Landing("held", "busy", got.detail)

    def _land(self, edit: Dict[str, Tuple[Entry, Entry]], message: str, record: str, on: Optional[str], root: str, force: bool, disk_only: Set[str]) -> Landing:
        op, now_on = self.busy(), self.branch()
        if op:
            return Landing("held", op)
        if on is not None and not self.plain and now_on != on:
            return Landing("held", "branch", now_on)
        folder = self._temp()
        try:
            plan = self.plan(edit, folder, force)
            if plan.clashes:
                return Landing("conflict", "clash", clashes=plan.clashes)
            head = "" if self.plain else self.rev("HEAD")
            own: Dict[str, Entry] = {}
            if not self.plain:
                in_head = {p: e for p, (_, e) in self.changes(self.git("hash-object", "-t", "tree", "-w", "--stdin", stdin=b"").strip(), head).items() if p in edit} \
                    if len(edit) > 200 else self._in_head(head, edit)
                staged = self._entries(os.path.join(self.gitdir, "index"), set(edit)) if os.path.exists(os.path.join(self.gitdir, "index")) else {}
                own = {p: e for p, (cur, e) in plan.files.items() if cur == in_head.get(p) == staged.get(p) and p not in disk_only}
            files = dict(plan.files)
            commit = ""
            if any(e != plan.files[p][0] for p, e in own.items()):
                tree = self._tree(head, own, folder)
                if self._hooked():
                    try:
                        commit = self._commit_hooked(tree, head, message, root)
                    except Trouble as e:
                        return Landing("held", "hook", str(e))
                    for p, (was, e) in self.changes(head, commit).items():   # a hook may format what is committed
                        if p not in files and self._now(p, folder) != was:
                            return Landing("held", "hook", f"it changes {p}")
                        files[p], own[p] = (files[p][0] if p in files else was, e), e
                        plan.seen.setdefault(p, _look(os.path.join(self.top, p)))
                    if self.rev("HEAD") != head or self.branch() != now_on:
                        return Landing("held", "moved", "the branch moved while the commit was made")
                else:
                    commit = self.commit(tree, [head], message)
            todo = {p: (cur, e) for p, (cur, e) in files.items() if cur != e}
            noted = {p: (cur if cur != e or p not in edit else edit[p][0], e) for p, (cur, e) in files.items()}
            made = self.rev(record) if not todo else ""
            if not made:
                before = self.commit(self._tree("", {p: a for p, (a, _) in noted.items() if a}, folder), [], "goa: files before")
                made = self.commit(self._tree("", {p: b for p, (_, b) in noted.items() if b}, folder), [before, self.rev(record)], "goa: files after")
                self.git("update-ref", record, made)
            done = [("D" if e is None else "A" if (edit[p][0] if p in edit else cur) is None else "M", p, not self.plain and p not in own) for p, (cur, e) in files.items()]
            if todo:
                staged_at = self._stage({p: e for p, (_, e) in todo.items()}, folder)
                for p in todo:
                    if _look(os.path.join(self.top, p)) != plan.seen[p]:
                        return Landing("held", "moved", f"{p} changed")
                self._journal({"ref": now_on or "HEAD", "old": head, "new": commit, "files": [[p, cur, e, p in own] for p, (cur, e) in todo.items()]})
                wrote: List[str] = []
                try:
                    for p, (_, e) in todo.items():
                        if _look(os.path.join(self.top, p)) != plan.seen[p]:
                            raise Trouble(f"{p} changed")
                        self._put(p, os.path.join(staged_at, p) if e is not None else "")
                        wrote.append(p)
                    if commit:
                        self.git("update-ref", "-m", message.splitlines()[0], now_on or "HEAD", commit, head)
                except (Trouble, OSError) as e:
                    _log.warning("landing taken back after %d file(s): %s", len(wrote), e)
                    self._take_back({p: todo[p] for p in wrote}, folder)
                    self._forget()
                    gone = isinstance(e, Trouble) and (self.rev("HEAD") != head or str(e).endswith(" changed"))
                    return Landing("held", "moved" if gone else "error", str(e))
                self._fix_index({p: own[p] for p in own if p in todo})
                self._forget()
            _log.info("landed %d file(s) in %s, commit %s, %d on disk only", len(done), self.top, commit[:7] or "none", sum(d for _, _, d in done))
            return Landing("clean", files=done, commit=commit, record=made)
        except Trouble as e:
            _log.warning("landing in %s stopped: %s", self.top, e)
            return Landing("held", "error", str(e))
        finally:
            self._done_with(folder)

    def _in_head(self, head: str, paths: Iterable[str]) -> Dict[str, Entry]:
        out: Dict[str, Entry] = {}
        for row in self.git("--literal-pathspecs", "ls-tree", "-z", "--full-tree", head, "--", *paths).split("\0"):
            meta, _, path = row.partition("\t")
            if path:
                mode, _, sha = meta.split()
                out[path] = (mode, sha)
        return out

    def _now(self, path: str, folder: str) -> Entry:
        index = self._index_copy(folder)
        if os.path.lexists(os.path.join(self.top, path)) or path in self._entries(index, {path}):
            self._add(index, [path])
        return self._entries(index, {path}).get(path)

    def _stage(self, entries: Dict[str, Entry], folder: str) -> str:
        """The new files as they are written to disk (line ends and filters as the repository asks), in a folder of their own."""
        index, to = os.path.join(folder, "stage-index"), os.path.join(folder, "stage")
        if os.path.exists(index):
            os.unlink(index)
        shutil.rmtree(to, ignore_errors=True)
        os.makedirs(to)
        there = {p: e for p, e in entries.items() if e is not None}
        self.git("read-tree", "--empty", index=index)
        self._set(index, there)
        if there:
            self.git("checkout-index", "-f", "-z", "--stdin", f"--prefix={to}/", index=index, stdin=b"\0".join(map(os.fsencode, there)))
        for p, e in there.items():   # a mode git does not keep (0600) stays
            try:
                was = os.lstat(os.path.join(self.top, p)).st_mode
                if stat.S_ISREG(was) and e is not None and e[0].startswith("100"):
                    os.chmod(os.path.join(to, p), stat.S_IMODE(was) | 0o111 & (was >> 2) if e[0] == "100755" else stat.S_IMODE(was) & ~0o111)
            except OSError:
                pass
        return to

    def _put(self, path: str, source: str) -> None:
        """Write one file in one move, or remove it, with the folders it leaves empty."""
        full = os.path.join(self.top, path)
        if source:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            try:
                os.replace(source, full)
            except OSError as e:
                if e.errno != 18:   # EXDEV: the conversation is on another disk
                    raise
                near = f"{full}.goa-{os.getpid()}"
                shutil.copy2(source, near, follow_symlinks=False)
                os.replace(near, full)
            return
        if os.path.lexists(full):
            os.unlink(full)
        at = os.path.dirname(path)
        while at:
            try:
                os.rmdir(os.path.join(self.top, at))
            except OSError:
                return
            at = os.path.dirname(at)

    def _take_back(self, wrote: Dict[str, Tuple[Entry, Entry]], folder: str) -> None:
        if not wrote:
            return
        mine = {p: cur for p, (cur, e) in wrote.items() if self._now(p, folder) == e}   # what the user wrote since stays
        at = self._stage(mine, folder)
        for p, cur in mine.items():
            self._put(p, os.path.join(at, p) if cur is not None else "")

    def _fix_index(self, entries: Dict[str, Entry]) -> None:
        """The user's index holds the committed version of these files; every other entry stays as it is."""
        if not entries or self.plain:
            return
        index = os.path.join(self.gitdir, "index")
        for wait in (0.05, 0.1, 0.2, 0.4, 0.8, 0):
            try:
                self._set(index, entries)
                self.raw("update-index", "-q", "--refresh", index=index)
                return
            except Trouble as e:
                if not wait:
                    _log.warning("the index of %s could not be updated: %s", self.top, e)
                time.sleep(wait)

    # --- a landing that was cut off ----------------------------------------------------------------------------------------------
    @property
    def _noted_at(self) -> str:
        return os.path.join(self.home, "goa-landing.json")

    def _journal(self, what: Dict[str, Any]) -> None:
        with open(self._noted_at + ".new", "w", encoding="utf-8", errors="surrogateescape") as f:
            json.dump({"top": self.top, "pid": os.getpid(), **what}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(self._noted_at + ".new", self._noted_at)

    def _forget(self) -> None:
        try:
            os.unlink(self._noted_at)
        except OSError:
            pass

    def _alive(self, pid: Any) -> bool:
        """Whether the process that wrote the note is still at it: a landing takes seconds."""
        try:
            if os.name == "nt" or time.time() - os.path.getmtime(self._noted_at) > 120:
                return False
            os.kill(int(pid), 0)
            return int(pid) != os.getpid()
        except (OSError, TypeError, ValueError):
            return False

    def recover(self) -> str:
        """Finish a landing the process died in, or take it back when the folder has moved on: "", "finished" or "taken back"."""
        if not os.path.exists(self._noted_at):
            return ""
        try:
            with open(self._noted_at, encoding="utf-8", errors="surrogateescape") as f:
                was = json.load(f)
        except (OSError, ValueError):
            self._forget()
            return ""
        if was.get("top") != self.top or self._alive(was.get("pid")):
            return ""
        folder = self._temp()
        try:
            files = {p: (tuple(a) if a else None, tuple(b) if b else None) for p, a, b, _ in was["files"]}
            now = {p: self._now(p, folder) for p in files}
            head = "" if self.plain else self.rev(was["ref"])
            here = self.plain or (self.branch() or "HEAD") == was["ref"]
            moved = bool(was["new"]) and head == was["new"]
            if here and not self.busy() and (moved or head == was["old"] and all(now[p] in files[p] for p in files)):
                left = {p: b for p, (a, b) in files.items() if now[p] == a and a != b}
                at = self._stage(left, folder)
                for p, e in left.items():
                    self._put(p, os.path.join(at, p) if e is not None else "")
                if was["new"] and not moved:
                    self.git("update-ref", "-m", "goa: finish applying", was["ref"], was["new"], was["old"])
                if was["new"]:
                    self._fix_index({p: files[p][1] for p, _, _, own in was["files"] if own})
                done = "finished"
            else:
                self._take_back({p: f for p, f in files.items() if now[p] == f[1]} if here and not moved else {}, folder)
                done = "taken back"
            self._forget()
            _log.warning("a landing in %s that was cut off is %s (%d file(s))", self.top, done, len(files))
            return done
        except (Trouble, KeyError, ValueError, OSError) as e:
            _log.error("a landing in %s that was cut off could not be read: %s", self.top, e)
            return ""
        finally:
            self._done_with(folder)


# --- what git ignores, for the folder GOA works in ----------------------------------------------------------------------------------
def _clone(src: str, dst: str) -> bool:
    """A copy that shares the disk blocks of the original until one of them changes; False where the disk has none."""
    import sys

    if sys.platform == "darwin":
        import ctypes

        try:
            return ctypes.CDLL(None, use_errno=True).clonefile(os.fsencode(src), os.fsencode(dst), 1) == 0
        except (OSError, AttributeError):
            return False
    if sys.platform.startswith("linux"):
        ok = subprocess.run(["cp", "-a", "--reflink=always", "--", src, dst], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if not ok:
            shutil.rmtree(dst, ignore_errors=True) if os.path.isdir(dst) and not os.path.islink(dst) else os.path.lexists(dst) and os.unlink(dst)
        return ok
    return False


def _many(folder: str, limit: int = 20000) -> bool:
    n = 0
    for _, dirs, files in os.walk(folder):
        n += len(dirs) + len(files)
        if n > limit:
            return True
    return False


def furnish(top: str, root: str, aside: Sequence[str]) -> Dict[str, Any]:
    """Put what git ignores (`.env`, `node_modules`) into the folder GOA works in, so tests run there: as copies that share the disk,
    or as links where the disk cannot. Returns {"put": every path put in, "links": [...],
    "copies": {path: [size, mtime]}}: none of them is part of the edit."""
    links: List[str] = []
    put: List[str] = []
    copies: Dict[str, List[int]] = {}
    for path in aside[:400]:
        name, is_dir = path.rstrip("/"), path.endswith("/")
        src, dst = os.path.join(top, name), os.path.join(root, name)
        if os.path.basename(name) in ("__pycache__", ".pytest_cache", ".mypy_cache", ".DS_Store") or os.path.lexists(dst) or not os.path.lexists(src):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            put.append(name)
            if is_dir:
                big = _many(src)
                if big and os.path.basename(name) not in HEAVY:
                    continue   # what a build left: made again when it is needed
                if big or not _clone(src, dst):
                    os.symlink(src, dst, target_is_directory=True)
                    links.append(name)
            elif os.path.isfile(src):
                if not _clone(src, dst):
                    if os.path.getsize(src) > MAX_NEW_BYTES:
                        os.symlink(src, dst)
                        links.append(name)
                        continue
                    shutil.copy2(src, dst)
                st = os.lstat(dst)
                copies[name] = [st.st_size, st.st_mtime_ns]
        except OSError as e:
            _log.debug("%s is not put in the work folder: %s", name, e)
    if len(aside) > 400:
        _log.info("%d ignored paths are not put in the work folder", len(aside) - 400)
    return {"put": put, "links": links, "copies": copies}


__all__ = ["Clash", "Entry", "Landing", "Place", "Plan", "Trouble", "furnish"]
