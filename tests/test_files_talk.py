"""GOA-46: what GOA says about the user's files is what is in them, and files are applied, dropped and taken back by a word."""
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock

from goa import Agent, filework, landing, oauth
from goa import agent as agent_module
from goa.decision import LocalDecision
from tests.gitrepo import git, make_repo

LINES = "".join(f"l{i}\n" for i in range(12))


class Talk(unittest.TestCase):
    """A scripted model that changes the files each step is told to; everything else is GOA's."""
    files = {"a.txt": LINES, "b.txt": "bee\n"}
    vcs, lang = True, "ko"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="goa-files-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ws = os.path.join(self.tmp, "ws")
        os.mkdir(self.ws)
        if self.vcs:
            make_repo(self.ws, self.files)
        else:
            for name, text in self.files.items():
                self.write(name, text)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        env.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(self.tmp, "cfg"), GOA_CLAUDE_BIN="goa-test-claude", GOA_AGENTS_MD="0", GOA_DEFAULT_MCP="0")
        for p in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(oauth, "runner", self.model)):
            p.start()
            self.addCleanup(p.stop)
        self.steps, self.act, self.claims = 0, {}, []
        self.a = self.agent()

    def agent(self, at=""):
        return Agent(os.path.join(self.ws, at, ".goa"), llm="claude-code", decision=LocalDecision(), lang=self.lang)

    def model(self, argv, stdin, timeout, cwd, env, **_):
        def reply(body):
            return 0, json.dumps({"is_error": False, "result": json.dumps(body), "structured_output": body}), ""
        if not argv[argv.index("--system-prompt") + 1].startswith("You are the worker"):
            return 0, json.dumps({"is_error": False, "result": ""}), ""
        if "\nNew message: " in stdin:
            return reply({"claims": []})
        self.steps += 1
        for name, text in self.act.items():
            path = os.path.join(cwd, name)
            if text is None:
                os.unlink(path)
            elif isinstance(text, tuple):
                with open(path, encoding="utf-8") as f:
                    body = f.read()
                self.write(name, body.replace(*text), cwd)
            else:
                self.write(name, text, cwd)
        self.act = {}
        return reply({"done": True, "remaining": [], "claims": self.claims})

    def write(self, name, text, at=""):
        path = os.path.join(at or self.ws, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read(self, name):
        try:
            with open(os.path.join(self.ws, name), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def say(self, text, mid=None, **act):
        self.act = {k.replace("_", "."): v for k, v in act.items()}
        out = self.a.submit(text)
        if mid:
            out += self.a.tick()
            mid()
        return "\n".join(x.text for x in out + self.a.run())

    def quiet(self, text):
        steps = self.steps
        said = self.say(text)
        self.assertEqual(self.steps, steps, f"{text}: the model was asked: {said}")
        return said

    def work(self, n):
        return self.a.repo.read_state("main").get(f"{filework.PREFIX}{n}")


class Truth(Talk):


    def test_the_words_of_the_model_do_not_hide_what_happened(self):
        with mock.patch.object(self.a.responder, "write", lambda facts: "a.txt를 다 고쳤습니다."):
            self.assertIn("바뀐 파일이 없습니다", self.say("a.txt 고쳐줘"))
            self.assertIn("바꾼 파일: a.txt", self.say("a.txt 고쳐줘", a_txt="x\n"))
            self.assertNotIn("파일이 없습니다", self.say("a.txt가 무슨 내용인지 설명해줘"))


if __name__ == "__main__":
    unittest.main()
