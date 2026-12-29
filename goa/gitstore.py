"""A real git repository driven with plumbing only: no checkout, no working tree races.

Every request is a branch `req/<n>`, every claim change is a commit with
trailers, every answer is a commit on `answers`, and merges are true
two-parent merge commits on `main`.
"""
from __future__ import annotations

import contextlib
import hashlib
import heapq
import io
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zlib
from typing import Dict, List, Optional, Tuple

from . import log, packfile
from .intake import redact
from .packfile import Packs
from .ontology import STATE_FILE, State, mirror_readable
from .safety import redact_claim_secrets

_log = log.get("git")
_SAFE_REF = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_HEX40 = re.compile(r"[0-9a-f]{40}")
_HEX40_BYTES = re.compile(rb"[0-9a-f]{40}")
# what git writes as the first line of packed-refs every time it rewrites the file
_PACKED_HEADER = b"# pack-refs with: peeled fully-peeled sorted \n"
# environment that changes how `git init` makes a repository: those stay git's
_INIT_ENV = ("GIT_DEFAULT_HASH", "GIT_DEFAULT_REF_FORMAT", "GIT_TEMPLATE_DIR")
# What makes git use another repository than the one it is pointed at: `git rev-parse --local-env-vars`, the namespace, and
# the quarantine of a push. A git hook or a shell sets these for the user's own repository, and `git -C <folder>` obeys
# them before the folder, so no git GOA starts ever gets them.
_PLACE_ENV = frozenset((
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_CONFIG", "GIT_DIR", "GIT_GRAFT_FILE", "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE", "GIT_INTERNAL_SUPER_PREFIX", "GIT_NAMESPACE", "GIT_NO_REPLACE_OBJECTS", "GIT_OBJECT_DIRECTORY", "GIT_PREFIX",
    "GIT_QUARANTINE_PATH", "GIT_REPLACE_REF_BASE", "GIT_SHALLOW_FILE", "GIT_WORK_TREE"))

_ENV = {
    "GIT_AUTHOR_NAME": "Git Ontology Agent", "GIT_AUTHOR_EMAIL": "goa@localhost",
    "GIT_COMMITTER_NAME": "Git Ontology Agent", "GIT_COMMITTER_EMAIL": "goa@localhost",
}
ANSWERS = "answers"
FIRST_SUBJECT = "C0: empty conversation state"   # the first commit of every conversation GOA made
LOCK_WAIT = 0.2       # seconds a ref lock someone has is waited for before it is looked at
LOCK_STALE_S = 60     # a ref lock without GOA's mark is left alone until it is this old
_LOCK_MODE = 0o600    # GOA's mark on a lock file it makes (git gives them 0644): put back once it is the ref
_logged_dropped = False


def _inherited_config(key: str) -> bool:
    """True for the variables that pass `git -c` style settings down to every git a process starts."""
    return key.startswith("GIT_CONFIG_") and (key in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
                                              or key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")))


def user_env() -> Dict[str, str]:
    """os.environ as it is now without what points git at another repository: for a git that works on the user's own
    repository, which is always named by its folder. The user's settings and hooks stay."""
    return {k: v for k, v in os.environ.items() if k not in _PLACE_ENV}


def clean_env(hooks: bool = False, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """`user_env` without the git settings a parent shell injected through GIT_CONFIG_COUNT/KEY_n/
    VALUE_n or GIT_CONFIG_PARAMETERS (a hooks path, say, that would run someone else's hooks on GOA's commits and
    add their trailers). With hooks=False, core.hooksPath points at os.devnull too, so no hook runs at all; with
    True the repository's own hooks still do. Built per call, so a later change to os.environ is seen."""
    global _logged_dropped
    env = user_env()
    dropped = [k for k in env if _inherited_config(k)]
    for k in dropped:
        del env[k]
    if dropped and not _logged_dropped:
        _logged_dropped = True
        _log.debug("ignored %d inherited git config variable(s) for GOA's own git calls", len(dropped))
    if not hooks:
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=os.devnull)
    if extra:
        env.update(extra)
    return env


def _env() -> Dict[str, str]:
    return clean_env(extra=_ENV)


class Damaged(RuntimeError):
    """An object of the history is there no more, or does not read (see goa.repair)."""


_WRITES = [0]  # ref writes this process made, any repository: the conversation lock tells others by it


def writes() -> int:
    """How many branch moves this process has made so far (see goa.proclock.ConversationLock)."""
    return _WRITES[0]


class Repo:
    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        os.makedirs(self.path, exist_ok=True)
        if not os.path.isdir(os.path.join(self.path, ".git")) and not os.path.exists(os.path.join(self.path, "HEAD")):
            if self._init_plain():
                _log.info("initialized repo at %s without git", self.path)
            else:
                self.git("init", "-q", "-b", "main")
                _log.info("initialized repo at %s", self.path)
        self.policy = ""
        self._logs_refs = False
        self._gitdir = self._plain_gitdir()
        self._states: Dict[str, str] = {}  # commit sha -> its state.yaml text (see _remember)
        self._states_bytes = 0
        self._clean_lines: set = set()  # lines of states with nothing to mask in them (see _holds_secret)
        self._commits: Dict[str, Tuple[str, Tuple[str, ...], int, str]] = {}  # sha -> tree, parents, time, message
        self._cat: Optional[subprocess.Popen] = None  # the `git cat-file --batch` shared inside reading()
        self._packs: Optional[Packs] = None  # packs mapped for a whole reading() block
        self._refs: Optional[Dict[str, Optional[str]]] = None  # every branch and its sha, read once a reading() block
        # while the conversation lock is held no other process moves a ref, so the refs read by one block serve the
        # next ones too (see hold_refs); None otherwise
        self._kept_refs: Optional[Dict[str, Optional[str]]] = None
        self._kept_stamp: Optional[tuple] = None  # _refs_stamp() when the lock was let go with _kept_refs set
        self._holding = False
        self._depth = 0
        self._cache_objects = True
        self._written = 0  # loose objects this process wrote since it last looked whether to pack them
        self._objs: Dict[str, Tuple[str, bytes]] = {}  # sha -> (kind, data) already read (see _object)
        self._objs_bytes = 0
        self._known_objs: set = set()  # object shas already written or verified on disk
        self._created_dirs: set = set()  # objects/<xx>, refs, and reflog folders already ensured
        self._fresh: List[int] = []  # open object files written since a ref last moved, not known to be on the disk itself yet
        self._grafts = _grafts(self._gitdir)  # commit -> the parents it goes on with instead of its own
        self._tmp_seq = 0  # per-instance counter for tmp_obj_ names without mkstemp RNG overhead

    def forget(self) -> None:
        """Read everything from the disk again: goa.repair moved files under this object."""
        self._gitdir = self._plain_gitdir()
        self._grafts = _grafts(self._gitdir)
        self._refs = self._kept_refs = None
        for kept in (self._states, self._commits, self._objs, self._known_objs, self._created_dirs):
            kept.clear()
        self._states_bytes = self._objs_bytes = 0
        if self._packs is not None:
            packs, self._packs = self._packs, None
            packs.close()
        if self._cat is not None:
            cat, self._cat = self._cat, None
            cat.stdin.close()
            cat.wait()
            cat.stdout.close()

    # --- low level ----------------------------------------------------------
    def git(self, *args: str, input: Optional[str] = None) -> str:
        env = _env()
        res = subprocess.run(["git", "-C", self.path, *args], input=input, capture_output=True,
                             text=True, env=env)
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
        return res.stdout.strip()

    def _init_plain(self) -> bool:
        """`git init -q -b main --template=` without starting git: HEAD on main, the core config git probes
        for this file system, and empty objects/ and refs/. Built in a scratch folder and renamed to .git, so a
        reader never sees half a repository. False leaves it to git (Windows, or GIT_* settings that change
        what init makes)."""
        if os.name == "nt" or any(k in os.environ for k in _INIT_ENV):
            return False
        tmp = os.path.join(self.path, ".git-init-%d-%s" % (os.getpid(), secrets.token_hex(4)))
        try:
            os.mkdir(tmp)
            for sub in ("objects/info", "objects/pack", "refs/heads", "refs/tags"):
                os.makedirs(os.path.join(tmp, *sub.split("/")))
            with open(os.path.join(tmp, "HEAD"), "w", encoding="ascii") as f:
                f.write("ref: refs/heads/main\n")
            config = os.path.join(tmp, "config")
            with open(config, "w", encoding="ascii") as f:
                f.write("[core]\n\trepositoryformatversion = 0\n")
            core = {"filemode": _probe_filemode(config), "bare": "false", "logallrefupdates": "true"}
            if not _probe_symlinks(tmp):
                core["symlinks"] = "false"
            if os.path.exists(os.path.join(tmp, "CoNfIg")):
                core["ignorecase"] = "true"
            if sys.platform == "darwin":
                core["precomposeunicode"] = _probe_precompose(tmp)
            with open(config, "a", encoding="ascii") as f:
                f.write("".join("\t%s = %s\n" % kv for kv in core.items()))
            os.rename(tmp, os.path.join(self.path, ".git"))
            return True
        except OSError as e:
            _log.debug("plain init of %s left to git: %s", self.path, e)
            shutil.rmtree(tmp, ignore_errors=True)
            return False

    def _plain_gitdir(self) -> Optional[str]:
        """The git directory when Python may read its refs and write its loose objects itself: a plain
        SHA-1 repository whose `.git` is a folder (or a bare one). Anything else goes through git."""
        gitdir = os.path.join(self.path, ".git")
        if not os.path.isdir(gitdir):
            gitdir = self.path if os.path.exists(os.path.join(self.path, "HEAD")) else ""
        if not gitdir or not os.path.isdir(os.path.join(gitdir, "objects")):
            return None
        try:
            with open(os.path.join(gitdir, "config"), encoding="utf-8") as f:
                config = f.read().lower()
        except OSError:
            return None
        if "objectformat" in config or "refstorage" in config or "worktreeconfig" in config:
            _log.debug("repo %s needs git for refs and objects", self.path)
            return None
        # git keeps a reflog of branch heads by default in a repository with a working tree
        bare = re.search(r"^\s*bare\s*=\s*true", config, re.M) is not None
        setting = re.search(r"^\s*logallrefupdates\s*=\s*(\w+)", config, re.M)
        self._logs_refs = setting.group(1) in ("true", "always", "yes", "on", "1") if setting else not bare
        return gitdir

    def _read_ref(self, ref: str, fresh: bool = False) -> Optional[str]:
        """refs/heads/<ref> read from the loose ref file or packed-refs; '' when Python cannot tell. Inside a
        reading() block the answer comes from the one read of all refs (see _heads), unless `fresh`: a writer
        checking the old value under its lock looks at the file itself."""
        if not self._gitdir or not _SAFE_REF.match(ref) or ".." in ref or ref.endswith(".lock"):
            return ""
        heads = None if fresh else self._heads()
        if heads is not None:
            return (heads[ref] or "") if ref in heads else None
        try:
            with open(os.path.join(self._gitdir, "refs", "heads", *ref.split("/")), encoding="ascii") as f:
                sha = f.read().strip()
            return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else ""
        except (FileNotFoundError, NotADirectoryError):
            pass
        except (OSError, UnicodeDecodeError):
            return ""
        try:
            with open(os.path.join(self._gitdir, "packed-refs"), encoding="utf-8") as f:
                for line in f:
                    sha, _, name = line.strip().partition(" ")
                    if name == f"refs/heads/{ref}":
                        return sha
        except FileNotFoundError:
            pass
        except OSError:
            return ""
        return None

    def _heads(self) -> Optional[Dict[str, Optional[str]]]:
        """Every branch and its sha as one read of packed-refs and the refs folder found them, kept for the
        whole reading() block: reopening a conversation asks for the branch list twice and for each head
        several times, and none of that opens a ref file again. What this process writes to a ref meanwhile is
        written here too. None outside a block, and when the refs cannot be read: then each ref is read on its
        own."""
        if not self._depth or not self._gitdir:
            return None
        if self._refs is None and self._kept_refs is not None and self._holding:
            self._refs = self._kept_refs
        if self._refs is None:
            try:
                self._refs = _scan_heads(self._gitdir)
                _log.debug("read %d branch head(s) of %s once for this block", len(self._refs), self.path)
            except (OSError, UnicodeDecodeError) as e:
                _log.debug("refs of %s are read one by one: %s: %s", self.path, type(e).__name__, e)
        return self._refs

    def _write_object(self, kind: str, data: bytes) -> str:
        """Write a loose object as `git hash-object -w` / `git mktree` would, without starting git."""
        raw = b"%s %d\0" % (kind.encode("ascii"), len(data)) + data
        sha = hashlib.sha1(raw).hexdigest()
        if self._depth and sha in self._known_objs:
            return sha
        folder = os.path.join(self._gitdir, "objects", sha[:2])
        target = os.path.join(folder, sha[2:])
        # a file of that name that does not read is written again: a commit must never lean on a damaged one
        there = os.path.exists(target)
        if there and sha not in self._known_objs and self._loose(sha) is None and self._is_ours():
            os.makedirs(os.path.join(self.path, "damaged"), exist_ok=True)
            os.replace(target, os.path.join(self.path, "damaged", sha))
            _log.warning("object %s did not read and is written again; the damaged file is in damaged/", sha)
            there = False
        if not there:
            # no mkdir up front: the open below makes objects/<xx> only when it is missing
            self._tmp_seq += 1
            tmp = os.path.join(folder, f"tmp_obj_{os.getpid()}_{self._tmp_seq}")
            needs_chmod = False
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
            except FileNotFoundError:
                os.makedirs(folder, exist_ok=True)
                self._created_dirs.add(folder)
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
            except FileExistsError:
                fd, tmp = tempfile.mkstemp(prefix="tmp_obj_", dir=folder)
                needs_chmod = True
            try:
                buf = memoryview(zlib.compress(raw, 1))
                while buf:
                    buf = buf[os.write(fd, buf):]
                if os.name == "nt":  # an open file cannot be renamed there
                    os.close(fd)
                    fd = -1
                if needs_chmod:
                    os.chmod(tmp, 0o444)
                os.replace(tmp, target)
                if fd >= 0:  # stays open for `_settle`: opening it again would cost as much as writing it
                    self._fresh.append(fd)
                    fd = -1
                self._written += 1
            except BaseException:
                if fd >= 0:
                    os.close(fd)
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        if len(self._known_objs) >= 8192:
            self._known_objs.clear()
        self._known_objs.add(sha)
        if len(self._fresh) >= 64:
            self._settle()
        return sha

    def pack_loose(self, opening: bool = False) -> int:
        """Bundle the loose objects into one pack once more than packfile.LOOSE_LIMIT have piled up, so a long
        conversation keeps a few files instead of one per object and reopens without opening each of them.
        Looks at the disk when a conversation is opened, and afterwards only once this process has written
        that many itself. Returns how many loose objects went; a repository git must handle, or any failure,
        leaves every object where it is."""
        limit = packfile.LOOSE_LIMIT
        if not self._gitdir or self._depth or limit <= 0 or not (opening or self._written > limit):
            return 0
        self._written = 0
        try:
            packed = packfile.pack_loose(self._gitdir, limit)
            if packed:
                self._known_objs.clear()
                self._created_dirs.clear()
            return packed
        except Exception as e:  # packing only saves files and time: the loose objects are all still there
            _log.warning("packing loose objects of %s failed, they stay loose: %s: %s", self.path,
                         type(e).__name__, e)
            return 0

    def hold_refs(self, held: bool, unchanged: bool = False) -> None:
        """The conversation lock was taken (True) or let go (False). While it is held only this process moves refs,
        and it writes each move into what it read, so one read of the refs serves every reading() block. Letting
        go keeps that read aside; taking the lock again uses it only when no other process wrote since
        (`unchanged`), and otherwise reads the disk again."""
        self._holding = held
        if not self._gitdir:
            return
        if not held:
            self._kept_stamp = _refs_stamp(self._gitdir) if self._kept_refs is not None else None
        elif self._kept_refs is not None and not (unchanged and self._kept_stamp is not None
                                                  and _refs_stamp(self._gitdir) == self._kept_stamp):
            self._kept_refs = None  # another writer (a process, or git itself) may have moved a ref

    def rev(self, ref: str, fresh: bool = False) -> Optional[str]:
        sha = self._read_ref(ref, fresh=fresh)
        if sha != "":
            return sha
        try:
            return self.git("rev-parse", "-q", "--verify", f"refs/heads/{ref}^{{commit}}")
        except RuntimeError:
            return None

    def short(self, sha: str) -> str:
        return sha[:7]

    def _tree(self, files: Dict[str, str]) -> str:
        # no key is ever written to git; the strings of state.yaml were masked one by one (see commit_state)
        files = {name: content if name == STATE_FILE else redact(content) for name, content in files.items()}
        if self._gitdir:
            # git sorts tree entries by name; these are plain file names, so sorted() matches it
            entries_b = b"".join(b"100644 %s\0" % name.encode("utf-8") +
                                 bytes.fromhex(self._write_object("blob", content.encode("utf-8")))
                                 for name, content in sorted(files.items()))
            return self._write_object("tree", entries_b)
        entries = []
        for name, content in sorted(files.items()):
            blob = self.git("hash-object", "-w", "--stdin", input=content)
            entries.append(f"100644 blob {blob}\t{name}")
        return self.git("mktree", input="\n".join(entries) + ("\n" if entries else ""))

    def _commit(self, tree: str, parents: List[str], message: str) -> str:
        message = redact(message)
        if self._gitdir and not any(k in os.environ for k in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE")):
            # what `git commit-tree tree -p ... -F -` writes: the message as given, our fixed identity, now
            now = time.time()
            off = time.localtime(now).tm_gmtoff // 60
            stamp = "%d %s%02d%02d" % (int(now), "-" if off < 0 else "+", abs(off) // 60, abs(off) % 60)
            who = lambda role: "%s %s <%s> %s\n" % (role, _ENV[f"GIT_{role.upper()}_NAME"],
                                                   _ENV[f"GIT_{role.upper()}_EMAIL"], stamp)
            head = "tree %s\n" % tree + "".join("parent %s\n" % p for p in parents)
            return self._write_object("commit", (head + who("author") + who("committer") + "\n" + message)
                                      .encode("utf-8"))
        args = ["commit-tree", tree]
        for p in parents:
            args += ["-p", p]
        return self.git(*args, "-F", "-", input=message)

    def _settle(self) -> None:
        """Have the disk hold the objects written since the last branch move before a branch points at them: a power cut
        in between must leave a branch at a commit that reads."""
        fresh, self._fresh = self._fresh, []
        for fd in fresh:
            try:
                os.fsync(fd)
            except OSError as e:
                _log.debug("fsync of an object: %s", e)
            finally:
                os.close(fd)

    def _set(self, ref: str, sha: str, old: Optional[str]) -> None:
        self._settle()
        try:
            if not (self._gitdir and self._read_ref(ref) != "" and self._set_loose(ref, sha, old)):
                self.git("update-ref", f"refs/heads/{ref}", sha, *( [old] if old else [] ))
        except BaseException:
            self._refs = self._kept_refs = None  # someone else moved the ref: the next read looks at the disk again
            raise
        _WRITES[0] += 1
        for refs in (self._refs, self._kept_refs):
            if refs is not None:
                refs[ref] = sha  # a reading() block goes on with what was just written

    def _set_loose(self, ref: str, sha: str, old: Optional[str]) -> bool:
        """`git update-ref refs/heads/<ref> sha [old]` without starting git: take `<ref>.lock` as git does,
        check the old value, write and rename, and append the reflog git would. False hands it back to git."""
        path = os.path.join(self._gitdir, "refs", "heads", *ref.split("/"))
        lock = path + ".lock"
        ref_dir = os.path.dirname(path)
        try:
            if ref_dir not in self._created_dirs:
                os.makedirs(ref_dir, exist_ok=True)
                self._created_dirs.add(ref_dir)
            try:
                fd = self._take_lock(lock)
            except FileNotFoundError:
                os.makedirs(ref_dir, exist_ok=True)
                self._created_dirs.add(ref_dir)
                fd = self._take_lock(lock)
        except OSError as e:
            _log.debug("loose ref %s left to git: %s", ref, e)
            return False
        try:
            current = self._read_ref(ref, fresh=True)
            if old and current != old:
                raise RuntimeError(f"git update-ref refs/heads/{ref} failed: is at {current} but expected {old}")
            buf = memoryview((sha + "\n").encode("ascii"))
            while buf:
                buf = buf[os.write(fd, buf):]
            os.close(fd)
            fd = -1
            self._log_ref(ref, current or "0" * 40, sha)
            os.replace(lock, path)
            os.chmod(path, 0o644)  # the mark of a lock of ours is off once it is the ref
            return True
        finally:
            if fd >= 0:
                os.close(fd)
            if os.path.exists(lock):
                os.unlink(lock)

    def _take_lock(self, lock: str) -> int:
        """A new `<ref>.lock` or `packed-refs.lock`, open for writing. FileExistsError when somebody else has it.

        A process killed between taking such a lock and renaming it leaves the file behind, and no ref it covers could
        ever move again. So a lock is waited for a moment, and one that is the same file all that time is removed when
        no living process can have it (see `_abandoned`)."""
        first, until = None, time.monotonic() + LOCK_WAIT
        while True:
            try:
                return os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _LOCK_MODE)
            except FileExistsError:
                if not self._holding:
                    raise
                seen = _lock_stamp(lock)
                first = first or seen
                if seen is None:
                    continue  # it went just now
                if time.monotonic() < until:
                    time.sleep(0.02)
                    continue
                if seen != first or not self._abandoned(seen):
                    raise
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(lock)
                _log.warning("removed %s: the process that made it stopped before it was done",
                             os.path.relpath(lock, self._gitdir))
                first, until = None, time.monotonic() + LOCK_WAIT

    def _abandoned(self, stamp: tuple) -> bool:
        """Whether nobody alive can have the lock file `stamp` tells of. Asked with goa.lock held, so no other GOA
        process writes this conversation: a lock with GOA's own mode is one a killed GOA left. One without it (made
        before locks were marked, or by a git someone runs here) must also be older than LOCK_STALE_S. Only in a
        repository GOA made: in any other one the locks are someone else's business."""
        if not self._is_ours():
            _log.debug("a ref lock in %s is left alone: GOA did not make this repository", self.path)
            return False
        _, _, mtime, _, mode = stamp
        return mode == _LOCK_MODE or time.time() - mtime / 1e9 > LOCK_STALE_S

    def _is_ours(self) -> bool:
        """Whether GOA made this repository: main starts at the empty state, or nothing was committed or staged yet."""
        head = self._read_ref("main", fresh=True)
        try:
            if head:
                while True:
                    _, parents, _, message = self._commit_info(head)
                    if not parents:
                        return message.startswith(FIRST_SUBJECT)
                    head = parents[0]
            return head is None and not _scan_heads(self._gitdir) and not os.path.exists(os.path.join(self._gitdir, "index"))
        except (OSError, RuntimeError, ValueError):
            return False

    def _log_ref(self, ref: str, old: str, new: str) -> None:
        logs = os.path.join(self._gitdir, "logs", "refs", "heads", *ref.split("/"))
        if not self._logs_refs and not os.path.exists(logs):
            return
        now = time.time()
        off = time.localtime(now).tm_gmtoff // 60
        log_dir = os.path.dirname(logs)
        if log_dir not in self._created_dirs:
            os.makedirs(log_dir, exist_ok=True)
            self._created_dirs.add(log_dir)
        line = "%s %s %s <%s> %d %s%02d%02d\t\n" % (old, new, _ENV["GIT_COMMITTER_NAME"], _ENV["GIT_COMMITTER_EMAIL"],
                                                    int(now), "-" if off < 0 else "+", abs(off) // 60, abs(off) % 60)
        try:
            with open(logs, "a", encoding="utf-8") as f:
                f.write(line)
        except FileNotFoundError:
            os.makedirs(log_dir, exist_ok=True)
            self._created_dirs.add(log_dir)
            with open(logs, "a", encoding="utf-8") as f:
                f.write(line)

    # --- state ----------------------------------------------------------------
    def read_state(self, ref: str, shared: bool = False) -> State:
        # `shared`: only to be looked at, so it is no copy (see State.from_yaml)
        # a commit never changes, so its state.yaml is kept by sha once read or written; branch heads, shas and
        # `<x>^` are read by Python (see _resolve), anything else (main~1) still goes through git show
        try:
            sha = self._resolve(ref)
        except RuntimeError:
            return State()
        text = self._states.get(sha) if sha else None
        if text is None:
            try:
                text = self.show(sha or ref, STATE_FILE)
            except Damaged:
                if sha and self.resolve(sha):  # the commit is there and its files are not: no empty state to go on with
                    raise
                return State()
            except RuntimeError:
                return State()
            self._remember(sha, text)
        state = State.from_yaml(text, shared=shared)
        # The readable name is only on main, the state a reader looks at. A request branch stays the stored claims,
        # so a correction of one input does not show up as a second claim that changed. The ref is compared as given:
        # resolving main on every read made the timed tests miss their budget.
        if ref == "main":
            mirror_readable(state)
        return state

    def _remember(self, sha: Optional[str], text: str) -> None:
        """Keep a state's text, the latest STATE_CACHE_BYTES of them. A count alone is no limit: every correction leaves
        two more claims in the state, so the texts of a long conversation grow to 100 KB and more each."""
        if not sha:
            return
        if not self._states:
            self._states_bytes = 0
        old = self._states.pop(sha, None)
        self._states_bytes += sys.getsizeof(text) - (sys.getsizeof(old) if old is not None else 0)
        self._states[sha] = text
        while self._states_bytes > STATE_CACHE_BYTES and len(self._states) > 1:
            self._states_bytes -= sys.getsizeof(self._states.pop(next(iter(self._states))))

    def _holds_secret(self, text: str) -> bool:
        """Whether a line of `text` (a state: one claim a line) holds something to mask. A line looked at before is not
        looked at again: a long conversation writes the same hundreds of lines with every commit."""
        lines = text.split("\n")
        new = [line for line in lines if line not in self._clean_lines]
        if any(redact(line) != line for line in new):
            return True
        if len(self._clean_lines) + len(new) > CLEAN_LINES:
            self._clean_lines = set(lines) if len(lines) <= CLEAN_LINES else set()
        else:
            self._clean_lines.update(new)
        return False

    def commit_state(self, branch: str, state: State, subject: str, trailers: Dict[str, str],
                     extra_parent: Optional[str] = None) -> str:
        head = self.rev(branch)
        text = state.to_yaml()
        if self._holds_secret(text):  # inside the claims first: quotes are escaped once they are written as JSON
            for c in state:
                redact_claim_secrets(c)
            text = redact(state.to_yaml(), json=True)
        files = {STATE_FILE: text}
        if self.policy:
            files["policy.yaml"] = self.policy
        tree = self._tree(files)
        parents = [p for p in (head, extra_parent) if p]
        sha = self._commit(tree, parents, _message(subject, trailers))
        self._remember(sha, files[STATE_FILE].strip())
        self._set(branch, sha, head)
        _log.info("commit %s on %s: %s", self.short(sha), branch, subject)
        return sha

    def ensure_main(self, policy: str = "") -> str:
        head = self.rev("main")
        if head:
            try:
                existing = self.show("main", "policy.yaml")
                self.policy = existing + ("\n" if existing and not existing.endswith("\n") else "")
            except RuntimeError:
                self.policy = policy
            return head
        self.policy = policy
        sha = self.commit_state("main", State(), FIRST_SUBJECT, {"Answer": "none"})
        if self._head() != "refs/heads/main":  # a repository GOA made has HEAD on main from the start
            self.git("symbolic-ref", "HEAD", "refs/heads/main")
        return sha

    def _head(self) -> Optional[str]:
        """The ref HEAD points at, read from the HEAD file; None when Python cannot tell."""
        if not self._gitdir:
            return None
        try:
            with open(os.path.join(self._gitdir, "HEAD"), encoding="ascii") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            return None
        return text[5:].strip() if text.startswith("ref: ") and text.endswith("\n") else None

    def branch(self, name: str, from_ref: str = "main") -> str:
        sha = self.rev(from_ref)
        if sha is None:
            raise RuntimeError(f"no such ref {from_ref}")
        self._set(name, sha, None)
        _log.info("branch %s from %s@%s", name, from_ref, self.short(sha))
        return sha

    def close(self, name: str, to: str) -> None:
        """Move a branch out of the way without losing history (e.g. req/1 -> cancelled/req/1)."""
        sha = self.rev(name)
        if sha:
            self._set(to, sha, None)
            if not self._delete_plain(name):
                self.git("update-ref", "-d", f"refs/heads/{name}")
            _WRITES[0] += 1
            for refs in (self._refs, self._kept_refs):
                if refs is not None:
                    refs.pop(name, None)
            _log.info("closed %s as %s", name, to)

    def _delete_plain(self, ref: str) -> bool:
        """`git update-ref -d refs/heads/<ref>` without starting git, under the locks git takes: `<ref>.lock`,
        then `packed-refs.lock` (git takes it for every delete). When packed-refs holds the ref, its line goes
        through `packed-refs.new`; then the loose file, its reflog and the folders they leave empty go. False
        hands it back to git: a lock someone else holds (git waits for it and reports it), a packed-refs git
        did not write sorted and fully peeled, or the branch HEAD is on."""
        if not self._gitdir or not _SAFE_REF.match(ref) or ".." in ref or ref.endswith(".lock"):
            return False
        full = f"refs/heads/{ref}"
        if self._head() in (None, full):
            return False
        heads = os.path.join(self._gitdir, "refs", "heads")
        path = os.path.join(heads, *ref.split("/"))
        packed = os.path.join(self._gitdir, "packed-refs")
        held: List[str] = []
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            for lock in (path + ".lock", packed + ".lock"):
                os.close(self._take_lock(lock))
                held.append(lock)
            if not _unpack(packed, full):
                return False
            logs = os.path.join(self._gitdir, "logs", *full.split("/"))
            for gone in (path, logs):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(gone)
            _prune(os.path.dirname(logs), os.path.join(self._gitdir, "logs", "refs", "heads"))
            self._created_dirs.discard(os.path.dirname(logs))
            _log.debug("deleted %s without git", full)
            return True
        except OSError as e:
            _log.debug("deleting %s left to git: %s", full, e)
            return False
        finally:
            for lock in reversed(held):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(lock)
            _prune(os.path.dirname(path), heads)
            self._created_dirs.discard(os.path.dirname(path))

    def _ref(self, name: str) -> str:
        return f"refs/heads/{name}" if self.rev(name) is not None else name

    def is_ancestor(self, a: str, b: str) -> bool:
        x, y = self._resolve(a), self._resolve(b)
        if x and y:
            return self._reaches(y, x)
        res = subprocess.run(
            ["git", "-C", self.path, "merge-base", "--is-ancestor", self._ref(a), self._ref(b)],
            capture_output=True, text=True, env=_env(),
        )
        if res.returncode in (0, 1):
            return res.returncode == 0
        raise RuntimeError(f"git merge-base --is-ancestor {a} {b} failed: {res.stderr.strip()}")

    def merged_into(self, ref: str, branches: List[str]) -> set:
        """The `branches` whose head `ref` already holds: `ref`'s ancestors are walked once, not once a branch."""
        if not branches:
            return set()
        try:
            head = self._resolve(ref)
            heads = {b: self._resolve(b) for b in branches}
        except RuntimeError:
            head, heads = None, {}
        if head and all(heads.values()):
            ancestors = self._ancestors(head)
            merged = {b for b, sha in heads.items() if sha in ancestors}
            _log.debug("merged_into %s: %d of %d branch(es) over %d commit(s)", ref, len(merged), len(branches),
                       len(ancestors))
            return merged
        out = self.git("for-each-ref", "--format=%(refname:short)", "--merged", self._ref(ref),
                       *(f"refs/heads/{b}" for b in branches))
        merged = {l for l in out.splitlines() if l} & set(branches)
        _log.debug("merged_into %s through git: %d of %d branch(es)", ref, len(merged), len(branches))
        return merged

    def merge_base(self, a: str, b: str) -> str:
        x, y = self._resolve(a), self._resolve(b)
        base = self._merge_base(x, y) if x and y else None
        return base or self.git("merge-base", self._ref(a), self._ref(b))

    def merges(self, ref: str = "main", n: int = 200) -> List[Tuple[str, str, str]]:
        """Recent two-parent merge commits on `ref` as (merge_sha, first_parent, second_parent)."""
        head = self._resolve(ref)
        if head:
            # `git rev-list` order: newest commit date first, ties in the order the walk met them
            rows: List[Tuple[str, str, str]] = []
            queue, seen, met = [(-self._commit_info(head)[2], 0, head)], {head}, 1
            while queue and len(rows) < n:
                sha = heapq.heappop(queue)[2]
                parents = self._commit_info(sha)[1]
                if len(parents) >= 2:
                    rows.append((sha, parents[0], parents[1]))
                for p in parents:
                    if p not in seen:
                        seen.add(p)
                        heapq.heappush(queue, (-self._commit_info(p)[2], met, p))
                        met += 1
            return rows
        out = self.git("rev-list", "--merges", "--parents", f"-n{n}", self._ref(ref))
        rows = []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                rows.append((parts[0], parts[1], parts[2]))
        return rows

    def parents(self, sha: str) -> List[str]:
        """The parents of a commit, first parent first."""
        try:
            return list(self._commit_info(sha)[1])
        except (OSError, RuntimeError, ValueError):
            return self.git("rev-list", "--parents", "-n1", sha).split()[1:]

    def first_parents(self, ref: str, n: int) -> List[Tuple[str, Optional[str]]]:
        """(commit, its first parent or None) from `ref` back along first parents, newest first, at most `n`."""
        from .snapshot_audit import _has_history_overrides
        head = self.rev(ref) or ref
        if self._gitdir and not _has_history_overrides(self._gitdir):
            try:
                pairs: List[Tuple[str, Optional[str]]] = []
                cur: Optional[str] = head
                while cur and len(pairs) < n:
                    parents = self._commit_info(cur)[1]
                    pairs.append((cur, parents[0] if parents else None))
                    cur = pairs[-1][1]
                return pairs
            except (OSError, RuntimeError, ValueError):
                pass
        walk = self.git("rev-list", "--first-parent", f"--max-count={n + 1}", head).splitlines()
        return [(walk[i], walk[i + 1] if i + 1 < len(walk) else None) for i in range(min(n, len(walk)))]

    def merge_commit(self, branch: str, state: State, subject: str, trailers: Dict[str, str]) -> str:
        return self.commit_state("main", state, subject, trailers, extra_parent=self.rev(branch))

    def record_answer(self, kind: str, text: str, source: str, extra: Dict[str, str],
                      user_text: str = "") -> str:
        """Answers live on their own branch so they never disturb state, yet stay replayable."""
        files = {"answer.txt": text + "\n"}
        if user_text:
            files["user.txt"] = user_text + "\n"
        tree = self._tree(files)
        first = text.splitlines()[0] if text else ""
        message = _message(f"answer({kind}): {first[:60]}", {"Answer": kind, "Source": source, **extra})
        head = self.rev(ANSWERS)
        for attempt in range(3):
            sha = self._commit(tree, [head] if head else [], message)
            try:
                self._set(ANSWERS, sha, head)
                return sha
            except RuntimeError as e:
                # the answers log only grows: when its head moved under us (a stale read, or a writer that
                # skipped the conversation lock), the answer goes on top of the head as it is now
                fresh = self.rev(ANSWERS, fresh=True)
                if attempt == 2 or fresh == head or "but expected" not in str(e):
                    raise
                _log.warning("answers moved from %s to %s while answering; retrying on the new head",
                             self.short(head or ""), self.short(fresh or ""))
                head = fresh
        raise RuntimeError("unreachable")

    def read_blobs(self, specs: List[str]) -> Dict[str, Optional[str]]:
        """Read many `<rev>:<path>` blobs, by Python where it can and the rest in one plumbing call;
        missing blobs map to None."""
        out: Dict[str, Optional[str]] = {}
        rest: List[str] = []
        for spec in specs:
            rev, _, path = spec.partition(":")
            try:
                sha = self._resolve(rev) if path and "/" not in path else None
                data = self._blob_in(sha, path) if sha else None
            except RuntimeError:
                out[spec] = None
                continue
            if sha:
                out[spec] = data.decode("utf-8", "replace") if data is not None else None
            else:
                rest.append(spec)
        if not rest:
            return out
        env = _env()
        res = subprocess.run(
            ["git", "-C", self.path, "cat-file", "--batch"],
            input=("\n".join(rest) + "\n").encode("utf-8"),
            capture_output=True, env=env,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git cat-file --batch failed: {res.stderr.decode('utf-8', 'replace').strip()}")
        stream = io.BytesIO(res.stdout)
        for spec in rest:
            got = _batch_entry(stream)
            out[spec] = got[1].decode("utf-8", "replace") if got and got[0] == "blob" else None
        return out

    def branches(self, prefix: str = "") -> List[str]:
        """`git for-each-ref refs/heads/<prefix>` short names, read from the refs folder and packed-refs: once
        for a whole reading() block, together with the shas rev() answers from."""
        if not self._gitdir or any(ch in prefix for ch in "*?[\\"):
            out = self.git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}")
            return [l for l in out.splitlines() if l]
        heads = self._heads()
        if heads is None:
            heads = _scan_heads(self._gitdir)
        under = prefix if not prefix or prefix.endswith("/") else prefix + "/"
        return sorted(n for n, sha in heads.items() if sha is not None and (n == prefix or n.startswith(under)))

    def log(self, ref: str = "main", n: int = 50) -> List[Tuple[str, str]]:
        rows = self._log(ref, n)
        if rows is not None:
            return rows
        out = self.git("log", f"-{n}", "--format=%H%x09%B%x1e", ref)
        rows = []
        for chunk in out.split("\x1e"):
            chunk = chunk.strip()
            if chunk:
                sha, _, body = chunk.partition("\t")
                rows.append((sha, body))
        return rows

    def message(self, ref: str) -> str:
        """The full message of the commit a branch or sha names, read by Python where it can."""
        try:
            sha = self._resolve(ref)
        except RuntimeError:
            return ""
        if sha:
            return self._commit_info(sha)[3]
        return self.git("log", "-1", "--format=%B", self._ref(ref))

    def show(self, ref: str, path: str) -> str:
        """`git show <ref>:<path>` as git() returns it (stripped); Python reads it for a top-level file."""
        sha = self._resolve(ref)
        if sha and "/" not in path:
            data = self._blob_in(sha, path)
            if data is None:
                raise RuntimeError(f"git show {ref}:{path} failed: path '{path}' does not exist")
            return data.decode("utf-8", "replace").strip()
        return self.git("show", f"{ref}:{path}")

    def resolve(self, name: str) -> Optional[str]:
        """The commit `name` points at, or None when there is none."""
        try:
            sha = self._resolve(name)
            if sha:
                self._commit_info(sha)
                return sha
        except RuntimeError:
            return None
        try:
            return self.git("rev-parse", "-q", "--verify", f"{name}^{{commit}}")
        except RuntimeError:
            return None

    # --- reading without git ----------------------------------------------------
    # Commits, trees and blobs are read by Python from loose objects and from packs (written by pack_loose()
    # or by `git gc`, see packfile.py). Only a pack Python does not read goes to `git cat-file --batch`: one
    # process for a whole reading() block.
    @contextlib.contextmanager
    def reading(self, *, cache_objects: bool = True):
        """Read the refs once, keep the packs mapped, and share one `git cat-file --batch` if one is needed,
        for the whole block. A ref another process moves meanwhile is seen by the next block."""
        previous = self._cache_objects
        self._cache_objects = previous and cache_objects
        self._depth += 1
        try:
            yield self
        finally:
            self._cache_objects = previous
            self._depth -= 1
            if not self._depth:
                self._kept_refs = self._refs if self._holding else None
                self._refs = None
            if not self._depth and self._packs is not None:
                packs, self._packs = self._packs, None
                packs.close()
            if not self._depth and self._cat is not None:
                cat, self._cat = self._cat, None
                cat.stdin.close()
                cat.wait()
                cat.stdout.close()

    def _resolve(self, name: str) -> Optional[str]:
        """The sha of a branch name, `refs/heads/<name>`, a full sha or `<one of them>^` read without git.
        None when Python cannot tell (git decides); RuntimeError when it does not exist."""
        if not self._gitdir:
            return None
        if name.endswith("^"):
            sha = self._resolve(name[:-1])
            if not sha:
                return None
            parents = self._commit_info(sha)[1]
            if not parents:
                raise RuntimeError(f"unknown revision {name}")
            return parents[0]
        if _HEX40.fullmatch(name):
            return name
        ref = name[len("refs/heads/"):] if name.startswith("refs/heads/") else name
        sha = self._read_ref(ref)
        if sha is None and not name.isupper():  # HEAD and friends are git's; GOA writes no tags
            raise RuntimeError(f"unknown revision {name}")
        return sha or None

    def _object(self, sha: str) -> Tuple[str, bytes]:
        # an object never changes under its sha: one read serves every later one (merge-base walks and state
        # reads ask for the same commits and trees again and again), up to OBJECT_CACHE_BYTES of them
        hit = self._objs.get(sha)
        if hit is not None:
            return hit
        # inside a reading() block the packs are mapped: looking there first costs no file, where trying the
        # loose file first opened one in vain for every packed object
        got = self._from_pack(sha, rescan=False) if self._depth else None
        got = got or self._loose(sha) or self._from_pack(sha) or self._packed(sha)
        if self._cache_objects and got and len(got[1]) <= OBJECT_CACHE_MAX_BYTES:
            if self._objs_bytes + len(got[1]) > OBJECT_CACHE_BYTES:
                self._objs.clear()
                self._objs_bytes = 0
            self._objs[sha] = got
            self._objs_bytes += len(got[1])
        return got

    def _loose(self, sha: str) -> Optional[Tuple[str, bytes]]:
        try:
            fd = os.open(f"{self._gitdir}/objects/{sha[:2]}/{sha[2:]}", os.O_RDONLY | getattr(os, "O_BINARY", 0))
            try:   # read from the descriptor: opening a long conversation reads many, each a few hundred bytes
                size = os.fstat(fd).st_size
                packed = os.read(fd, size)
                while len(packed) < size:
                    more = os.read(fd, size - len(packed))
                    if not more:
                        break
                    packed += more
            finally:
                os.close(fd)
            raw = zlib.decompress(packed)
            head, _, data = raw.partition(b"\0")
            kind, _, size = head.partition(b" ")
            if size.isdigit() and int(size) == len(data):
                return kind.decode("ascii"), data
        except (OSError, zlib.error, UnicodeDecodeError):
            pass
        return None

    def _has_packed(self, raw: bytes) -> bool:
        """Whether a pack mapped now holds the object `raw`."""
        return self._packs is not None and self._packs._find(raw) is not None

    def _from_pack(self, sha: str, rescan: bool = True) -> Optional[Tuple[str, bytes]]:
        """A packed object read by Python; None hands it on (not packed here, or a pack we do not read).
        Without `rescan` only the packs already mapped are asked, and the pack folder is not listed again."""
        packs = self._packs or Packs(os.path.join(self._gitdir, "objects", "pack"), self._loose)
        try:
            return packs.read(sha, rescan)
        except Exception as e:  # any failure is git's to answer: it reads every pack it writes
            _log.debug("pack read of %s in %s left to git: %s: %s", sha, self.path, type(e).__name__, e)
            packs.close()
            return None
        finally:
            if self._depth and packs._packs is not None:
                self._packs = packs
            elif not self._depth:
                packs.close()

    def _packed(self, sha: str) -> Tuple[str, bytes]:
        if self._depth:
            if self._cat is None or self._cat.poll() is not None:
                _log.debug("starting git cat-file --batch for packed objects in %s", self.path)
                self._cat = subprocess.Popen(["git", "-C", self.path, "cat-file", "--batch"], stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             env=_env())
            self._cat.stdin.write(sha.encode("ascii") + b"\n")
            self._cat.stdin.flush()
            got = _batch_entry(self._cat.stdout)
        else:
            res = subprocess.run(["git", "-C", self.path, "cat-file", "--batch"], input=sha.encode("ascii") + b"\n",
                                 capture_output=True, env=_env())
            got = _batch_entry(io.BytesIO(res.stdout)) if res.returncode == 0 else None
        if got is None:
            raise Damaged(f"git cat-file {sha} failed: no such object")
        return got

    def _commit_info(self, sha: str) -> Tuple[str, Tuple[str, ...], int, str]:
        """(tree, parents, committer time, message) of a commit; commits never change, so kept by sha."""
        info = self._commits.get(sha)
        if info is None:
            data = self._packs.commit(bytes.fromhex(sha)) if self._depth and self._packs is not None else None
            if data is None:
                kind, data = self._object(sha)
                if kind != "commit":
                    raise RuntimeError(f"{sha} is a {kind}, not a commit")
            head, _, msg = data.partition(b"\n\n")
            # git writes the tree first, then each parent, then the author and the committer
            tree, parents, when, at = head[5:45].decode("ascii") if head.startswith(b"tree ") else "", [], 0, 46
            while head.startswith(b"parent ", at):
                parents.append(head[at + 7:at + 47].decode("ascii"))
                at += 48
            stamp = head[head.find(b"\ncommitter ", at - 1) + 1:].partition(b"\n")[0].rsplit(b" ", 2)
            if len(stamp) == 3 and stamp[0].startswith(b"committer ") and stamp[1].isdigit():
                when = int(stamp[1])
            if sha in self._grafts:
                parents = self._grafts[sha]
            info = (tree, tuple(parents), when, msg.decode("utf-8", "replace"))
            if len(self._commits) >= 4096:
                self._commits.clear()
            self._commits[sha] = info
        return info

    def _blob_in(self, commit: str, name: str) -> Optional[bytes]:
        """The top-level file `name` of a commit, or None when it has none."""
        kind, data = self._object(self._commit_info(commit)[0])
        want, i = name.encode("utf-8"), 0
        while i < len(data):
            sp = data.index(b" ", i)
            nul = data.index(b"\0", sp)
            if data[sp + 1:nul] == want:
                if data[i:sp].startswith(b"4"):  # a folder
                    return None
                kind, blob = self._object(data[nul + 1:nul + 21].hex())
                return blob if kind == "blob" else None
            i = nul + 21
        return None

    def _log(self, ref: str, n: int) -> Optional[List[Tuple[str, str]]]:
        """`git log -n <ref>` for a single-parent chain (`x`, `x^`, `a..b`); None leaves it to git."""
        stop = None
        if ".." in ref:
            a, _, b = ref.partition("..")
            if not a or not b or "." in b:
                return None
            stop, head = self._resolve(a), self._resolve(b)
            if not stop:
                return None
        else:
            head = self._resolve(ref)
        if not head:
            return None
        rows: List[Tuple[str, str]] = []
        sha: Optional[str] = head
        while sha and sha != stop:
            _, parents, _, msg = self._commit_info(sha)
            if len(rows) < n:
                rows.append((sha, msg.rstrip()))
            elif stop is None:
                break
            if len(parents) > 1:  # git orders a merged history by date: leave it to git
                return None
            sha = parents[0] if parents else None
        if stop and sha != stop:  # `a` is not on b's chain: git knows which commits a range leaves out
            return None
        return rows

    def _reaches(self, head: str, target: str) -> bool:
        seen, stack = {head}, [head]
        while stack:
            sha = stack.pop()
            if sha == target:
                return True
            for p in self._commit_info(sha)[1]:
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return False

    def _ancestors(self, head: str) -> set:
        seen, stack = {head}, [head]
        while stack:
            for p in self._commit_info(stack.pop())[1]:
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return seen

    def _merge_base(self, x: str, y: str) -> Optional[str]:
        """The best common ancestor of x and y, or None when there is not exactly one (git decides)."""
        if self._reaches(y, x):   # the usual case, known after the few commits of a branch
            return x
        theirs = self._ancestors(y)
        found, seen, stack = [], {x}, [x]
        while stack:
            for p in self._commit_info(stack.pop())[1]:
                if p not in seen:
                    seen.add(p)
                    (found if p in theirs else stack).append(p)
        best = [c for c in found if not any(c != d and self._reaches(d, c) for d in found)]
        return best[0] if len(best) == 1 else None


STATE_CACHE_BYTES = 2 << 20        # state texts a Repo keeps; the oldest go first
CLEAN_LINES = 4096                 # lines of states known to hold nothing to mask
OBJECT_CACHE_BYTES = 8 << 20       # decoded object bytes a Repo keeps; cleared all at once when full
OBJECT_CACHE_MAX_BYTES = 64 << 10  # larger objects are read again each time


def _grafts(gitdir: Optional[str]) -> Dict[str, List[str]]:
    """`info/grafts` as git reads it: a commit and the parents it has instead of its own."""
    try:
        with open(os.path.join(gitdir or "", "info", "grafts"), encoding="ascii") as f:
            rows = [line.split() for line in f if gitdir and not line.startswith("#")]
    except (OSError, UnicodeDecodeError):
        return {}
    return {r[0]: r[1:] for r in rows if r and all(_HEX40.fullmatch(x) for x in r)}


def _lock_stamp(path: str) -> Optional[tuple]:
    """(inode, size, mtime, ctime, mode) of a lock file; None once it is gone."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode & 0o777


def _refs_stamp(gitdir: str) -> Optional[tuple]:
    """The modification times of packed-refs and of every folder under refs/heads: a ref written, renamed or
    deleted changes one of them. Stats only, no ref file is opened. None when they cannot be read."""
    stamp = []
    try:
        try:
            st = os.stat(os.path.join(gitdir, "packed-refs"))
            stamp.append(("packed-refs", st.st_mtime_ns, st.st_size))
        except FileNotFoundError:
            stamp.append(("packed-refs", None, None))
        top = os.path.join(gitdir, "refs", "heads")
        pending = [top]
        while pending:
            folder = pending.pop()
            stamp.append((folder, os.stat(folder).st_mtime_ns))
            with os.scandir(folder) as it:
                pending.extend(e.path for e in it if e.is_dir(follow_symlinks=False))
    except OSError:
        return None
    return tuple(sorted(stamp, key=lambda x: x[0]))


def _scan_heads(gitdir: str) -> Dict[str, Optional[str]]:
    """Every branch under refs/heads and its sha, from one read of packed-refs and one of each loose ref file
    (a loose ref wins, as in git). '' stands for a branch git must resolve (a symbolic ref, or a broken file
    over a packed ref) and None for a file that is no ref: it is not listed, and git decides what it is."""
    heads: Dict[str, Optional[str]] = {}
    try:
        with open(os.path.join(gitdir, "packed-refs"), encoding="utf-8") as f:
            for line in f:
                sha, _, name = line.strip().partition(" ")
                if name.startswith("refs/heads/"):
                    heads[name[len("refs/heads/"):]] = sha if _HEX40.fullmatch(sha) else None
    except FileNotFoundError:
        pass
    top = os.path.join(gitdir, "refs", "heads")
    for folder, _, files in os.walk(top):
        rel = os.path.relpath(folder, top).replace(os.sep, "/")
        for fname in files:
            if fname.endswith(".lock"):
                continue
            name = fname if rel == "." else f"{rel}/{fname}"
            try:  # a sha and a newline, or `ref: <branch>`: read from the descriptor, no file object for each
                fd = os.open(os.path.join(folder, fname), os.O_RDONLY)
                try:
                    text = os.read(fd, 512).strip()
                finally:
                    os.close(fd)
            except OSError:
                text = b""
            if _HEX40_BYTES.fullmatch(text):
                heads[name] = text.decode("ascii")
            else:
                symbolic = text.startswith(b"ref: ") and text.isascii()
                heads[name] = "" if symbolic or heads.get(name) else None
    return heads


def _unpack(packed: str, full: str) -> bool:
    """With packed-refs.lock held, drop `full` (and its peeled line) from packed-refs as git does: write
    packed-refs.new with git's header and rename it over. Nothing to do when the ref is not packed. False when
    the file is not one Python rewrites byte for byte as git would."""
    try:
        with open(packed, "rb") as f:
            lines = f.read().splitlines(keepends=True)
    except FileNotFoundError:
        return True
    target = b" " + full.encode("ascii") + b"\n"
    hit = lambda line: line.endswith(target) and len(line) == 40 + len(target)
    if not any(hit(line) for line in lines):
        return True
    head = lines[0]
    traits = head[len(b"# pack-refs with:"):].split() if head.startswith(b"# pack-refs with:") else []
    if b"sorted" not in traits or b"fully-peeled" not in traits or not lines[-1].endswith(b"\n"):
        _log.debug("packed-refs header %r left to git", head)
        return False
    kept, drop = [_PACKED_HEADER], False
    for line in lines[1:]:
        if not line.startswith(b"^"):
            drop = hit(line)
        if not drop:
            kept.append(line)
    new = packed + ".new"
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(b"".join(kept))
        os.replace(new, packed)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(new)
        raise
    return True


def _prune(folder: str, stop: str) -> None:
    """Remove `folder` and its parents while empty, up to but not including `stop`, as git does after a delete."""
    stop = os.path.abspath(stop)
    folder = os.path.abspath(folder)
    while folder != stop and folder.startswith(stop + os.sep):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def _probe_filemode(path: str) -> str:
    """git init's core.filemode probe: does flipping the owner's execute bit stick?"""
    try:
        before = os.lstat(path).st_mode
        os.chmod(path, before ^ 0o100)
        after = os.lstat(path).st_mode
        os.chmod(path, before)
        return "true" if after != before else "false"
    except OSError:
        return "false"


def _probe_symlinks(folder: str) -> bool:
    """git init's core.symlinks probe: can this file system hold a symbolic link?"""
    link = os.path.join(folder, "tXXXXXX")
    try:
        os.symlink("testing", link)
        os.lstat(link)
        os.unlink(link)
        return True
    except (OSError, NotImplementedError):
        return False


def _probe_precompose(folder: str) -> str:
    """git init's core.precomposeunicode probe on macOS: is a file made as NFC "ä" found by its NFD name?"""
    nfc, nfd = os.path.join(folder, "\u00e4"), os.path.join(folder, "a\u0308")
    try:
        os.close(os.open(nfc, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    except OSError:
        return "false"
    try:
        return "true" if os.access(nfd, os.R_OK) else "false"
    finally:
        with contextlib.suppress(OSError):
            os.unlink(nfc)


_CTRL_LINE_RE = re.compile(r"[\r\n\x00]+")


def _clean_line(text: object) -> str:
    return _CTRL_LINE_RE.sub(" ", str(text)).strip()


def _message(subject: str, trailers: Dict[str, str]) -> str:
    clean_subject = _clean_line(subject)
    lines: List[str] = []
    for k, v in trailers.items():
        if (not isinstance(k, str) or not k
                or ":" in k or any(ch.isspace() or ch == "\x00" for ch in k)):
            raise ValueError(f"invalid trailer key {k!r}")
        if v in (None, ""):
            continue
        clean_v = _clean_line(v)
        if clean_v:
            lines.append(f"{k}: {clean_v}")
    body = "\n".join(lines)
    return f"{clean_subject}\n\n{body}\n" if body else clean_subject + "\n"


def _batch_entry(stream) -> Optional[Tuple[str, bytes]]:
    """One `git cat-file --batch` answer from `stream`: (type, content), or None for a missing object."""
    parts = stream.readline().split()
    if len(parts) != 3 or not parts[2].isdigit():
        return None
    data = stream.read(int(parts[2]))
    if len(data) != int(parts[2]) or stream.read(1) != b"\n":  # git died on a damaged object after its header
        return None
    return parts[1].decode("ascii"), data
