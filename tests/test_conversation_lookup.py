"""Read-only conversation lookup through a real offline goa serve process."""
import json
import os
import subprocess

from goa.agent import Agent
from tests import test_serve


class ConversationLookup(test_serve.Case):
    def run_serve(self, *commands):
        proc = subprocess.run(
            self.argv("--llm", "offline", "--decision", "local"),
            input="".join(json.dumps(c) + "\n" for c in commands),
            capture_output=True, text=True, env=self.env, cwd=self.tmp, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def test_pages_searches_and_opens_requests_outside_replay_window(self):
        agent = Agent(os.path.join(self.tmp, "conv"), lang="en")
        original = "Original question\n  예산  😀 [A+B]? Straße"
        with agent.lock:
            main = agent.repo.short(agent.repo.rev("main"))
            for n in range(1, 65):
                text = original if n == 2 else f"Request {n}"
                if n == 1:
                    text += " OLD QUESTION"
                agent.repo.record_answer("interim", f"Interim {n}", "", {"Request": f"req.{n}"}, user_text=text)
                if n == 20:
                    agent.repo.record_answer("final", "OLD RESULT for both\n예산  😀 [A+B]? finished",
                                             f"main@{main}", {"Request": "req.2, req.20"})
                if n == 12:
                    agent.repo.record_answer("final", "Only request twelve", "", {"Request": "req.12"})
            refs = agent.repo.git("show-ref")

        events = self.run_serve(
            {"type": "timeline", "id": 1},
            {"type": "timeline", "before": 15, "id": 2},
            {"type": "search", "query": "예산  😀 [a+b]?", "id": 3},
            {"type": "search", "query": "old", "limit": 2, "id": 4},
            {"type": "search", "query": "OLD", "before": 2, "id": 5},
            {"type": "search", "query": "STRASSE", "id": 6},
            {"type": "request_detail", "n": 2, "id": 7},
            {"type": "request_detail", "n": 20, "id": 8},
            {"type": "history", "limit": 1},
        )
        results = [e for e in events if e["type"] == "conversation_lookup"]
        page, older, special, search, more, unicode, detail, shared = results
        self.assertEqual([e["id"] for e in results], list(range(1, 9)))
        self.assertEqual([r["n"] for r in page["rows"]], list(range(64, 14, -1)))
        self.assertEqual(page["next_before"], 15)
        self.assertEqual([r["n"] for r in older["rows"]], list(range(14, 0, -1)))
        self.assertIsNone(older["next_before"])
        self.assertEqual([r["n"] for r in special["rows"]], [20, 2])
        self.assertIsNone(special["rows"][0]["question"])
        self.assertIn("예산  😀 [A+B]?", special["rows"][1]["question"])
        self.assertIn("[A+B]? finished", special["rows"][1]["answer"])
        self.assertEqual([r["n"] for r in search["rows"]], [20, 2])
        self.assertEqual(search["next_before"], 2)
        self.assertEqual([r["n"] for r in more["rows"]], [1])
        self.assertIn("Straße", unicode["rows"][0]["question"])
        self.assertEqual(detail["text"], original)
        self.assertEqual([(a["kind"], a["source"]) for a in detail["answers"]],
                         [("interim", ""), ("final", f"main@{main}")])
        self.assertEqual([a["text"] for a in detail["answers"]],
                         ["Interim 2", "OLD RESULT for both\n예산  😀 [A+B]? finished"])
        self.assertEqual(shared["text"], "Request 20")
        self.assertEqual(shared["answers"][-1]["commit"], detail["answers"][1]["commit"])
        initial, paged = (e for e in events if e["type"] == "history")
        self.assertEqual([i["n"] for i in initial["items"] if i["type"] == "user"], list(range(16, 65)))
        self.assertEqual(paged["items"][0]["n"], 15)
        self.assertEqual(agent.repo.git("show-ref"), refs)

    def test_lookup_preserves_pending_and_clear_changes_conversation(self):
        agent = Agent(os.path.join(self.tmp, "conv"), lang="en")
        agent.submit("Plan my Busan business trip next week")
        agent.submit("R99 keep the budget under 400,000 won")
        self.assertIsNotNone(agent.pending)
        refs = agent.repo.git("show-ref")
        events = self.run_serve(
            {"type": "search", "query": "400,000"},
            {"type": "request_detail", "n": 2},
            {"type": "request_detail", "n": 99},
            {"type": "request_detail", "n": True},
            {"type": "search", "query": " "},
            {"type": "timeline", "before": "main"},
        )
        self.assertEqual(events[-1]["pending"], events[0]["pending"])
        self.assertEqual(events[-1]["pending"]["n"], 2)
        self.assertEqual(agent.repo.git("show-ref"), refs)
        self.assertFalse(any(e["type"] in ("user", "answer", "submitted", "error") for e in events))
        search, detail, *invalid = [e for e in events if e["type"] == "conversation_lookup"]
        self.assertEqual(search["rows"][0]["n"], 2)
        self.assertIn(events[0]["pending"]["question"], [a["text"] for a in detail["answers"]])
        self.assertEqual([e["error"] for e in invalid], ["missing", "request", "query", "page"])
        events = self.run_serve({"type": "clear"}, {"type": "timeline"}, {"type": "search", "query": "Busan"})
        self.assertEqual([e["rows"] for e in events if e["type"] == "conversation_lookup"], [[], []])
        self.assertIsNone(events[-1]["pending"])

    def test_large_bodies_stay_out_of_unrelated_results(self):
        import tracemalloc
        from goa.conversation_lookup import lookup

        agent = Agent(os.path.join(self.tmp, "conv"), lang="en")
        with agent.lock:
            for n in range(1, 33):
                agent.repo.record_answer("final", "x" * 131072 + str(n), "", {"Request": f"req.{n}"},
                                         user_text=f"Question {n}")
        for command in ({"type": "timeline"}, {"type": "request_detail", "n": 1},
                        {"type": "search", "query": "absent"}):
            with self.subTest(command=command):
                tracemalloc.start()
                try:
                    result = lookup(agent, command)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertNotIn("error", result)
                self.assertLess(peak, 2 << 20)

    def test_packed_legacy_original_and_new_answers_on_the_same_reader(self):
        from goa.conversation_lookup import lookup
        from goa.ontology import Claim, REQUEST

        path = os.path.join(self.tmp, "conv")
        writer = Agent(path, lang="en")
        with writer.lock:
            state = writer.repo.read_state("main")
            state.put(Claim("req.1", REQUEST, "Legacy question", "req.1"))
            main = writer.repo.commit_state("main", state, "Legacy request", {})
            writer.repo.record_answer("interim", "Found first", f"main@{main}", {"Request": "req.1"})
            writer.repo.git("gc", "--quiet")
        reader = Agent(path, lang="en")
        detail = {"type": "request_detail", "n": 1}
        self.assertEqual(lookup(reader, detail)["text"], "Legacy question")
        with writer.lock:
            writer.repo.record_answer("final", "Found shared", "", {"Request": "req.1, req.2"})
            writer.repo.record_answer("final", "Found latest\n", "", {"Request": "req.2"},
                                      user_text="Second question\n")
            refs = writer.repo.git("show-ref")
        self.assertEqual([a["text"] for a in lookup(reader, detail)["answers"]], ["Found first", "Found shared"])
        self.assertEqual(lookup(reader, dict(detail, n=2))["text"], "Second question\n")
        search = {"type": "search", "query": "FOUND", "limit": 1}
        page = lookup(reader, search)
        self.assertEqual(page["rows"], [{"n": 2, "question": None, "answer": "Found latest\n"}])
        self.assertEqual(lookup(reader, dict(search, before=page["next_before"]))["rows"],
                         [{"n": 1, "question": None, "answer": "Found shared"}])
        self.assertEqual(writer.repo.git("show-ref"), refs)
        reader.clear()
        self.assertEqual(lookup(reader, detail), {"error": "missing"})
        reader.submit("What is 2 + 3?")
        self.assertEqual(lookup(reader, detail)["text"], "What is 2 + 3?")
        self.assertEqual(lookup(reader, search)["rows"], [])
