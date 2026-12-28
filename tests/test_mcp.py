"""Exercise the public stdio command with MCP requests and notifications."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEETING = "What time is tomorrow's meeting?"


def request(request_id, method, **params):
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def handshake(version="2025-11-25"):
    return [request("init", "initialize", protocolVersion=version, capabilities={},
                    clientInfo={"name": "goa-test", "version": "1"}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"}]


def tool(request_id, name, **arguments):
    return request(request_id, "tools/call", name=name, arguments=arguments)


class MCP(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="goa-mcp-test-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.repo = self.tmp / "conversation"
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GOA_")}
        self.env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=str(self.tmp / "config"), GOA_LOG="info",
                        PYTHONPATH=str(ROOT), PYTHONIOENCODING="ascii")

    def exchange(self, messages, argv=None):
        if argv is None:
            argv = [sys.executable, "-m", "goa", "mcp", "--repo", str(self.repo),
                    "--llm", "offline", "--decision", "local", "--lang", "en"]
        lines = [message if isinstance(message, bytes) else json.dumps(message).encode("utf-8")
                 for message in messages]
        proc = subprocess.run(argv, input=b"\n".join(lines) + b"\n", capture_output=True,
                              cwd=self.tmp, env=self.env, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode(errors="replace"))
        self.assertIn(b"goa.cli", proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertTrue(all(reply["jsonrpc"] == "2.0" for reply in replies))
        return replies

    def tool_result(self, reply):
        result = reply["result"]
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(result["content"][0]["type"], "text")
        data = json.loads(result["content"][0]["text"])
        self.assertEqual(data, result["structuredContent"])
        return data

    def test_initialize_and_list_tools(self):
        for requested, negotiated in [("2025-11-25", "2025-11-25"), ("2025-06-18", "2025-06-18"),
                                      ("unknown-version", "2025-11-25")]:
            with self.subTest(requested=requested):
                init, listed, ping = self.exchange([*handshake(requested), request(2, "tools/list"),
                                                    request(3, "ping")])
                self.assertEqual([init["id"], listed["id"], ping["id"]], ["init", 2, 3])
                self.assertEqual(init["result"]["protocolVersion"], negotiated)
                self.assertEqual(init["result"]["serverInfo"]["name"], "git-ontology-agent")
                self.assertIn("tools", init["result"]["capabilities"])
                self.assertEqual(ping["result"], {})
                tools = {entry["name"]: entry for entry in listed["result"]["tools"]}
                expected_tools = {
                    "goa_ask",
                    "goa_history",
                    "goa_state",
                    "goa_preview_merge",
                    "goa_impact",
                    "goa_audit",
                    "goa_diff",
                    "goa_stop",
                    "goa_restore",
                    "goa_safety_audit",
                    "goa_simulate",
                    "goa_trace",
                    "goa_policy",
                    "goa_recheck",
                }
                self.assertEqual(set(tools), expected_tools)
                self.assertEqual(tools["goa_ask"]["inputSchema"]["required"], ["messages"])
                self.assertEqual(tools["goa_impact"]["inputSchema"]["required"], ["claim_id"])
                self.assertEqual(tools["goa_restore"]["inputSchema"]["required"], ["branch"])
                self.assertEqual(tools["goa_simulate"]["inputSchema"]["oneOf"],
                                 [{"required": ["changes"]}, {"required": ["alternatives"]}])
                for name in expected_tools:
                    self.assertIs(tools[name]["inputSchema"]["additionalProperties"], False)
                mutating = {"goa_ask", "goa_stop", "goa_restore", "goa_policy", "goa_recheck"}
                for ro_name in expected_tools - mutating:
                    self.assertTrue(tools[ro_name]["annotations"]["readOnlyHint"])
                for mut_name in mutating:
                    self.assertNotIn("annotations", tools[mut_name])
                self.assertFalse(self.repo.exists())

    def test_ask_merges_request_and_follow_up(self):
        _, reply = self.exchange([*handshake(), tool(2, "goa_ask", messages=[
            "Plan my Busan business trip next week", "Oh, keep the budget under 500,000 won"])])
        data = self.tool_result(reply)
        answers = data["answers"]
        self.assertEqual(answers[0]["kind"], "interim")
        self.assertEqual(answers[-1]["kind"], "final")
        self.assertTrue(all(answer["kind"] == "interim" for answer in answers[:-1]))
        self.assertTrue(any(answer["relation"] == "k1" for answer in answers))
        self.assertIn("₩500,000", answers[-1]["text"])
        self.assertRegex(answers[-1]["source"], r"^main@[0-9a-f]{7}$")
        self.assertFalse(data["in_progress"])
        self.assertFalse(data["needs_clarification"])
        git = ["git", "-C", str(self.repo)]
        self.assertEqual(subprocess.check_output([*git, "rev-parse", "answers"], text=True).strip(),
                         answers[-1]["commit"])
        self.assertEqual(subprocess.check_output([*git, "rev-parse", "--short=7", "main"], text=True).strip(),
                         answers[-1]["source"].split("@")[1])

    def test_history_survives_restart(self):
        _, reply = self.exchange([*handshake(), tool(2, "goa_ask", messages=[MEETING])])
        all_answers = self.tool_result(reply)["answers"]
        started, final = all_answers[0], all_answers[-1]

        _, reply = self.exchange([*handshake(), tool(2, "goa_history", limit=1)])
        recent = self.tool_result(reply)
        self.assertEqual([item["commit"] for item in recent["items"]], [final["commit"]])
        self.assertEqual(recent["next_before"], final["commit"])

        _, reply = self.exchange([*handshake(), tool(2, "goa_history", limit=len(all_answers), before=recent["next_before"])])
        older = self.tool_result(reply)
        self.assertEqual(older["items"][0], {"type": "user", "n": 1, "text": MEETING})
        self.assertEqual(older["items"][1]["commit"], started["commit"])
        self.assertIsNone(older["next_before"])

    def test_bad_requests_do_not_end_session(self):
        replies = self.exchange([
            request(0, "tools/list"), *handshake(), b"{malformed", b"\xff", b"{}",
            request(2, "goa/missing"), tool(3, "goa_missing"),
            request(4, "tools/call", name="goa_ask", arguments=[]),
            tool(5, "goa_ask", messages=[MEETING, "  "]),
            tool(6, "goa_history", limit=True), tool(7, "goa_history", before="--all"),
            tool(8, "goa_history", before="0" * 40), tool(9, "goa_history"), tool(10, "goa_ask", messages=[MEETING]),
        ])
        self.assertEqual([reply["id"] for reply in replies], [0, "init", None, None, None, *range(2, 11)])
        self.assertEqual([reply["error"]["code"] for reply in [replies[0], *replies[2:8]]],
                         [-32002, -32700, -32700, -32600, -32601, -32602, -32602])
        self.assertTrue(all(reply["result"]["isError"] for reply in replies[8:12]))
        self.assertEqual(self.tool_result(replies[12])["items"], [])
        self.assertEqual(self.tool_result(replies[13])["answers"][-1]["kind"], "final")

    def test_readme_configuration(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        example = re.search(r"^## MCP\n.*?^```json\n(.*?)^```", readme, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(example)
        config = json.loads(example.group(1))["mcpServers"]["goa"]
        argv = [config["command"], *config["args"]]
        argv[argv.index("--repo") + 1] = str(self.repo)
        _, listed = self.exchange([*handshake(), request(2, "tools/list")], argv=argv)
        expected_tools = {
            "goa_ask",
            "goa_history",
            "goa_state",
            "goa_preview_merge",
            "goa_impact",
            "goa_audit",
            "goa_diff",
            "goa_stop",
            "goa_restore",
            "goa_safety_audit",
            "goa_simulate",
            "goa_trace",
            "goa_policy",
            "goa_recheck",
        }
        self.assertEqual({entry["name"] for entry in listed["result"]["tools"]}, expected_tools)
        for tool_name in expected_tools:
            self.assertIn(f"`{tool_name}`", readme)

    def test_readonly_inspection_tools_and_single_pass_state(self):
        from unittest.mock import patch
        from goa.agent import Agent
        from goa.gitstore import Repo
        from goa.mcp import Server
        from goa.ontology import CONSTRAINT, DECISION, FINDING, Claim, State

        agent = Agent(str(self.repo), llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        for _ in range(4):
            agent.tick()
        # Add a second cancelled branch and a branch with a redundant edge for goa_audit
        agent.repo.branch("cancelled/req/2", "main")
        red_state = State([
            Claim("src.a", FINDING, "1"),
            Claim("src.b", FINDING, "2", depends_on=["src.a"]),
            Claim("out", DECISION, "3", depends_on=["src.*", "src.a"]),
        ])
        agent.repo.commit_state("cancelled/req/2", red_state, "archived redundant", {"Branch": "req/2"})

        main_state = agent.repo.read_state("main")
        main_state.put(Claim("constraint.budget", CONSTRAINT, "₩500,000", "req.9", label="budget", at=99))
        agent.repo.commit_state("main", main_state, "budget on main", {})
        refs_before = agent.repo.git("show-ref")

        # 1. Server.state uses reading() + merged_into() instead of 2N is_ancestor calls
        srv = Server(lambda: agent)
        with patch.object(Repo, "is_ancestor", side_effect=AssertionError("is_ancestor should not be called")):
            st_data = srv.state({})
        self.assertEqual(st_data["branches"]["open"], ["req/1"])
        self.assertEqual(st_data["branches"]["cancelled"], ["cancelled/req/2"])

        # 2. Exercise goa_preview_merge, goa_impact, goa_audit, goa_diff + error inputs over stdio MCP
        replies = self.exchange([
            *handshake(),
            tool(1, "goa_preview_merge", branch="req/1"),
            tool(2, "goa_preview_merge"),
            tool(3, "goa_impact", claim_id="plan.hotel", ref="req/1"),
            tool(4, "goa_impact", claim_id="missing.claim"),
            tool(5, "goa_audit", refs=["main", "cancelled/req/2"], history=2),
            tool(6, "goa_audit", refs=["cancelled/req/2"], redundant=True),
            tool(7, "goa_diff", ref="req/1"),
            tool(8, "goa_diff"),
            tool(9, "goa_audit", refs=["req/1"]),
            tool(10, "goa_preview_merge", branch="req/999"),
            tool(11, "goa_impact", claim_id="  "),
            tool(12, "goa_audit", refs=[]),
            tool(13, "goa_audit", history=True),
            tool(14, "goa_diff", ref="--bad"),
        ])
        preview1 = self.tool_result(replies[1])
        preview_default = self.tool_result(replies[2])
        self.assertEqual(preview1["branch"], "req/1")
        self.assertEqual(preview_default["branch"], "req/1")
        self.assertFalse(preview1["ready_to_merge"])
        self.assertIn("plan.hotel", preview1["stale"])

        impact = self.tool_result(replies[3])
        self.assertTrue(impact["found"])
        self.assertEqual(impact["ref"], "req/1")
        self.assertEqual(len(impact["short"]), 7)
        self.assertIn("hotel.candidates", impact["upstream"])
        self.assertIn("plan.total", impact["downstream"])

        miss_impact = self.tool_result(replies[4])
        self.assertFalse(miss_impact["found"])
        self.assertEqual(miss_impact["ref"], "main")

        audit_res = self.tool_result(replies[5])
        self.assertTrue(audit_res["ok"])
        self.assertFalse(audit_res["redundant"])
        self.assertEqual(len(audit_res["rows"]), 4)
        self.assertTrue(all("redundant" not in r for r in audit_res["rows"]))

        audit_red = self.tool_result(replies[6])
        self.assertTrue(audit_red["ok"])
        self.assertTrue(audit_red["redundant"])
        self.assertEqual(audit_red["rows"][0]["redundant"], [["out", "src.a"]])

        diff1 = self.tool_result(replies[7])
        diff_default = self.tool_result(replies[8])
        self.assertEqual(diff1["ref"], "req/1")
        self.assertEqual(diff_default["ref"], "req/1")
        self.assertTrue(any(c["id"] == "plan.hotel" for c in diff1["added"]))

        audit_missing = self.tool_result(replies[9])
        self.assertFalse(audit_missing["ok"])
        self.assertTrue(audit_missing["rows"][0]["missing"])

        for err_reply in replies[10:]:
            self.assertTrue(err_reply["result"]["isError"], err_reply)

        self.assertEqual(agent.repo.git("show-ref"), refs_before)

    def test_stop_restore_safety_audit_and_explicit_null_rejections(self):
        from goa.agent import Agent
        from goa.ontology import ASSUMPTION, CONSTRAINT, DECISION, Claim, State

        agent = Agent(str(self.repo), llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.tick()
        agent.submit("By the way, what time is tomorrow's meeting?")

        agent.repo.branch("check/unsafe", "main")
        agent.repo.commit_state("check/unsafe", State([
            Claim("a.low", ASSUMPTION, "guess", "req.1", evidence="inferred", confidence=0.4),
            Claim("c.ban", CONSTRAINT, "exclude luxury", "req.1"),
            Claim("d.pick", DECISION, "luxury suite", "req.1", depends_on=["a.low", "c.ban"]),
        ]), "unsafe snapshot", {})

        replies = self.exchange([
            *handshake(),
            # 1. goa_stop latest ("") -> stops req/2, then goa_stop("all") -> stops req/1
            tool(1, "goa_stop"),
            tool(2, "goa_stop", branch="all"),
            # 2. goa_restore by cancelled/req/1 and by number "2"
            tool(3, "goa_restore", branch="cancelled/req/1"),
            tool(4, "goa_restore", branch="2"),
            # 3. goa_safety_audit clean main vs unsafe branch
            tool(5, "goa_safety_audit"),
            tool(6, "goa_safety_audit", ref="check/unsafe", min_confidence=0.7, required_ids=["missing.id"]),
            # 4. Explicit null / bool / dash-ref rejections across all tools
            tool(10, "goa_history", limit=None),
            tool(11, "goa_history", before=None),
            tool(12, "goa_state", ref=None),
            tool(13, "goa_preview_merge", branch=None),
            tool(14, "goa_impact", claim_id="plan.train", ref=None),
            tool(15, "goa_audit", refs=None),
            tool(16, "goa_audit", history=None),
            tool(17, "goa_audit", redundant=None),
            tool(18, "goa_diff", ref=None),
            tool(19, "goa_stop", branch=None),
            tool(20, "goa_stop", branch="--bad"),
            tool(21, "goa_restore", branch=None),
            tool(22, "goa_restore", branch="cancelled/req/999"),
            tool(23, "goa_safety_audit", ref=None),
            tool(24, "goa_safety_audit", ref="--bad"),
            tool(25, "goa_safety_audit", min_confidence=None),
            tool(26, "goa_safety_audit", min_confidence=True),
            tool(27, "goa_safety_audit", required_ids=None),
            tool(28, "goa_safety_audit", required_ids=[""]),
        ])

        stop1 = self.tool_result(replies[1])
        self.assertEqual(stop1["target"], "")
        self.assertEqual([t["branch"] for t in stop1["stopped"]], ["req/2"])

        stop_all = self.tool_result(replies[2])
        self.assertEqual(stop_all["target"], "all")
        self.assertEqual([t["branch"] for t in stop_all["stopped"]], ["req/1"])

        rest1 = self.tool_result(replies[3])
        self.assertEqual((rest1["n"], rest1["branch"], rest1["title"]), (1, "req/1", "Busan trip plan"))
        self.assertRegex(rest1["base"], r"^[0-9a-f]{7}$")

        rest2 = self.tool_result(replies[4])
        self.assertEqual((rest2["n"], rest2["branch"]), (2, "req/2"))

        safe_main = self.tool_result(replies[5])
        self.assertEqual(safe_main["ref"], "main")
        self.assertTrue(safe_main["ok"])
        self.assertEqual(safe_main["semantic_conflicts"], [])

        safe_bad = self.tool_result(replies[6])
        self.assertEqual(safe_bad["ref"], "check/unsafe")
        self.assertFalse(safe_bad["ok"])
        self.assertEqual(len(safe_bad["semantic_conflicts"]), 1)
        self.assertEqual(safe_bad["assumptions"]["missing_required"], ["missing.id"])
        self.assertEqual(len(safe_bad["assumptions"]["low_confidence"]), 1)
        self.assertEqual(safe_bad["assumptions"]["counterfactual_impact"]["a.low"], ["d.pick"])

        for err_reply in replies[7:]:
            self.assertTrue(err_reply["result"]["isError"], err_reply)

    def test_simulate_trace_policy_and_recheck_tools(self):
        from goa import verify
        from goa.agent import Agent
        from goa.mcp import Server
        from goa.ontology import DECISION, INVALID, Claim
        from goa.skills import Skill

        agent = Agent(str(self.repo), llm="offline", decision="local", lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.run()
        agent.submit("Actually, not Busan but Daegu")
        agent.run()

        # Open a branch req/3 to test merge_into preview without touching Git refs
        agent.submit("Plan my Busan business trip next week")
        for _ in range(4):
            agent.tick()
        refs_before_ro = agent.repo.git("show-ref")

        # 1. Read-only goa_simulate & goa_trace over real stdio MCP subprocess
        ro_replies = self.exchange([
            *handshake(),
            tool(1, "goa_simulate", changes=[{"id": "constraint.budget", "value": "₩500,000"}],
                 ref="req/3", mode="supplement", merge_into="main"),
            tool(2, "goa_simulate", changes=[{"id": "trip.city", "value": "Seoul"}], ref="main"),
            tool(3, "goa_trace", ref="main"),
            tool(4, "goa_trace", ref="main", claim_id="trip.city", history=10),
            tool(5, "goa_policy"),
            # Input validation errors (null, bad types, unknown keys, single-sided policy)
            tool(10, "goa_simulate", changes=[]),
            tool(11, "goa_simulate", changes=[{"id": "trip.city", "value": "Seoul", "extra": 1}]),
            tool(12, "goa_simulate", changes=[{"id": "trip.city", "value": "Seoul", "type": None}]),
            tool(13, "goa_simulate", changes=[{"id": "req.1", "value": "x", "type": "Request"}]),
            tool(14, "goa_simulate", changes=[{"id": "trip.city", "value": "Seoul"}], mode="bad"),
            tool(15, "goa_simulate", changes=[{"id": "trip.city", "value": "Seoul"}], merge_into=None),
            tool(16, "goa_trace", ref=None),
            tool(17, "goa_trace", claim_id="  "),
            tool(18, "goa_trace", history=True),
            tool(19, "goa_policy", key="relation_confidence"),
            tool(20, "goa_policy", key="relation_confidence", value=True),
            tool(21, "goa_policy", key="relation_confidence", value=None),
            tool(22, "goa_policy", key="relation_confidence", value=1.5),
            tool(23, "goa_recheck", extra=1),
        ])

        sim_sup = self.tool_result(ro_replies[1])
        self.assertEqual(sim_sup["ref"], "req/3")
        self.assertEqual(sim_sup["mode"], "supplement")
        self.assertEqual(sim_sup["applied"][0]["type"], "Constraint")
        self.assertEqual(sim_sup["applied"][0]["action"], "added")
        self.assertEqual(sim_sup["invalidated"], ["hotel.candidates", "plan.hotel", "plan.total"])
        self.assertEqual(sim_sup["kept"], ["plan.train"])
        self.assertIn("merge_preview", sim_sup)
        self.assertEqual(sim_sup["merge_preview"]["into"], "main")
        self.assertFalse(sim_sup["merge_preview"]["ready_to_merge"])

        sim_cor = self.tool_result(ro_replies[2])
        self.assertEqual(sim_cor["mode"], "correct")
        self.assertEqual(sim_cor["applied"][0]["action"], "corrected")
        self.assertEqual(sim_cor["applied"][0]["old_value"], "Daegu")
        self.assertNotIn("merge_preview", sim_cor)

        tr_graph = self.tool_result(ro_replies[3])
        self.assertIn("summary", tr_graph)
        self.assertGreaterEqual(tr_graph["summary"]["requests"], 2)
        self.assertGreaterEqual(tr_graph["summary"]["nodes"], 5)
        self.assertGreaterEqual(tr_graph["summary"]["edges"], 4)

        tr_claim = self.tool_result(ro_replies[4])
        self.assertTrue(tr_claim["found"])
        self.assertEqual(tr_claim["id"], "trip.city")
        actions = [e["action"] for e in tr_claim["timeline"]]
        self.assertIn("changed", actions)
        self.assertIn("added", actions)

        pol_read = self.tool_result(ro_replies[5])
        self.assertEqual(pol_read["changed"], "")
        self.assertEqual(pol_read["policy"]["relation_confidence"], 0.8)

        for err_reply in ro_replies[6:]:
            self.assertTrue(err_reply["result"]["isError"], err_reply)
        self.assertEqual(agent.repo.git("show-ref"), refs_before_ro)

        # 2. goa_policy mutation persists in git; goa_recheck unblocks a task held on a claim check
        gate = {"ok": False}

        def fake_checker(cmd, cwd, timeout, cid):
            return verify.CheckResult(cid, cmd, gate["ok"], 0 if gate["ok"] else 1, "check output", False)

        class _CheckedSkill(Skill):
            name = "checked"

            def owns(self, text):
                return True

            def next_step(self, state, req, at):
                c = state.get("d.checked")
                if c is not None and c.status != INVALID:
                    return None
                return [Claim("d.checked", DECISION, "verified plan", req, check="run-verify", label="plan", at=at)]

        check_repo = self.tmp / "recheck-conv"
        chk_agent = Agent(str(check_repo), llm="offline", decision="local", lang="en",
                          skills=[_CheckedSkill("en")], checker=fake_checker)
        chk_agent.submit("build verified plan")
        chk_agent.run()
        self.assertTrue(chk_agent.held_on_checks())

        srv = Server(lambda: chk_agent)
        pol_set = srv.policy({"key": "intent_change", "value": 0.65})
        self.assertEqual(pol_set, {"policy": {"relation_confidence": 0.8, "intent_change": 0.65},
                                   "changed": "intent_change"})

        still_held = srv.recheck({})
        self.assertTrue(still_held["held_on_checks"])
        self.assertTrue(still_held["in_progress"])

        gate["ok"] = True
        passed = srv.recheck({})
        self.assertFalse(passed["held_on_checks"])
        self.assertFalse(passed["in_progress"])
        self.assertTrue(any(a["kind"] == "final" for a in passed["answers"]))
        self.assertEqual(chk_agent.repo.read_state("main").get("d.checked").value, "verified plan")
