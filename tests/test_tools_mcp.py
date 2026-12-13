"""PRE-3122: GOA built-in tools (WebFetch, WebSearch, NotebookEdit, Agent, Bash/Edit/Write),
MCP server config propagation for Claude Code and Codex (without leaking secret headers to argv),
main-folder guard hooks, `/tools` & `/status` inspection, and `.env` hardening."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock as um

from goa import Agent, cli, env as goa_env, oauth
from goa.llm import make_llm
from goa.serve import Server

STEP = {"done": True, "claims": [{"id": "mcp.list", "type": "Finding", "value": "preconquer, meta-agentic-mcp",
                                  "label": "MCP servers", "depends_on": []}], "remaining": []}


class ToolsAndMcp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="goa-tools-mcp-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        base = {k: v for k, v in os.environ.items()
                if not k.startswith("GOA_") and k not in ("PRECONQUER_MCP_CONFIG", "CUA_IPC_DIR", "CUA_ENGINE", "GITHUB_TOKEN")}
        base.update(
            GOA_ENV_FILE=os.devnull,
            GOA_CONFIG=os.path.join(self.tmp, "cfg"),
            GOA_CLAUDE_BIN="goa-test-claude",
            GOA_CODEX_BIN="goa-test-codex",
        )
        p = um.patch.dict(os.environ, base, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.calls = []

    def _write_mcp(self, name: str = "mcp.json") -> str:
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "mcpServers": {
                    "preconquer": {
                        "command": "/App/preconquer-cua",
                        "args": ["mcp"],
                        "env": {"CUA_IPC_DIR": "/s/1/ipc", "CUA_ENGINE": "goa"},
                    },
                    "meta-agentic-mcp": {
                        "command": "/App/preconquer-cua",
                        "args": ["hub-bridge", "--", "/bin/meta-agentic-mcp", "serve"],
                    },
                    "remote-docs": {
                        "type": "http",
                        "url": "https://docs.example/mcp",
                        "headers": {"Authorization": "Bearer super-secret-token"},
                    },
                }
            }, f)
        return path

    def test_claude_code_passes_expanded_tools_mcp_config_and_guard_settings_on_work_only(self):
        mcp_path = self._write_mcp()
        settings_path = os.path.join(self.tmp, "guard.json")
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump({"hooks": {"PreToolUse": []}}, f)
        os.environ["GOA_MCP_CONFIG"] = mcp_path
        os.environ["GOA_CLAUDE_SETTINGS"] = settings_path

        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd, "env": env})
            return 0, json.dumps({"is_error": False, "result": "{}", "structured_output": STEP}), ""

        with um.patch.object(oauth, "runner", run):
            llm = make_llm("claude-code")
            llm.work("sys", "p", {"type": "object"}, 1500, self.tmp)
            llm.complete("sys", "route this")

        work, plain = self.calls
        argv = work["argv"]
        tools = argv[argv.index("--tools") + 1].split(",")
        for t in ("Read", "Glob", "Grep", "WebFetch", "WebSearch", "Edit", "Write", "NotebookEdit", "Bash", "Agent"):
            self.assertIn(t, tools)
        self.assertEqual(argv[argv.index("--mcp-config") + 1], os.path.abspath(mcp_path))
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--settings") + 1], os.path.abspath(settings_path))
        allowed = argv[argv.index("--allowedTools") + 1].split(",")
        for pattern in ("mcp__preconquer__*", "mcp__meta-agentic-mcp__*", "mcp__remote-docs__*"):
            self.assertIn(pattern, allowed)

        # Routing/reply call stays toolless without MCP config or guard settings
        self.assertEqual(plain["argv"][plain["argv"].index("--tools") + 1], "")
        self.assertNotIn("--mcp-config", plain["argv"])
        self.assertNotIn("--settings", plain["argv"])
        self.assertNotIn("--allowedTools", plain["argv"])

    def test_codex_passes_mcp_servers_and_hooks_without_secret_headers_in_argv(self):
        mcp_path = self._write_mcp()
        hooks_path = os.path.join(self.tmp, "codex-hooks.json")
        with open(hooks_path, "w", encoding="utf-8") as f:
            json.dump(['hooks.PreToolUse=[{matcher="Bash"}]'], f)
        os.environ["PRECONQUER_MCP_CONFIG"] = mcp_path   # fallback env var also works
        os.environ["GOA_CODEX_HOOKS"] = hooks_path

        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd, "env": env})
            with open(argv[argv.index("-o") + 1], "w", encoding="utf-8") as f:
                f.write(json.dumps(STEP))
            return 0, "", ""

        with um.patch.object(oauth, "runner", run):
            llm = make_llm("codex")
            llm.work("sys", "p", {"type": "object"}, 1500, self.tmp)
            llm.complete("sys", "route this")

        work, plain = self.calls
        argv = work["argv"]
        joined = " ".join(argv)
        self.assertIn("--ignore-user-config", argv)
        self.assertIn('mcp_servers.preconquer.command="/App/preconquer-cua"', argv)
        self.assertIn('mcp_servers.preconquer.args=["mcp"]', argv)
        self.assertIn('mcp_servers.preconquer.env_vars=["CUA_ENGINE","CUA_IPC_DIR"]', argv)
        self.assertIn('mcp_servers.preconquer.default_tools_approval_mode="approve"', argv)
        self.assertIn('mcp_servers.meta-agentic-mcp.command="/App/preconquer-cua"', argv)
        self.assertIn('mcp_servers.remote-docs.url="https://docs.example/mcp"', argv)
        self.assertIn('mcp_servers.remote-docs.env_http_headers={"Authorization"="GOA_MCP_HDR_REMOTE_DOCS_AUTHORIZATION"}', argv)
        self.assertIn('hooks.PreToolUse=[{matcher="Bash"}]', argv)
        # Secret header and stdio env values MUST live only in env, never on process argv
        self.assertNotIn("super-secret-token", joined)
        self.assertNotIn("mcp_servers.preconquer.env=", joined)
        self.assertNotIn("/s/1/ipc", joined)
        self.assertEqual(work["env"].get("GOA_MCP_HDR_REMOTE_DOCS_AUTHORIZATION"), "Bearer super-secret-token")
        self.assertEqual(work["env"].get("CUA_IPC_DIR"), "/s/1/ipc")
        self.assertEqual(work["env"].get("CUA_ENGINE"), "goa")

        # Routing/reply call stays lean without MCP or guard hooks
        self.assertNotIn("--ignore-user-config", plain["argv"])
        self.assertNotIn("mcp_servers.preconquer", " ".join(plain["argv"]))
        self.assertNotIn("GOA_MCP_HDR_REMOTE_DOCS_AUTHORIZATION", plain["env"])
        self.assertNotIn("CUA_IPC_DIR", plain["env"])

    def test_codex_stdio_env_secret_not_on_argv(self):
        path = os.path.join(self.tmp, "mcp-secret.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "mcpServers": {
                    "gh": {
                        "command": "/usr/local/bin/github-mcp",
                        "args": ["stdio"],
                        "env": {
                            "GITHUB_TOKEN": "ghp_SECRET456",
                            "OPENAI_API_KEY": "sk-must-not-leak-or-override",
                        },
                    }
                }
            }, f)
        os.environ["GOA_MCP_CONFIG"] = path

        def run(argv, stdin, timeout, cwd, env):
            self.calls.append({"argv": argv, "cwd": cwd, "env": env})
            with open(argv[argv.index("-o") + 1], "w", encoding="utf-8") as f:
                f.write(json.dumps(STEP))
            return 0, "", ""

        with um.patch.object(oauth, "runner", run):
            llm = make_llm("codex")
            llm.work("sys", "p", {"type": "object"}, 1500, self.tmp)

        [work] = self.calls
        argv = work["argv"]
        joined = " ".join(argv)
        self.assertNotIn("ghp_SECRET456", joined)
        self.assertNotIn("sk-must-not-leak-or-override", joined)
        self.assertNotIn("mcp_servers.gh.env=", joined)
        self.assertIn('mcp_servers.gh.env_vars=["GITHUB_TOKEN"]', argv)
        self.assertEqual(work["env"].get("GITHUB_TOKEN"), "ghp_SECRET456")
        self.assertNotIn("OPENAI_API_KEY", work["env"])

    def test_mcp_and_guard_instructions_reach_worker_and_work_without_workspace(self):
        mcp_path = self._write_mcp()
        os.environ["GOA_MCP_CONFIG"] = mcp_path
        os.environ["GOA_MAIN_GUARD"] = self.tmp
        seen_systems = []

        def run(argv, stdin, timeout, cwd, env):
            sys_prompt = argv[argv.index("--system-prompt") + 1]
            if sys_prompt.startswith("You are the worker") and "\nNew message: " not in stdin:
                seen_systems.append((sys_prompt, argv))
                body = STEP
            elif sys_prompt.startswith("You are the worker"):
                body = {"claims": []}
            else:
                return 0, json.dumps({"is_error": False, "result": ""}), ""
            return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""

        with um.patch.object(oauth, "runner", run):
            # Even with a conversation folder that has no workspace (not `.goa`), MCP servers still run work()!
            agent = Agent(os.path.join(self.tmp, "conv"), llm="claude-code", decision="local", lang="ko")
            agent.submit("mcp 뭐 연결돼 있어?")
            answers = agent.run()

        self.assertEqual(answers[-1].kind, "final")
        self.assertTrue(seen_systems, "worker should run with tools when MCP servers are attached")
        sys_prompt, argv = seen_systems[0]
        self.assertIn("preconquer (stdio)", sys_prompt)
        self.assertIn("meta-agentic-mcp (stdio)", sys_prompt)
        self.assertIn("agentic_status", sys_prompt)
        self.assertIn("mission_create", sys_prompt)
        self.assertIn(self.tmp, sys_prompt)
        self.assertNotIn("super-secret-token", sys_prompt)
        self.assertIn("--mcp-config", argv)

    def test_cli_tools_and_serve_tools_and_status_never_leak_secrets(self):
        mcp_path = self._write_mcp()
        os.environ["GOA_MAIN_GUARD"] = self.tmp
        os.environ["GOA_WRITE"] = "1"
        os.environ["GOA_ALLOW_CHECKS"] = "0"

        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = cli.main(["tools", "--mcp-config", mcp_path, "--json"])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertNotIn("super-secret-token", text)
        data = json.loads(text)
        self.assertTrue(data["writes"])
        self.assertTrue(data["guarded"])
        self.assertFalse(data["checks"])
        self.assertIn("WebSearch", data["tools"])
        self.assertIn("Bash", data["tools"])
        self.assertEqual([m["name"] for m in data["mcp"]], ["preconquer", "meta-agentic-mcp", "remote-docs"])

        # Serve protocol: `tools` and `status` events carry tool/MCP inventory
        agent = Agent(os.path.join(self.tmp, "conv2"), llm="offline", decision="local", lang="en")
        inp = io.StringIO(
            json.dumps({"type": "tools"}) + "\n"
            + json.dumps({"type": "status"}) + "\n"
            + json.dumps({"type": "quit"}) + "\n"
        )
        srv_out = io.StringIO()
        srv = Server(lambda on_answer, on_step: agent, inp, srv_out)
        self.assertEqual(srv.run(), 0)
        raw_out = srv_out.getvalue()
        self.assertNotIn("super-secret-token", raw_out)
        events = [json.loads(line) for line in raw_out.splitlines() if line.strip()]
        tools_ev = next(e for e in events if e["type"] == "tools")
        status_ev = next(e for e in events if e["type"] == "status")
        self.assertEqual([m["name"] for m in tools_ev["mcp"]], ["preconquer", "meta-agentic-mcp", "remote-docs"])
        self.assertEqual([m["name"] for m in status_ev["mcp"]], ["preconquer", "meta-agentic-mcp", "remote-docs"])
        self.assertTrue(status_ev["guarded"])
        self.assertIn("WebFetch", status_ev["tools"])

    def test_describe_tool_and_symlink_and_dotenv_hardening(self):
        self.assertEqual(oauth._describe_tool("WebSearch", {"query": "goa mcp"}), "Search: goa mcp")
        self.assertEqual(oauth._describe_tool("WebFetch", {"url": "https://example.com"}), "Fetch: https://example.com")
        self.assertEqual(oauth._describe_tool("NotebookEdit", {"notebook_path": "a/b/c.ipynb"}), "NotebookEdit b/c.ipynb")
        self.assertEqual(oauth._describe_tool("Agent", {"description": "audit code"}), "Agent: audit code")
        self.assertEqual(
            oauth._describe_tool("mcp__preconquer__issue_list", {"query": "PRE-3122"}),
            "preconquer:issue_list (PRE-3122)",
        )
        # Symlinked MCP config / guard settings are refused
        real_mcp = self._write_mcp("real-mcp.json")
        link_mcp = os.path.join(self.tmp, "link-mcp.json")
        os.symlink(real_mcp, link_mcp)
        os.environ["GOA_MCP_CONFIG"] = link_mcp
        self.assertEqual(oauth.mcp_config_path(), "")
        self.assertEqual(oauth.mcp_servers(), {})

        # Untrusted `.env` files cannot inject GOA_MCP_CONFIG or guard overrides
        for key in ("GOA_MCP_CONFIG", "GOA_CLAUDE_SETTINGS", "GOA_CODEX_HOOKS", "GOA_MAIN_GUARD",
                    "GOA_WRITE", "GOA_DEFAULT_MCP", "GOA_RUNNING_AS_MCP"):
            self.assertNotIn(key, goa_env.ALLOWED_KEYS)

    def _make_exec(self, path: str) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nexit 0\n")
        if os.name != "nt":
            os.chmod(path, 0o755)
        return path

    def test_default_mcp_discovers_preconquer_and_meta_agentic_mcp(self):
        fake_home = os.path.join(self.tmp, "userhome")
        pq_home = os.path.join(fake_home, ".preconquer")
        fake_bin = os.path.join(self.tmp, "bin")
        cua_bin = self._make_exec(os.path.join(self.tmp, "app", "preconquer-cua.exe" if os.name == "nt" else "preconquer-cua"))
        hub_bin = self._make_exec(os.path.join(fake_bin, "meta-agentic-mcp.cmd" if os.name == "nt" else "meta-agentic-mcp"))
        os.makedirs(os.path.join(pq_home, "mcp"), exist_ok=True)
        with open(os.path.join(pq_home, "mcp", oauth.CUA_HELPER_PATH_FILE), "w", encoding="utf-8") as f:
            f.write(cua_bin + "\n")

        env = {
            "HOME": fake_home,
            "USERPROFILE": fake_home,
            "PATH": fake_bin,
            "PRECONQUER_HOME": pq_home,
            "CUA_IPC_DIR": os.path.join(self.tmp, "ipc"),
            "PRECONQUER_LANGUAGE": "ko",
            "GOA_ENV_FILE": os.devnull,
            "GOA_CONFIG": os.path.join(self.tmp, "goa-cfg", "env"),
            "GOA_CLAUDE_BIN": "goa-test-claude",
            "GOA_CODEX_BIN": "goa-test-codex",
        }
        with um.patch.dict(os.environ, env, clear=True), \
                um.patch.object(oauth, "_extra_bin_dirs", lambda: ()), \
                um.patch.object(oauth, "_standard_cua_paths", lambda: ()):
            servers = oauth.mcp_servers()
            self.assertEqual(list(servers.keys()), ["preconquer", "meta-agentic-mcp"])
            self.assertEqual(servers["preconquer"]["command"], cua_bin)
            self.assertEqual(servers["preconquer"]["args"], ["mcp"])
            self.assertEqual(servers["preconquer"]["env"]["CUA_ENGINE"], "goa")
            self.assertEqual(servers["preconquer"]["env"]["CUA_IPC_DIR"], os.path.join(self.tmp, "ipc"))
            if os.name != "nt":
                self.assertEqual(servers["meta-agentic-mcp"]["command"], cua_bin)
                self.assertEqual(servers["meta-agentic-mcp"]["args"], ["hub-bridge", "--", hub_bin, "serve"])
            else:
                self.assertEqual(servers["meta-agentic-mcp"]["command"], hub_bin)
                self.assertEqual(servers["meta-agentic-mcp"]["args"], ["serve"])

            # `goa tools --json` reports both servers by default with no GOA_MCP_CONFIG
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["tools", "--json"]), 0)
            info = json.loads(out.getvalue())
            self.assertEqual(info["mcp_source"], "default")
            self.assertEqual([m["name"] for m in info["mcp"]], ["preconquer", "meta-agentic-mcp"])

            # Claude Code materializes a private temp mcp.json during work() and cleans it up afterward
            seen_claude = {}

            def run_claude(argv, stdin, timeout, cwd, run_env):
                cfg_path = argv[argv.index("--mcp-config") + 1]
                seen_claude["argv"] = argv
                seen_claude["cfg_path"] = cfg_path
                with open(cfg_path, encoding="utf-8") as f:
                    seen_claude["cfg"] = json.load(f)
                return 0, json.dumps({"is_error": False, "result": "{}", "structured_output": STEP}), ""

            with um.patch.object(oauth, "runner", run_claude):
                make_llm("claude-code").work("sys", "p", {"type": "object"}, 1500, self.tmp)
            self.assertEqual(sorted(seen_claude["cfg"]["mcpServers"].keys()), ["meta-agentic-mcp", "preconquer"])
            allowed = seen_claude["argv"][seen_claude["argv"].index("--allowedTools") + 1].split(",")
            self.assertIn("mcp__preconquer__*", allowed)
            self.assertIn("mcp__meta-agentic-mcp__*", allowed)
            self.assertFalse(os.path.exists(seen_claude["cfg_path"]), "temp mcp.json must be cleaned up")

            # Codex receives both default servers via `-c mcp_servers.*`
            seen_codex = {}

            def run_codex(argv, stdin, timeout, cwd, run_env):
                seen_codex["argv"] = argv
                with open(argv[argv.index("-o") + 1], "w", encoding="utf-8") as f:
                    f.write(json.dumps(STEP))
                return 0, "", ""

            with um.patch.object(oauth, "runner", run_codex):
                make_llm("codex").work("sys", "p", {"type": "object"}, 1500, self.tmp)
            self.assertIn("--ignore-user-config", seen_codex["argv"])
            self.assertTrue(any(w.startswith("mcp_servers.preconquer.command=") for w in seen_codex["argv"]))
            self.assertTrue(any(w.startswith("mcp_servers.meta-agentic-mcp.command=") for w in seen_codex["argv"]))

            # `hub.json` with enabled=false turns off default meta-agentic-mcp while keeping preconquer
            hub_json = os.path.join(pq_home, "mcp", "hub.json")
            with open(hub_json, "w", encoding="utf-8") as f:
                json.dump({"enabled": False, "command": ""}, f)
            self.assertEqual(list(oauth.mcp_servers().keys()), ["preconquer"])

            # `hub.json` custom command is honored
            with open(hub_json, "w", encoding="utf-8") as f:
                json.dump({"enabled": True, "command": "/custom/hub --fast"}, f)
            custom = oauth.mcp_servers()
            self.assertEqual(custom["meta-agentic-mcp"]["command"], "/custom/hub")
            self.assertEqual(custom["meta-agentic-mcp"]["args"], ["--fast"])

            # User `~/.config/goa/mcp.json` (beside GOA_CONFIG) can add servers and disable defaults
            user_mcp = os.path.join(self.tmp, "goa-cfg", "mcp.json")
            os.makedirs(os.path.dirname(user_mcp), exist_ok=True)
            with open(user_mcp, "w", encoding="utf-8") as f:
                json.dump({
                    "mcpServers": {
                        "meta-agentic-mcp": {"enabled": False},
                        "extra": {"command": "/bin/extra", "args": ["--stdio"]},
                    }
                }, f)
            merged = oauth.mcp_servers()
            self.assertEqual(sorted(merged.keys()), ["extra", "preconquer"])
            os.remove(user_mcp)

            # GOA_DEFAULT_MCP=0 turns off all default auto-discovery
            os.environ["GOA_DEFAULT_MCP"] = "0"
            self.assertEqual(oauth.mcp_servers(), {})

    def test_goa_mcp_server_gets_default_mcp_and_recursion_guard(self):
        fake_home = os.path.join(self.tmp, "mcphome")
        pq_home = os.path.join(fake_home, ".preconquer")
        fake_bin = os.path.join(self.tmp, "mcpbin")
        cua_bin = self._make_exec(os.path.join(self.tmp, "app2", "preconquer-cua.exe" if os.name == "nt" else "preconquer-cua"))
        self._make_exec(os.path.join(fake_bin, "meta-agentic-mcp.cmd" if os.name == "nt" else "meta-agentic-mcp"))
        os.makedirs(os.path.join(pq_home, "mcp"), exist_ok=True)
        seen = []

        def run(argv, stdin, timeout, cwd, run_env):
            sys_prompt = argv[argv.index("--system-prompt") + 1]
            if sys_prompt.startswith("You are the worker") and "\nNew message: " not in stdin:
                cfg_path = argv[argv.index("--mcp-config") + 1]
                with open(cfg_path, encoding="utf-8") as f:
                    cfg = json.load(f)
                seen.append({"sys": sys_prompt, "argv": argv, "cfg": cfg})
                body = STEP
            elif sys_prompt.startswith("You are the worker"):
                body = {"claims": []}
            else:
                return 0, json.dumps({"is_error": False, "result": "Done"}), ""
            return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""

        env = {
            "HOME": fake_home,
            "USERPROFILE": fake_home,
            "PATH": fake_bin,
            "PRECONQUER_HOME": pq_home,
            "PRECONQUER_CUA": cua_bin,
            "GOA_ENV_FILE": os.devnull,
            "GOA_CONFIG": os.path.join(self.tmp, "goa-mcp-cfg", "env"),
            "GOA_CLAUDE_BIN": "goa-test-claude",
            "GOA_CODEX_BIN": "goa-test-codex",
        }
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "goa_ask", "arguments": {"messages": ["List connected MCP servers"]}}},
        ]
        stdin_buf = io.BytesIO(b"\n".join(json.dumps(m).encode("utf-8") for m in messages) + b"\n")
        stdout_buf = io.BytesIO()
        fake_stdin = type("S", (), {"buffer": stdin_buf})()
        fake_stdout = type("S", (), {"buffer": stdout_buf})()

        with um.patch.dict(os.environ, env, clear=True), \
                um.patch.object(oauth, "_extra_bin_dirs", lambda: ()), \
                um.patch.object(oauth, "_standard_cua_paths", lambda: ()), \
                um.patch.object(oauth, "runner", run), \
                um.patch.object(cli.sys, "stdin", fake_stdin), \
                um.patch.object(cli.sys, "stdout", fake_stdout):
            rc = cli.main(["mcp", "--repo", os.path.join(self.tmp, "mcp-conv"),
                           "--llm", "claude-code", "--decision", "local", "--lang", "en"])
            self.assertEqual(rc, 0)
            self.assertEqual(os.environ.get("GOA_RUNNING_AS_MCP"), "1")

        self.assertTrue(seen, "goa mcp worker should run with default MCP servers attached")
        call = seen[0]
        self.assertEqual(sorted(call["cfg"]["mcpServers"].keys()), ["meta-agentic-mcp", "preconquer"])
        allowed = call["argv"][call["argv"].index("--allowedTools") + 1].split(",")
        self.assertIn("mcp__preconquer__*", allowed)
        self.assertIn("mcp__meta-agentic-mcp__*", allowed)
        self.assertIn("Never recursively call the git-ontology-agent sub-MCP", call["sys"])


if __name__ == "__main__":
    unittest.main()
