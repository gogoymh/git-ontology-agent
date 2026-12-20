"""Read-only, batched inspection of committed conversation states."""
import contextlib
import io
import os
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


def _diagnostics(repo, blobs, include_redundant=False):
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
            result = state.audit_dependencies(include_redundant=include_redundant)
            result["held"] = [claim.id for claim in state.held()]
            result["stale"] = state.stale_results()
            result["ok"] = result["ok"] and not result["stale"]
        except (ValueError, TypeError, RecursionError) as exc:
            result = dict(ok=False, error=str(exc))
        results[oid] = result
    if stream.read():
        raise ValueError("unexpected Git blob data")
    return results


def audit_snapshots(repo, refs, history, include_redundant=False):
    def _empty_row(ref):
        row = dict(ref=ref, sha=None, missing=None, cycles=None)
        if include_redundant:
            row["redundant"] = None
        row.update(held=None, stale=None, ok=False)
        return row

    rows = [_empty_row(ref) for ref in refs]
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
        if history:
            expanded = []
            walks = {}
            unique_tips = {row["sha"] for row in rows if row["sha"]}
            gitdir = getattr(repo, "_gitdir", None)
            use_python_walk = (
                len(unique_tips) >= 2
                and bool(gitdir)
                and not os.path.exists(os.path.join(gitdir, "shallow"))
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
                            expanded.append(dict(row, ref=row["ref"] if len(refs) > 1 else sha,
                                                 sha=sha))
                    except (OSError, RuntimeError, ValueError) as exc:
                        expanded.append(dict(row, error=str(exc)))
            rows = expanded
        paths = {r["sha"]: f"{r['sha']}:{STATE_FILE}" for r in rows if r["sha"]}
        blobs = _objects(repo, paths.values(), "blob")
        diagnostics = _diagnostics(repo, blobs.values(), include_redundant=include_redundant)
        for row in rows:
            if row["sha"] and "error" not in row:
                oid = blobs.get(paths[row["sha"]])
                row.update(diagnostics[oid] if oid else {"error": "missing state blob"})
    except (OSError, RuntimeError, ValueError) as exc:
        for row in rows:
            row.update(ok=False, error=str(exc))
    return rows
