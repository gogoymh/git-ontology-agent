"""A real git repository driven with plumbing only: no checkout, no working tree races.

Every request is a branch `req/<n>`, every claim change is a commit with
trailers, every answer is a commit on `answers`, and merges are true
two-parent merge commits on `main`.
"""
from __future__ import annotations

import hashlib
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
        # a commit never changes, so its state.yaml is kept by sha once read or written (branch heads resolve
        # without git, see rev); other refs (a sha, main~1) still go through git show
        sha = self._read_ref(ref) or (ref if re.fullmatch(r"[0-9a-f]{40}", ref) and self._gitdir else None)
        text = self._states.get(sha) if sha else None
        if text is None:
            try:
                text = self.git("show", f"{ref}:{STATE_FILE}")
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
                existing = self.git("show", "main:policy.yaml")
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
        res = subprocess.run(
            ["git", "-C", self.path, "merge-base", "--is-ancestor", self._ref(a), self._ref(b)],
            capture_output=True, text=True, env={**os.environ, **_ENV},
        )
        if res.returncode in (0, 1):
            return res.returncode == 0
        raise RuntimeError(f"git merge-base --is-ancestor {a} {b} failed: {res.stderr.strip()}")

    def merge_base(self, a: str, b: str) -> str:
        return self.git("merge-base", self._ref(a), self._ref(b))

    def merges(self, ref: str = "main", n: int = 200) -> List[Tuple[str, str, str]]:
        """Recent two-parent merge commits on `ref` as (merge_sha, first_parent, second_parent)."""
        out = self.git("rev-list", "--merges", "--parents", f"-n{n}", self._ref(ref))
        rows: List[Tuple[str, str, str]] = []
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
        """Read many `<rev>:<path>` blobs in one plumbing call; missing blobs map to None."""
        if not specs:
            return {}
        env = {**os.environ, **_ENV}
        res = subprocess.run(
            ["git", "-C", self.path, "cat-file", "--batch"],
            input=("\n".join(specs) + "\n").encode("utf-8"),
            capture_output=True, env=env,
        )
        if res.returncode != 0:
            raise RuntimeError(f"git cat-file --batch failed: {res.stderr.decode('utf-8', 'replace').strip()}")
        out: Dict[str, Optional[str]] = {}
        data = res.stdout
        pos = 0
        for spec in specs:
            nl = data.find(b"\n", pos)
            if nl < 0:
                out[spec] = None
                continue
            header = data[pos:nl].decode("utf-8", "replace")
            pos = nl + 1
            parts = header.split()
            if len(parts) == 3 and parts[1] == "blob" and parts[2].isdigit():
                size = int(parts[2])
                out[spec] = data[pos:pos + size].decode("utf-8", "replace")
                pos += size + 1  # trailing newline after blob payload
            else:
                out[spec] = None
        return out

    def branches(self, prefix: str = "") -> List[str]:
        out = self.git("for-each-ref", "--format=%(refname:short)", f"refs/heads/{prefix}")
        return [l for l in out.splitlines() if l]

    def log(self, ref: str = "main", n: int = 50) -> List[Tuple[str, str]]:
        out = self.git("log", f"-{n}", "--format=%H%x09%B%x1e", ref)
        rows = []
        for chunk in out.split("\x1e"):
            chunk = chunk.strip()
            if chunk:
                sha, _, body = chunk.partition("\t")
                rows.append((sha, body))
        return rows


def _message(subject: str, trailers: Dict[str, str]) -> str:
    body = "\n".join(f"{k}: {v}" for k, v in trailers.items() if v not in (None, ""))
    return f"{subject}\n\n{body}\n" if body else subject + "\n"
