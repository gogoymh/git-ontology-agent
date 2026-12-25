"""What of an agent's answers a screen shows.

Every step of the work is committed and stays in `goa log`. On a screen, the report of a step that took no time only makes the
result harder to find, so it is held: the next answer to the same request takes its place, and when nothing more comes for a
second (a model or a tool is at work) it is shown after all. A step that itself took a second or more is always shown.
A correction is said in one short line there. `verbose` shows every answer as it was written."""
from __future__ import annotations

import os
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, List, Optional

from . import log

if TYPE_CHECKING:
    from .agent import Answer

_log = log.get("screen")

QUICK = 1.0      # seconds: a step under this is not worth a line of its own


def wanted(verbose: bool = False) -> bool:
    """Whether every step is to be shown: `--verbose`, or GOA_VERBOSE for what starts `goa serve` itself."""
    return verbose or os.environ.get("GOA_VERBOSE", "").strip().lower() in ("1", "true", "yes", "on")


def short(a: "Answer") -> "Answer":
    return replace(a, text=a.brief) if a.brief else a


def spoken(answers: Iterable["Answer"], verbose: bool = False) -> List["Answer"]:
    """`answers` of work that is over, without the quick steps; all of them when nothing else is there."""
    rows = list(answers)
    if verbose:
        return rows
    return [short(a) for a in rows if not a.quick] or rows


class Screen:
    """An `on_answer` that passes on to `show` what a screen shows. Thread-safe; `close` drops what is still held."""

    def __init__(self, show: Callable[["Answer"], Any], verbose: bool = False, wait: float = QUICK):
        self.show, self.verbose, self.wait = show, wanted(verbose), wait
        self.lock = threading.RLock()
        self.held: List["Answer"] = []
        self.timer: Optional[threading.Timer] = None

    def __call__(self, a: "Answer") -> None:
        with self.lock:
            if self.verbose:
                self.show(a)
                return
            self._stop()
            if a.quick:
                self.held.append(a)
            else:
                about = {r.strip() for r in a.request.split(",")}
                self.held = [h for h in self.held if h.request not in about]
                self.show(short(a))
            if self.held:
                self.timer = threading.Timer(self.wait, self._late)
                self.timer.daemon = True
                self.timer.start()

    def _stop(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def _late(self) -> None:
        with self.lock:
            if self.timer is None or threading.current_thread() is not self.timer:
                return  # another answer came while this one was about to fire
            held, self.held, self.timer = self.held, [], None
            _log.debug("work goes on: %d held step(s) shown", len(held))
            for a in held[-1:]:  # the newest says where the work is
                self.show(a)

    def close(self) -> None:
        with self.lock:
            self._stop()
            self.held = []


__all__ = ["QUICK", "Screen", "short", "spoken", "wanted"]
