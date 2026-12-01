"""`goa install` writes a `goa` launcher that works from any folder (GOA-107)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(os.name == "nt", "the POSIX launcher")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="goa-install-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "SHELL": "/bin/zsh", "NO_COLOR": "1"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install(self, *args, root=ROOT, env=None):
        return subprocess.run([sys.executable, "-m", "goa", "install", *args], cwd=root,
                              env={**self.env, **(env or {})}, capture_output=True, text=True, timeout=60)

    def goa(self, launcher, *args, cwd=None, env=None):
        return subprocess.run([str(launcher), *args], cwd=cwd or self.tmp, env={**self.env, **(env or {})},
                              capture_output=True, text=True, timeout=120)

    def test_runs_from_any_folder(self):
        bin_dir = self.home / ".local" / "bin"
        env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
        r = self.install(env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        launcher = bin_dir / "goa"
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertNotIn("not on PATH", r.stdout)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "json.py").write_text("raise SystemExit('stray json.py imported')\n")
        found = subprocess.run(["sh", "-c", "command -v goa"], env={**self.env, **env}, capture_output=True,
                               text=True)
        self.assertEqual(found.stdout.strip(), str(launcher))
        v = subprocess.run(["sh", "-c", "goa --version"], cwd=elsewhere, env={**self.env, **env},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(v.returncode, 0, v.stderr)
        self.assertTrue(v.stdout.startswith("goa "), v.stdout)
        d = self.goa(launcher, "demo", "--delay", "0", "--lang", "en", "--repo", str(self.tmp / "conv"),
                     cwd=elsewhere, env=env)
        self.assertEqual(d.returncode, 0, d.stderr)
        self.assertIn("Busan", d.stdout)
        self.assertFalse((elsewhere / ".goa").exists())

    def test_path_hint(self):
        bin_dir = self.tmp / "offpath"
        r = self.install("--bin", str(bin_dir))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((bin_dir / "goa").is_file())
        self.assertIn(f"{bin_dir} is not on PATH", r.stdout)
        self.assertIn(f"export PATH=\"{bin_dir}:$PATH\"", r.stdout)
        self.assertIn("~/.zshrc", r.stdout)
        home_bin = self.install()      # default folder off PATH is shown under $HOME
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', home_bin.stdout)

    def test_moved_checkout(self):
        copy = self.tmp / "checkout"
        shutil.copytree(ROOT / "goa", copy / "goa", ignore=shutil.ignore_patterns("__pycache__"))
        bin_dir = self.tmp / "bin"
        self.assertEqual(self.install("--bin", str(bin_dir), root=copy).returncode, 0)
        self.assertEqual(self.goa(bin_dir / "goa", "--version").returncode, 0)
        copy.rename(self.tmp / "moved")
        r = self.goa(bin_dir / "goa", "--version")
        self.assertEqual(r.returncode, 127)
        self.assertIn("python3 -m goa install", r.stderr)
        self.assertIn(str(copy), r.stderr)

    def test_remove_and_foreign_file(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        foreign = bin_dir / "goa"
        foreign.write_text("#!/bin/sh\necho mine\n")
        r = self.install("--bin", str(bin_dir))
        self.assertEqual(r.returncode, 1)
        self.assertIn("not written by goa install", r.stderr)
        self.assertEqual(self.install("--bin", str(bin_dir), "--remove").returncode, 1)
        self.assertEqual(foreign.read_text(), "#!/bin/sh\necho mine\n")
        foreign.unlink()
        self.assertEqual(self.install("--bin", str(bin_dir)).returncode, 0)
        self.assertEqual(self.install("--bin", str(bin_dir)).returncode, 0)   # reinstall overwrites our own
        r = self.install("--bin", str(bin_dir), "--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(foreign.exists())
        self.assertEqual(list(bin_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
