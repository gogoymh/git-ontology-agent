"""Read-only, batched inspection of committed conversation states."""
import contextlib
import io
import math
import os
import re
import subprocess
import tempfile

from .gitstore import _env
from .ontology import STATE_FILE, State


def _batch(repo, option, names):
    data = b"".join(name.encode("utf-8") + b"\n" for name in names)
    proc = subprocess.run(["git", "-C", repo.path, "cat-file", option],
                          input=data, capture_output=True, env=_env())
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", "replace").strip() or "cat-file failed")
    return io.BytesIO(proc.stdout)


def _objects(repo, names, kind):
    names = list(dict.fromkeys(names))
    stream = _batch(repo, "--batch-check", names)
    objects = {}
    for name in names:
        header = stream.readline()
        if header in [name.encode() + suffix for suffix in (b" missing\n", b" ambiguous\n")]:
            continue
        match = re.fullmatch(rb"([0-9a-f]{40}|[0-9a-f]{64}) ([a-z]+) ([0-9]+)\n", header)
        if not match:
            raise ValueError("invalid Git object header")
        if match[2].decode() == kind:
            objects[name] = match[1].decode()
    if stream.read():
        raise ValueError("unexpected Git batch output")
    return objects


@contextlib.contextmanager
def _blob_stream(repo, blobs):
    # Only stdout is a pipe. File-backed requests and stderr let Git read and
    # report errors even while the caller is busy diagnosing a blob.
    with tempfile.TemporaryFile() as requests, tempfile.TemporaryFile() as errors:
        for oid in blobs:
            requests.write(oid.encode("ascii") + b"\n")
        requests.seek(0)
        with subprocess.Popen(["git", "-C", repo.path, "cat-file", "--batch"],
                              stdin=requests, stdout=subprocess.PIPE, stderr=errors,
                              env=_env()) as proc:
            protocol_error = None
            try:
                try:
                    yield proc.stdout
                except ValueError as exc:
                    # Git's exit status and stderr take precedence over framing
                    # errors, as with the buffered batch reader.
                    protocol_error = exc
                    while proc.stdout.read(64 * 1024):
                        pass
                status = proc.wait()
            except BaseException:
                proc.kill()
                raise
            if status:
                errors.seek(0)
                raise ValueError(errors.read().decode("utf-8", "replace").strip() or "cat-file failed")
            if protocol_error is not None:
                raise protocol_error


def _diagnose_blob(stream, oid, diagnose):
    header = stream.readline()
    match = re.fullmatch(oid.encode() + rb" blob ([0-9]+)\n", header)
    if not match:
        raise ValueError("missing or invalid Git blob header")
    size = int(match[1])
    data = stream.read(size)
    if len(data) != size or stream.read(1) != b"\n":
        raise ValueError("invalid Git blob length")
    try:
        return diagnose(State.from_yaml(data.decode("utf-8"), strict=True))
    except (ValueError, TypeError, RecursionError) as exc:
        return dict(ok=False, error=str(exc))


def _diagnostics(repo, blobs, diagnose):
    blobs = dict.fromkeys(blobs)
    with _blob_stream(repo, blobs) as stream:
        results = {oid: _diagnose_blob(stream, oid, diagnose) for oid in blobs}
        if stream.read(1):
            raise ValueError("unexpected Git blob data")
    return results


def _has_history_overrides(gitdir: str) -> bool:
    """True when shallow, grafts, or replace refs may alter commit parent history."""
    if "GIT_GRAFT_FILE" in os.environ or "GIT_REPLACE_REF_BASE" in os.environ:
        return True
    dirs = [gitdir]
    commondir_file = os.path.join(gitdir, "commondir")
    if os.path.isfile(commondir_file):
        try:
            with open(commondir_file, encoding="utf-8") as f:
                rel = f.read().strip()
            if rel:
                common = os.path.normpath(os.path.join(gitdir, rel))
                if common not in dirs:
                    dirs.append(common)
        except OSError:
            return True
    env_common = os.environ.get("GIT_COMMON_DIR", "").strip()
    if env_common and env_common not in dirs:
        dirs.append(env_common)

    for d in dirs:
        if os.path.exists(os.path.join(d, "shallow")) or os.path.exists(os.path.join(d, "info", "grafts")):
            return True
        replace_dir = os.path.join(d, "refs", "replace")
        if os.path.isdir(replace_dir):
            for _, _, files in os.walk(replace_dir):
                if files:
                    return True
        packed_refs = os.path.join(d, "packed-refs")
        if os.path.isfile(packed_refs):
            try:
                with open(packed_refs, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if not line or line[0] in ("#", "^"):
                            continue
                        _, _, refname = line.strip().partition(" ")
                        if refname.startswith("refs/replace/"):
                            return True
            except OSError:
                return True
    return False


def audit_snapshots(repo, refs, history, include_redundant=False):
    def diagnose(state):
        result = state.audit_dependencies(include_redundant=include_redundant)
        result["held"] = [claim.id for claim in state.held()]
        result["stale"] = state.stale_results()
        result["ok"] = result["ok"] and not result["stale"]
        return result

    empty = dict(missing=None, cycles=None, held=None, stale=None)
    if include_redundant:
        empty["redundant"] = None
    return _audit_snapshots(repo, refs, history, diagnose, empty)


def safety_snapshots(repo, refs, history=None, *, required_ids=(), min_confidence=0.7):
    from .safety import safety_audit_state

    def diagnose(state):
        return safety_audit_state(state, required_ids=required_ids, min_confidence=min_confidence)

    rows = _audit_snapshots(repo, refs, history, diagnose, {}, keep_history_ref=True)
    for row in rows:
        row["short"] = repo.short(row["sha"]) if row["sha"] else None
    return rows


def clean_ref(raw):
    """Validate and trim a ref input, rejecting blanks, option flags, and control characters."""
    if not isinstance(raw, str) or any(ch in raw for ch in "\r\n\0"):
        raise ValueError(f"invalid ref {raw!r}")
    cleaned = raw.strip()
    if not cleaned or cleaned.startswith("-"):
        raise ValueError(f"invalid ref {raw!r}")
    return cleaned


def safety_request(arguments):
    """Validate the safety audit options shared by serve and MCP."""
    if "refs" in arguments:
        if "ref" in arguments:
            raise ValueError("Pass either ref or refs.")
        raw_refs = arguments["refs"]
        if not isinstance(raw_refs, list) or not raw_refs:
            raise ValueError("refs must be a non-empty list of nonblank strings")
        refs = [clean_ref(ref) for ref in raw_refs]
    else:
        refs = [clean_ref(arguments.get("ref", "main"))]
    history = arguments.get("history")
    if "history" in arguments and (type(history) is not int or history < 1):
        raise ValueError("history must be a positive integer")
    confidence = arguments.get("min_confidence", 0.7)
    if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("min_confidence must be a number between 0.0 and 1.0")
    required = arguments.get("required_ids", [])
    if not isinstance(required, list) or any(not isinstance(r, str) or not r.strip() for r in required):
        raise ValueError("required_ids must be a list of nonblank strings")
    options = dict(min_confidence=float(confidence), required_ids=[r.strip() for r in required])
    return refs, history, options, "refs" in arguments or history is not None


def _audit_snapshots(repo, refs, history, diagnose, empty, *, keep_history_ref=False):
    rows = [dict(ref=ref, sha=None, ok=False, **empty) for ref in refs]
    try:
        valid = {ref for ref in refs if isinstance(ref, str) and ref and ref == ref.strip()
                 and not ref.startswith("-") and not any(c in ref for c in "\r\n\0")}
        # Preserve branch precedence over tags and other revision expressions.
        branches = {ref: f"refs/heads/{ref}^{{commit}}" for ref in valid}
        revisions = {ref: f"{ref}^{{commit}}" for ref in valid}
        commits = _objects(repo, [*branches.values(), *revisions.values()], "commit")
        for row in rows:
            ref = row["ref"]
            row["sha"] = commits.get(branches.get(ref)) or commits.get(revisions.get(ref))
            if not row["sha"]:
                row["error"] = "invalid or unknown ref"
        if history:
            expanded = []
            walks = {}
            unique_tips = {row["sha"] for row in rows if row["sha"]}
            gitdir = getattr(repo, "_gitdir", None)
            use_python_walk = (
                len(unique_tips) >= 2
                and bool(gitdir)
                and not _has_history_overrides(gitdir)
            )
            read_ctx = repo.reading() if use_python_walk else contextlib.nullcontext()
            with read_ctx:
                for row in rows:
                    tip = row["sha"]
                    if not tip:
                        expanded.append(row)
                        continue
                    try:
                        if tip not in walks:
                            walk = None
                            if use_python_walk:
                                try:
                                    py_walk = []
                                    cur = tip
                                    for _ in range(history):
                                        if cur in walks:
                                            py_walk.extend(walks[cur][:history - len(py_walk)])
                                            break
                                        parents = repo._commit_info(cur)[1]
                                        py_walk.append(cur)
                                        if not parents:
                                            break
                                        cur = parents[0]
                                    walk = py_walk
                                except (OSError, RuntimeError, ValueError):
                                    walk = None
                            if walk is None:
                                walk = repo.git("rev-list", "--first-parent", f"--max-count={history}",
                                                tip).splitlines()
                            if not walk or walk[0] != tip:
                                raise ValueError("invalid Git history")
                            walks[tip] = walk
                        for sha in walks[tip]:
                            expanded.append(dict(row, ref=row["ref"] if keep_history_ref or len(refs) > 1 else sha,
                                                 sha=sha))
                    except (OSError, RuntimeError, ValueError) as exc:
                        expanded.append(dict(row, error=str(exc)))
            rows = expanded
        paths = {r["sha"]: f"{r['sha']}:{STATE_FILE}" for r in rows if r["sha"]}
        blobs = _objects(repo, paths.values(), "blob")
        diagnostics = _diagnostics(repo, blobs.values(), diagnose)
        for row in rows:
            if row["sha"] and "error" not in row:
                oid = blobs.get(paths[row["sha"]])
                row.update(diagnostics[oid] if oid else {"error": "missing state blob"})
    except (OSError, RuntimeError, ValueError) as exc:
        for row in rows:
            row.update(ok=False, error=str(exc))
    return rows


def trace_lineage(repo, ref="main", claim_id="", history=50):
    from .agent import trace_lineage as _trace_lineage

    return _trace_lineage(repo, ref=ref, claim_id=claim_id, history=history)
