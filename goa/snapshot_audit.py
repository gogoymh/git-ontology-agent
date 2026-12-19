"""Read-only, batched inspection of committed conversation states."""
import io
import re
import subprocess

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


def _diagnostics(repo, blobs):
    blobs = list(dict.fromkeys(blobs))
    stream = _batch(repo, "--batch", blobs)
    results = {}
    for oid in blobs:
        header = stream.readline()
        match = re.fullmatch(oid.encode() + rb" blob ([0-9]+)\n", header)
        if not match:
            raise ValueError("missing or invalid Git blob header")
        size = int(match[1])
        data = stream.read(size)
        if len(data) != size or stream.read(1) != b"\n":
            raise ValueError("invalid Git blob length")
        try:
            state = State.from_yaml(data.decode("utf-8"), strict=True)
            result = state.audit_dependencies(include_redundant=False)
            result["held"] = [claim.id for claim in state.held()]
            result["stale"] = state.stale_results()
            result["ok"] = result["ok"] and not result["stale"]
        except (ValueError, TypeError, RecursionError) as exc:
            result = dict(ok=False, error=str(exc))
        results[oid] = result
    if stream.read():
        raise ValueError("unexpected Git blob data")
    return results


def audit_snapshots(repo, refs, history):
    rows = [dict(ref=ref, sha=None, missing=None, cycles=None, held=None, stale=None, ok=False)
            for ref in refs]
    try:
        valid = {ref for ref in refs if ref and not ref.startswith("-")
                 and not any(c in ref for c in "\r\n\0")}
        # Preserve branch precedence over tags and other revision expressions.
        branches = {ref: f"refs/heads/{ref}^{{commit}}" for ref in valid}
        revisions = {ref: f"{ref}^{{commit}}" for ref in valid}
        commits = _objects(repo, [*branches.values(), *revisions.values()], "commit")
        for row in rows:
            ref = row["ref"]
            row["sha"] = commits.get(branches.get(ref)) or commits.get(revisions.get(ref))
            if not row["sha"]:
                row["error"] = "invalid or unknown ref"
        if history and rows[0]["sha"]:
            shas = repo.git("rev-list", "--first-parent", f"--max-count={history}",
                            rows[0]["sha"]).splitlines()
            if not shas or shas[0] != rows[0]["sha"]:
                raise ValueError("invalid Git history")
            rows = [dict(rows[0], ref=sha, sha=sha) for sha in shas]
        paths = {r["sha"]: f"{r['sha']}:{STATE_FILE}" for r in rows if r["sha"]}
        blobs = _objects(repo, paths.values(), "blob")
        diagnostics = _diagnostics(repo, blobs.values())
        for row in rows:
            if row["sha"]:
                oid = blobs.get(paths[row["sha"]])
                row.update(diagnostics[oid] if oid else {"error": "missing state blob"})
    except (OSError, RuntimeError, ValueError) as exc:
        for row in rows:
            row.update(ok=False, error=str(exc))
    return rows
