"""Cross-process conversation lock: one writer at a time on a `.goa` repository.

Two `goa ask` runs, a `goa serve` and a `goa ask`, or two terminals may open the same conversation. Every
section that writes it (opening a request, committing a step, moving refs, merging) runs under one lock file,
`<repo>/goa.lock`, taken with `fcntl.flock` on POSIX and `msvcrt.locking` on Windows. The operating system
drops the lock when the process dies, so a crash never leaves the conversation locked.

`ConversationLock` is what `Agent.lock` is: the thread lock the agent always had, plus this file lock the first
time a thread of the process takes it. When the lock comes back after another process wrote (the refs differ
from what this process saw when it let go), `on_change` runs first, so the agent rebuilds its view from git
before it reads or writes anything.

A process that cannot get the lock within GOA_LOCK_TIMEOUT seconds (default 30) raises `ConversationBusy`,
which names the process holding it; it never waits forever.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

from . import log

_log = log.get("lock")

LOCK_FILE = "goa.lock"
DEFAULT_TIMEOUT = 30.0
_POLL = 0.01          # seconds between tries while another process holds the lock
_YIELD = 0.03         # a holder that lets go while another process waits pauses this long before taking it again
_WIN_OFFSET = 1 << 20  # Windows locks a byte past the holder note, so the note stays readable to waiters


class ConversationBusy(RuntimeError):
    """Another process kept the conversation locked longer than GOA_LOCK_TIMEOUT."""


def timeout() -> float:
    raw = os.environ.get("GOA_LOCK_TIMEOUT", "").strip()
    try:
        value = float(raw) if raw else DEFAULT_TIMEOUT
    except ValueError:
        _log.warning("GOA_LOCK_TIMEOUT=%r is not a number; using %.0fs", raw, DEFAULT_TIMEOUT)
        return DEFAULT_TIMEOUT
    return value if value >= 0 and value == value else DEFAULT_TIMEOUT


if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _WIN_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, _WIN_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except (BlockingIOError, PermissionError):
            return False
        except OSError as e:  # a file system without flock: say so once and go on unlocked rather than stop
            _log.warning("file lock unavailable (%s); concurrent writers are not serialized", e)
            return True

    def _unlock(fd: int) -> None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


class ProcessLock:
    """The file lock, counted across the threads of this process: the first holder takes it from the OS, the
    last one gives it back."""

    def __init__(self, folder: str):
        self.folder = os.path.abspath(folder)
        self.path = os.path.join(self.folder, LOCK_FILE)
        self._mutex = threading.Lock()
        self._count = 0
        self._fd = -1
        self._since = 0.0
        self.generation = 0  # bumped by every holder that wrote; another value on taking it means someone else did
        self._note = ""

    @property
    def held(self) -> bool:
        return self._count > 0

    def _wait_mark(self) -> str:
        return f"{self.path}.wait-{os.getpid()}"

    def _others_waiting(self) -> bool:
        prefix = LOCK_FILE + ".wait-"
        try:
            names = os.listdir(self.folder)
        except OSError:
            return False
        for name in names:
            if name.startswith(prefix):
                pid = name[len(prefix):]
                if pid.isdigit() and int(pid) != os.getpid():
                    if _alive(int(pid)):
                        return True
                    try:  # a waiter that died: its mark goes
                        os.unlink(os.path.join(self.folder, name))
                    except OSError:
                        pass
        return False

    def holder(self) -> str:
        try:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                return f.read(400).strip().splitlines()[0] if f else ""
        except (OSError, IndexError):
            return ""

    def acquire(self) -> bool:
        """Take the lock; True when this call took it from the OS (no thread of this process held it)."""
        with self._mutex:
            if self._count:
                self._count += 1
                return False
            try:
                fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
            except FileNotFoundError:  # a conversation folder not made yet
                os.makedirs(self.folder, exist_ok=True)
                fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                self._take(fd)
            except BaseException:
                os.close(fd)
                raise
            self._fd, self._count, self._since = fd, 1, time.time()
            self.generation = self._read_generation(fd)
            self._note = f"pid {os.getpid()} ({_command()}) since {time.strftime('%H:%M:%S')}"
            self._write(fd)
            return True

    @staticmethod
    def _read_generation(fd: int) -> int:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            text = os.read(fd, 1024).decode("utf-8", "replace")
        except OSError:
            return 0
        for line in text.splitlines():
            if line.startswith("generation "):
                value = line[len("generation "):].strip()
                return int(value) if value.isdigit() else 0
        return 0

    def _write(self, fd: int) -> None:
        """The holder note (what a waiter names when it gives up) and the write generation."""
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            os.ftruncate(fd, 0)
            os.write(fd, f"{self._note}\ngeneration {self.generation}\n".encode("utf-8"))
        except OSError:
            pass

    def bump(self) -> int:
        """Say that this holder wrote the conversation: the next process to take the lock sees a new generation."""
        if self._fd >= 0:
            self.generation += 1
            self._write(self._fd)
        return self.generation

    def _take(self, fd: int) -> None:
        if _try_lock(fd):
            return
        limit = timeout()
        start = time.monotonic()
        mark = self._wait_mark()
        _log.info("conversation %s is locked by %s; waiting up to %.0fs", self.folder, self.holder() or "another process",
                  limit)
        try:
            with open(mark, "w"):
                pass
        except OSError:
            mark = ""
        try:
            while True:
                if _try_lock(fd):
                    _log.info("conversation lock on %s taken after %.2fs", self.folder, time.monotonic() - start)
                    return
                if time.monotonic() - start >= limit:
                    who = self.holder() or "another process"
                    _log.warning("conversation lock on %s still held by %s after %.0fs; giving up", self.folder, who,
                               limit)
                    raise ConversationBusy(f"conversation {self.folder} is busy: locked by {who}; waited {limit:.0f}s "
                                           f"(set GOA_LOCK_TIMEOUT to wait longer)")
                time.sleep(_POLL)
        finally:
            if mark:
                try:
                    os.unlink(mark)
                except OSError:
                    pass

    def release(self, before_unlock: Optional[Callable[[], None]] = None) -> None:
        yield_turn = False
        with self._mutex:
            if self._count <= 0:
                return
            self._count -= 1
            if self._count:
                return
            try:
                if before_unlock is not None:
                    before_unlock()
            finally:
                fd, self._fd = self._fd, -1
                held = time.time() - self._since
                _unlock(fd)
                os.close(fd)
                yield_turn = self._others_waiting()
                _log.debug("conversation lock on %s released after %.3fs", self.folder, held)
        if yield_turn:  # let a waiting process in before this one takes the lock again
            time.sleep(_YIELD)


class ConversationLock:
    """`Agent.lock`: a reentrant thread lock that also holds the conversation's file lock.

    `written()` is a counter of this process's writes to the conversation. A holder that wrote bumps the lock file's
    generation when it lets go; a process that takes the lock and finds a generation it did not leave runs
    `on_change()` first, before the caller reads or writes anything."""

    def __init__(self, folder: str, written: Callable[[], int], on_change: Callable[[], None],
                 on_hold: Optional[Callable[[bool, bool], None]] = None):
        # told when this process takes (True) or lets go (False) of the lock, and whether no other process wrote
        # since it last let go
        self._on_hold = on_hold or (lambda held, unchanged: None)
        self._rlock = threading.RLock()
        self.file = ProcessLock(folder)
        self._written = written
        self._on_change = on_change
        self._seen: Optional[int] = None  # the generation this process left the lock at
        self._writes = 0  # what written() said when the lock was taken

    def _take_file(self) -> None:
        if self.file.acquire():
            try:
                self._writes = self._written()
                unchanged = self._seen is not None and self.file.generation == self._seen
                self._on_hold(True, unchanged)
                if self._seen is not None and not unchanged:
                    _log.info("conversation %s changed in another process (generation %d -> %d); reloading",
                              self.file.folder, self._seen, self.file.generation)
                    self._on_change()
            except BaseException:
                self._give_file()
                raise

    def _give_file(self) -> None:
        self.file.release(before_unlock=self._remember)

    def _remember(self) -> None:
        self._on_hold(False, True)
        if self._written() != self._writes:
            self.file.bump()
        self._seen = self.file.generation

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not self._rlock.acquire(blocking, timeout):
            return False
        try:
            self._take_file()
        except BaseException:
            self._rlock.release()
            raise
        return True

    def release(self) -> None:
        try:
            self._give_file()
        finally:
            self._rlock.release()

    __enter__ = acquire

    def __exit__(self, *exc) -> None:
        self.release()

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Keep the file lock (not the thread lock) for a whole block: a tick's model calls run without the
        thread lock so a message can come in, yet no other process writes between its read and its commit."""
        with self._rlock:
            self._take_file()
        try:
            yield
        finally:
            self._give_file()


def _command() -> str:
    argv = [a for a in sys.argv[1:3] if a and not a.startswith("-")]
    return "goa " + " ".join(argv[:1]) if argv else "goa"
