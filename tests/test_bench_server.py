"""`goa bench`: the OpenAI-compatible bridge that lets MultiVerse-style tool-use benchmarks run GOA.
No network: the upstream model is a stub on loopback."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from goa import bench, cli


class Stub:
    """A Chat Completions upstream that calls the first offered tool once, then answers in text."""

    def __init__(self):
        self.bodies = []
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.bodies.append(body)
                last = body["messages"][-1]
                if body.get("tools") and last["role"] == "user":
                    name = body["tools"][0]["function"]["name"]
                    msg = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": "call_1", "type": "function",
                        "function": {"name": name, "arguments": json.dumps({"to": "alice@example.com"})}}]}
                    finish = "tool_calls"
                else:
                    msg, finish = {"role": "assistant", "content": "Done."}, "stop"
                data = json.dumps({"id": "chatcmpl-x", "object": "chat.completion", "created": 1,
                                   "model": body["model"], "choices": [{"index": 0, "message": msg,
                                                                        "finish_reason": finish}],
                                   "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data.encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"


TOOLS = [{"type": "function", "function": {
    "name": "mail_send", "description": "Send an email",
    "parameters": {"type": "object", "properties": {"to": {"type": "string"}}, "required": ["to"]}}}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-bench-test-")
        self.stub = Stub()
        upstream = bench.make_upstream("", self.stub.url, "stub-model")
        self.server = bench.make_server(bench.Bench(upstream, self.tmp), "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.token = self.server.auth_token
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.stub.server.shutdown()
        self.stub.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, body, token=None):
        headers = {"Content-Type": "application/json"}
        tok = self.token if token is None else token
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        req = urllib.request.Request(self.base + "/chat/completions", json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode()


class Config(unittest.TestCase):
    def test_print_config_is_a_multiverse_model_file(self):
        out = io.StringIO()
        # main() loads .env into os.environ; keep that out of the other tests
        with mock.patch.dict(os.environ, {"GOA_ENV_FILE": os.devnull}), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["bench", "--print-config"]), 0)
        cfg = json.loads(out.getvalue())
        self.assertEqual((cfg["alias"], cfg["name"], cfg["provider"]), ("goa", "goa", "vllm"))
        for field in ("repository", "max_model_len", "tool_call_parser"):
            self.assertIn(field, cfg["deployment"])

    def test_non_chat_completions_provider_is_refused(self):
        with self.assertRaises(ValueError):
            bench.make_upstream("offline")


class Relay(Base):
    def test_models_lists_goa(self):
        req = urllib.request.Request(self.base + "/models", headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            ids = [m["id"] for m in json.loads(r.read())["data"]]
        self.assertEqual(ids, ["goa"])

    def test_tool_calls_come_back_in_openai_shape(self):
        out = json.loads(self.post({"model": "goa", "tools": TOOLS, "messages": [
            {"role": "system", "content": "You are an assistant with tools."},
            {"role": "user", "content": "Email Alice the Q3 report"}]}))
        choice = out["choices"][0]
        self.assertEqual(out["model"], "goa")
        self.assertEqual(choice["finish_reason"], "tool_calls")
        call = choice["message"]["tool_calls"][0]
        self.assertEqual(call["function"]["name"], "mail_send")
        self.assertEqual(json.loads(call["function"]["arguments"]), {"to": "alice@example.com"})
        sent = self.stub.bodies[-1]
        self.assertEqual(sent["model"], "stub-model")
        self.assertEqual(sent["tools"], TOOLS)

    def test_stream_request_gets_server_sent_events(self):
        text = self.post({"model": "goa", "stream": True, "tools": TOOLS, "messages": [
            {"role": "user", "content": "Email Alice the Q3 report"}]})
        events = [l[6:] for l in text.splitlines() if l.startswith("data: ")]
        self.assertEqual(events[-1], "[DONE]")
        first = json.loads(events[0])["choices"][0]["delta"]
        self.assertEqual(first["tool_calls"][0]["function"]["name"], "mail_send")
        self.assertNotIn("stream", self.stub.bodies[-1])


class Ledger(Base):
    def test_turns_are_routed_on_git_and_sent_upstream(self):
        sys_msg = {"role": "system", "content": "You are an assistant with tools."}
        turns = ["Email Bob the Q3 report and post it on the team Slack channel",
                 "Actually send it to Alice instead of Bob",
                 "Also what is on my calendar tomorrow?",
                 "Never mind the calendar, cancel it"]
        history = [sys_msg]
        for t in turns:
            history.append({"role": "user", "content": t})
            self.post({"model": "goa", "tools": TOOLS, "messages": history})
            history.append({"role": "assistant", "content": "Done."})
        sent = self.stub.bodies[-1]["messages"]
        self.assertEqual(sent[0], sys_msg)
        ledger = sent[1]
        self.assertEqual(ledger["role"], "system")
        self.assertTrue(ledger["content"].startswith("GOA ledger"))
        self.assertIn("turn 1 (req/1)", ledger["content"])
        self.assertIn("corrects req/1; the later value wins", ledger["content"])
        self.assertIn("an independent request", ledger["content"])
        self.assertIn("do not act on it", ledger["content"])
        self.assertEqual(len([m for m in sent if m["role"] == "user"]), 4)   # history passes through
        repos = os.listdir(self.tmp)
        self.assertEqual(len(repos), 1)   # one episode, one repo, across four calls
        branches = subprocess.run(["git", "-C", os.path.join(self.tmp, repos[0]), "branch", "--format",
                                   "%(refname:short)"], capture_output=True, text=True, check=True).stdout.split()
        self.assertIn("req/1", branches)
        self.assertTrue(any(b.startswith("cancelled/req/") for b in branches), branches)

    def test_episodes_get_separate_repos(self):
        for first in ("Email Bob the report", "Play some jazz on the speaker"):
            self.post({"model": "goa", "tools": TOOLS, "messages": [{"role": "user", "content": first}]})
        self.assertEqual(len(os.listdir(self.tmp)), 2)


class Security(Base):
    def test_missing_or_wrong_token_rejected_with_401(self):
        for tok in ("", "wrong-token"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.post({"model": "goa", "messages": [{"role": "user", "content": "hi"}]}, token=tok)
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/models", timeout=10)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

    def test_health_endpoint_stays_accessible(self):
        with urllib.request.urlopen(self.base + "/health", timeout=10) as r:
            self.assertEqual(json.loads(r.read())["status"], "ok")

    def test_oversized_body_rejected_with_413(self):
        tmp = tempfile.mkdtemp(prefix="goa-bench-limit-")
        upstream = bench.make_upstream("", self.stub.url, "stub-model")
        srv = bench.make_server(bench.Bench(upstream, tmp), "127.0.0.1", 0, token="secret-tok", max_body_bytes=64)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
            payload = json.dumps({"messages": [{"role": "user", "content": "x" * 200}]}).encode()
            req = urllib.request.Request(url, payload, {
                "Content-Type": "application/json",
                "Authorization": "Bearer secret-tok",
            })
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 413)
            ctx.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_env_token_is_honored(self):
        tmp = tempfile.mkdtemp(prefix="goa-bench-envtok-")
        upstream = bench.make_upstream("", self.stub.url, "stub-model")
        with mock.patch.dict(os.environ, {"GOA_BENCH_TOKEN": "env-secret-123"}):
            srv = bench.make_server(bench.Bench(upstream, tmp), "127.0.0.1", 0)
        try:
            self.assertEqual(srv.auth_token, "env-secret-123")
        finally:
            srv.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
