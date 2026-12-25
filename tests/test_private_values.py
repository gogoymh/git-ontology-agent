"""No personal number, password or token reaches a file of the conversation, by any way in; ordinary text stays."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from goa import mock
from goa.agent import Agent
from goa.intake import redact
from tests.spec_talk import Talk
from unittest import mock as um

ROOT = Path(__file__).resolve().parent.parent
# Made up, and put together here so that no scanner takes this file for a leak: what is said -> the part to be gone.
_X = "aB3dE" * 8
SECRETS = {
    "900101-" + "1234568": "1234568", "4111 1111 " + "1111 1111": "1111 1111", "비밀번호: " + "hunter2Secret": "hunter2Secret",
    "password=" + "Tr0ub4dor&3": "Tr0ub4dor", "postgres://admin:" + "s3cretPw@db.example.com/x": "s3cretPw",
    "sk_" + "live_" + _X[:24]: _X[:24], "glpat-" + _X[:20]: _X[:20], "npm_" + _X[:36]: _X[:36], "hf_" + _X[:34]: _X[:34],
    "Authorization: Bearer " + _X[:30]: _X[:30],
    "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + _X + "xyz": _X}
ORDINARY = ("주문번호 1234-5678-9012-3456 확인해줘", "비밀번호 정책을 정리해줘", "password reset page", "2026-12-25 회의 01012345678",
            "900101-1234567 자리 번호", "수량 9001011234567개")


def stored(folder):
    """Every byte the conversation in `folder` keeps: its files, and its Git objects unpacked."""
    out = []
    for top, _, names in os.walk(folder):
        out += [Path(top, n).read_bytes() for n in names]
        if top.endswith(".git"):
            out.append(subprocess.run(["git", "-C", top, "cat-file", "--batch-all-objects", "--batch"], capture_output=True).stdout)
    return b"\0".join(out)


class Patterns(unittest.TestCase):
    def test_ordinary_text_stays(self):
        for text in ORDINARY:
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_each_is_masked(self):
        for text, gone in SECRETS.items():
            with self.subTest(text=text[:8]):
                self.assertNotIn(gone, redact("메모 " + text + " 끝"))

    def test_a_long_message_is_read_in_a_moment(self):
        for part in ("1", "1-", "password", "eyJ", "a.", "postgres://", "Bearer ", "4111 "):
            text = part * (200_000 // len(part))
            t = time.process_time()
            redact(text)
            self.assertLess(time.process_time() - t, 3, part)


class EveryWayIn(unittest.TestCase):
    def test_offline_and_after_a_restart(self):
        talk = Talk(self)
        for text in SECRETS:
            talk.say("견적서: 수량 20개, 단가 15000원 " + text)
        talk.agent = Agent(talk.path, lang="ko")
        talk.say("이거 저장해줘 " + " ".join(SECRETS))
        kept = stored(talk.path)
        self.assertGreater(len(kept), 1000)
        for text, gone in SECRETS.items():
            self.assertNotIn(gone.encode(), kept, text[:8])
        self.assertEqual(talk.values()["invoice.total"], 330000)

    def test_online(self):
        env = {k: v for k, v in os.environ.items() if k not in mock.FAKE_KEYS and not k.startswith("GOA_")}
        with um.patch.dict(os.environ, {**env, "GOA_ENV_FILE": os.devnull}, clear=True), mock.session() as sim:
            talk = Talk(self)
            agent = Agent(talk.path + "-online", llm="anthropic", decision="typesafe", lang="en")
            for text in SECRETS:
                agent.submit("Plan my Busan business trip next week, " + text)
                agent.run()
            seen = stored(talk.path + "-online") + repr(sim.calls).encode()
        for text, gone in SECRETS.items():
            self.assertNotIn(gone.encode(), seen, text[:8])

    def test_serve_and_mcp(self):
        talk = Talk(self)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(PYTHONPATH=str(ROOT), GOA_ENV_FILE=os.devnull, GOA_CONFIG=talk.path + "-config", GOA_LOG="debug")
        said = "Quote: 20 units at 15000 won. " + " ".join(SECRETS)
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "goa_ask", "arguments": {"messages": [said]}}}
        start = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                                                               "clientInfo": {"name": "t", "version": "1"}}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        for way, lines in (("serve", [{"type": "submit", "text": said}]), ("mcp", [*start, call])):
            with self.subTest(way=way):
                path = f"{talk.path}-{way}"
                p = subprocess.run([sys.executable, "-m", "goa", way, "--repo", path, "--llm", "offline", "--decision", "local", "--lang", "en"],
                                   input="".join(json.dumps(x) + "\n" for x in lines), capture_output=True, text=True, env=env,
                                   cwd=os.path.dirname(talk.path), timeout=60)
                self.assertEqual(p.returncode, 0, p.stderr[-500:])
                self.assertIn("330,000", p.stdout)
                everything = stored(path) + p.stdout.encode() + p.stderr.encode()
                for text, gone in SECRETS.items():
                    self.assertNotIn(gone.encode(), everything, text[:8])


if __name__ == "__main__":
    unittest.main()
