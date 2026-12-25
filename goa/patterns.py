"""Regular expressions compiled when they are first used.

Every `goa` command imports the readers of a conversation, and most commands read only a few kinds of message: compiling
all their patterns on import cost each process about 30 ms of CPU."""
from __future__ import annotations

import re
from typing import Any


class Lazy:
    """Stands for `re.compile(pattern, flags)`; the first use of a method compiles it."""

    def __init__(self, pattern: str, flags: int = 0):
        self.pattern, self._flags = pattern, flags

    def __getattr__(self, name: str) -> Any:  # only for what is not set yet: afterwards the bound method is found directly
        if name.startswith("__"):
            raise AttributeError(name)
        got = getattr(re.compile(self.pattern, self._flags), name)
        setattr(self, name, got)
        return got


def lazy(pattern: str, flags: int = 0) -> Any:
    return Lazy(pattern, flags)


__all__ = ["Lazy", "lazy"]


class later:
    """A module of goa that is loaded when something of it is used first: what only work with a model needs costs an
    offline start nothing."""

    def __init__(self, name: str):
        self._name = name

    def __getattr__(self, attr: str) -> Any:
        import importlib

        module = importlib.import_module("goa." + self._name)
        self.__dict__.update({k: v for k, v in vars(module).items() if not k.startswith("__")})
        return getattr(module, attr)
