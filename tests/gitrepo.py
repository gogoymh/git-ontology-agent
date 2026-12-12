"""Throwaway git repositories for tests: built once per process, copied for each test.

Every git call costs 3-4.5 ms CPU on a Mac whose /usr/bin/git is an Xcode shim, and the CPU budgets in
tests/time_budgets.json count it. A test that runs `git init`, `git config` and an initial commit in its setUp pays
that again for every test; these helpers pay it once and hand each test a `shutil.copytree` copy instead.

    from tests.gitrepo import git, make_repo, cached_tree, copy_tree

    make_repo(path, {"base.txt": "original\\n"})        # a repo on main with one commit holding those files
    tpl = cached_tree("remote+clone", build)           # build(folder) runs once per process; later calls reuse it
    copy_tree(tpl, path)                               # a copy whose absolute paths (remotes, worktrees) point at path

Identities: GIT_ENV carries author and committer, so commits need no `git config user.*` call; repositories from
make_repo also have user.name and user.email in .git/config, for code under test that reads them from there.
"""
import atexit
import os
import shutil
import subprocess
import tempfile
from typing import Callable, Dict, Optional, Tuple

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Test User", GIT_AUTHOR_EMAIL="test@example.com",
               GIT_COMMITTER_NAME="Test User", GIT_COMMITTER_EMAIL="test@example.com",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
# tests/__init__ already took the inherited GIT_CONFIG_COUNT/KEY_n/VALUE_n/PARAMETERS out of os.environ; this keeps
# GIT_ENV free of them even when the module is loaded some other way
for _k in [k for k in GIT_ENV if k in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")
           or k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]:
    del GIT_ENV[_k]
DEFAULT_USER = ("Test User", "test@example.com")

_root: Optional[str] = None
_trees: Dict[object, str] = {}


def git_run(cwd, *args: str, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """Runs `git -C cwd args` with GIT_ENV (or `env`) and returns the finished process, whatever its status."""
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env or GIT_ENV)


def git(cwd, *args: str, env: Optional[Dict[str, str]] = None, check: bool = True) -> str:
    """Runs `git -C cwd args`, returns stdout stripped; raises RuntimeError with git's message when check fails."""
    p = git_run(cwd, *args, env=env)
    if check and p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr or p.stdout}")
    return p.stdout.strip()


def _templates_root() -> str:
    global _root
    if _root is None:
        _root = os.path.realpath(tempfile.mkdtemp(prefix="goa-test-git-templates-"))
        atexit.register(shutil.rmtree, _root, True)
    return _root


def cached_tree(key, build: Callable[[str], None]) -> str:
    """The folder `build(folder)` filled, built the first time `key` is asked for in this process."""
    path = _trees.get(key)
    if path is None:
        path = os.path.join(_templates_root(), str(len(_trees)))
        os.makedirs(path)
        build(path)
        _trees[key] = path
    return path


def _relocate(dst: str, src: str) -> None:
    """Rewrites `src` to `dst` in git's own files that hold absolute paths: config (remote urls), worktree links."""
    for folder, dirs, files in os.walk(dst):
        dirs[:] = [d for d in dirs if d not in ("objects", "refs", "logs", "hooks")]
        for name in files:
            if name not in ("config", "gitdir", ".git", "commondir"):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            if src in text:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text.replace(src, dst))


def copy_tree(src: str, dst) -> str:
    """Copies a template from cached_tree to `dst` (which may already exist, empty) and points its paths at `dst`."""
    dst = os.path.realpath(str(dst))
    shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
    _relocate(dst, src)
    return dst


def make_repo(dst, files: Dict[str, str], *, branch: str = "main", message: str = "initial",
              user: Tuple[str, str] = DEFAULT_USER) -> str:
    """A copy of a repository on `branch` whose one commit holds `files` (path -> text), user set in .git/config."""
    def build(path: str) -> None:
        git(path, "init", "-q", "--template=", "-b", branch)
        with open(os.path.join(path, ".git", "config"), "a", encoding="utf-8") as fh:
            fh.write(f"[user]\n\tname = {user[0]}\n\temail = {user[1]}\n")
        for rel, text in files.items():
            full = os.path.join(path, rel)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fh:
                fh.write(text)
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", message)
    return copy_tree(cached_tree(("repo", tuple(sorted(files.items())), branch, message, user), build), dst)
