"""Harbor installed-agent adapter that runs GOA on Terminal-Bench 2.0 tasks.

    harbor run -d terminal-bench@2.0 -a goa_agent:GoaAgent -i <task> ...   (PYTHONPATH=benchmarks/terminal_bench)

Setup copies this checkout's `goa/` package into the task container (GOA needs only Python 3.9+ and git),
runs `python3 -m goa install`, and installs the Claude Code or Codex CLI when GOA's provider is a sign-in.
Each task's instruction goes to one non-interactive `goa ask --json` run that ends on a `done` event.

Only GOA's own provider settings reach the container (goa.env.ALLOWED_KEYS, GOA_<PROVIDER>_MODEL/_EFFORT,
the default `goa auth --use` saved), passed as exec environment and never on a command line or in a log.
Harbor (Python 3.12+) is imported under try, so this module and its command builders load without it:
tests/test_tbench_adapter.py checks them offline. Also a small CLI for scripts/tbench_run.sh:

    python3 goa_agent.py --model-label     # the GOA model spec the run uses (no key values)
    python3 goa_agent.py --env-names       # names of the variables forwarded to the container
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Mapping, Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent           # the git-ontology-agent checkout
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from goa import env as goa_env, log  # noqa: E402  (stdlib only; the same allowlist GOA's .env loader uses)

_log = log.get("tbench")

try:  # Harbor is a benchmark tool, never a GOA dependency
    from harbor.agents.installed.base import BaseInstalledAgent, PackageSpec, with_prompt_template
    HARBOR = True
except ImportError:  # pragma: no cover - depends on the host
    BaseInstalledAgent, PackageSpec, HARBOR = object, None, False

    def with_prompt_template(fn):
        return fn

AGENT_DIR = "/installed-agent/goa"           # GOA source inside the container
CONV_REPO = "/tmp/goa-tbench/.goa"           # GOA's conversation repo, outside the task's folder
LOG_DIR = "/logs/agent"                      # Harbor syncs this folder back to the trial directory
EVENTS_FILE = "goa.jsonl"
STDERR_FILE = "goa.log"
SIGN_IN_CLIS = {
    "claude-code": "command -v claude >/dev/null 2>&1 || "
                   "{ curl -fsSL https://claude.ai/install.sh | bash && ln -sf \"$HOME/.local/bin/claude\" /usr/local/bin/claude; }",
    "codex": "command -v codex >/dev/null 2>&1 || npm install -g @openai/codex",
}
# A sign-in CLI in a container cannot reach the host's keychain: it signs in with a token instead.
SIGN_IN_ENV = {"claude-code": ("CLAUDE_CODE_OAUTH_TOKEN",), "codex": ("CODEX_API_KEY",)}
# Fixed for every run: the container is the task's sandbox, so GOA may write and run checks there.
RUN_ENV = {"GOA_WRITE": "1", "GOA_ALLOW_CHECKS": "1", "GOA_LOG": "info", "NO_COLOR": "1",
           "GIT_TERMINAL_PROMPT": "0"}
_PER_PROVIDER = re.compile(r"^GOA_[A-Z0-9_]+_(MODEL|EFFORT)$")
_SPEC = re.compile(r"^[A-Za-z0-9_.:/@+-]*$")


def saved_settings(environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """GOA_LLM / GOA_DECISION saved by `goa auth --use` (GOA_CONFIG or $XDG_CONFIG_HOME/goa/env)."""
    environ = os.environ if environ is None else environ
    path = environ.get("GOA_CONFIG") or os.path.join(
        environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"), "goa", "env")
    saved = goa_env.parse(path)
    return {k: saved[k] for k in ("GOA_LLM", "GOA_DECISION") if saved.get(k)}


def provider_of(environ: Optional[Mapping[str, str]] = None) -> str:
    """The provider part of the GOA_LLM spec the run uses ('' when GOA picks one itself)."""
    environ = os.environ if environ is None else environ
    llm = environ.get("GOA_LLM") or saved_settings(environ).get("GOA_LLM", "")
    return llm.split(":", 1)[0].strip().lower()


def forwarded_env(environ: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Provider settings to pass to the container: GOA's allowlist, per-provider model/effort overrides,
    the saved default, and the sign-in token of a sign-in provider. Nothing else of the host leaks in."""
    environ = os.environ if environ is None else environ
    out = {k: v for k, v in saved_settings(environ).items()}
    for k, v in environ.items():
        if v and (k in goa_env.ALLOWED_KEYS or _PER_PROVIDER.match(k)):
            out[k] = v
    for k in SIGN_IN_ENV.get(provider_of(environ), ()):
        if environ.get(k):
            out[k] = environ[k]
    return out


def model_label(environ: Optional[Mapping[str, str]] = None, default: str = "auto") -> str:
    """The model the run uses, as GOA spells it (e.g. `claude-code`, `anthropic:claude-sonnet-5-5`).
    Built from setting names only; a value that is not a plain spec is never echoed."""
    environ = os.environ if environ is None else environ
    llm = (environ.get("GOA_LLM") or saved_settings(environ).get("GOA_LLM", "")).strip()
    if not llm or llm == "auto":
        return default
    provider = llm.split(":", 1)[0].lower()
    if ":" not in llm:
        model = environ.get(f"GOA_{provider.upper().replace('-', '_')}_MODEL") or environ.get("GOA_MODEL") or ""
        if model:
            llm = f"{llm}:{model}"
    return llm if _SPEC.match(llm) else provider


def goa_command(instruction: str, repo: str = CONV_REPO, log_dir: str = LOG_DIR) -> str:
    """The shell line that hands one task instruction to GOA. The instruction is one shlex-quoted
    argument after `--`, so quotes, `$`, backticks, newlines or a leading dash stay literal text."""
    events, err = shlex.quote(f"{log_dir}/{EVENTS_FILE}"), shlex.quote(f"{log_dir}/{STDERR_FILE}")
    return (f"mkdir -p {shlex.quote(log_dir)} {shlex.quote(os.path.dirname(repo))} && "
            'GOA_WORKSPACE="$(pwd)" '
            f"goa ask --json --repo {shlex.quote(repo)} -- {shlex.quote(instruction)} "
            f"2>{err} | tee {events}")


def install_command(agent_dir: str = AGENT_DIR) -> str:
    """Put `goa` on PATH from the uploaded source; fail early on a Python older than 3.9."""
    d = shlex.quote(agent_dir)
    return (f"python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' "
            f"|| {{ echo 'goa: Python 3.9+ is required in the task container' >&2; exit 1; }}; "
            f"cd {d} && python3 -m goa install --bin /usr/local/bin && goa --version")


def sign_in_install_command(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Shell line installing the CLI a sign-in provider runs (None for API-key providers)."""
    return SIGN_IN_CLIS.get(provider_of(environ))


def goa_commit(root: Path = ROOT) -> str:
    """HEAD sha of the GOA checkout ('unknown' outside git)."""
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                             timeout=10)
        return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _package_copy() -> str:
    """A temporary copy of goa/ without caches, for upload. The caller removes the folder."""
    tmp = tempfile.mkdtemp(prefix="goa-tbench-")
    shutil.copytree(ROOT / "goa", os.path.join(tmp, "goa"), ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return tmp


class GoaAgent(BaseInstalledAgent):
    """Harbor installed agent: Git Ontology Agent, one `goa ask --json` run per task."""

    if HARBOR:
        SYSTEM_PACKAGES = {
            **BaseInstalledAgent.SYSTEM_PACKAGES,
            "python3": PackageSpec(commands=("python3",), packages={
                "apt-get": ("python3",), "dnf": ("python3",), "yum": ("python3",), "apk": ("python3",)}),
            "npm": PackageSpec(commands=("npm",), packages={
                "apt-get": ("nodejs", "npm"), "dnf": ("nodejs", "npm"), "yum": ("nodejs", "npm"),
                "apk": ("nodejs", "npm")}),
        }

    @staticmethod
    def name() -> str:
        return "goa"

    def version(self) -> Optional[str]:
        return getattr(self, "_version", None) or goa_commit()[:12]

    async def install(self, environment) -> None:
        deps = ("python3", "git", "bash", "curl", "ca_certificates")
        if provider_of() == "codex":
            deps += ("npm",)
        await self.ensure_system_dependencies(environment, deps)
        src = _package_copy()
        try:
            _log.info("goa tbench: uploading goa/ (%s) to %s", goa_commit()[:12], AGENT_DIR)
            await self.exec_as_root(environment, command=f"mkdir -p {shlex.quote(AGENT_DIR)}")
            await environment.upload_dir(src, AGENT_DIR)
        finally:
            shutil.rmtree(src, ignore_errors=True)
        await self.exec_as_root(environment, command=install_command())
        cli = sign_in_install_command()
        if cli:
            _log.info("goa tbench: installing the %s CLI for the sign-in provider", provider_of())
            await self.exec_as_root(environment, command=cli)

    @with_prompt_template
    async def run(self, instruction: str, environment, context) -> None:
        env = {**forwarded_env(), **RUN_ENV}
        _log.info("goa tbench: run with model %s, forwarding %s", model_label(), sorted(forwarded_env()))
        await self.exec_as_agent(environment, command=goa_command(instruction), env=env)


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--model-label"]:
        print(model_label())
        return 0
    if args == ["--env-names"]:
        print("\n".join(sorted(forwarded_env())))
        return 0
    print("usage: goa_agent.py --model-label | --env-names", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
