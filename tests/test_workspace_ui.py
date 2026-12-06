"""PRE-2301: the terminal UI names the folder GOA works on, and its first build does not fill the screen with npm."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from goa import cli

ROOT = Path(__file__).resolve().parent.parent


class Ready(unittest.TestCase):
    def ready(self, **env):
        tmp = tempfile.mkdtemp(prefix="goa-ws-")
        self.addCleanup(shutil.rmtree, tmp, True)
        environ = {k: v for k, v in os.environ.items() if not k.startswith("GOA_")}
        environ.update(GOA_ENV_FILE=os.devnull, GOA_CONFIG=os.path.join(tmp, "config"), PYTHONPATH=str(ROOT), **env)
        repo = os.path.join(tmp, "session", "goa", ".goa")
        p = subprocess.run([sys.executable, "-m", "goa", "serve", "--lang", "en", "--llm", "offline", "--decision", "local",
                            "--repo", repo], input="", capture_output=True, text=True, env=environ, cwd=tmp, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.splitlines()[0]), tmp

    def test_ready_names_the_workspace_from_goa_workspace(self):
        project = tempfile.mkdtemp(prefix="goa-project-")
        self.addCleanup(shutil.rmtree, project, True)
        ready, _ = self.ready(GOA_WORKSPACE=project)
        self.assertEqual(ready["type"], "ready")
        self.assertEqual(ready["workspace"], os.path.abspath(project))

    def test_without_it_the_workspace_is_the_folder_holding_goa(self):
        ready, tmp = self.ready()
        self.assertEqual(os.path.realpath(ready["workspace"]), os.path.realpath(os.path.join(tmp, "session", "goa")))


class FirstBuild(unittest.TestCase):
    NOISE = "> goa-ui@0.1.0 prepare\n> node scripts/clean-dist.mjs && tsc -p .\n\nadded 47 packages in 2s\n"

    def build(self, code, entry):
        done = subprocess.CompletedProcess([], code, stdout=self.NOISE, stderr="npm ERR! boom\n" if code else "")
        with mock.patch.object(cli.subprocess, "run", return_value=done) as run, \
                mock.patch.object(cli, "_ui_entry", lambda: entry), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            got = cli._build_ui("/usr/bin/npm")
        self.assertIn("--loglevel=error", run.call_args.args[0])
        self.assertTrue(run.call_args.kwargs.get("capture_output"))
        return got, out.getvalue(), err.getvalue()

    def test_a_build_that_works_leaves_no_npm_output(self):
        got, out, err = self.build(0, "/x/ui/dist/cli.js")
        self.assertEqual(got, "/x/ui/dist/cli.js")
        self.assertNotIn("added 47 packages", out + err)
        self.assertNotIn("goa-ui@0.1.0 prepare", out + err)
        self.assertIn("Preparing the terminal UI", out)
        self.assertTrue(out.endswith("\r\033[2K"), repr(out))   # the status line is wiped before the UI draws

    def test_a_failed_build_shows_what_npm_said(self):
        got, out, err = self.build(1, None)
        self.assertIsNone(got)
        self.assertIn("Building the terminal UI failed", err)
        self.assertIn("npm ERR! boom", err)


if __name__ == "__main__":
    unittest.main()
