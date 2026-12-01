"""`goa install`: put a `goa` command on PATH that runs this checkout with this Python.

pip is not needed (an old pip cannot install a pyproject-only package in editable mode, and its
script folder is often off PATH). The launcher is a small shell script (`goa.cmd` on Windows)
that holds absolute paths to the interpreter and the checkout, and says how to reinstall when
either is gone. A `goa` file not written by us is never overwritten or removed.
"""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import List, Optional

from . import log

_log = log.get("install")

MARK = "goa launcher written by `goa install` (git-ontology-agent)"
ROOT = Path(__file__).resolve().parent.parent
WIN = os.name == "nt"
NAME = "goa.cmd" if WIN else "goa"
# sys.path[0] would be the current folder for -c; point it at the checkout so a stray json.py
# in the folder the user runs goa from is never imported.
_BOOT = ("import sys; sys.path[0] = sys.argv.pop(1); sys.argv[0] = 'goa'; "
         "from goa.cli import main; raise SystemExit(main())")


def _path_dirs() -> List[str]:
    return [os.path.normcase(os.path.realpath(os.path.expanduser(p)))
            for p in os.environ.get("PATH", "").split(os.pathsep) if p]


def on_path(folder: Path) -> bool:
    return os.path.normcase(os.path.realpath(str(folder))) in _path_dirs()


def default_bin() -> Path:
    home = Path.home()
    candidates = [home / ".local" / "bin", home / "bin"]
    return next((c for c in candidates if on_path(c)), candidates[0])


def launcher(python: str, root: Path) -> str:
    if WIN:
        return (f"@echo off\r\nrem {MARK}\r\n"
                f'if not exist "{root}\\goa\\cli.py" (echo goa: {root} is gone. Reinstall from the new folder: '
                f"python -m goa install 1>&2 & exit /b 127)\r\n"
                f'"{python}" -c "{_BOOT}" "{root}" %*\r\n')
    r, py = shlex.quote(str(root)), shlex.quote(python)
    return (f"#!/bin/sh\n# {MARK}\n"
            f"GOA_ROOT={r}\nGOA_PY={py}\n"
            'if [ ! -f "$GOA_ROOT/goa/cli.py" ] || [ ! -x "$GOA_PY" ]; then\n'
            '  echo "goa: $GOA_ROOT or $GOA_PY is gone (moved or deleted)." >&2\n'
            '  echo "Reinstall from the folder you cloned to: python3 -m goa install" >&2\n'
            "  exit 127\n"
            "fi\n"
            f'exec "$GOA_PY" -c "{_BOOT}" "$GOA_ROOT" "$@"\n')


def ours(path: Path) -> bool:
    try:
        return MARK in path.read_text(encoding="utf-8", errors="replace")[:400]
    except OSError:
        return False


def path_hint(folder: Path) -> str:
    """The one line that puts `folder` on PATH for the user's shell."""
    if WIN:
        return f'setx PATH "%PATH%;{folder}"'
    home = str(Path.home())
    shown = "$HOME" + str(folder)[len(home):] if str(folder).startswith(home + os.sep) else str(folder)
    shell = os.path.basename(os.environ.get("SHELL", ""))
    rc = {"zsh": "~/.zshrc", "bash": "~/.bashrc", "fish": "~/.config/fish/config.fish"}.get(shell, "~/.profile")
    if shell == "fish":
        return f"fish_add_path {shown}"
    return f"echo 'export PATH=\"{shown}:$PATH\"' >> {rc} && . {rc}"


def install(bin_dir: Optional[str] = None, remove: bool = False, out=sys.stdout) -> int:
    folder = Path(bin_dir).expanduser() if bin_dir else default_bin()
    target = folder / NAME
    if remove:
        if not target.exists():
            print(f"goa install: nothing to remove at {target}", file=out)
            return 0
        if not ours(target):
            print(f"goa install: {target} was not written by goa install; left as is", file=sys.stderr)
            return 1
        target.unlink()
        _log.info("removed launcher %s", target)
        print(f"removed {target}", file=out)
        return 0
    if target.exists() and not ours(target):
        print(f"goa install: {target} already exists and was not written by goa install; left as is. "
              f"Pick another folder with --bin DIR.", file=sys.stderr)
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{NAME}.tmp{os.getpid()}")
    tmp.write_bytes(launcher(sys.executable, ROOT).encode("utf-8"))
    os.chmod(tmp, 0o755)
    os.replace(tmp, target)
    _log.info("wrote launcher %s -> %s with %s", target, ROOT, sys.executable)
    print(f"installed {target}  (runs {ROOT} with {sys.executable})", file=out)
    if on_path(folder):
        print("Try it: goa --version", file=out)
    else:
        print(f"{folder} is not on PATH. Add it with:\n  {path_hint(folder)}", file=out)
    return 0
