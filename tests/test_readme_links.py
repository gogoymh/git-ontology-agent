"""Regression tests guarding GOA README against broken badges, dead anchors, and clipped TUI previews."""
import tempfile
import unittest
from pathlib import Path

from tests import readme_links_check as rlc


class TestReadmeLinks(unittest.TestCase):
    def test_real_readme_passes_all_guards(self):
        readme = rlc.ROOT / "README.md"
        local_count, anchor_count = rlc.check(readme)
        self.assertGreaterEqual(local_count, 5)
        self.assertGreaterEqual(anchor_count, 5)
        self.assertNotIn("actions/workflows/ci.yml", readme.read_text(encoding="utf-8"))

    def test_rejects_missing_github_workflow_badge(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            readme = root / "README.md"
            readme.write_text(
                '<a href="https://github.com/gogoymh/git-ontology-agent/actions/workflows/ci.yml">'
                '<img src="https://github.com/gogoymh/git-ontology-agent/actions/workflows/ci.yml/badge.svg" alt="CI"></a>\n',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "missing GitHub Actions workflows"):
                rlc.check(readme)

    def test_rejects_missing_anchor_and_wide_tui_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            readme = root / "README.md"
            readme.write_text("# Real\n\n[Broken](#nope)\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing anchor headings"):
                rlc.check(readme)

            readme.write_text(
                "```text\n╭" + "─" * 98 + "╮\n│ wide │\n╰" + "─" * 98 + "╯\n```\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "terminal UI preview exceeds"):
                rlc.check(readme)


if __name__ == "__main__":
    unittest.main()
