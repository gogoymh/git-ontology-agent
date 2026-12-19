"""`goa bench`: GOA as an OpenAI-compatible Chat Completions server, so tool-use benchmarks such as
Google DeepMind's MultiVerse (https://github.com/google-deepmind/MultiVerse) can run against it.

MultiVerse calls a self-served model like a vLLM server at 127.0.0.1:8777. `goa bench` listens there:

    POST /v1/chat/completions   messages + tools in, the upstream model's reply (text or tool_calls) out
    GET  /v1/models             lists the served name (`goa`)

The tool loop itself belongs to the benchmark harness and the upstream model. GOA adds what it is for:
every new user turn of a conversation is submitted to a GOA agent, which records it on git (`req/<n>`,
`cancelled/req/<n>`, typed claims in state.yaml) and judges its relation to the work in progress
(k1 supplement, k2 correction, k3 independent, k4 cancel, k5 progress). That routing goes to the upstream
model as a short system message (the "GOA ledger"), so a later correction wins and a cancelled request is
not acted on. `goa bench --print-config` prints the model file MultiVerse needs.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

from . import __version__, http, log
from .agent import NAMES, Agent
from .llm import OpenAICompatible, make_llm

_log = log.get("bench")
SERVED = "goa"
HOST, PORT = "127.0.0.1", 8777   # where MultiVerse looks for a self-served (vLLM) model
UPSTREAM_TIMEOUT = 300.0
MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB default request body cap

EFFECT = {
    "": "a new request",
    "k1": "adds to {target}; apply it on top",
    "k2": "corrects {target}; the later value wins",
    "k3": "an independent request; handle it separately",
    "k4": "cancels {target}; do not act on it",
    "k5": "asks how {target} is going; report, do not redo work",
}


def registry_config(alias: str = SERVED, context: int = 262144) -> Dict[str, Any]:
    """The MultiVerse model file (multiverse/model_registry/configs/<alias>.json) for `goa bench`."""
    return {"alias": alias, "name": SERVED, "provider": "vllm",
            "deployment": {"repository": "git-ontology-agent/goa", "max_model_len": context,
                           "tool_call_parser": "hermes"}}


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content if isinstance(content, str) else ""


class Conversation:
    """One benchmark episode: a GOA agent with its own git repo and the ledger of the user turns seen."""

    def __init__(self, repo: str, decision: str, lang: str):
        self.agent = Agent(repo, llm="offline", decision=decision, lang=lang)
        self.lines: List[str] = []
        self.seen = 0
        self.lock = threading.Lock()

    def observe(self, users: List[str]) -> None:
        """Submit the user turns not seen yet. GOA keeps requests open while the harness works on them,
        so a follow-up is judged against the work in progress rather than started from scratch."""
        with self.lock:
            for text in users[self.seen:]:
                self.seen += 1
                self.lines.append(self._submit(self.seen, text))

    def _submit(self, turn: int, text: str) -> str:
        a = self.agent
        before = {t.n: t.status for t in a.tasks}
        out = a.submit(text)
        rel = next((x.relation for x in out if x.relation), "")
        short = " ".join(text.split())[:120]
        if a.pending:   # GOA would ask which request it belongs to; here the upstream model decides
            target = a.pending["target"]
            question = a.pending.get("question", "")
            a.pending = None
            _log.info("bench turn %d: relation unclear, left to the upstream model", turn)
            if target is None:
                return f'- turn {turn}: "{short}" -> {question}'
            return f'- turn {turn}: "{short}" -> relation to req/{target.n} unclear; ask the user if it matters'
        started = [t for t in a.tasks if t.n not in before]
        cancelled = [t for t in a.tasks if t.status == "cancelled" and before.get(t.n) == "open"]
        target = (cancelled or started or a.open_tasks() or [None])[0]
        if rel in ("k1", "k2", "k5") and a.open_tasks():
            target = next((t for t in a.open_tasks() if t not in started), target)
        name = f"req/{target.n}" if target else "the request"
        if rel == "k4" and not cancelled:
            effect = "asks to stop, but nothing is in progress"
        else:
            effect = EFFECT.get(rel, EFFECT[""]).format(target=name)
        where = f"req/{started[0].n}" if started else name
        _log.info("bench turn %d -> %s %s (%s)", turn, rel or "new", NAMES.get(rel, ""), where)
        return f'- turn {turn} ({where}): "{short}" -> {effect}'

    def ledger(self) -> str:
        if not self.lines:
            return ""
        return ("GOA ledger: the user's turns as Git Ontology Agent routed them (git branches req/<n>). "
                "Follow the latest correction, never act on a cancelled request, and keep independent "
                "requests apart.\n" + "\n".join(self.lines))


class Bench:
    """Relays chat completions to an OpenAI-compatible upstream, adding the GOA ledger per conversation."""

    def __init__(self, upstream: OpenAICompatible, root: str, decision: str = "local", lang: str = "en"):
        self.upstream, self.root, self.decision, self.lang = upstream, root, decision, lang
        self.conversations: Dict[str, Conversation] = {}
        self.lock = threading.Lock()

    def conversation(self, messages: List[Dict[str, Any]]) -> Conversation:
        """An episode is named by its system prompt and first user turn, which every call resends."""
        first = next((_text(m.get("content")) for m in messages if m.get("role") == "user"), "")
        system = "".join(_text(m.get("content")) for m in messages if m.get("role") == "system")
        key = hashlib.sha256(f"{system}\0{first}".encode()).hexdigest()[:16]
        with self.lock:
            conv = self.conversations.get(key)
            if conv is None:
                repo = os.path.join(self.root, key)
                _log.info("bench new conversation %s repo=%s", key, repo)
                conv = self.conversations[key] = Conversation(repo, self.decision, self.lang)
            return conv

    def complete(self, body: Dict[str, Any]) -> Dict[str, Any]:
        messages = list(body.get("messages") or [])
        conv = self.conversation(messages)
        conv.observe([_text(m.get("content")) for m in messages if m.get("role") == "user"])
        ledger = conv.ledger()
        if ledger:
            at = next((i for i, m in enumerate(messages) if m.get("role") != "system"), len(messages))
            messages.insert(at, {"role": "system", "content": ledger})
        out = {k: v for k, v in body.items() if k not in ("stream", "stream_options")}
        out["messages"], out["model"] = messages, self.upstream.model
        if self.upstream.name == "opengateway" and "max_tokens" in out:
            out.setdefault("max_completion_tokens", out.pop("max_tokens"))
        url, headers, _ = self.upstream.request("", "")
        started = time.monotonic()
        reply = http.post_json(url, headers, out, timeout=UPSTREAM_TIMEOUT)
        calls = sum(len((c.get("message") or {}).get("tool_calls") or []) for c in reply.get("choices") or [])
        _log.info("bench upstream %s/%s in %.0f ms, %d tool call(s), %d tool(s) offered", self.upstream.name,
                  self.upstream.model, (time.monotonic() - started) * 1000, calls, len(body.get("tools") or []))
        reply["model"] = SERVED
        return reply


def _chunks(reply: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A finished reply as stream chunks, for clients that ask for `stream: true`."""
    base = {"id": reply.get("id") or f"chatcmpl-{uuid.uuid4().hex}", "object": "chat.completion.chunk",
            "created": reply.get("created") or int(time.time()), "model": SERVED}
    out = []
    for c in reply.get("choices") or []:
        msg, i = c.get("message") or {}, c.get("index", 0)
        delta: Dict[str, Any] = {"role": "assistant", "content": msg.get("content")}
        if msg.get("tool_calls"):
            delta["tool_calls"] = [{**tc, "index": n} for n, tc in enumerate(msg["tool_calls"])]
        out.append({**base, "choices": [{"index": i, "delta": delta, "finish_reason": None}]})
        out.append({**base, "choices": [{"index": i, "delta": {}, "finish_reason": c.get("finish_reason")}]})
    if reply.get("usage"):
        out.append({**base, "choices": [], "usage": reply["usage"]})
    return out


def _max_body_bytes() -> int:
    raw = os.environ.get("GOA_BENCH_MAX_BODY_BYTES", "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return MAX_BODY_BYTES


def make_server(bench: Bench, host: str = HOST, port: int = PORT,
                token: Optional[str] = None, max_body_bytes: Optional[int] = None) -> ThreadingHTTPServer:
    auth_token = (token if token is not None else os.environ.get("GOA_BENCH_TOKEN", "")).strip()
    if not auth_token:
        auth_token = secrets.token_urlsafe(32)
    body_limit = max_body_bytes if max_body_bytes is not None else _max_body_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):   # http.server prints to stderr; keep one logger
            _log.debug("http " + fmt, *a)

        def _send(self, status: int, obj: Any) -> None:
            data = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            header = self.headers.get("Authorization") or ""
            scheme, _, supplied = header.partition(" ")
            if scheme.lower() == "bearer" and hmac.compare_digest(supplied.strip(), auth_token):
                return True
            _log.warning("bench rejected unauthorized %s %s", self.command, self.path)
            self._send(401, {"error": {"message": "unauthorized"}})
            return False

        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/")
            if path in ("/health", "/v1/health", ""):
                return self._send(200, {"status": "ok", "version": __version__})
            if not self._authorized():
                return
            if path in ("/v1/models", "/models"):
                return self._send(200, {"object": "list", "data": [
                    {"id": SERVED, "object": "model", "owned_by": "goa", "created": 0}]})
            self._send(404, {"error": {"message": f"no route {self.path}"}})

        def do_POST(self):
            path = self.path.split("?")[0].rstrip("/")
            if path not in ("/v1/chat/completions", "/chat/completions"):
                return self._send(404, {"error": {"message": f"no route {self.path}"}})
            if not self._authorized():
                return
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                length = 0
            else:
                try:
                    length = int(raw_len.strip())
                except ValueError:
                    return self._send(400, {"error": {"message": "invalid Content-Length"}})
            if length < 0:
                return self._send(400, {"error": {"message": "invalid Content-Length"}})
            if length > body_limit:
                _log.warning("bench rejected oversized request (%d > %d bytes)", length, body_limit)
                return self._send(413, {"error": {"message": f"request body exceeds {body_limit} bytes"}})
            try:
                raw = self.rfile.read(length) if length else b"{}"
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    return self._send(400, {"error": {"message": "request body must be a JSON object"}})
            except ValueError:
                return self._send(400, {"error": {"message": "invalid JSON body"}})
            try:
                reply = bench.complete(body)
            except http.HTTPError as e:
                _log.error("bench upstream failed: %s", e.status)
                return self._send(e.status, {"error": {"message": f"upstream: {e.body[:500]}"}})
            except Exception as e:   # the harness gets an error, the server keeps serving
                _log.error("bench request failed: %s", e)
                return self._send(500, {"error": {"message": str(e)}})
            if not body.get("stream"):
                return self._send(200, reply)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for chunk in _chunks(reply):
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

    server = ThreadingHTTPServer((host, port), Handler)
    server.auth_token = auth_token  # type: ignore[attr-defined]
    server.max_body_bytes = body_limit  # type: ignore[attr-defined]
    return server


def make_upstream(spec: str, url: str = "", model: str = "") -> OpenAICompatible:
    """`--upstream URL --model M` names any Chat Completions endpoint (a local vLLM too);
    otherwise an OpenAI-compatible provider spec such as `openrouter:z-ai/glm-5.2`."""
    if url:
        return OpenAICompatible("upstream", url, "GOA_UPSTREAM_API_KEY", model or "default")
    llm = make_llm(spec)
    if not isinstance(llm, OpenAICompatible):
        raise ValueError(f"goa bench relays tool calls in the Chat Completions shape; {spec!r} is not an "
                         "OpenAI-compatible provider (use openai, xai, meta, openrouter, opengateway, or --upstream URL)")
    return llm


def run(bench: Bench, host: str, port: int, ready=None,
        token: Optional[str] = None, max_body_bytes: Optional[int] = None) -> Tuple[str, int]:
    server = make_server(bench, host, port, token=token, max_body_bytes=max_body_bytes)
    addr = server.server_address[:2]
    _log.info("bench serving %s on %s:%d, upstream %s/%s (auth=bearer, max_body_bytes=%d)", SERVED, addr[0], addr[1],
              bench.upstream.name, bench.upstream.model, server.max_body_bytes)  # type: ignore[attr-defined]
    if ready:
        ready(server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return addr
