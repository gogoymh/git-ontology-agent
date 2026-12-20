"""MCP tools for a single local GOA conversation over stdio."""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from functools import cached_property
from typing import Any, BinaryIO, Callable, Dict, Optional

from . import __version__, log
from .agent import DEFAULT_POLICY, Agent, _policy
from .gitstore import ANSWERS
from .safety import safety_audit_state
from .serve import HISTORY_LIMIT, HISTORY_MAX, pending
from .snapshot_audit import audit_snapshots

_log = log.get("mcp")
VERSIONS = ("2025-11-25", "2025-06-18")
COMMIT_ID = r"^([0-9a-f]{40}|[0-9a-f]{64})$"

ASK = {
    "name": "goa_ask",
    "description": "Submit messages to GOA and return its answers and their Git provenance. "
                   "Pass a request and its follow-ups in order to apply them before running the work.",
    "inputSchema": {
        "type": "object",
        "properties": {"messages": {"type": "array", "minItems": 1,
                                    "items": {"type": "string", "pattern": r"\S"}}},
        "required": ["messages"],
        "additionalProperties": False,
    },
}
HISTORY = {
    "name": "goa_history",
    "description": "Read recent GOA conversation turns from Git in chronological order. "
                   "Pass the returned next_before value as before to read an older page.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": HISTORY_MAX, "default": HISTORY_LIMIT,
                      "description": "Maximum number of answers, including their associated user turns."},
            "before": {"type": "string", "pattern": COMMIT_ID,
                       "description": "An answer commit returned as next_before by a previous page."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
STATE = {
    "name": "goa_state",
    "description": "Inspect ontology claims, branches, policy, and any pending clarifying question at a ref or commit.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "ref": {"type": "string", "pattern": r"\S", "default": "main",
                    "description": "Branch name or commit SHA to inspect (default: main)."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
PREVIEW_MERGE = {
    "name": "goa_preview_merge",
    "description": "Preview the 3-way ontology merge of a request branch into main without changing Git refs.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "branch": {"type": "string", "pattern": r"\S",
                       "description": "Request branch (e.g. req/1, cancelled/req/1, or 1); defaults to the latest open request."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
IMPACT = {
    "name": "goa_impact",
    "description": "Trace upstream causes, provenance, history, and downstream dependents of a claim at a ref or commit.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "claim_id": {"type": "string", "pattern": r"\S",
                         "description": "Claim ID to trace (e.g. trip.city or plan.hotel)."},
            "ref": {"type": "string", "pattern": r"\S", "default": "main",
                    "description": "Branch name or commit SHA to inspect (default: main)."},
        },
        "required": ["claim_id"],
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
AUDIT = {
    "name": "goa_audit",
    "description": "Audit committed ontology snapshots for missing dependencies, cycles, stale confirmed results, and optional redundant edges.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "refs": {"type": "array", "minItems": 1,
                     "items": {"type": "string", "pattern": r"\S"},
                     "default": ["main"],
                     "description": "Branches or commit SHAs to audit (default: [\"main\"])."},
            "history": {"type": "integer", "minimum": 1,
                        "description": "Maximum number of first-parent commits to audit per ref, newest first."},
            "redundant": {"type": "boolean", "default": False,
                          "description": "Include redundant transitive dependency edges in each audited row."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
DIFF = {
    "name": "goa_diff",
    "description": "Compute a read-only structured ontology claim diff for a branch against its base commit (or main against its parent).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "ref": {"type": "string", "pattern": r"\S",
                    "description": "Branch or commit ref to diff; defaults to the latest open request branch or main."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
STOP = {
    "name": "goa_stop",
    "description": "Cancel the latest open request branch, a named request branch (req/<n> or <n>), or \"all\" open requests into cancelled/req/<n> without merging into main.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "branch": {"type": "string", "pattern": r"\S",
                       "description": "Open request branch to stop (e.g. req/1, 1, or \"all\"); omit to stop the latest open request."},
        },
        "additionalProperties": False,
    },
}
RESTORE = {
    "name": "goa_restore",
    "description": "Reopen a cancelled request branch (cancelled/req/<n>, req/<n>, or <n>) back to req/<n> while preserving its Git history.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "branch": {"type": "string", "pattern": r"\S",
                       "description": "Cancelled request branch to restore (e.g. cancelled/req/1, req/1, or 1)."},
        },
        "required": ["branch"],
        "additionalProperties": False,
    },
}
SAFETY_AUDIT = {
    "name": "goa_safety_audit",
    "description": "Audit a committed ontology state for semantic conflicts, low-confidence or missing required assumptions with counterfactual blast radius, and unresolved issues.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "ref": {"type": "string", "pattern": r"\S", "default": "main",
                    "description": "Branch name or commit SHA to audit (default: main)."},
            "min_confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0, "default": 0.7,
                               "description": "Minimum confidence threshold in [0.0, 1.0] for confirmed assumptions (default: 0.7)."},
            "required_ids": {"type": "array",
                             "items": {"type": "string", "pattern": r"\S"},
                             "default": [],
                             "description": "Required claim IDs that must exist in the state."},
        },
        "additionalProperties": False,
    },
    "annotations": {"readOnlyHint": True},
}
TOOLS = (ASK, HISTORY, STATE, PREVIEW_MERGE, IMPACT, AUDIT, DIFF, STOP, RESTORE, SAFETY_AUDIT)


class RPCError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class ToolInputError(ValueError):
    pass


def _error(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_error(message: str) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _invalid_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


class Server:
    def __init__(self, make_agent: Callable[[], Agent]):
        self.make_agent = make_agent
        self.version = ""
        self.ready = False

    @cached_property
    def agent(self) -> Agent:
        return self.make_agent()

    def handle(self, line: bytes) -> Optional[Dict[str, Any]]:
        try:
            message = json.loads(line.decode("utf-8"), parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            return _error(None, -32700, "Parse error")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, -32600, "Invalid Request")
        request_id = message.get("id")
        is_request = "id" in message
        if is_request and type(request_id) not in (int, str):
            return _error(None, -32600, "Request ID must be a string or an integer")
        method = message.get("method")
        if not isinstance(method, str):
            return _error(request_id, -32600, "Invalid Request")
        params = message.get("params", {})
        if not is_request:
            if method == "notifications/initialized" and self.version and isinstance(params, dict):
                self.ready = True
            return None
        if not isinstance(params, dict):
            return _error(request_id, -32602, "params must be an object")
        try:
            result = self.dispatch(method, params)
        except RPCError as exc:
            return _error(request_id, exc.code, str(exc))
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def dispatch(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "initialize":
            return self.initialize(params)
        if method == "ping":
            return {}
        if not self.ready:
            raise RPCError(-32002, "Server is not initialized")
        if method == "tools/list":
            if params.get("cursor") is not None:
                raise RPCError(-32602, "Unknown tools cursor")
            return {"tools": list(TOOLS)}
        if method == "tools/call":
            return self.call_tool(params)
        raise RPCError(-32601, "Method not found")

    def initialize(self, params: Dict[str, Any]) -> Dict[str, Any]:
        if self.version:
            raise RPCError(-32600, "Server already initialized")
        version = params.get("protocolVersion")
        client = params.get("clientInfo")
        if (not isinstance(version, str) or not isinstance(params.get("capabilities"), dict)
                or not isinstance(client, dict) or not isinstance(client.get("name"), str)
                or not isinstance(client.get("version"), str)):
            raise RPCError(-32602, "initialize requires protocolVersion, capabilities and clientInfo")
        self.version = version if version in VERSIONS else VERSIONS[0]
        return {"protocolVersion": self.version, "capabilities": {"tools": {}},
                "serverInfo": {"name": "git-ontology-agent", "version": __version__}}

    def call_tool(self, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise RPCError(-32602, "tools/call requires a tool name and an arguments object")
        tools = {
            ASK["name"]: self.ask,
            HISTORY["name"]: self.history,
            STATE["name"]: self.state,
            PREVIEW_MERGE["name"]: self.preview_merge,
            IMPACT["name"]: self.impact,
            AUDIT["name"]: self.audit,
            DIFF["name"]: self.diff,
            STOP["name"]: self.stop,
            RESTORE["name"]: self.restore,
            SAFETY_AUDIT["name"]: self.safety_audit,
        }
        if name not in tools:
            raise RPCError(-32602, "Unknown tool")
        try:
            data = tools[name](arguments)
        except ToolInputError as exc:
            return _tool_error(str(exc))
        except Exception as exc:
            _log.error("%s failed: %s", name, exc)
            return _tool_error("GOA could not complete this call. See the server's stderr for details.")
        return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                "structuredContent": data}

    def ask(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        messages = arguments.get("messages")
        if (arguments.keys() != {"messages"} or not isinstance(messages, list) or not messages
                or any(not isinstance(message, str) or not message.strip() for message in messages)):
            raise ToolInputError("Provide messages as a nonempty array of nonblank strings.")
        agent = self.agent
        answers = []
        for message in messages:
            answers.extend(agent.submit(message))
        # Leave the target open so the next call can answer the clarification first.
        if not agent.pending:
            answers.extend(agent.run())
        return {"answers": [asdict(answer) for answer in answers], "in_progress": agent.busy(),
                "needs_clarification": bool(agent.pending), "pending": pending(agent)}

    def history(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        limit = arguments.get("limit", HISTORY_LIMIT)
        before = arguments.get("before")
        if arguments.keys() - {"limit", "before"} or type(limit) is not int or not 1 <= limit <= HISTORY_MAX:
            raise ToolInputError(f"Pass a limit between 1 and {HISTORY_MAX} and an optional before cursor.")
        if "before" in arguments and (not isinstance(before, str) or not re.fullmatch(COMMIT_ID, before)):
            raise ToolInputError("Use an answer commit from next_before as the before cursor.")
        agent = self.agent
        if before:
            head = agent.repo.rev(ANSWERS)
            try:
                valid_cursor = head and agent.repo.is_ancestor(before, head)
            except RuntimeError:
                valid_cursor = False
            if not valid_cursor:
                raise ToolInputError("The before cursor is not in this conversation's answer history.")
        items = agent.history(limit=limit, before=before or "")
        oldest = next((item["commit"] for item in items if item["type"] == "answer"), "")
        return {"items": items, "next_before": oldest if oldest and agent.has_older(oldest) else None}

    def _resolve_ref_sha(self, ref: str) -> str:
        repo = self.agent.repo
        sha = repo.rev(ref)
        if not sha:
            sha = repo.resolve(ref)
        if not sha:
            try:
                sha = repo.git("rev-parse", "-q", "--verify", f"{repo._ref(ref)}^{{commit}}")
            except RuntimeError:
                sha = None
        if not sha:
            raise ToolInputError(f"Unknown ref {ref!r}.")
        return sha

    def state(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"ref"}:
            raise ToolInputError("Pass an optional ref (branch name or commit SHA).")
        ref = arguments.get("ref", "main")
        if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-") or any(c in ref for c in "\r\n\0"):
            raise ToolInputError(f"Invalid ref {ref!r}.")
        ref = ref.strip()
        agent = self.agent
        repo = agent.repo
        with agent.lock, repo.reading():
            sha = self._resolve_ref_sha(ref)
            state = repo.read_state(sha)
            try:
                pol_text = repo.show(sha, "policy.yaml")
            except RuntimeError:
                pol_text = DEFAULT_POLICY
            policy = _policy(pol_text)
            req_branches = sorted(repo.branches("req/"))
            merged_set = repo.merged_into("main", req_branches)
            open_b = [b for b in req_branches if b not in merged_set]
            merged_b = [b for b in req_branches if b in merged_set]
            cancelled_b = sorted(repo.branches("cancelled/"))
            waiting = pending(agent)
            short = repo.short(sha)
        return {
            "ref": ref,
            "sha": sha,
            "short": short,
            "policy": policy,
            "branches": {"open": open_b, "merged": merged_b, "cancelled": cancelled_b},
            "pending": waiting,
            "claims": [c.to_dict() for c in state],
        }

    def preview_merge(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"branch"}:
            raise ToolInputError("Pass an optional branch name.")
        branch = ""
        if "branch" in arguments:
            raw = arguments["branch"]
            if not isinstance(raw, str) or not raw.strip() or raw.strip().startswith("-") or any(c in raw for c in "\r\n\0"):
                raise ToolInputError(f"Invalid branch {raw!r}.")
            branch = raw.strip()
        try:
            return self.agent.preview_merge(branch)
        except ValueError as exc:
            raise ToolInputError(str(exc))

    def impact(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"claim_id", "ref"} or "claim_id" not in arguments:
            raise ToolInputError("Pass a required claim_id and an optional ref.")
        claim_id = arguments.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip() or any(c in claim_id for c in "\r\n\0"):
            raise ToolInputError("Provide claim_id as a nonblank string.")
        claim_id = claim_id.strip()
        ref = arguments.get("ref", "main")
        if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-") or any(c in ref for c in "\r\n\0"):
            raise ToolInputError(f"Invalid ref {ref!r}.")
        ref = ref.strip()
        agent = self.agent
        with agent.lock, agent.repo.reading():
            sha = self._resolve_ref_sha(ref)
            trace = agent.repo.read_state(sha).trace_causes(claim_id)
            short = agent.repo.short(sha)
        return {"ref": ref, "sha": sha, "short": short, **trace}

    def audit(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"refs", "history", "redundant"}:
            raise ToolInputError("Pass optional refs, history, and redundant arguments.")
        refs = arguments.get("refs", ["main"])
        if not isinstance(refs, list) or not refs or any(not isinstance(r, str) or not r.strip() for r in refs):
            raise ToolInputError("Provide refs as a nonempty array of nonblank strings.")
        history = None
        if "history" in arguments:
            raw_hist = arguments["history"]
            if type(raw_hist) is not int or raw_hist < 1:
                raise ToolInputError("Pass history as a positive integer.")
            history = raw_hist
        redundant = arguments.get("redundant", False)
        if type(redundant) is not bool:
            raise ToolInputError("Pass redundant as a boolean.")
        agent = self.agent
        with agent.lock:
            raw_rows = audit_snapshots(agent.repo, refs, history, include_redundant=redundant)
        rows = []
        for r in raw_rows:
            item = dict(r)
            if item.get("missing") is not None:
                item["missing"] = [list(pair) for pair in item["missing"]]
            if item.get("redundant") is not None:
                item["redundant"] = [list(pair) for pair in item["redundant"]]
            rows.append(item)
        return {"rows": rows, "ok": all(r["ok"] for r in rows), "redundant": redundant}

    def diff(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"ref"}:
            raise ToolInputError("Pass an optional ref (branch name or commit SHA).")
        ref = ""
        if "ref" in arguments:
            raw = arguments["ref"]
            if not isinstance(raw, str) or not raw.strip() or raw.strip().startswith("-") or any(c in raw for c in "\r\n\0"):
                raise ToolInputError(f"Invalid ref {raw!r}.")
            ref = raw.strip()
        try:
            return self.agent.diff_ref(ref)
        except ValueError as exc:
            raise ToolInputError(str(exc))

    def stop(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"branch"}:
            raise ToolInputError("Pass an optional branch (e.g. req/1, 1, or \"all\").")
        target = ""
        if "branch" in arguments:
            raw = arguments["branch"]
            if not isinstance(raw, str) or not raw.strip() or raw.strip().startswith("-") or any(c in raw for c in "\r\n\0"):
                raise ToolInputError(f"Invalid branch {raw!r}.")
            target = raw.strip()
        try:
            stopped = self.agent.stop_tasks(target)
        except ValueError as exc:
            raise ToolInputError(str(exc))
        return {"stopped": stopped, "target": target}

    def restore(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() != {"branch"}:
            raise ToolInputError("Pass a required branch (e.g. cancelled/req/1, req/1, or 1).")
        raw = arguments["branch"]
        if not isinstance(raw, str) or not raw.strip() or raw.strip().startswith("-") or any(c in raw for c in "\r\n\0"):
            raise ToolInputError(f"Invalid branch {raw!r}.")
        branch = raw.strip()
        agent = self.agent
        try:
            restored = agent.restore_task(branch)
        except ValueError as exc:
            raise ToolInputError(str(exc))
        base_short = agent.repo.short(restored.base) if restored.base else ""
        return {"n": restored.n, "branch": restored.branch, "title": restored.title, "base": base_short}

    def safety_audit(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments.keys() - {"ref", "min_confidence", "required_ids"}:
            raise ToolInputError("Pass optional ref, min_confidence, and required_ids arguments.")
        ref = arguments.get("ref", "main")
        if not isinstance(ref, str) or not ref.strip() or ref.strip().startswith("-") or any(c in ref for c in "\r\n\0"):
            raise ToolInputError(f"Invalid ref {ref!r}.")
        ref = ref.strip()
        min_conf = 0.7
        if "min_confidence" in arguments:
            raw_mc = arguments["min_confidence"]
            if isinstance(raw_mc, bool) or not isinstance(raw_mc, (int, float)):
                raise ToolInputError("Pass min_confidence as a number between 0.0 and 1.0.")
            min_conf = float(raw_mc)
            if min_conf != min_conf or min_conf < 0.0 or min_conf > 1.0:
                raise ToolInputError("Pass min_confidence between 0.0 and 1.0.")
        req_ids = []
        if "required_ids" in arguments:
            raw_req = arguments["required_ids"]
            if not isinstance(raw_req, list) or any(not isinstance(r, str) or not r.strip() for r in raw_req):
                raise ToolInputError("Pass required_ids as an array of nonblank strings.")
            req_ids = [r.strip() for r in raw_req]
        agent = self.agent
        with agent.lock, agent.repo.reading():
            sha = self._resolve_ref_sha(ref)
            state = agent.repo.read_state(sha)
            short = agent.repo.short(sha)
        report = safety_audit_state(state, required_ids=req_ids, min_confidence=min_conf)
        return {"ref": ref, "sha": sha, "short": short, **report}


def serve_mcp(make_agent: Callable[[], Agent], stdin: BinaryIO, stdout: BinaryIO) -> int:
    server = Server(make_agent)
    for line in stdin:
        reply = server.handle(line)
        if reply is not None:
            try:
                stdout.write(json.dumps(reply).encode("utf-8") + b"\n")
                stdout.flush()
            except BrokenPipeError:
                break
    return 0
