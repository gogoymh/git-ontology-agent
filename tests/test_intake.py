"""What a message goes through first: keys are masked, a long one is read in part, two jobs are told apart."""
import os
import subprocess
import time
import unittest
from pathlib import Path

from goa.agent import Agent
from goa.intake import READ_CHARS, redact
from tests.spec_talk import SPECS, Talk, request

QUOTE = "견적서: 수량 20개, 단가 15000원"
KEYS = {"anthropic": "sk-ant-api03-" + "Ab1" * 30, "openai": "sk-proj-" + "Ab1" * 14, "github": "ghp_" + "Zz9" * 12,
        "aws": "AKIA" + "ABCD1234" * 2, "google": "AIza" + "Ab1cd" * 7}


class SecretTest(unittest.TestCase):
    def assertClean(self, path):
        for folder, _, files in os.walk(path):
            data = [Path(folder, f).read_bytes() for f in files]
            if folder.endswith(".git"):
                data.append(subprocess.run(["git", "-C", folder, "cat-file", "--batch-all-objects", "--batch"],
                                           stdout=subprocess.PIPE, check=True).stdout)
            for name, key in KEYS.items():
                self.assertFalse(any(key.encode() in d for d in data), f"{name} key in {folder}")

    def test_no_key_reaches_git_or_a_file(self):
        talk = Talk(self, f"{QUOTE}, 키 {KEYS['anthropic']}", f"수량을 30개로 바꿔줘 {KEYS['github']}",
                    f"이 토큰 저장해줘 {KEYS['aws']}", f"토큰은{KEYS['openai']}이고 {KEYS['google']}야")
        self.assertEqual(talk.values()["invoice.total"], 495000)
        self.assertClean(talk.path)

    def test_the_user_is_told_once(self):
        told = Talk(self).say(f"{QUOTE}, 키 {KEYS['anthropic']}")
        self.assertEqual(told.count("비밀키"), 1)
        self.assertNotIn("비밀키", Talk(self).say(QUOTE))

    def test_a_restarted_conversation(self):
        talk = Talk(self)
        talk.agent.submit(f"{QUOTE} {KEYS['github']}")
        talk.agent = Agent(talk.path, lang="ko")
        talk.agent.run()
        self.assertEqual(talk.values()["invoice.total"], 330000)
        self.assertClean(talk.path)

    def test_what_is_written_past_submit(self):
        """The last look right before a commit: a claim a skill made itself."""
        from goa.ontology import FINDING, Claim
        talk = Talk(self, QUOTE)
        repo = talk.agent.repo
        repo.branch("req/9", "main")
        state = repo.read_state("req/9")
        state.put(Claim("note.key", FINDING, {"a": ['say "' + KEYS["aws"] + '"']}, "req.9"))
        repo.commit_state("req/9", state, f"note {KEYS['github']}", {"Request": "req.9"})
        self.assertClean(talk.path)
        self.assertIsNotNone(repo.read_state("req/9").get("note.key"))

    def test_plain_sentences_are_no_keys(self):
        for text in ("sk-learn-pipeline-with-long-name 비교해줘", "ask-anything-about-the-monthly-budget-2026",
                     "ghp_ 로 시작하는 토큰이 뭐야?", "AKIA로 시작하는 키는 어디서 만들어?", "비밀번호를 바꾸는 방법 알려줘",
                     "the password = short", "수량 1234567890123456789012345개", "https://example.com/task-12345678901234567890",
                     "MAKIAABCD1234ABCD1234 부품"):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_keys_next_to_korean_and_blocks(self):
        for name, key in KEYS.items():
            with self.subTest(key=name):
                self.assertNotIn(key, redact(f"키는{key}입니다"))
        block = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc123\n-----END RSA PRIVATE KEY-----"
        self.assertNotIn("MIIEabc123", redact(f"이거 {block} 끝"))
        self.assertNotIn("hunter2hunter2", redact("OPENAI_API_KEY=hunter2hunter2"))


class LongMessageTest(unittest.TestCase):
    def test_accepted_in_time_and_kept_whole(self):
        for filler in ("가", "1", "1,", "수량 ", "a", "만", "말고 ", "ghp_", " 10%", "그리고 ", "\n"):
            with self.subTest(filler=filler):
                talk = Talk(self)
                text = (QUOTE + " " + (filler * 200000)[:200000]).strip()
                t0 = time.process_time()
                told = talk.submit(text)
                self.assertLess(time.process_time() - t0, 3)
                if len(text) > READ_CHARS:
                    self.assertIn(f"{READ_CHARS:,}자", told)
                self.assertEqual(talk.agent.repo.read_state("req/1").get("req.1").value, text)
                if filler != "말고 ":  # "15000원 말고" turns that price down
                    self.assertEqual(talk.agent.repo.read_state("req/1").get("invoice.price").value, 15000)

    def test_split_first_as_serve_does(self):
        """A front end splits a message and submits each part: nothing is lost, and no key is cut in two."""
        for text in (f"행사 60명 준비해줘. 그리고 {QUOTE} " + "가" * 20000 + KEYS["github"],
                     QUOTE + " " + "가" * (READ_CHARS - 40) + KEYS["github"] + "나" * 9000):
            talk = Talk(self)
            parts = talk.agent.split_intents(text)
            told = " ".join(talk.submit(p) for p in parts)
            self.assertIn("비밀키", told)
            self.assertIn("자까지만", told)
            last = talk.agent.repo.read_state(f"req/{len(parts)}").get(f"req.{len(parts)}").value
            self.assertTrue(last.endswith(redact(text)[-9000:]))
            self.assertNotIn("Zz9", last)

    def test_a_normal_message_has_no_notice(self):
        self.assertNotIn("자까지만", Talk(self).say(QUOTE))


class TwoJobsTest(unittest.TestCase):
    def test_every_spec_with_another(self):
        """Each half comes out as it does alone."""
        names = list(SPECS)
        alone = {}
        for lang, join in (("ko", ". 그리고 "), ("en", ". And also ")):
            for i, a in enumerate(names):
                b = names[(i + 5 + 4 * (lang == "en")) % len(names)]
                with self.subTest(pair=(a, b), lang=lang):
                    got = Talk(self, request(a, lang) + join + request(b, lang), lang=lang).values()
                    for n in (a, b):
                        if (n, lang) not in alone:
                            alone[n, lang] = Talk(self, request(n, lang), lang=lang).values()
                        self.assertEqual({k: got.get(k) for k in alone[n, lang]}, alone[n, lang])

    def test_not_split(self):
        for text in ("수량을 30개로 바꿔줘. 그리고 단가는 2만원으로", "견적서: 수량 20개. 그리고 단가 15000원",
                     "행사 준비 견적 바꿔줘. 그리고 예산 100만원"):
            with self.subTest(text=text):
                self.assertEqual(Talk(self).agent.split_intents(text), [text])

    def test_mixed_values_are_asked_about(self):
        talk = Talk(self)
        told = talk.say("대출 3억원 수량 20개 단가 15000원 견적서 금리 4%")
        self.assertIn("나눠", told)
        self.assertEqual(talk.values(), {})


if __name__ == "__main__":
    unittest.main()
