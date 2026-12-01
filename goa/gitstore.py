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
import subprocess
import tempfile
import time
import zlib
from typing import Dict, List, Optional, Tuple

from . import log
from .ontology import STATE_FILE, State

_log = log.get("git")
_SAFE_REF = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
_HEX40 = re.compile(r"[0-9a-f]{40}")

_ENV = {
    "GIT_AUTHOR_NAME": "Git Ontology Agent", "GIT_AUTHOR_EMAIL": "goa@localhost",
    "GIT_COMMITTER_NAME": "Git Ontology Agent", "GIT_COMMITTER_EMAIL": "goa@localhost",
}
ANSWERS = "answers"


class Repo:
    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        os.makedirs(self.path, exist_ok=True)
        if not os.path.isdir(os.path.join(self.path, ".git")) and not os.path.exists(os.path.join(self.path, "HEAD")):
            self.git("init", "-q", "-b", "main")
            _log.info("initialized repo at %s", self.path)
        self.policy = ""
        self._logs_refs = False
        self._gitdir = self._plain_gitdir()
        self._states: Dict[str, str] = {}  # commit sha -> its state.yaml text
        self._commits: Dict[str, Tuple[str, Tuple[str, ...], int, str]] = {}  # sha -> tree, parents, time, message
        self._cat: Optional[subprocess.Popen] = None  # the `git cat-file --batch` shared inside reading()
        self._depth = 0

    # --- low level ----------------------------------------------------------
    def git(self, *args: str, input: Optional[str] = None) -> str:
        env = {**os.environ, **_ENV}
        res = subprocess.run(["git", "-C", self.path, *args], input=input, capture_output=True,
                             text=True, env=env)
        if res.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
        return res.stdout.strip()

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

    def _read_ref(self, ref: str) -> Optional[str]:
        """refs/heads/<ref> read from the loose ref file or packed-refs; '' when Python cannot tell."""
        if not self._gitdir or not _SAFE_REF.match(ref) or ".." in ref or ref.endswith(".lock"):
            return ""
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

    def _write_object(self, kind: str, data: bytes) -> str:
        """Write a loose object as `git hash-object -w` / `git mktree` would, without starting git."""
        raw = b"%s %d\0" % (kind.encode("ascii"), len(data)) + data
        sha = hashlib.sha1(raw).hexdigest()
        folder = os.path.join(self._gitdir, "objects", sha[:2])
        target = os.path.join(folder, sha[2:])
        if not os.path.exists(target):
            os.makedirs(folder, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix="tmp_obj_", dir=folder)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(zlib.compress(raw))
                os.chmod(tmp, 0o444)
                os.replace(tmp, target)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        return sha

    def rev(self, ref: str) -> Optional[str]:
        sha = self._read_ref(ref)
        if sha != "":
            return sha
        try:
            return self.git("rev-parse", "-q", "--verify", f"refs/heads/{ref}^{{commit}}")
        except RuntimeError:
            return None

    def short(self, sha: str) -> str:
        return sha[:7]

    def _tree(self, files: Dict[str, str]) -> str:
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

    def _set(self, ref: str, sha: str, old: Optional[str]) -> None:
        if self._gitdir and self._read_ref(ref) != "" and self._set_loose(ref, sha, old):
            return
        self.git("update-ref", f"refs/heads/{ref}", sha, *( [old] if old else [] ))

    def _set_loose(self, ref: str, sha: str, old: Optional[str]) -> bool:
        """`git update-ref refs/heads/<ref> sha [old]` without starting git: take `<ref>.lock` as git does,
        check the old value, write and rename, and append the reflog git would. False hands it back to git."""
        path = os.path.join(self._gitdir, "refs", "heads", *ref.split("/"))
        lock = path + ".lock"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except OSError as e:
            _log.debug("loose ref %s left to git: %s", ref, e)
            return False
        try:
            current = self._read_ref(ref)
            if old and current != old:
                raise RuntimeError(f"git update-ref refs/heads/{ref} failed: is at {current} but expected {old}")
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(sha + "\n")
            fd = -1
            self._log_ref(ref, current or "0" * 40, sha)
            os.replace(lock, path)
            return True
        finally:
            if fd >= 0:
                os.close(fd)
            if os.path.exists(lock):
                os.unlink(lock)

    def _log_ref(self, ref: str, old: str, new: str) -> None:
        logs = os.path.join(self._gitdir, "logs", "refs", "heads", *ref.split("/"))
        if not self._logs_refs and not os.path.exists(logs):
            return
        now = time.time()
        off = time.localtime(now).tm_gmtoff // 60
        os.makedirs(os.path.dirname(logs), exist_ok=True)
        with open(logs, "a", encoding="utf-8") as f:
            f.write("%s %s %s <%s> %d %s%02d%02d\t\n" % (old, new, _ENV["GIT_COMMITTER_NAME"], _ENV["GIT_COMMITTER_EMAIL"],
                                                       int(now), "-" if off < 0 else "+", abs(off) // 60, abs(off) % 60))

    # --- state ----------------------------------------------------------------
    def read_state(self, ref: str) -> State:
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
            except RuntimeError:
                return State()
            self._remember(sha, text)
        return State.from_yaml(text)

    def _remember(self, sha: Optional[str], text: str) -> None:
        if sha:
            if len(self._states) >= 512:
                self._states.clear()
            self._states[sha] = text

    def commit_state(self, branch: str, state: State, subject: str, trailers: Dict[str, str],
                     extra_parent: Optional[str] = None) -> str:
        head = self.rev(branch)
        files = {STATE_FILE: state.to_yaml()}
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
        sha = self.commit_state("main", State(), "C0: empty conversation state", {"Answer": "none"})
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        return sha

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
            self.git("update-ref", "-d", f"refs/heads/{name}")
            _log.info("closed %s as %s", name, to)

    def _ref(self, name: str) -> str:
        return f"refs/heads/{name}" if self.rev(name) is not None else name

    def is_ancestor(self, a: str, b: str) -> bool:
        x, y = self._resolve(a), self._resolve(b)
        if x and y:
            return self._reaches(y, x)
        res = subprocess.run(
            ["git", "-C", self.path, "merge-base", "--is-ancestor", self._ref(a), self._ref(b)],
            capture_output=True, text=True, env={**os.environ, **_ENV},
        )
        if res.returncode in (0, 1):
            return res.returncode == 0
        raise RuntimeError(f"git merge-base --is-ancestor {a} {b} failed: {res.stderr.strip()}")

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

    def merge_commit(self, branch: str, state: State, subject: str, trailers: Dict[str, str]) -> str:
        return self.commit_state("main", state, subject, trailers, extra_parent=self.rev(branch))

    def record_answer(self, kind: str, text: str, source: str, extra: Dict[str, str],
                      user_text: str = "") -> str:
        """Answers live on their own branch so they never disturb state, yet stay replayable."""
        head = self.rev(ANSWERS)
        files = {"answer.txt": text + "\n"}
        if user_text:
            files["user.txt"] = user_text + "\n"
        tree = self._tree(files)
        first = text.splitlines()[0] if text else ""
        sha = self._commit(tree, [head] if head else [],
                           _message(f"answer({kind}): {first[:60]}", {"Answer": kind, "Source": source, **extra}))
        self._set(ANSWERS, sha, head)
        return sha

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
        env = {**os.environ, **_ENV}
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
        """`git for-each-ref refs/heads/<prefix>` short names, read from the refs folder and packed-refs."""
        if not self._gitdir or any(ch in prefix for ch in "*?[\\"):
            out = self.git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}")
            return [l for l in out.splitlines() if l]
        full = "refs/heads/" + prefix
        under = full if full.endswith("/") else full + "/"
        names = set()
        try:
            with open(os.path.join(self._gitdir, "packed-refs"), encoding="utf-8") as f:
                for line in f:
                    sha, _, name = line.strip().partition(" ")
                    if _HEX40.fullmatch(sha) and name.startswith("refs/heads/"):
                        names.add(name)
        except FileNotFoundError:
            pass
        heads = os.path.join(self._gitdir, "refs", "heads")
        for folder, _, files in os.walk(heads):
            rel = os.path.relpath(folder, heads).replace(os.sep, "/")
            for fname in files:
                if fname.endswith(".lock"):
                    continue
                name = "refs/heads/" + (fname if rel == "." else f"{rel}/{fname}")
                try:
                    with open(os.path.join(folder, fname), encoding="ascii") as f:
                        content = f.read().strip()
                except (OSError, UnicodeDecodeError):
                    continue
                if _HEX40.fullmatch(content) or content.startswith("ref: "):
                    names.add(name)
        return sorted(n[len("refs/heads/"):] for n in names if n == full or n.startswith(under))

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
    # Commits, trees and blobs are read from loose objects by Python. An object git keeps in a pack (after
    # `git gc`) comes from `git cat-file --batch`: one process for a whole reading() block.
    @contextlib.contextmanager
    def reading(self):
        """Share one `git cat-file --batch` among every packed object read inside the block."""
        self._depth += 1
        try:
            yield self
        finally:
            self._depth -= 1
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
        try:
            with open(os.path.join(self._gitdir, "objects", sha[:2], sha[2:]), "rb") as f:
                raw = zlib.decompress(f.read())
            head, _, data = raw.partition(b"\0")
            kind, _, size = head.partition(b" ")
            if size.isdigit() and int(size) == len(data):
                return kind.decode("ascii"), data
        except (OSError, zlib.error, UnicodeDecodeError):
            pass
        return self._packed(sha)

    def _packed(self, sha: str) -> Tuple[str, bytes]:
        if self._depth:
            if self._cat is None or self._cat.poll() is not None:
                _log.debug("starting git cat-file --batch for packed objects in %s", self.path)
                self._cat = subprocess.Popen(["git", "-C", self.path, "cat-file", "--batch"], stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             env={**os.environ, **_ENV})
            self._cat.stdin.write(sha.encode("ascii") + b"\n")
            self._cat.stdin.flush()
            got = _batch_entry(self._cat.stdout)
        else:
            res = subprocess.run(["git", "-C", self.path, "cat-file", "--batch"], input=sha.encode("ascii") + b"\n",
                                 capture_output=True, env={**os.environ, **_ENV})
            got = _batch_entry(io.BytesIO(res.stdout)) if res.returncode == 0 else None
        if got is None:
            raise RuntimeError(f"git cat-file {sha} failed: no such object")
        return got

    def _commit_info(self, sha: str) -> Tuple[str, Tuple[str, ...], int, str]:
        """(tree, parents, committer time, message) of a commit; commits never change, so kept by sha."""
        info = self._commits.get(sha)
        if info is None:
            kind, data = self._object(sha)
            if kind != "commit":
                raise RuntimeError(f"{sha} is a {kind}, not a commit")
            head, _, msg = data.partition(b"\n\n")
            tree, parents, when = "", [], 0
            for line in head.split(b"\n"):
                key, _, val = line.partition(b" ")
                if key == b"tree":
                    tree = val.decode("ascii")
                elif key == b"parent":
                    parents.append(val.decode("ascii"))
                elif key == b"committer":
                    stamp = val.rsplit(b" ", 2)
                    when = int(stamp[1]) if len(stamp) == 3 and stamp[1].isdigit() else 0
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
        theirs = self._ancestors(y)
        if x in theirs:
            return x
        found, seen, stack = [], {x}, [x]
        while stack:
            for p in self._commit_info(stack.pop())[1]:
                if p not in seen:
                    seen.add(p)
                    (found if p in theirs else stack).append(p)
        best = [c for c in found if not any(c != d and self._reaches(d, c) for d in found)]
        return best[0] if len(best) == 1 else None


def _message(subject: str, trailers: Dict[str, str]) -> str:
    body = "\n".join(f"{k}: {v}" for k, v in trailers.items() if v not in (None, ""))
    return f"{subject}\n\n{body}\n" if body else subject + "\n"


def _batch_entry(stream) -> Optional[Tuple[str, bytes]]:
    """One `git cat-file --batch` answer from `stream`: (type, content), or None for a missing object."""
    parts = stream.readline().split()
    if len(parts) != 3 or not parts[2].isdigit():
        return None
    data = stream.read(int(parts[2]))
    stream.read(1)  # the newline after the content
    return parts[1].decode("ascii"), data
