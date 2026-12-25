#!/usr/bin/env python3
"""Lifecycle hook keeping agents aligned with GOA's original concept (Git Ontology Agent.html & CLAUDE.md).

Modes:
  claude-start   Claude Code SessionStart hook (plain text reminder on stdout)
  claude-stop    Claude Code Stop hook (blocks once with exit 2 + stderr review when work changed)
  agy-start      Antigravity SessionStart hook (JSON injectSteps systemMessage on stdout)
  agy-stop       Antigravity Stop hook (JSON decision:"continue" once when work changed)
  verify         Deterministic check that concept files, hook configs and stdlib-only rules hold
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SPEC_FILE = "Git Ontology Agent.html"
RULES_FILE = "CLAUDE.md"
AGENTS_FILE = "AGENTS.md"

SPEC_MARKERS = (
    "Git records",
    "The ontology tracks",
    "state.yaml",
    "depends_on",
    "k1",
    "k2",
    "k3",
    "k4",
    "k5",
    "Scope",
)

START_REMINDER = (
    "[GOA Concept Guard] Read CLAUDE.md before changing code, filing issues or writing docs. "
    "Original spec: `Git Ontology Agent.html` (Git = who/when/what on req/<n>, cancelled/req/<n>, answers & main; "
    "Ontology = typed claims in state.yaml with from/depends_on/status, partial invalidation & 3-way type merge; "
    "Decision = neutral choice k1..k5 + noul; LLM = status-accurate interim & provenance final replies). "
    "Out of scope unless explicitly requested: cross-session memory, multi-agent coordination, external DB/file connectors, "
    "and any runtime Python dependency in pyproject.toml."
)


def read_stdin_json() -> Dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
    )


def resolve_repo(payload: Dict[str, Any]) -> Path:
    override = os.environ.get("GOA_CONCEPT_HOOK_DIR")
    if override:
        return Path(override).resolve()
    candidates: List[Path] = []
    claude_dir = os.environ.get("CLAUDE_PROJECT_DIR")
    if claude_dir:
        # a session opened in a repository that holds GOA as a submodule (Preconquer) names that repository here;
        # it is GOA's only when the concept spec is there, else the hook's cwd or this script's own repository is
        if (Path(claude_dir) / SPEC_FILE).exists():
            return Path(claude_dir).resolve()
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        candidates.append(Path(cwd))
    workspaces = payload.get("workspacePaths")
    if isinstance(workspaces, list):
        for w in workspaces:
            if isinstance(w, str) and w:
                candidates.append(Path(w))
    candidates.append(Path(__file__).resolve().parent.parent)
    for candidate in candidates:
        res = git(candidate, "rev-parse", "--show-toplevel")
        if res.returncode == 0 and res.stdout.strip():
            return Path(res.stdout.strip()).resolve()
        if (candidate / RULES_FILE).exists() or (candidate / SPEC_FILE).exists():
            return candidate.resolve()
    return Path(__file__).resolve().parent.parent


def log(repo: Path, message: str) -> None:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{stamp} {os.getpid()} concept-hook: {message}\n"
    log_dir = repo / ".claude" / "logs"
    log_file = log_dir / "concept-check.log"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(line)
        lines = log_file.read_text(encoding="utf-8").splitlines(keepends=True)
        if len(lines) > 200:
            tmp = log_file.with_suffix(".log.tmp")
            tmp.write_text("".join(lines[-100:]), encoding="utf-8")
            tmp.replace(log_file)
    except OSError:
        pass
    if not os.environ.get("GOA_CONCEPT_HOOK_DIR"):
        try:
            p_logs = Path(os.environ.get("PRECONQUER_HOME") or Path.home() / ".preconquer") / "logs"
            p_logs.mkdir(parents=True, exist_ok=True)
            with open(p_logs / "preconquer.log", "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


def git_dir(repo: Path) -> Optional[Path]:
    res = git(repo, "rev-parse", "--path-format=absolute", "--git-dir")
    if res.returncode != 0 or not res.stdout.strip():
        res = git(repo, "rev-parse", "--git-dir")
        if res.returncode != 0 or not res.stdout.strip():
            return None
        p = Path(res.stdout.strip())
        return p if p.is_absolute() else (repo / p).resolve()
    return Path(res.stdout.strip()).resolve()


def head_sha(repo: Path) -> Optional[str]:
    res = git(repo, "rev-parse", "--verify", "HEAD")
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


def dirty_lines(repo: Path) -> List[str]:
    res = git(repo, "status", "--porcelain", "--untracked-files=normal")
    if res.returncode != 0:
        return []
    out: List[str] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        path_part = line[3:].strip()
        if path_part.startswith(".claude/logs/") or path_part == ".claude/logs":
            continue
        out.append(line)
    return out


def record_session_base(repo: Path) -> None:
    gdir = git_dir(repo)
    sha = head_sha(repo)
    if not gdir or not sha:
        return
    base_file = gdir / "goa-concept-check.base"
    try:
        base_file.write_text(sha + "\n", encoding="utf-8")
    except OSError:
        pass


def session_base(repo: Path) -> Optional[str]:
    gdir = git_dir(repo)
    if gdir:
        base_file = gdir / "goa-concept-check.base"
        if base_file.exists():
            val = base_file.read_text(encoding="utf-8").strip()
            if val:
                return val
    sha = head_sha(repo)
    if not sha:
        return None
    work = os.environ.get("PRECONQUER_WORK_BRANCH") or git(repo, "config", "--get", "preconquer.workBranch").stdout.strip()
    for ref in (
        *((f"refs/heads/{work}", f"refs/remotes/origin/{work}") if work else ()),
        "refs/heads/main",
        "refs/remotes/origin/main",
    ):
        ver = git(repo, "rev-parse", "--verify", ref)
        if ver.returncode != 0:
            continue
        mb = git(repo, "merge-base", sha, ver.stdout.strip())
        if mb.returncode == 0 and mb.stdout.strip():
            return mb.stdout.strip()
    return sha


def snapshot_state(repo: Path) -> Tuple[bool, str, List[str]]:
    """Returns (changed_in_session, fingerprint, changed_paths)."""
    gdir = git_dir(repo)
    if not gdir:
        return False, "no-git", []
    dirty = dirty_lines(repo)
    sha = head_sha(repo) or "no-head"
    base = session_base(repo)
    committed = bool(base and sha != "no-head" and sha != base)
    changed = bool(dirty) or committed

    paths = set()
    for line in dirty:
        paths.add(line[3:].strip().strip('"'))
    if committed and base:
        diff_names = git(repo, "diff", "--name-only", f"{base}..{sha}")
        if diff_names.returncode == 0:
            for p in diff_names.stdout.splitlines():
                if p.strip():
                    paths.add(p.strip())

    untracked_hashes: List[str] = []
    for line in dirty:
        if line.startswith("?? "):
            rel = line[3:].strip().strip('"')
            target = repo / rel
            try:
                if target.is_file():
                    data = target.read_bytes()[:262144]
                    untracked_hashes.append(f"{rel}:{target.stat().st_size}:{hashlib.sha256(data).hexdigest()[:16]}")
            except OSError:
                pass

    wt_diff = git(repo, "diff", "HEAD").stdout if sha != "no-head" else ""
    digest = hashlib.sha256(
        ("\n".join(dirty) + "\n---\n" + "\n".join(untracked_hashes) + "\n---\n" + wt_diff).encode("utf-8", errors="replace")
    ).hexdigest()[:16]
    return changed, f"{sha}:{digest}", sorted(paths)


def check_pyproject_dependencies(pyproject: Path) -> Optional[str]:
    if not pyproject.exists():
        return "pyproject.toml is missing"
    text = pyproject.read_text(encoding="utf-8")
    m = re.search(r"(?m)^\s*dependencies\s*=\s*\[([^\]]*)\]", text)
    if not m:
        return "pyproject.toml must declare `dependencies = []` (zero runtime dependencies)"
    inner = re.sub(r"#.*", "", m.group(1)).strip()
    if inner:
        return f"pyproject.toml adds runtime dependencies ({inner}); GOA core must stay stdlib-only"
    return None


def check_hard_violations(repo: Path, changed_paths: Optional[List[str]] = None) -> List[str]:
    problems: List[str] = []
    spec = repo / SPEC_FILE
    if not spec.exists():
        problems.append(f"`{SPEC_FILE}` is missing; never delete the canonical concept spec")
    else:
        spec_text = spec.read_text(encoding="utf-8")
        missing = [m for m in SPEC_MARKERS if m not in spec_text]
        if missing:
            problems.append(f"`{SPEC_FILE}` lost core concept sections/markers: {', '.join(missing)}")

    for doc in (RULES_FILE, AGENTS_FILE):
        p = repo / doc
        if not p.exists():
            problems.append(f"`{doc}` is missing")
        elif SPEC_FILE not in p.read_text(encoding="utf-8"):
            problems.append(f"`{doc}` no longer references `{SPEC_FILE}`")

    dep_err = check_pyproject_dependencies(repo / "pyproject.toml")
    if dep_err:
        problems.append(dep_err)

    if changed_paths and os.environ.get("GOA_ALLOW_CONCEPT_EDIT") != "1":
        if SPEC_FILE in changed_paths:
            problems.append(
                f"`{SPEC_FILE}` was modified (`git checkout -- \"{SPEC_FILE}\"` unless the user explicitly asked to edit the spec)"
            )
    return problems


def verify_wiring(repo: Path) -> List[str]:
    problems = check_hard_violations(repo)
    claude_cfg = repo / ".claude" / "settings.json"
    if not claude_cfg.exists():
        problems.append("`.claude/settings.json` is missing")
    else:
        try:
            data = json.loads(claude_cfg.read_text(encoding="utf-8"))
            hooks = data.get("hooks", {})
            for event, token in (("SessionStart", "claude-start"), ("Stop", "claude-stop")):
                raw = json.dumps(hooks.get(event, []))
                if "concept_hook.py" not in raw or token not in raw:
                    problems.append(f"`.claude/settings.json` missing `{token}` in `{event}`")
        except ValueError as e:
            problems.append(f"`.claude/settings.json` invalid JSON: {e}")

    agy_cfg = repo / ".agents" / "hooks.json"
    if not agy_cfg.exists():
        problems.append("`.agents/hooks.json` is missing")
    else:
        try:
            data = json.loads(agy_cfg.read_text(encoding="utf-8"))
            guard = data.get("goa-concept-guard", {})
            if guard.get("enabled") is False:
                problems.append("`.agents/hooks.json` has `goa-concept-guard` disabled")
            for event, token in (("SessionStart", "agy-start"), ("Stop", "agy-stop")):
                raw = json.dumps(guard.get(event, []))
                if "concept_hook.py" not in raw or token not in raw:
                    problems.append(f"`.agents/hooks.json` missing `{token}` in `{event}`")
        except ValueError as e:
            problems.append(f"`.agents/hooks.json` invalid JSON: {e}")
    return problems


def build_review_message(repo: Path, violations: List[str], changed_paths: List[str]) -> str:
    rules_path = repo / RULES_FILE
    rules_text = rules_path.read_text(encoding="utf-8") if rules_path.exists() else START_REMINDER
    parts: List[str] = []
    if violations:
        parts.append("CONCEPT GUARD VIOLATION(S) DETECTED — fix these before ending:")
        for v in violations:
            parts.append(f"- {v}")
        parts.append("")
    if changed_paths:
        preview = ", ".join(changed_paths[:12])
        more = f" (+{len(changed_paths) - 12} more)" if len(changed_paths) > 12 else ""
        parts.append(f"Changed files in this session: {preview}{more}")
    parts.append(
        "Before ending, verify this work against GOA's original concept (`CLAUDE.md` and `Git Ontology Agent.html`):"
    )
    parts.append(
        "1. Does it preserve Git branch/merge semantics (`main`, `req/<n>`, `cancelled/req/<n>`, `answers`) and ontology claim/dependency/merge/status rules?"
    )
    parts.append(
        "2. Does it stay strictly within single-agent Git-ontology scope (no cross-session memory, multi-agent coordination, external DB/file connectors, or runtime dependencies unless explicitly asked)?"
    )
    parts.append(
        "Fix anything that drifts from the concept or breaks a rule, then end. If everything holds, end concisely without repeating your full report."
    )
    parts.append("")
    parts.append(rules_text.rstrip())
    return "\n".join(parts)


def already_reviewed(repo: Path, fingerprint: str) -> bool:
    gdir = git_dir(repo)
    if not gdir:
        return False
    state_file = gdir / "goa-concept-check.reviewed"
    if not state_file.exists():
        return False
    return state_file.read_text(encoding="utf-8").strip() == fingerprint


def mark_reviewed(repo: Path, fingerprint: str) -> None:
    gdir = git_dir(repo)
    if not gdir:
        return
    try:
        (gdir / "goa-concept-check.reviewed").write_text(fingerprint + "\n", encoding="utf-8")
    except OSError:
        pass


def handle_claude_start(repo: Path) -> int:
    record_session_base(repo)
    log(repo, "claude-start: injected concept reminder")
    print(START_REMINDER)
    return 0


def handle_agy_start(repo: Path) -> int:
    record_session_base(repo)
    log(repo, "agy-start: injected concept reminder")
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": START_REMINDER}}]}))
    return 0


def evaluate_stop(repo: Path, loop_guard_active: bool) -> Tuple[bool, str]:
    """Returns (should_block, review_message)."""
    changed, fingerprint, changed_paths = snapshot_state(repo)
    violations = check_hard_violations(repo, changed_paths if changed else None)

    if violations and not loop_guard_active:
        log(repo, f"block: hard violation(s): {'; '.join(violations)}")
        return True, build_review_message(repo, violations, changed_paths)

    if loop_guard_active:
        log(repo, "allow: already reviewed this turn")
        if changed and not violations:
            mark_reviewed(repo, fingerprint)
        return False, ""

    if not changed:
        log(repo, "allow: working tree clean and no new session commits")
        return False, ""

    if not violations and already_reviewed(repo, fingerprint):
        log(repo, f"allow: snapshot {fingerprint[:12]} already reviewed")
        return False, ""

    if not violations:
        mark_reviewed(repo, fingerprint)
    log(repo, f"block: asked for concept review on {fingerprint[:12]} ({len(changed_paths)} file(s))")
    return True, build_review_message(repo, violations, changed_paths)


def handle_claude_stop(repo: Path, payload: Dict[str, Any]) -> int:
    active = bool(payload.get("stop_hook_active"))
    block, msg = evaluate_stop(repo, active)
    if not block:
        return 0
    sys.stderr.write(msg + "\n")
    return 2


def handle_agy_stop(repo: Path, payload: Dict[str, Any]) -> int:
    if payload.get("fullyIdle") is False:
        log(repo, "allow: background task still running (fullyIdle=false)")
        print(json.dumps({"decision": ""}))
        return 0
    reason = payload.get("terminationReason")
    if isinstance(reason, str) and reason and reason != "NO_TOOL_CALL":
        log(repo, f"allow: non-normal terminationReason={reason}")
        print(json.dumps({"decision": ""}))
        return 0
    active = bool(payload.get("continuationActive"))
    block, msg = evaluate_stop(repo, active)
    if not block:
        print(json.dumps({"decision": ""}))
        return 0
    print(json.dumps({"decision": "continue", "reason": msg}))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    mode = args[0] if args else "verify"
    if mode == "verify":
        repo = resolve_repo({})
        problems = verify_wiring(repo)
        if problems:
            for p in problems:
                sys.stderr.write(f"concept_hook verify: {p}\n")
            return 1
        print("ok concept_hook: CLAUDE.md, AGENTS.md, Git Ontology Agent.html, .claude and .agents hooks verified")
        return 0

    payload = read_stdin_json()
    repo = resolve_repo(payload)
    if mode == "claude-start":
        return handle_claude_start(repo)
    if mode == "claude-stop":
        return handle_claude_stop(repo, payload)
    if mode == "agy-start":
        return handle_agy_start(repo)
    if mode == "agy-stop":
        return handle_agy_stop(repo, payload)

    sys.stderr.write(f"concept_hook: unknown mode {mode!r}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
