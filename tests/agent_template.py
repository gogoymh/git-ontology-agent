"""Template conversation repositories for the git-heavy scenario tests.

Most scenario tests open an agent, submit the same first request ("Plan my Busan business trip next week") and
then check one follow-up. Building that start costs dozens of git processes, repeated for every subTest. Here it is
built once per (language, first messages) in a test process and copied into each test's folder; the agent opened
on the copy restores the open request from its `req/*` branch, as it would after a restart (tests/test_resume.py).
"""
import atexit
import shutil
import tempfile

from goa.agent import Agent
from goa import log

_log = log.get("goa.tests.template")
_TEMPLATES = {}  # (lang, first messages) -> folder holding the repository after them
_ROOT = []  # one temporary folder per process holding every template, removed at exit


def _root():
    if not _ROOT:
        _ROOT.append(tempfile.mkdtemp(prefix="goa-template-"))
        atexit.register(shutil.rmtree, _ROOT[0], True)
    return _ROOT[0]


def template(lang, first):
    """The folder of a repository where `first` was submitted to a fresh agent in `lang`; built on first use."""
    key = (lang, tuple(first))
    path = _TEMPLATES.get(key)
    if path is None:
        path = tempfile.mkdtemp(prefix="t-", dir=_root())
        agent = Agent(path, lang=lang)
        for text in first:
            agent.submit(text)
        _TEMPLATES[key] = path
        _log.debug("built template lang=%s messages=%d at %s", lang, len(first), path)
    return path


def fresh_agent(path, lang="en", *first):
    """An agent in `path` (replaced) that has already been sent `first`, copied from its template."""
    shutil.rmtree(path, ignore_errors=True)
    shutil.copytree(template(lang, first), path, symlinks=True)
    return Agent(path, lang=lang)
