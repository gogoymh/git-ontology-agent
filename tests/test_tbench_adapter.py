"""Tests for the Terminal-Bench adapter (benchmarks/terminal_bench) and scripts/tbench_run.sh.

No docker, harbor, model or network: Harbor's results are fake folders written here, and docker and
harbor are small stand-in scripts on PATH.
"""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "benchmarks" / "terminal_bench"
RUN = ROOT / "scripts" / "tbench_run.sh"
sys.path.insert(0, str(BENCH))
import goa_agent  # noqa: E402
import summarize  # noqa: E402

SECRET = "sk-test-not-a-real-key-0123456789"
KEYS = {"date", "goa_commit", "model", "tasks", "resolved", "accuracy", "failed_tasks"}


def trial(task, *, reward=None, exc=None, finished="2026-12-18T01:00:00Z", steps=None):
    out = {"task_name": task, "trial_name": f"{task}__x", "finished_at": finished,
           "verifier_result": None if reward is None else {"rewards": {"reward": reward}},
           "exception_info": None if exc is None else {"exception_type": exc, "exception_message": SECRET}}
    if steps:
        out["step_results"] = steps
    return out


def write_trials(job_dir, trials):
    job_dir = Path(job_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "result.json").write_text(json.dumps({"id": "job", "stats": {}}))  # job level: no task_name
    for i, t in enumerate(trials):
        d = job_dir / f"trial{i}__{t['trial_name'].rsplit('/', 1)[-1]}"
        d.mkdir()
        (d / "result.json").write_text(json.dumps(t))


def clean_env(tmp, **extra):
    """The test process's environment without any GOA/provider setting, and no saved `goa auth` default."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("GOA_") or k.endswith(("_API_KEY", "_TOKEN")) or k in ("TBENCH_DATASET", "HARBOR_BIN"))}
    env.update(GOA_CONFIG=str(Path(tmp) / "no-goa-env"), **extra)
    return env


class SubsetTest(unittest.TestCase):
    def test_ten_unique_tasks_with_a_seeded_header(self):
        text = (BENCH / "subset.txt").read_text(encoding="utf-8")
        tasks = summarize.read_subset(BENCH / "subset.txt")
        self.assertEqual(len(tasks), 10)
        self.assertEqual(len([l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]), 10)
        self.assertIn("20261217", text)
        self.assertIn("terminal-bench@2.0", text)
        for t in tasks:
            self.assertRegex(t, r"^[a-z0-9][a-z0-9._-]*$")

    def test_comments_blank_lines_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "s.txt"
            p.write_text("# head\n\nalpha\n  beta  # note\nalpha\n")
            self.assertEqual(summarize.read_subset(p), ["alpha", "beta"])


class SummarizeTest(unittest.TestCase):
    TASKS = ["ok-a", "ok-b", "timeout-a", "agent-a", "tests-a", "verifier-a", "env-a", "missing-a", "retry-a",
             "noreward-a"]

    def fake_job(self, root):
        write_trials(Path(root) / "jobs" / "job1", [
            trial("ok-a", reward=1.0),
            trial("terminal-bench/ok-b", reward=1),                                   # Hub package name
            trial("timeout-a", reward=0.0, exc="AgentTimeoutError"),
            trial("agent-a", exc="NonZeroAgentExitCodeError"),
            trial("tests-a", reward=0.0),
            trial("verifier-a", exc="RewardFileNotFoundError"),
            trial("env-a", exc="EnvironmentStartError"),
            trial("retry-a", reward=0.0, finished="2026-12-18T01:00:00Z"),
            trial("retry-a", reward=1.0, finished="2026-12-18T02:00:00Z"),              # latest trial wins
            trial("noreward-a", steps=[{"step_name": "s", "exception_info": {"exception_type": "ApiRateLimitError"}}]),
        ])
        return Path(root) / "jobs"

    def test_counts_accuracy_and_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = summarize.summarize(self.TASKS, summarize.load_trials(self.fake_job(tmp)), date="2026-12-18",
                                    goa_commit="abc", model="anthropic:x")
        self.assertTrue(KEYS <= set(s))
        self.assertEqual((s["tasks"], s["resolved"], s["accuracy"]), (10, 3, 0.3))
        self.assertEqual({f["name"]: f["reason"] for f in s["failed_tasks"]}, {
            "timeout-a": "timeout", "agent-a": "agent_error", "tests-a": "test_failed",
            "verifier-a": "verifier_error", "env-a": "environment_error", "missing-a": "not_run",
            "noreward-a": "agent_error"})
        for f in s["failed_tasks"]:
            self.assertEqual(set(f), {"name", "reason"})

    def test_cli_writes_summary_json_without_exception_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            jobs = self.fake_job(tmp)
            subset = Path(tmp) / "subset.txt"
            subset.write_text("\n".join(["# t"] + self.TASKS) + "\n")
            out = Path(tmp) / "out" / "summary.json"
            with contextlib.redirect_stderr(io.StringIO()):
                code = summarize.main(["--jobs", str(jobs), "--subset", str(subset), "--out", str(out),
                                       "--model", "m", "--commit", "c", "--date", "2026-12-18"])
            self.assertEqual(code, 0)
            raw = out.read_text()
        data = json.loads(raw)
        self.assertEqual((data["date"], data["goa_commit"], data["model"], data["resolved"]), ("2026-12-18", "c", "m", 3))
        self.assertNotIn(SECRET, raw)

    def test_dry_run_and_empty_folder(self):
        s = summarize.summarize(["a", "b"], {}, date="d", goa_commit="c", model="dry-run", dry_run=True)
        self.assertEqual((s["tasks"], s["resolved"], s["accuracy"], s["failed_tasks"]), (2, 0, 0.0, []))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(summarize.load_trials(Path(tmp) / "absent"), {})


class CommandTest(unittest.TestCase):
    NASTY = ("Fix the \"parser\" in 'src/a.py'; don't touch $HOME or `rm -rf /`.\n"
             "Second line\twith a tab -- and \\backslash\n-n starts like a flag")

    def test_instruction_is_one_quoted_argument(self):
        cmd = goa_agent.goa_command(self.NASTY)
        words = shlex.split(cmd)
        i = words.index("--")
        self.assertEqual(words[i - 4:i], ["ask", "--json", "--repo", goa_agent.CONV_REPO])
        self.assertEqual(words[i + 1], self.NASTY)
        self.assertIn("goa ask --json", cmd)

    def test_shell_hands_goa_the_exact_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir, logs, work = Path(tmp) / "bin", Path(tmp) / "logs", Path(tmp) / "work"
            bin_dir.mkdir(), work.mkdir()
            fake = bin_dir / "goa"
            fake.write_text(f"#!{sys.executable}\nimport json, os, sys\n"
                            "print(json.dumps({'argv': sys.argv[1:], 'ws': os.environ.get('GOA_WORKSPACE')}))\n")
            fake.chmod(0o755)
            cmd = goa_agent.goa_command(self.NASTY, repo=str(Path(tmp) / "conv" / ".goa"), log_dir=str(logs))
            env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
            out = subprocess.run(["bash", "-c", f"set -o pipefail; {cmd}"], cwd=work, env=env,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(out.returncode, 0, out.stderr)
            got = json.loads((logs / goa_agent.EVENTS_FILE).read_text())
        self.assertEqual(got["argv"][-1], self.NASTY)
        self.assertEqual(got["argv"][:4], ["ask", "--json", "--repo", str(Path(tmp) / "conv" / ".goa")])
        self.assertEqual(os.path.realpath(got["ws"]), os.path.realpath(str(work)))

    def test_install_and_sign_in_commands(self):
        self.assertIn("python3 -m goa install --bin /usr/local/bin", goa_agent.install_command())
        self.assertIn("claude", goa_agent.sign_in_install_command({"GOA_LLM": "claude-code", "GOA_CONFIG": "/none"}))
        self.assertIsNone(goa_agent.sign_in_install_command({"GOA_LLM": "anthropic", "GOA_CONFIG": "/none"}))


class EnvTest(unittest.TestCase):
    def test_only_goa_provider_settings_are_forwarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "env"
            cfg.write_text("GOA_LLM=claude-code\nOPENAI_API_KEY=from-config\n")
            env = {"GOA_CONFIG": str(cfg), "OPENROUTER_API_KEY": SECRET, "GOA_ANTHROPIC_MODEL": "m1",
                   "CLAUDE_CODE_OAUTH_TOKEN": "tok", "AWS_SECRET_ACCESS_KEY": "aws", "PATH": "/bin",
                   "GOA_CLAUDE_BIN": "/evil", "GOA_WRITE": "0", "EMPTY_ONE": ""}
            got = goa_agent.forwarded_env(env)
            label = goa_agent.model_label(env)
        self.assertEqual(got, {"GOA_LLM": "claude-code", "OPENROUTER_API_KEY": SECRET, "GOA_ANTHROPIC_MODEL": "m1",
                               "CLAUDE_CODE_OAUTH_TOKEN": "tok"})
        self.assertEqual(label, "claude-code")
        self.assertEqual(goa_agent.RUN_ENV["GOA_WRITE"], "1")

    def test_model_label_never_echoes_values_that_are_not_specs(self):
        none = {"GOA_CONFIG": "/nonexistent"}
        self.assertEqual(goa_agent.model_label(none), "auto")
        self.assertEqual(goa_agent.model_label(dict(none, GOA_LLM="anthropic", GOA_ANTHROPIC_MODEL="claude-x")),
                         "anthropic:claude-x")
        self.assertEqual(goa_agent.model_label(dict(none, GOA_LLM="openrouter:a/b")), "openrouter:a/b")
        self.assertEqual(goa_agent.model_label(dict(none, GOA_LLM=f"openai:{SECRET} x")), "openai")

    def test_cli_prints_names_not_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, str(BENCH / "goa_agent.py"), "--env-names"], capture_output=True,
                                 text=True, env=clean_env(tmp, OPENAI_API_KEY=SECRET), timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("OPENAI_API_KEY", out.stdout)
        self.assertNotIn(SECRET, out.stdout + out.stderr)


class RunScriptTest(unittest.TestCase):
    def run_script(self, tmp, *args, **env):
        return subprocess.run(["bash", str(RUN), *args], capture_output=True, text=True, timeout=60,
                              env=clean_env(tmp, **env))

    def test_dry_run_writes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_script(tmp, "--dry-run", "--out", str(Path(tmp) / "o"), OPENAI_API_KEY=SECRET)
            self.assertEqual(out.returncode, 0, out.stderr)
            s = json.loads((Path(tmp) / "o" / "summary.json").read_text())
        self.assertTrue(KEYS <= set(s))
        self.assertEqual((s["tasks"], s["resolved"], s["accuracy"], s["model"]), (10, 0, 0.0, "dry-run"))
        self.assertRegex(s["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(s["goa_commit"], r"^([0-9a-f]{40}|unknown)$")
        self.assertIn("harbor run -d terminal-bench@2.0 -a goa_agent:GoaAgent", out.stdout)
        self.assertNotIn(SECRET, out.stdout + out.stderr)

    def test_dry_run_uses_the_configured_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_script(tmp, "--dry-run", "--out", str(Path(tmp) / "o"), GOA_LLM="anthropic",
                                  GOA_MODEL="claude-sonnet-5-5")
            self.assertEqual(out.returncode, 0, out.stderr)
            s = json.loads((Path(tmp) / "o" / "summary.json").read_text())
        self.assertEqual(s["model"], "anthropic:claude-sonnet-5-5")

    def test_usage_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_script(tmp, "--help").returncode, 0)
            missing = self.run_script(tmp)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("--out", missing.stderr)

    def fake_bin(self, tmp, docker_ok=True, harbor=True):
        bin_dir = Path(tmp) / "bin"
        bin_dir.mkdir()
        (bin_dir / "docker").write_text(f"#!/bin/sh\nexit {0 if docker_ok else 1}\n")
        if harbor:  # writes one trial per -i task (the plain name, not the */name pattern) like Harbor would
            (bin_dir / "harbor").write_text(textwrap.dedent(f"""\
                #!{sys.executable}
                import json, os, sys
                a = sys.argv[1:]
                assert os.environ["PYTHONPATH"].split(os.pathsep)[0].endswith("terminal_bench")
                job = os.path.join(a[a.index("-o") + 1], a[a.index("--job-name") + 1])
                tasks = [a[i + 1] for i, x in enumerate(a) if x == "-i" and "/" not in a[i + 1]]
                for n, t in enumerate(tasks):
                    d = os.path.join(job, t + "__t")
                    os.makedirs(d)
                    res = {{"rewards": {{"reward": 1.0 if n < 3 else 0.0}}}}
                    with open(os.path.join(d, "result.json"), "w") as f:
                        json.dump({{"task_name": t, "verifier_result": res, "exception_info": None}}, f)
                """))
        for f in bin_dir.iterdir():
            f.chmod(0o755)
        return f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"

    def test_missing_docker_daemon_or_harbor_fails_with_a_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_script(tmp, "--out", str(Path(tmp) / "o"), PATH=self.fake_bin(tmp, docker_ok=False))
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("docker", out.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_script(tmp, "--out", str(Path(tmp) / "o"), PATH=self.fake_bin(tmp, harbor=False),
                                  HARBOR_BIN=str(Path(tmp) / "no-harbor"))
            self.assertNotEqual(out.returncode, 0)
            self.assertIn("harbor is not installed", out.stderr)

    def test_real_run_summarizes_harbor_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.run_script(tmp, "--out", str(Path(tmp) / "o"), PATH=self.fake_bin(tmp), GOA_LLM="gemini")
            self.assertEqual(out.returncode, 0, out.stderr)
            s = json.loads((Path(tmp) / "o" / "summary.json").read_text())
        self.assertEqual((s["tasks"], s["resolved"], s["accuracy"], s["model"]), (10, 3, 0.3, "gemini"))
        self.assertEqual({f["reason"] for f in s["failed_tasks"]}, {"test_failed"})
        self.assertEqual(len(s["failed_tasks"]), 7)


class HarborOptionalTest(unittest.TestCase):
    def test_module_loads_without_harbor(self):
        out = subprocess.run([sys.executable, "-c", "import sys; sys.modules['harbor'] = None; "
                              f"sys.path.insert(0, {str(BENCH)!r}); import goa_agent; print(goa_agent.GoaAgent.name())"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "goa")
        self.assertRegex((ROOT / "pyproject.toml").read_text(), re.compile(r"^dependencies = \[\]$", re.M))


if __name__ == "__main__":
    unittest.main()
