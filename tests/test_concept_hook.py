import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "scripts" / "concept_hook.py"


class ConceptHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="goa-concept-hook-"))
        self._git("init", "-q")
        self._git("config", "user.email", "test@example.com")
        self._git("config", "user.name", "Test")
        for rel in (
            "Git Ontology Agent.html",
            "CLAUDE.md",
            "AGENTS.md",
            "pyproject.toml",
            ".gitignore",
            ".claude/settings.json",
            ".agents/hooks.json",
            "scripts/concept_hook.py",
        ):
            src = ROOT / rel
            dst = self.tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        self._git("add", ".")
        self._git("commit", "-q", "-m", "init")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _git(self, *args):
        res = subprocess.run(
            ["git", "-C", str(self.tmp), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout.strip()

    def _run_hook(self, mode, payload=None, extra_env=None, cwd=None):
        env = dict(os.environ)
        env["GOA_CONCEPT_HOOK_DIR"] = str(self.tmp)
        env.pop("CLAUDE_PROJECT_DIR", None)
        if extra_env:
            env.update(extra_env)
        stdin_text = json.dumps(payload) if payload is not None else ""
        return subprocess.run(
            [sys.executable, str(self.tmp / "scripts" / "concept_hook.py"), mode],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(cwd or self.tmp),
            env=env,
        )

    def test_real_repo_verify_passes(self):
        res = subprocess.run(
            [sys.executable, str(HOOK), "verify"],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ok concept_hook", res.stdout)

    def test_verify_in_a_session_of_the_parent_repository(self):
        # a session opened in the repository that holds GOA as a submodule names that repository, not GOA
        parent = Path(tempfile.mkdtemp(prefix="goa-concept-parent-"))
        self.addCleanup(shutil.rmtree, parent, True)
        (parent / "CLAUDE.md").write_text("parent\n")
        env = {k: v for k, v in os.environ.items() if k != "GOA_CONCEPT_HOOK_DIR"}
        env["CLAUDE_PROJECT_DIR"] = str(parent)
        res = subprocess.run([sys.executable, str(HOOK), "verify"], capture_output=True, text=True,
                             cwd=str(ROOT), env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ok concept_hook", res.stdout)

    def test_session_start_injects_reminder_and_records_base(self):
        c_res = self._run_hook("claude-start", {})
        self.assertEqual(c_res.returncode, 0)
        self.assertIn("Git Ontology Agent.html", c_res.stdout)
        self.assertIn("CLAUDE.md", c_res.stdout)

        a_res = self._run_hook("agy-start", {}, cwd=self.tmp / ".agents")
        self.assertEqual(a_res.returncode, 0)
        out = json.loads(a_res.stdout)
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("Git Ontology Agent.html", msg)
        base_file = self.tmp / ".git" / "goa-concept-check.base"
        self.assertTrue(base_file.exists())
        self.assertEqual(base_file.read_text(encoding="utf-8").strip(), self._git("rev-parse", "HEAD"))

    def test_clean_turn_allows_stop_without_blocking(self):
        self._run_hook("claude-start", {})
        c_res = self._run_hook("claude-stop", {"stop_hook_active": False})
        self.assertEqual(c_res.returncode, 0)
        self.assertEqual(c_res.stderr, "")

        a_res = self._run_hook("agy-stop", {"continuationActive": False, "terminationReason": "NO_TOOL_CALL"})
        self.assertEqual(a_res.returncode, 0)
        self.assertEqual(json.loads(a_res.stdout), {"decision": ""})

    def test_dirty_tree_blocks_once_then_allows_for_claude_and_agy(self):
        self._run_hook("claude-start", {})
        (self.tmp / "feature.py").write_text("x = 1\n", encoding="utf-8")

        first = self._run_hook("claude-stop", {"stop_hook_active": False})
        self.assertEqual(first.returncode, 2)
        self.assertIn("Git Ontology Agent.html", first.stderr)
        self.assertIn("feature.py", first.stderr)

        second = self._run_hook("claude-stop", {"stop_hook_active": True})
        self.assertEqual(second.returncode, 0)

        # Modify again -> triggers review for the new snapshot on Antigravity too
        (self.tmp / "feature.py").write_text("x = 2\n", encoding="utf-8")
        agy_first = self._run_hook(
            "agy-stop",
            {"continuationActive": False, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True},
            cwd=self.tmp / ".agents",
        )
        self.assertEqual(agy_first.returncode, 0)
        agy_out = json.loads(agy_first.stdout)
        self.assertEqual(agy_out["decision"], "continue")
        self.assertIn("Git Ontology Agent.html", agy_out["reason"])

        agy_second = self._run_hook(
            "agy-stop",
            {"continuationActive": True, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True},
            cwd=self.tmp / ".agents",
        )
        self.assertEqual(agy_second.returncode, 0)
        self.assertEqual(json.loads(agy_second.stdout), {"decision": ""})

    def test_committed_change_still_triggers_concept_review_once(self):
        self._run_hook("claude-start", {})
        (self.tmp / "committed.py").write_text("y = 1\n", encoding="utf-8")
        self._git("add", "committed.py")
        self._git("commit", "-q", "-m", "feat: add y")

        # Working tree is clean, but HEAD moved ahead of session base -> must still review once!
        first = self._run_hook("claude-stop", {"stop_hook_active": False})
        self.assertEqual(first.returncode, 2)
        self.assertIn("committed.py", first.stderr)

        # Next stop with unchanged HEAD is already reviewed -> allowed
        second = self._run_hook("claude-stop", {"stop_hook_active": False})
        self.assertEqual(second.returncode, 0)

    def test_agy_background_or_user_cancel_never_blocks(self):
        self._run_hook("agy-start", {})
        (self.tmp / "work.py").write_text("z = 1\n", encoding="utf-8")

        bg = self._run_hook("agy-stop", {"fullyIdle": False, "terminationReason": "NO_TOOL_CALL"})
        self.assertEqual(json.loads(bg.stdout), {"decision": ""})

        canceled = self._run_hook("agy-stop", {"fullyIdle": True, "terminationReason": "USER_CANCELED"})
        self.assertEqual(json.loads(canceled.stdout), {"decision": ""})

    def test_hard_violation_runtime_dependency_or_spec_edit_is_caught(self):
        self._run_hook("claude-start", {})
        pyproject = self.tmp / "pyproject.toml"
        pyproject.write_text(
            pyproject.read_text(encoding="utf-8").replace("dependencies = []", 'dependencies = ["requests"]'),
            encoding="utf-8",
        )
        verify = self._run_hook("verify")
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("runtime dependencies", verify.stderr)

        stop = self._run_hook("claude-stop", {"stop_hook_active": False})
        self.assertEqual(stop.returncode, 2)
        self.assertIn("CONCEPT GUARD VIOLATION", stop.stderr)


if __name__ == "__main__":
    unittest.main()
