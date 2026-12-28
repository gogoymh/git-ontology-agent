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
    def test_what_did_not_land_is_no_confirmed_claim_until_it_does(self):
        self.claims = [{"id": "files.a", "type": "Finding", "value": "a.txt fixed", "label": "a", "depends_on": [], "evidence": "verified"}]
        said = self.say("a.txt 고쳐줘", mid=lambda: git(self.ws, "checkout", "-q", "-b", "other"), a_txt="GOA\n")
        for part in ("a.txt", "main", "other", "보관"):
            self.assertIn(part, said)
        main = self.a.repo.read_state("main")
        self.assertIsNone(main.get("files.a"))
        self.assertEqual((self.work(1).status, self.work(1).value["why"]), ("in_progress", "branch"))
        git(self.ws, "checkout", "-q", "main")
        self.a = self.agent()
        self.quiet("적용해줘")
        main = self.a.repo.read_state("main")
        self.assertEqual((self.read("a.txt"), main.get("files.a").value, self.work(1).status, self.work(1).from_), ("GOA\n", "a.txt fixed", "confirmed", "req.2"))

    def test_cut_off_between_the_files_and_the_record_of_them(self):
        def die(*args, **kw):
            raise KeyboardInterrupt
        with mock.patch.object(agent_module.filework, "record", die), self.assertRaises(KeyboardInterrupt):
            self.say("a.txt 고쳐줘", a_txt="GOA\n")
        self.assertEqual(self.read("a.txt"), "GOA\n")
        self.a = self.agent()
        self.a.run()
        self.assertEqual((self.a.open_tasks(), self.read("a.txt"), git(self.ws, "status", "--porcelain")), ([], "GOA\n", ""))
        self.assertEqual((self.work(1).value["state"], self.work(1).value["files"][0][:2]), ("applied", ["M", "a.txt"]))
        self.quiet("되돌려줘")
        self.assertEqual(self.read("a.txt"), LINES)

    def test_the_words_of_the_model_do_not_hide_what_happened(self):
        with mock.patch.object(self.a.responder, "write", lambda facts: "a.txt를 다 고쳤습니다."):
            self.assertIn("바뀐 파일이 없습니다", self.say("a.txt 고쳐줘"))
            self.assertIn("바꾼 파일: a.txt", self.say("a.txt 고쳐줘", a_txt="x\n"))
            self.assertNotIn("파일이 없습니다", self.say("a.txt가 무슨 내용인지 설명해줘"))

    def test_many_files_are_counted(self):
        said = self.say("파일을 만들어줘", **{f"n{i}_txt": "x\n" for i in range(20)})
        self.assertIn("외 14개", said)
        self.assertNotIn("n19.txt", said)

    def test_an_ignored_file_that_changed_is_told(self):
        self.write(".gitignore", ".env\n")
        self.write(".env", "KEY=1\n")
        self.assertRegex(self.say("a.txt 고쳐줘", **{"a_txt": "x\n", "_env": "KEY=2\n"}), r"\.env.*원본에는 넣지 않")
        self.assertEqual(self.read(".env"), "KEY=1\n")

    def test_a_key_goes_in_without_a_commit_when_the_user_says_so(self):
        key = "ghp_" + "a1B2c3D4e5" * 3
        said = self.say("conf.py 만들어줘", conf_py=f"x = 1\nT = '{key}'\n")
        self.assertIn("conf.py 2번째 줄", said)
        self.assertNotIn(key, said + self.quiet("diff 보여줘"))
        self.assertIsNone(self.read("conf.py"))
        self.quiet("적용해줘")
        self.assertIn(key, self.read("conf.py"))
        self.assertNotIn(key, git(self.ws, "log", "-p", "HEAD"))


class Turning(Talk):
    def test_back_and_again_step_by_step(self):
        self.say("a.txt 고쳐줘", a_txt=("l1\n", "ONE\n"))
        self.say("a.txt 고쳐줘", a_txt=("l5\n", "TWO\n"))
        one, two = LINES.replace("l1\n", "ONE\n"), LINES.replace("l1\n", "ONE\n").replace("l5\n", "TWO\n")
        for text, want in (("되돌려줘", one), ("되돌려줘", LINES), ("다시 적용해줘", one), ("전부 되돌려줘", LINES)):
            self.quiet(text)
            self.assertEqual(self.read("a.txt"), want, text)
        self.quiet("두 번째 요청에서 바꾼 파일 다시 적용해줘")
        self.assertIn(self.read("a.txt"), (one, two, LINES.replace("l5\n", "TWO\n")))
        self.assertEqual(git(self.ws, "status", "--porcelain"), "")
        self.assertIn("되돌릴 파일 변경이 없습니다", self.quiet("전부 되돌려줘") and self.quiet("파일 되돌려줘"))

    def test_a_value_is_not_taken_for_a_file(self):
        self.say("견적서: 수량 20개, 단가 15000원")
        self.say("a.txt 고쳐줘", a_txt="x\n")
        self.say("수량을 20으로 되돌려줘")
        self.assertEqual(self.read("a.txt"), "x\n")

    def test_an_offer_just_made_comes_before_a_held_file(self):
        self.say("견적서: 수량 20개, 단가 15000원")
        self.say("a.txt 고치고 적용하기 전에 먼저 보여줘", a_txt="x\n")
        self.say("수량이 30개면 얼마야?")
        self.say("적용해줘")
        self.assertEqual((self.read("a.txt"), {c.id: c.value for c in self.a.repo.read_state("main")}["invoice.qty"]), (LINES, 30))
        self.quiet("파일에 적용해줘")
        self.assertEqual(self.read("a.txt"), "x\n")

    def test_a_held_or_clashing_edit_holds_up_no_other_request(self):
        self.say("a.txt 고쳐줘", mid=lambda: self.write("a.txt", "mine\n"), a_txt="x\n")
        self.assertEqual(self.work(1).status, "conflict")
        self.say("b.txt 고치고 적용하기 전에 먼저 보여줘", b_txt="y\n")
        self.say("견적서: 수량 20개, 단가 15000원")
        self.say("a2.txt 만들어줘", a2_txt="new\n")
        self.assertEqual((self.a.open_tasks(), self.read("a2.txt")), ([], "new\n"))
        self.assertEqual({c.id: c.value for c in self.a.repo.read_state("main")}["invoice.qty"], 20)

    def test_not_while_the_user_is_merging(self):
        self.say("a.txt 고쳐줘", a_txt="x\n")
        self.write(".git/MERGE_HEAD", git(self.ws, "rev-parse", "HEAD") + "\n")
        self.assertIn("병합", self.quiet("되돌려줘"))
        self.assertEqual(self.read("a.txt"), "x\n")


class English(Talk):
    lang = "en"

    def test_discard_it_names_the_work_once(self):
        self.claims = [{"id": "plan.x", "type": "Decision", "value": "ok", "label": "x", "depends_on": []}]
        self.say("think of a plan")
        self.assertNotIn("the the", self.say("discard it"))

    def test_the_folder_a_name_is_read_from(self):
        os.makedirs(os.path.join(self.ws, "pkg"))
        self.a = self.agent("pkg")
        self.assertIn("Added: n.txt.", self.say("create n.txt", n_txt="x\n"))
        self.assertEqual(self.read("pkg/n.txt"), "x\n")
        self.assertIn("n.txt was not there before", self.quiet("what was in n.txt before?"))


class NoGit(Talk):
    vcs = False

    def test_a_folder_too_large_is_told_once(self):
        with mock.patch.object(landing, "PLAIN_FILES", 1):
            first, second = self.say("a.txt 고쳐줘", a_txt="x\n"), self.say("b.txt 고쳐줘", b_txt="y\n")
        self.assertIn("되돌릴 수 없습니다", first)
        self.assertNotIn("되돌릴 수 없습니다", second)
        self.assertEqual((self.read("a.txt"), self.read("b.txt")), ("x\n", "y\n"))


class Reading(unittest.TestCase):
    def test_words_that_ask_for_a_look_first(self):
        for text in ("a.txt 고치고 적용하기 전에 보여줘", "b.py 수정하되 아직 반영하지 마", "fix it but don't apply it yet", "show me before you apply it"):
            self.assertTrue(filework.wants_look([text]), text)
        for text in ("a.txt 고쳐서 적용해줘", "할인 적용해줘", "apply the discount before tax", "쿠폰이 적용되는 코드 고쳐줘"):
            self.assertFalse(filework.wants_look([text]), text)

    def test_every_reader_is_quick_on_long_repeated_text(self):
        readers = [v for k, v in vars(filework).items() if hasattr(v, "pattern") and k.startswith("_")] + [re.compile(filework._NAME)]
        self.assertGreater(len(readers), 10)
        for piece in ("a.b", "a", "파일 ", "바꾼 내용 ", "적용하기 전에 ", "which file ", "첫 번째 ", "show me the "):
            text = piece * (20000 // len(piece))
            for r in readers:
                began = time.process_time()
                r.search(text)
                self.assertLess(time.process_time() - began, 3, (piece, r.pattern[:40]))


if __name__ == "__main__":
    unittest.main()
